"""Pydantic request and response schemas for Document Ingestion (`src.ingest.schemas`).

Enforces strict collection identifier and approved Vertex AI embedding model
guardrails at API deserialization time, and defines the `IngestResponse` OpenAPI contract.
"""

from typing import Annotated, List, Union

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field

from src.core.ai_security.guardrails import (
    validate_collection_name,
    validate_embedding_model,
)


class IngestRequest(BaseModel):
    """JSON request schema for local-development `POST /ingest` calls using `pdf_paths`."""

    pdf_paths: Union[str, List[str]] = Field(
        ...,
        description="Path or list of paths (or a single path) to PDF files to ingest",
    )
    collection_name: Annotated[str, AfterValidator(validate_collection_name)] = Field(
        ...,
        description="Name of the Chroma vectorstore collection",
    )
    embedding_model: Annotated[str, BeforeValidator(validate_embedding_model)] = Field(
        default="",
        validate_default=True,
        description="Approved Vertex AI embedding model name (defaults to first entry in ALLOWED_EMBEDDING_MODELS)",
    )


class IngestResponse(BaseModel):
    """Structured JSON confirmation returned by `POST /ingest` after vector indexing."""

    status: str = Field(default="success", description="Ingestion operation status indicator.")
    message: str = Field(..., description="Human-readable summary of chunks and collection indexed.")
    chunks_added: int = Field(..., ge=0, description="Total number of chunks indexed into ChromaDB.")
    collection_name: str = Field(..., description="Validated target Chroma collection name.")
    embedding_model: str = Field(..., description="Approved Vertex AI embedding model used.")
    processed_files: List[str] = Field(
        ...,
        description="Ordered list of sanitized PDF filenames or local paths processed.",
    )


__all__ = ["IngestRequest", "IngestResponse"]

