"""Pydantic request and response schemas for Vectorstore Similarity Search (`src.query.schemas`).

Enforces strict collection identifier, query length, top-k (`1..50`), and approved
Vertex AI embedding model guardrails at API deserialization time, and defines the
OpenAPI-typed `QueryResultItem` and `QueryResponse` contracts.
"""

from typing import Annotated, Any, Dict, List

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from src.core.ai_security.guardrails import (
    validate_collection_name,
    validate_embedding_model,
    validate_query_text,
)


class QueryRequest(BaseModel):
    """JSON request schema for `POST /query` similarity search over a Chroma collection."""

    query: Annotated[str, AfterValidator(validate_query_text)] = Field(
        ...,
        description="Query text to search for in vector store",
    )
    collection_name: Annotated[str, AfterValidator(validate_collection_name)] = Field(
        ...,
        description="Name of the Chroma vectorstore collection",
    )
    k: int = Field(
        default=5,
        ge=1,
        le=50,
        description="Number of results to retrieve (1-50)",
    )
    embedding_model: Annotated[str, BeforeValidator(validate_embedding_model)] = Field(
        default="",
        validate_default=True,
        description="Approved Vertex AI embedding model name (defaults to first entry in ALLOWED_EMBEDDING_MODELS)",
    )


class QueryResultItem(BaseModel):
    """Single sanitized document chunk returned by `POST /query`."""

    page_content: str = Field(
        ...,
        description="Cloud DLP-sanitized text content of the matching document chunk.",
    )
    metadata: Dict[str, Any] = Field(
        default_factory=dict,
        description="Chunk metadata dictionary (including `source` filename and 0-indexed `page`).",
    )


class QueryResponse(BaseModel):
    """Structured JSON response returned by `POST /query`."""

    status: str = Field(default="success", description="Request execution status label.")
    query: str = Field(..., description="Validated search query text.")
    collection_name: str = Field(..., description="Target Chroma collection name.")
    results_count: int = Field(
        ...,
        ge=0,
        description="Number of returned document chunks after security screening.",
    )
    results: List[QueryResultItem] = Field(
        default_factory=list,
        description="Ordered list of sanitized matching chunks.",
    )


__all__ = ["QueryRequest", "QueryResponse", "QueryResultItem"]

