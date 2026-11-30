"""Authenticated `/collections` FastAPI router (`src.manage.collections`).

Exposes tenant-scoped `GET /collections` and `DELETE /collections/{collection_name}`
endpoints backed by GCS-synced per-user ChromaDB locks, RBAC role guards, OpenAPI schemas,
and compliance audit logging. Mounted on `agent-api` so collection listings share the warm
`/tmp/chroma_db/{uid}` cache with `/query` and `/agent`.
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field

from src.core.ai_security.guardrails import validate_collection_name
from src.core.ai_security.safety import INTERNAL_ERROR_MESSAGE
from src.core.auth import AuthenticatedUser, require_roles
from src.core.compliance.audit import emit_audit_event
from src.core.config import (
    get_allowed_embedding_models,
    get_allowed_llm_models,
    get_default_embedding_model,
    get_default_llm_model,
)
from src.core.logger import setup_logging
from src.core.storage.chroma import list_collections, remove_collection
from src.core.storage.locks import LockTimeoutError, user_read_lock, user_write_lock
from src.manage.schemas import CollectionDeleteResponse, CollectionListResponse

try:
    from src.core.app_factory import ErrorResponse
except ImportError:

    class ErrorResponse(BaseModel):  # type: ignore[no-redef]
        """Standardized JSON error response schema."""

        detail: str = Field(..., description="Human-readable error description.")


logger = setup_logging(name="manage.collections")

collections_router = APIRouter()


@collections_router.get(
    "/collections",
    response_model=CollectionListResponse,
    response_model_exclude_none=True,
    tags=["Collections"],
    summary="List tenant Chroma collections and approved models",
    responses={
        401: {"model": ErrorResponse, "description": "Missing, expired, revoked, or invalid Bearer token."},
        403: {"model": ErrorResponse, "description": "Insufficient role or email verification/domain policy failure."},
        500: {"model": ErrorResponse, "description": "Internal server error."},
    },
)
def get_collections(
    current_user: AuthenticatedUser = Depends(require_roles("viewer", "user", "admin")),
) -> Dict[str, Any]:
    """Lists all existing ChromaDB collections and chunk counts for the authenticated user.

    Args:
        current_user: Verified `AuthenticatedUser` injected by `require_roles('viewer', 'user', 'admin')`.

    Returns:
        JSON payload conforming to `CollectionListResponse` with `'collections'`, `'details'`,
        and approved LLM/embedding model catalogs.

    Raises:
        HTTPException: HTTP 500 if ChromaDB sync or model catalog configuration fails.
    """
    uid = current_user.uid
    try:
        with user_read_lock(uid) as persist_directory:
            payload = list_collections(persist_directory)
        collections = payload.get("collections", []) if isinstance(payload, dict) else []
        if isinstance(payload, dict):
            payload = {
                **payload,
                "allowed_llm_models": list(get_allowed_llm_models()),
                "allowed_embedding_models": list(get_allowed_embedding_models()),
                "default_llm_model": get_default_llm_model(),
                "default_embedding_model": get_default_embedding_model(),
            }
        emit_audit_event(
            "collection.list",
            uid=uid,
            collection_count=len(collections),
        )
        return payload
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"Error fetching collections for uid='{uid}'.")
        emit_audit_event(
            "collection.list",
            severity="ERROR",
            status="error",
            http_status=500,
            uid=uid,
        )
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@collections_router.delete(
    "/collections/{collection_name}",
    response_model=CollectionDeleteResponse,
    tags=["Collections"],
    summary="Delete a tenant Chroma collection",
    responses={
        401: {"model": ErrorResponse, "description": "Missing, expired, revoked, or invalid Bearer token."},
        403: {"model": ErrorResponse, "description": "Insufficient role or email verification/domain policy failure."},
        404: {"model": ErrorResponse, "description": "Collection not found for this user."},
        409: {"model": ErrorResponse, "description": "Distributed GCS write lock timeout."},
        422: {"model": ErrorResponse, "description": "Invalid collection_name identifier."},
        500: {"model": ErrorResponse, "description": "Internal server error."},
    },
)
def delete_collection(
    collection_name: str = Path(
        ...,
        description="Target Chroma collection name matching ^[a-zA-Z0-9_-]{1,64}$.",
    ),
    current_user: AuthenticatedUser = Depends(require_roles("user", "admin")),
) -> CollectionDeleteResponse:
    """Deletes a specific ChromaDB vector collection belonging to the authenticated user.

    Keeps `collection_name` validation inside the handler so invalid identifiers emit
    structured `collection.delete` audit events before returning HTTP 422.

    Args:
        collection_name: URL path parameter naming the collection to remove.
        current_user: Verified `AuthenticatedUser` injected by `require_roles('user', 'admin')`.

    Returns:
        `CollectionDeleteResponse` confirming deletion of `collection_name`.

    Raises:
        HTTPException: HTTP 404 if absent, HTTP 409 on lock timeout, HTTP 422 on invalid
            collection name, or HTTP 500 on unexpected storage errors.
    """
    uid = current_user.uid
    try:
        safe_collection = validate_collection_name(collection_name)
        with user_write_lock(uid) as persist_directory:
            remove_collection(persist_directory, safe_collection)
            logger.info(
                f"Successfully deleted Chroma collection '{safe_collection}' for uid='{uid}'."
            )
            emit_audit_event(
                "collection.delete",
                uid=uid,
                collection_name=safe_collection,
            )
            return CollectionDeleteResponse(
                status="success",
                message=f"Successfully deleted collection '{safe_collection}'.",
                collection_name=safe_collection,
            )
    except ValueError as e:
        emit_audit_event(
            "collection.delete",
            severity="WARNING",
            status="invalid_request",
            http_status=422,
            uid=uid,
            reason="invalid_collection_name",
        )
        raise HTTPException(status_code=422, detail=str(e))
    except FileNotFoundError as e:
        emit_audit_event(
            "collection.delete",
            severity="WARNING",
            status="not_found",
            http_status=404,
            uid=uid,
            collection_name=collection_name,
        )
        raise HTTPException(status_code=404, detail=str(e))
    except LockTimeoutError as e:
        emit_audit_event(
            "collection.delete",
            severity="WARNING",
            status="lock_timeout",
            http_status=409,
            uid=uid,
            collection_name=collection_name,
        )
        raise HTTPException(status_code=409, detail=str(e))
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"Error deleting collection '{collection_name}' for uid='{uid}'.")
        emit_audit_event(
            "collection.delete",
            severity="ERROR",
            status="error",
            http_status=500,
            uid=uid,
        )
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


__all__ = ["collections_router", "delete_collection", "get_collections"]

