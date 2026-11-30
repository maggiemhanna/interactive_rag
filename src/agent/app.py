"""FastAPI Interactive Read & Control-Plane microservice (`agent-api`).

Mounts three cohesive read/control-plane routers onto a high-concurrency (`32`) Cloud Run service
sharing a single warm `/tmp/chroma_db/{uid}` cache and `_QUERY_RATE_LIMITER`:
- `src.agent.routes.agent_router`: `POST /agent` and `POST /agent/stream` (LangGraph Agentic RAG + SSE).
- `src.query.routes.query_router`: `POST /query` (top-`k` vectorstore similarity search).
- `src.manage.routes.manage_router`: `GET /collections`, `DELETE /collections/{collection_name}`, and
  `GET`/`DELETE /compliance/my-data` wired with `MEMORY_SAVER` thread inventory and purge hooks.
"""

import uvicorn

from src.agent.display import print_header
from src.agent.routes import agent, agent_router, agent_stream
from src.core.app_factory import create_app
from src.core.config import AGENT_PORT, get_service_port, is_reload_enabled
from src.manage.routes import manage_router
from src.query.routes import query_router

_AGENT_API_DESCRIPTION = (
    "Interactive Read & Control-Plane service for multi-tenant Agentic RAG. "
    "Requires Google Identity Platform / Firebase Bearer JWT authentication (except `/health`) "
    "and enforces RBAC, Model Armor screening, Cloud DLP redaction, EU AI Act Art. 50 "
    "provenance metadata, and GDPR Art. 15/17 self-service DSAR controls."
)

_AGENT_OPENAPI_TAGS = [
    {
        "name": "Health",
        "description": "Shallow unauthenticated container liveness and readiness probe.",
    },
    {
        "name": "Agent",
        "description": "Hardened LangGraph Agentic RAG Q&A (synchronous JSON and SSE streaming).",
    },
    {
        "name": "Query",
        "description": "Direct top-k vectorstore similarity search with Cloud DLP sanitization.",
    },
    {
        "name": "Collections",
        "description": "Tenant-isolated ChromaDB collection listing and deletion.",
    },
    {
        "name": "Compliance",
        "description": "GDPR Art. 15 Right of Access and Art. 17 Right to Erasure endpoints.",
    },
]

app = create_app(
    title="Agentic RAG API",
    service_name="agent-api",
    description=_AGENT_API_DESCRIPTION,
    openapi_tags=_AGENT_OPENAPI_TAGS,
    servers=[
        {"url": "/api/agent", "description": "HTTPS Load Balancer path"},
        {"url": f"http://localhost:{AGENT_PORT}", "description": "Local development"},
    ],
    routers=[
        agent_router,
        query_router,
        manage_router,
    ],
)


def main() -> None:
    """Starts the Uvicorn HTTP server for `agent-api` on `PORT` (default `8001`)."""
    print_header("Agentic RAG Assistant Server Initialized", "magenta")
    port = get_service_port(AGENT_PORT)
    uvicorn.run(
        "src.agent.app:app",
        host="0.0.0.0",
        port=port,
        reload=is_reload_enabled(),
    )


if __name__ == "__main__":
    main()

__all__ = ["agent", "agent_router", "agent_stream", "app", "main"]
