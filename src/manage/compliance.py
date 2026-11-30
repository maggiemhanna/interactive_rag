"""Self-service GDPR Data Subject Access Request (DSAR) FastAPI router (`src.manage.compliance`).

Exposes authenticated `/compliance/my-data` `GET` (Art. 15 Right of Access) and `DELETE`
(Art. 17 Right to Erasure) endpoints, inspecting and purging in-memory LangGraph conversation
checkpoints, GCS and local `/tmp` storage, and Identity Platform user accounts.
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from src.agent.memory import MEMORY_SAVER
from src.core.ai_security.safety import INTERNAL_ERROR_MESSAGE
from src.core.auth import AuthenticatedUser, require_roles
from src.core.compliance.audit import emit_audit_event
from src.core.compliance.dsar import get_user_data_inventory, purge_all_user_data
from src.core.context import get_request_id
from src.core.logger import setup_logging
from src.core.storage.locks import LockTimeoutError
from src.manage.schemas import UserDataEraseResponse, UserDataInventoryResponse

try:
    from src.core.app_factory import ErrorResponse
except ImportError:

    class ErrorResponse(BaseModel):  # type: ignore[no-redef]
        """Standardized JSON error response schema."""

        detail: str = Field(..., description="Human-readable error description.")


logger = setup_logging(name="manage.compliance")

compliance_router = APIRouter()


@compliance_router.get(
    "/compliance/my-data",
    response_model=UserDataInventoryResponse,
    tags=["Compliance"],
    summary="Export GDPR Art. 15 personal data inventory",
    responses={
        401: {"model": ErrorResponse, "description": "Missing, expired, revoked, or invalid Bearer token."},
        403: {"model": ErrorResponse, "description": "Insufficient role or email verification/domain policy failure."},
        500: {"model": ErrorResponse, "description": "Internal server error."},
    },
)
def export_my_data_inventory(
    current_user: AuthenticatedUser = Depends(require_roles("viewer", "user", "admin")),
) -> Dict[str, Any]:
    """GDPR Art. 15 (Right of Access) — returns per-user inventory of collections, PDFs, bytes, and threads.

    Args:
        current_user: Verified `AuthenticatedUser` injected by `require_roles('viewer', 'user', 'admin')`.

    Returns:
        JSON inventory dictionary conforming to `UserDataInventoryResponse`.

    Raises:
        HTTPException: HTTP 500 if inventory inspection fails.
    """
    uid = current_user.uid
    try:
        inventory = get_user_data_inventory(uid, checkpointer=MEMORY_SAVER)

        emit_audit_event(
            "dsar.export_inventory",
            uid=uid,
            collection_count=inventory["collection_count"],
            total_chunks=inventory["total_chunks"],
            uploaded_pdf_count=inventory["uploaded_pdf_count"],
            gcs_live_object_count=inventory["gcs_live_object_count"],
            gcs_noncurrent_version_count=inventory["gcs_noncurrent_version_count"],
            total_bytes=inventory["total_bytes"],
            memory_thread_count=inventory["memory_thread_count"],
        )
        return inventory
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"Error building DSAR data inventory for uid='{uid}'.")
        emit_audit_event(
            "dsar.export_inventory",
            severity="ERROR",
            status="error",
            http_status=500,
            uid=uid,
        )
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@compliance_router.delete(
    "/compliance/my-data",
    response_model=UserDataEraseResponse,
    tags=["Compliance"],
    summary="Erase all stored data, memory, and Identity account (GDPR Art. 17)",
    responses={
        401: {"model": ErrorResponse, "description": "Missing, expired, revoked, or invalid Bearer token."},
        403: {"model": ErrorResponse, "description": "Insufficient role or email verification/domain policy failure."},
        409: {"model": ErrorResponse, "description": "Distributed GCS write lock timeout (identity left intact for retry)."},
        500: {"model": ErrorResponse, "description": "Internal error or partial failure during Identity Platform account deletion."},
    },
)
def erase_my_data(
    current_user: AuthenticatedUser = Depends(require_roles("user", "admin")),
) -> UserDataEraseResponse:
    """GDPR Art. 17 (Right to Erasure) — permanently deletes GCS versions, caches, memory, and Identity account.

    Args:
        current_user: Verified `AuthenticatedUser` injected by `require_roles('user', 'admin')`.

    Returns:
        `UserDataEraseResponse` detailing erased GCS objects, local caches, memory threads,
        and Identity Platform account deletion status.

    Raises:
        HTTPException: HTTP 409 if the GCS write lock times out; HTTP 500 on partial failure or
            internal storage/identity error (safe for idempotent retry).
    """
    uid = current_user.uid
    try:
        purge_result = purge_all_user_data(uid, checkpointer=MEMORY_SAVER)

        emit_audit_event(
            "dsar.erase_user_data",
            uid=uid,
            storage_backend=purge_result["storage_backend"],
            deleted_gcs_live_objects=purge_result["deleted_gcs_live_objects"],
            deleted_gcs_noncurrent_versions=purge_result["deleted_gcs_noncurrent_versions"],
            deleted_local_chroma=purge_result["deleted_local_chroma"],
            deleted_local_uploads=purge_result["deleted_local_uploads"],
            deleted_memory_threads=purge_result["deleted_memory_threads"],
            deleted_identity_account=purge_result["deleted_identity_account"],
            identity_deletion_status=purge_result["identity_deletion_status"],
        )
        return UserDataEraseResponse(
            status="success",
            message=(
                "All personal data, vector collections, archived PDFs, conversation history, "
                "and account identity records have been permanently erased."
            ),
            request_id=get_request_id(),
            **purge_result,
        )
    except LockTimeoutError as e:
        emit_audit_event(
            "dsar.erase_user_data",
            severity="WARNING",
            status="lock_timeout",
            http_status=409,
            uid=uid,
        )
        raise HTTPException(status_code=409, detail=str(e))
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"Error erasing DSAR user data for uid='{uid}'.")
        if not getattr(exc, "_dsar_partial_failure_audited", False):
            emit_audit_event(
                "dsar.erase_user_data",
                severity="ERROR",
                status="error",
                http_status=500,
                uid=uid,
            )
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


__all__ = ["compliance_router", "erase_my_data", "export_my_data_inventory"]

