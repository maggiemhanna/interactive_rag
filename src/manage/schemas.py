"""Pydantic OpenAPI response schemas for collection management and GDPR DSAR endpoints (`src.manage.schemas`).

Defines strongly typed contracts for:
- `GET /collections` (`CollectionDetail`, `CollectionListResponse`)
- `DELETE /collections/{collection_name}` (`CollectionDeleteResponse`)
- `GET /compliance/my-data` (`DSARCollectionSummary`, `DSARUploadedPDF`, `UserDataInventoryResponse`)
- `DELETE /compliance/my-data` (`UserDataEraseResponse`)
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class CollectionDetail(BaseModel):
    """Metadata summary for a single tenant ChromaDB collection."""

    name: str = Field(..., description="Validated Chroma collection identifier.")
    count: int = Field(..., ge=0, description="Number of indexed document chunks in the collection.")
    embedding_model: Optional[str] = Field(
        default=None,
        description="Approved Vertex AI embedding model bound to this collection, when known.",
    )


class CollectionListResponse(BaseModel):
    """Response payload returned by `GET /collections`."""

    collections: List[str] = Field(..., description="Ordered list of collection names owned by the user.")
    details: List[CollectionDetail] = Field(
        ...,
        description="Per-collection chunk counts and bound embedding models.",
    )
    allowed_llm_models: List[str] = Field(
        ...,
        description="Server-approved Vertex AI generative LLM model identifiers.",
    )
    allowed_embedding_models: List[str] = Field(
        ...,
        description="Server-approved Vertex AI embedding model identifiers.",
    )
    default_llm_model: str = Field(..., description="Primary default generative LLM model identifier.")
    default_embedding_model: str = Field(..., description="Primary default embedding model identifier.")


class CollectionDeleteResponse(BaseModel):
    """Confirmation payload returned by `DELETE /collections/{collection_name}`."""

    status: str = Field(default="success", description="Deletion status indicator.")
    message: str = Field(..., description="Human-readable deletion confirmation message.")
    collection_name: str = Field(..., description="Name of the deleted Chroma collection.")


class DSARCollectionSummary(BaseModel):
    """Collection summary included inside a GDPR Art. 15 personal data inventory."""

    name: str = Field(..., description="Chroma collection identifier.")
    count: int = Field(..., ge=0, description="Number of stored chunks in the collection.")


class DSARUploadedPDF(BaseModel):
    """Metadata entry for an archived PDF object stored in GCS for the authenticated user."""

    filename: str = Field(..., description="Sanitized original PDF display filename.")
    blob_name: str = Field(..., description="Full GCS object path under the user's upload prefix.")
    size_bytes: int = Field(..., ge=0, description="Stored GCS object size in bytes.")
    updated_at: Optional[str] = Field(
        default=None,
        description="ISO-8601 object last-updated timestamp, if available.",
    )


class UserDataInventoryResponse(BaseModel):
    """GDPR Art. 15 (Right of Access) personal data inventory returned by `GET /compliance/my-data`."""

    uid: str = Field(..., description="Verified tenant user identifier.")
    generated_at: str = Field(..., description="ISO-8601 UTC timestamp when the inventory was generated.")
    region: str = Field(..., description="Pinned single GCP region where tenant data resides.")
    storage_backend: Literal["gcs", "local"] = Field(
        ...,
        description="Active persistence backend (`'gcs'` or `'local'`).",
    )
    gcs_bucket: Optional[str] = Field(
        default=None,
        description="Configured GCS bucket name when running with GCS persistence, else `null`.",
    )
    collection_count: int = Field(..., ge=0, description="Total number of Chroma collections owned.")
    total_chunks: int = Field(..., ge=0, description="Total number of indexed vector chunks across collections.")
    collections: List[DSARCollectionSummary] = Field(
        ...,
        description="Per-collection chunk inventory.",
    )
    uploaded_pdf_count: int = Field(..., ge=0, description="Total archived live PDF objects in GCS.")
    uploaded_pdfs: List[DSARUploadedPDF] = Field(
        ...,
        description="Archived PDF object metadata entries.",
    )
    gcs_live_object_count: int = Field(..., ge=0, description="Number of live GCS objects under `users/{uid}/`.")
    gcs_noncurrent_version_count: int = Field(
        ...,
        ge=0,
        description="Number of noncurrent GCS object versions retained under `users/{uid}/`.",
    )
    gcs_total_bytes: int = Field(..., ge=0, description="Total bytes across live and noncurrent GCS objects.")
    local_cache_bytes: int = Field(..., ge=0, description="Local `/tmp` Chroma and upload cache byte usage.")
    total_bytes: int = Field(..., ge=0, description="Total personal data byte footprint across active storage.")
    memory_thread_count: int = Field(
        ...,
        ge=0,
        description="Number of active LangGraph conversation checkpoint threads for the user.",
    )
    request_id: str = Field(..., description="End-to-end audit correlation identifier.")


class UserDataEraseResponse(BaseModel):
    """GDPR Art. 17 (Right to Erasure) summary returned by `DELETE /compliance/my-data`."""

    status: str = Field(default="success", description="Erasure outcome status indicator.")
    message: str = Field(..., description="Human-readable confirmation of complete erasure.")
    request_id: str = Field(..., description="End-to-end audit correlation identifier.")
    uid: str = Field(..., description="Verified tenant user identifier erased.")
    storage_backend: Literal["gcs", "local"] = Field(
        ...,
        description="Persistence backend erased (`'gcs'` or `'local'`).",
    )
    deleted_gcs_live_objects: int = Field(..., ge=0, description="Count of live GCS objects permanently deleted.")
    deleted_gcs_noncurrent_versions: int = Field(
        ...,
        ge=0,
        description="Count of noncurrent GCS object versions permanently deleted.",
    )
    deleted_local_chroma: bool = Field(..., description="True when local `/tmp/chroma_db/{uid}` was removed.")
    deleted_local_uploads: bool = Field(..., description="True when local `/tmp/uploads/{uid}` was removed.")
    deleted_memory_threads: int = Field(..., ge=0, description="Count of LangGraph conversation threads purged.")
    deleted_identity_account: bool = Field(
        ...,
        description="True when the Identity Platform user account was deleted by this call.",
    )
    identity_deletion_status: str = Field(
        ...,
        description="Identity account deletion outcome (`'deleted'`, `'not_found'`, or `'skipped_local_bypass'`).",
    )


__all__ = [
    "CollectionDeleteResponse",
    "CollectionDetail",
    "CollectionListResponse",
    "DSARCollectionSummary",
    "DSARUploadedPDF",
    "UserDataEraseResponse",
    "UserDataInventoryResponse",
]
