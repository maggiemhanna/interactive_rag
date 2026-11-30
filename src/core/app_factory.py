"""Shared FastAPI application factory for InteractiveRAG microservices.

Constructs standardized FastAPI instances (`ingest-api` and `agent-api`) wired with
OpenAPI metadata, CORS origin policies, `RequestCorrelationMiddleware`
(`X-Request-Id` / `X-Cloud-Trace-Context`), end-of-request Cloud Trace span flushing,
unauthenticated `/health` probes, graceful shutdown flushing for audit and telemetry
dispatchers, and explicit domain routers supplied by each service.
"""

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List, Optional, Sequence

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

import src.core.config  # noqa: F401 - ensures .env files are loaded
from src.core.config import get_allowed_origins
from src.core.context import RequestCorrelationMiddleware
from src.core.logger import setup_logging
from src.core.observability.telemetry import shutdown_telemetry_dispatcher
from src.core.observability.tracing import flush_request_spans

logger = setup_logging(name="core.app_factory")


class ErrorResponse(BaseModel):
    """Standardized JSON error payload returned by HTTP error responses."""

    detail: str = Field(..., description="Sanitized human-readable error description.")


class HealthResponse(BaseModel):
    """Shallow container liveness and readiness probe payload returned by `GET /health`."""

    status: str = Field(..., description="Health status indicator (`'ok'` when healthy).")
    service: str = Field(
        ...,
        description="Logical microservice identifier (`'ingest-api'` or `'agent-api'`).",
    )


class _RequestSpanFlushMiddleware:
    """Pure ASGI middleware flushing per-request Cloud Trace spans before context reset."""

    def __init__(self, app: Any) -> None:
        """Initializes the span-flush middleware wrapper.

        Args:
            app: Downstream ASGI application callable.
        """
        self.app = app

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        """Forwards ASGI events and flushes collected request spans in a `finally` block.

        Args:
            scope: ASGI connection scope dictionary.
            receive: ASGI receive awaitable.
            send: ASGI send awaitable.
        """
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        try:
            await self.app(scope, receive, send)
        finally:
            try:
                flush_request_spans()
            except Exception as exc:
                logger.warning(f"Failed to flush per-request Cloud Trace spans: {exc}")


@asynccontextmanager
async def _app_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manages FastAPI startup and shutdown lifecycle hooks.

    Ensures buffered compliance audit and AI telemetry queues are flushed cleanly before
    container shutdown.

    Args:
        app: Active `FastAPI` microservice application instance.

    Yields:
        Control back to FastAPI while serving HTTP requests.
    """
    _ = app
    try:
        yield
    finally:
        try:
            from src.core.compliance import audit as audit_module

            shutdown_audit = getattr(audit_module, "shutdown_audit_dispatcher", None)
            if callable(shutdown_audit):
                shutdown_audit()
        except Exception as exc:
            logger.warning(f"Audit dispatcher shutdown encountered an error: {exc}")

        try:
            shutdown_telemetry_dispatcher()
        except Exception as exc:
            logger.warning(f"Telemetry dispatcher shutdown encountered an error: {exc}")


def create_app(
    title: str,
    service_name: str,
    *,
    routers: Optional[Sequence[APIRouter]] = None,
    description: str = "",
    openapi_tags: Optional[List[Dict[str, Any]]] = None,
    servers: Optional[List[Dict[str, str]]] = None,
) -> FastAPI:
    """Creates a FastAPI service configured with OpenAPI metadata, CORS, correlation, and health probes.

    Args:
        title: OpenAPI specification title for the FastAPI application.
        service_name: Logical microservice identifier (`'ingest-api'` or `'agent-api'`).
        routers: Optional sequence of FastAPI `APIRouter` instances to mount on this service.
        description: Optional Markdown description published in the OpenAPI `info` object.
        openapi_tags: Optional OpenAPI tag metadata list describing route groups.
        servers: Optional OpenAPI `servers` list advertising load-balancer and local URLs.

    Returns:
        Configured `FastAPI` application instance.
    """
    app = FastAPI(
        title=title,
        version="1.0.0",
        description=description,
        openapi_tags=openapi_tags,
        servers=servers,
        lifespan=_app_lifespan,
    )

    allowed_origins = get_allowed_origins()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials="*" not in allowed_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id"],
    )
    # Registered before RequestCorrelationMiddleware so it runs inside the bound RequestContext
    # and flushes spans before reset_request_context runs.
    app.add_middleware(_RequestSpanFlushMiddleware)
    app.add_middleware(RequestCorrelationMiddleware, service_name=service_name)

    @app.get(
        "/health",
        response_model=HealthResponse,
        tags=["Health"],
        summary="Shallow container health check",
    )
    async def health_check() -> HealthResponse:
        """Unauthenticated shallow container liveness and readiness probe endpoint for Cloud Run.

        Returns:
            `HealthResponse` indicating `status='ok'` and the logical `service` name.
        """
        return HealthResponse(status="ok", service=service_name)

    if routers:
        for router in routers:
            app.include_router(router)
    return app


__all__ = ["ErrorResponse", "HealthResponse", "create_app"]

