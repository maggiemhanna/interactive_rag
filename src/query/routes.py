"""FastAPI `/query` router (`src.query.routes`).

Exposes authenticated `POST /query` similarity search mounted on `agent-api` so read-path
vector queries share the warm `/tmp/chroma_db/{uid}` cache and `_QUERY_RATE_LIMITER` with
`/agent` and `/collections` and never contend with CPU-bound PDF ingestion.
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException

from src.core.ai_security.armor import SecurityScreeningUnavailableError
from src.core.ai_security.safety import (
    INTERNAL_ERROR_MESSAGE,
    SCREENING_UNAVAILABLE_MESSAGE,
)
from src.core.app_factory import ErrorResponse
from src.core.auth import AuthenticatedUser, require_roles
from src.core.compliance.audit import emit_audit_event
from src.core.compliance.policy import enforce_query_rate_limit
from src.core.logger import setup_logging
from src.core.observability.state import get_quarantined_chunks_count
from src.core.observability.telemetry import emit_telemetry_event
from src.core.storage import LockTimeoutError
from src.query.schemas import QueryRequest, QueryResponse
from src.query.service import search_collection

logger = setup_logging(name="query.routes")

query_router = APIRouter()

_QUERY_ERROR_RESPONSES: Dict[int | str, Dict[str, Any]] = {
    401: {
        "model": ErrorResponse,
        "description": "Missing, malformed, expired, revoked, or invalid Bearer ID token.",
    },
    403: {
        "model": ErrorResponse,
        "description": "Insufficient role permissions, unverified email, or blocked email domain.",
    },
    404: {
        "model": ErrorResponse,
        "description": "Requested Chroma collection was not found for the authenticated user.",
    },
    409: {
        "model": ErrorResponse,
        "description": "Distributed tenant ChromaDB lock contention timeout.",
    },
    422: {
        "model": ErrorResponse,
        "description": "Request payload failed schema, model allowlist, or guardrail validation.",
    },
    429: {
        "model": ErrorResponse,
        "description": "Per-user query rate limit exceeded.",
    },
    500: {
        "model": ErrorResponse,
        "description": "Sanitized internal server error.",
    },
    503: {
        "model": ErrorResponse,
        "description": "Model Armor / Cloud DLP screening or identity verification unavailable.",
    },
}


@query_router.post(
    "/query",
    response_model=QueryResponse,
    tags=["Query"],
    summary="Run top-k similarity search over a collection",
    responses=_QUERY_ERROR_RESPONSES,
)
def query(
    request: QueryRequest,
    user: AuthenticatedUser = Depends(require_roles("viewer", "user", "admin")),
) -> Dict[str, Any]:
    """Executes top-`k` vector similarity search over a user's Chroma collection.

    Args:
        request: Validated `QueryRequest` specifying `query`, `collection_name`, `k`, and `embedding_model`.
        user: Verified `AuthenticatedUser` satisfying RBAC (`viewer`, `user`, or `admin`).

    Returns:
        JSON response conforming to `QueryResponse` containing sanitized chunk `results` and `results_count`.

    Raises:
        HTTPException: With status `401`/`403` on auth/RBAC denial, `404` when the collection
            does not exist, `409` on distributed lock timeout, `429` on rate-limit excess,
            `503` when fail-closed security screening is unavailable, or `500` on unexpected errors.
    """
    uid = user if isinstance(user, str) else user.uid
    try:
        enforce_query_rate_limit(uid)
        results = search_collection(
            uid=uid,
            query=request.query,
            collection_name=request.collection_name,
            k=request.k,
            embedding_model=request.embedding_model,
        )
        quarantined_chunks = get_quarantined_chunks_count()
        emit_audit_event(
            "vectorstore.query",
            uid=uid,
            collection_name=request.collection_name,
            embedding_model=request.embedding_model,
            k=request.k,
            results_count=len(results),
            query=request.query,
        )
        emit_telemetry_event(
            "vectorstore.query",
            uid=uid,
            collection_name=request.collection_name,
            embedding_model=request.embedding_model,
            k=request.k,
            results_count=len(results),
            quarantined_chunks=quarantined_chunks,
            query=request.query,
        )
        return {
            "status": "success",
            "query": request.query,
            "collection_name": request.collection_name,
            "results_count": len(results),
            "results": results,
        }
    except SecurityScreeningUnavailableError as e:
        emit_audit_event(
            "vectorstore.query",
            severity="ERROR",
            status="screening_unavailable",
            reason=e.reason,
            http_status=503,
            uid=uid,
            collection_name=request.collection_name,
            query=request.query,
        )
        raise HTTPException(status_code=503, detail=SCREENING_UNAVAILABLE_MESSAGE)
    except LockTimeoutError as e:
        emit_audit_event(
            "vectorstore.query",
            severity="WARNING",
            status="lock_timeout",
            http_status=409,
            uid=uid,
            collection_name=request.collection_name,
            query=request.query,
        )
        raise HTTPException(status_code=409, detail=str(e))
    except FileNotFoundError as e:
        emit_audit_event(
            "vectorstore.query",
            severity="WARNING",
            status="not_found",
            http_status=404,
            uid=uid,
            collection_name=request.collection_name,
            query=request.query,
        )
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception:
        logger.exception(
            f"Failed to query vectorstore collection '{request.collection_name}' for uid='{uid}'."
        )
        emit_audit_event(
            "vectorstore.query",
            severity="ERROR",
            status="error",
            http_status=500,
            uid=uid,
            collection_name=request.collection_name,
            query=request.query,
        )
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


__all__ = ["query", "query_router"]

