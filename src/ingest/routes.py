"""FastAPI `/ingest` router (`src.ingest.routes`).

Exposes authenticated `POST /ingest` on the dedicated `ingest-api` Cloud Run service
so heavy PDF parsing, PII redaction, chunking, Vertex AI embedding, and GCS snapshot sync
are completely isolated from interactive `/query`, `/collections`, and `/agent` requests.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from src.core.ai_security.armor import SecurityScreeningUnavailableError
from src.core.ai_security.safety import (
    INTERNAL_ERROR_MESSAGE,
    SCREENING_UNAVAILABLE_MESSAGE,
)
from src.core.auth import AuthenticatedUser, require_roles
from src.core.compliance.audit import emit_audit_event
from src.core.logger import setup_logging
from src.core.observability.telemetry import emit_telemetry_event
from src.core.storage import LockTimeoutError
from src.ingest.schemas import IngestRequest, IngestResponse
from src.ingest.service import ingest_documents
from src.ingest.upload_parser import prepare_payload

try:
    from src.core.app_factory import ErrorResponse
except ImportError:

    class ErrorResponse(BaseModel):  # type: ignore[no-redef]
        """Standardized JSON error response schema."""

        detail: str = Field(..., description="Human-readable error description.")


logger = setup_logging(name="ingest.routes")

ingest_router = APIRouter()

_INGEST_REQUEST_BODY_OPENAPI = {
    "required": True,
    "content": {
        "multipart/form-data": {
            "schema": {
                "type": "object",
                "required": ["collection_name"],
                "properties": {
                    "files": {
                        "type": "array",
                        "items": {"type": "string", "format": "binary"},
                        "description": "One or more PDF documents to parse, PII-redact, chunk, and index.",
                    },
                    "file": {
                        "type": "string",
                        "format": "binary",
                        "description": "Optional single PDF file upload field alias.",
                    },
                    "collection_name": {
                        "type": "string",
                        "pattern": "^[a-zA-Z0-9_-]{1,64}$",
                        "description": "Target Chroma vectorstore collection name.",
                    },
                    "embedding_model": {
                        "type": "string",
                        "description": "Optional approved Vertex AI embedding model identifier.",
                    },
                    "pdf_paths": {
                        "type": "string",
                        "description": "Local development only (forbidden on Cloud Run): newline-separated server PDF paths.",
                    },
                },
            }
        },
        "application/json": {
            "schema": IngestRequest.model_json_schema(),
        },
    },
}


@ingest_router.post(
    "/ingest",
    response_model=IngestResponse,
    tags=["Ingestion"],
    summary="Ingest PDF documents into a Chroma collection",
    openapi_extra={"requestBody": _INGEST_REQUEST_BODY_OPENAPI},
    responses={
        400: {
            "model": ErrorResponse,
            "description": "Invalid PDF payload, unsupported content type, or file/chunk ceiling exceeded.",
        },
        401: {
            "model": ErrorResponse,
            "description": "Missing, expired, revoked, or invalid Bearer token.",
        },
        403: {
            "model": ErrorResponse,
            "description": "Insufficient role, unverified/disallowed email, collection quota exceeded, or server path rejected on Cloud Run.",
        },
        404: {
            "model": ErrorResponse,
            "description": "Local-dev server PDF file path not found.",
        },
        409: {
            "model": ErrorResponse,
            "description": "Distributed GCS write lock timeout.",
        },
        413: {
            "model": ErrorResponse,
            "description": "Uploaded PDF exceeds MAX_UPLOAD_MB.",
        },
        422: {
            "model": ErrorResponse,
            "description": "Invalid collection_name or unsupported embedding_model.",
        },
        429: {
            "model": ErrorResponse,
            "description": "Per-user ingestion rate limit exceeded.",
        },
        500: {
            "model": ErrorResponse,
            "description": "Internal server error during document ingestion.",
        },
        503: {
            "model": ErrorResponse,
            "description": "Model Armor / Cloud DLP screening unavailable in fail-closed mode.",
        },
    },
)
async def ingest(
    request: Request,
    current_user: AuthenticatedUser = Depends(require_roles("user", "admin")),
) -> IngestResponse:
    """Loads, PII-redacts, chunks, and indexes uploaded PDF documents into the user's Chroma collection.

    Offloads blocking PDF parsing, Model Armor SDP redaction, Chroma embedding, and GCS sync
    work to worker threads via `asyncio.to_thread` so the Uvicorn event loop remains responsive
    for `/health` liveness probes during large multi-PDF uploads.

    Args:
        request: Raw FastAPI `Request` carrying multipart PDF uploads or local JSON `pdf_paths`.
        current_user: Verified `AuthenticatedUser` injected by `require_roles('user', 'admin')`.

    Returns:
        `IngestResponse` confirming `chunks_added`, `collection_name`, and `processed_files`.

    Raises:
        HTTPException: HTTP 400/403/404/409/413/422/429/500/503 on validation, auth, lock,
            quota, screening, or internal errors.
    """
    uid = current_user.uid
    payload = None
    try:
        payload = await prepare_payload(request=request, uid=uid)

        logger.info(
            f"Ingesting {len(payload.chunks)} chunks for uid='{uid}' into collection '{payload.collection_name}' "
            f"(embedding_model='{payload.embedding_model}', files={payload.processed_files})."
        )

        await asyncio.to_thread(
            ingest_documents,
            uid=uid,
            documents=payload.chunks,
            collection_name=payload.collection_name,
            embedding_model=payload.embedding_model,
        )

        await asyncio.to_thread(
            emit_audit_event,
            "document.ingest",
            uid=uid,
            collection_name=payload.collection_name,
            embedding_model=payload.embedding_model,
            chunks_added=len(payload.chunks),
            file_count=len(payload.processed_files),
            processed_files=payload.processed_files,
        )
        await asyncio.to_thread(
            emit_telemetry_event,
            "document.ingest",
            uid=uid,
            collection_name=payload.collection_name,
            embedding_model=payload.embedding_model,
            chunks_added=len(payload.chunks),
            file_count=len(payload.processed_files),
        )

        return IngestResponse(
            status="success",
            message=(
                f"Successfully added {len(payload.chunks)} document chunks to collection "
                f"'{payload.collection_name}'."
            ),
            chunks_added=len(payload.chunks),
            collection_name=payload.collection_name,
            embedding_model=payload.embedding_model,
            processed_files=payload.processed_files,
        )
    except SecurityScreeningUnavailableError as e:
        await asyncio.to_thread(
            emit_audit_event,
            "document.ingest",
            severity="ERROR",
            status="screening_unavailable",
            reason=e.reason,
            http_status=503,
            uid=uid,
            collection_name=payload.collection_name if payload else None,
        )
        raise HTTPException(status_code=503, detail=SCREENING_UNAVAILABLE_MESSAGE)
    except LockTimeoutError as e:
        await asyncio.to_thread(
            emit_audit_event,
            "document.ingest",
            severity="WARNING",
            status="lock_timeout",
            http_status=409,
            uid=uid,
            collection_name=payload.collection_name if payload else None,
        )
        raise HTTPException(status_code=409, detail=str(e))
    except FileNotFoundError as e:
        logger.error(f"File not found error during ingestion for uid='{uid}': {e}")
        await asyncio.to_thread(
            emit_audit_event,
            "document.ingest",
            severity="WARNING",
            status="not_found",
            http_status=404,
            uid=uid,
            collection_name=payload.collection_name if payload else None,
        )
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException as e:
        await asyncio.to_thread(
            emit_audit_event,
            "document.ingest",
            severity="WARNING",
            status="rejected",
            uid=uid,
            http_status=e.status_code,
            collection_name=payload.collection_name if payload else None,
        )
        raise
    except Exception:
        logger.exception(f"Failed to ingest documents for uid='{uid}'.")
        await asyncio.to_thread(
            emit_audit_event,
            "document.ingest",
            severity="ERROR",
            status="error",
            http_status=500,
            uid=uid,
            collection_name=payload.collection_name if payload else None,
        )
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


__all__ = ["ingest", "ingest_router"]

