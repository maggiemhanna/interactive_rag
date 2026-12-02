"""FastAPI `/agent` and `/agent/stream` router (`src.agent.routes`).

Exposes authenticated `POST /agent` (grounded JSON or Server-Sent Events) and
`POST /agent/stream` (dedicated SSE stream) on `agent-api`.
"""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from src.agent.memory import MEMORY_SAVER
from src.agent.schemas import AgentRequest, AgentResponse
from src.agent.service import (
    SSE_HEADERS,
    emit_agent_query_events,
    stream_events,
    stream_sse,
)
from src.core.ai_security.armor import (
    SecurityScreeningUnavailableError,
    ensure_screening_available,
)
from src.core.ai_security.safety import (
    INTERNAL_ERROR_MESSAGE,
    SCREENING_UNAVAILABLE_MESSAGE,
)
from src.core.app_factory import ErrorResponse
from src.core.auth import AuthenticatedUser, require_roles
from src.core.compliance.audit import emit_audit_event
from src.core.compliance.policy import enforce_query_rate_limit
from src.core.compliance.provenance import build_compliance_metadata
from src.core.context import scrub_query_fields
from src.core.logger import setup_logging
from src.core.storage import LockTimeoutError, require_collection, user_read_lock

logger = setup_logging(name="agent.routes")

agent_router = APIRouter()

_SSE_STREAM_RESPONSE: Dict[str, Any] = {
    "description": (
        "Server-Sent Events (`text/event-stream`) yielding message events, a terminal "
        "`compliance` provenance frame, and `data: [DONE]`."
    ),
    "content": {
        "text/event-stream": {
            "schema": {
                "type": "string",
                "example": (
                    'data: {"event": "message", "message": {"type": "ai", "content": "..."}}\n\n'
                    "data: [DONE]\n\n"
                ),
            }
        }
    },
}

_AGENT_ERROR_RESPONSES: Dict[int | str, Dict[str, Any]] = {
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


@agent_router.post(
    "/agent",
    response_model=AgentResponse,
    tags=["Agent"],
    summary="Run an Agentic RAG turn (JSON or SSE stream)",
    responses={
        200: _SSE_STREAM_RESPONSE,
        **_AGENT_ERROR_RESPONSES,
    },
)
def agent(
    request: AgentRequest,
    user: AuthenticatedUser = Depends(require_roles("viewer", "user", "admin")),
) -> Any:
    """Executes an Agentic RAG turn for `user`, returning grounded JSON or an SSE `StreamingResponse`.

    Pre-validates per-user query rate limits, Model Armor fail-closed configuration, and the
    tenant's synced ChromaDB collection before starting execution so rate-limited, unscreened,
    or missing-collection requests fail fast across both JSON and SSE streaming modes.

    Args:
        request: Validated `AgentRequest` specifying `query`, `collection_name`, models, and `stream`.
        user: Verified `AuthenticatedUser` satisfying RBAC (`viewer`, `user`, or `admin`).

    Returns:
        JSON dictionary conforming to `AgentResponse` when `stream=False`, or an SSE
        `StreamingResponse` when `stream=True`.

    Raises:
        HTTPException: With status `401`/`403` on auth/RBAC denial, `404` when the collection
            does not exist, `409` on distributed lock timeout, `429` on rate-limit excess,
            `503` when fail-closed security screening is unavailable, or `500` on unexpected errors.
    """
    uid = user if isinstance(user, str) else user.uid
    scoped_thread_id = f"{uid}:{request.thread_id}"
    try:
        enforce_query_rate_limit(uid)
        ensure_screening_available()

        scrubbed = scrub_query_fields({"query": request.query})
        logger.info(
            f"Received Agentic RAG query from uid='{uid}' for collection '{request.collection_name}' "
            f"(query_sha256='{scrubbed['query_sha256']}', query_chars={scrubbed['query_chars']}, stream={request.stream})."
        )

        # Pre-validate user's synced ChromaDB & collection so missing collections return 404 even when stream=True
        with user_read_lock(uid) as persist_directory:
            MEMORY_SAVER.sync_user_workspace(uid, persist_directory)
            require_collection(persist_directory, request.collection_name)

            if request.stream:
                return StreamingResponse(
                    stream_sse(
                        uid=uid,
                        request=request,
                        scoped_thread_id=scoped_thread_id,
                    ),
                    media_type="text/event-stream",
                    headers=SSE_HEADERS,
                )

            events = list(
                stream_events(
                    query=request.query,
                    collection_name=request.collection_name,
                    thread_id=scoped_thread_id,
                    model_name=request.model_name,
                    embedding_model=request.embedding_model,
                    persist_directory=persist_directory,
                    verbose_console=False,
                )
            )

        formatted_messages = [evt["message"] for evt in events]
        final_answer = ""
        for msg in reversed(formatted_messages):
            if msg["type"] == "ai" and msg.get("content"):
                final_answer = msg["content"]
                break

        compliance_meta = build_compliance_metadata(
            model_name=request.model_name,
            answer=final_answer,
            messages=formatted_messages,
            scoped_thread_id=scoped_thread_id,
            checkpointer=MEMORY_SAVER,
        ).model_dump()

        emit_agent_query_events(
            uid=uid,
            request=request,
            stream=False,
            final_answer=final_answer,
            compliance_meta=compliance_meta,
        )

        return AgentResponse(
            status="success",
            query=request.query,
            answer=final_answer,
            collection_name=request.collection_name,
            messages=formatted_messages,
            compliance=compliance_meta,
        ).model_dump()
    except SecurityScreeningUnavailableError as e:
        logger.error(
            f"Fail-closed screening unavailable on /agent for uid='{uid}' (reason={e.reason})."
        )
        emit_audit_event(
            "agent.query",
            severity="ERROR",
            status="screening_unavailable",
            reason=e.reason,
            http_status=503,
            uid=uid,
            collection_name=request.collection_name,
            model_name=request.model_name,
            embedding_model=request.embedding_model,
            stream=request.stream,
            query=request.query,
        )
        raise HTTPException(status_code=503, detail=SCREENING_UNAVAILABLE_MESSAGE)
    except LockTimeoutError as e:
        emit_audit_event(
            "agent.query",
            severity="WARNING",
            status="lock_timeout",
            http_status=409,
            uid=uid,
            collection_name=request.collection_name,
            model_name=request.model_name,
            embedding_model=request.embedding_model,
            stream=request.stream,
            query=request.query,
        )
        raise HTTPException(status_code=409, detail=str(e))
    except FileNotFoundError as e:
        logger.error(f"Collection not found for uid='{uid}': {e}")
        emit_audit_event(
            "agent.query",
            severity="WARNING",
            status="not_found",
            http_status=404,
            uid=uid,
            collection_name=request.collection_name,
            model_name=request.model_name,
            embedding_model=request.embedding_model,
            stream=request.stream,
            query=request.query,
        )
        raise HTTPException(status_code=404, detail=str(e))
    except HTTPException:
        raise
    except Exception:
        logger.exception(f"Error running Agentic RAG for uid='{uid}'.")
        emit_audit_event(
            "agent.query",
            severity="ERROR",
            status="error",
            http_status=500,
            uid=uid,
            collection_name=request.collection_name,
            model_name=request.model_name,
            embedding_model=request.embedding_model,
            stream=request.stream,
            query=request.query,
        )
        raise HTTPException(status_code=500, detail=INTERNAL_ERROR_MESSAGE)


@agent_router.post(
    "/agent/stream",
    response_class=StreamingResponse,
    tags=["Agent"],
    summary="Stream an Agentic RAG turn via Server-Sent Events",
    responses={
        200: _SSE_STREAM_RESPONSE,
        **_AGENT_ERROR_RESPONSES,
    },
)
def agent_stream(
    request: AgentRequest,
    user: AuthenticatedUser = Depends(require_roles("viewer", "user", "admin")),
) -> StreamingResponse:
    """Dedicated Server-Sent Events (`text/event-stream`) endpoint forcing `stream=True`.

    Args:
        request: Validated `AgentRequest` payload.
        user: Verified `AuthenticatedUser` satisfying RBAC (`viewer`, `user`, or `admin`).

    Returns:
        `StreamingResponse` yielding SSE `message`, `compliance`, and `[DONE]` frames.

    Raises:
        HTTPException: Same error status codes (`401`, `403`, `404`, `409`, `429`, `500`, `503`)
            as `POST /agent` if pre-flight checks fail before streaming starts.
    """
    return agent(request=request.model_copy(update={"stream": True}), user=user)


__all__ = ["agent", "agent_router", "agent_stream"]

