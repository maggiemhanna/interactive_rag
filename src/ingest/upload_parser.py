"""HTTP upload parser, binary PDF validator, and per-request `/tmp` staging manager (`src.ingest.upload_parser`).

Handles both `multipart/form-data` binary PDF uploads and local-dev `application/json`
`pdf_paths` payloads for `POST /ingest`:
- Blocks `pdf_paths` server filesystem reads inside Cloud Run (`HTTP 403`).
- Validates `%PDF-` magic header bytes, non-empty payloads, `MAX_UPLOAD_MB` (`HTTP 413`),
  `MAX_FILES_PER_REQUEST` (`HTTP 400`), and `MAX_CHUNKS_PER_INGEST` (`HTTP 400`).
- Defers optional GCS upload archiving (`ARCHIVE_UPLOADS_TO_GCS=true`, default `False`) until
  after PDF parsing, chunk ceiling validation, and page-level PII redaction succeed, and
  guarantees per-request `/tmp/uploads/{uid}/{request_uuid}` cleanup inside a `finally` block.
"""

import asyncio
import contextlib
from dataclasses import dataclass
import os
import shutil
from typing import Any, List, Optional, Tuple
import uuid

from fastapi import HTTPException, Request
from langchain_core.documents import Document
from pydantic import ValidationError

from src.core.ai_security.guardrails import (
    sanitize_filename,
    validate_chunk_count,
    validate_collection_name,
    validate_embedding_model,
    validate_file_count,
    validate_pdf_bytes,
    validate_server_pdf_paths,
)
from src.core.compliance.policy import (
    enforce_collection_quota,
    enforce_ingest_rate_limit,
)
from src.core.config import (
    get_max_upload_mb,
    is_archive_uploads_to_gcs_enabled,
)
from src.core.logger import setup_logging
from src.core.storage import archive_upload, get_upload_user_dir
from src.ingest.schemas import IngestRequest
from src.ingest.splitter import split_pdfs

logger = setup_logging(name="ingest.upload_parser")


@dataclass
class IngestPayload:
    """Validated and chunked document ingestion payload ready for Chroma indexing.

    Attributes:
        chunks: Split LangChain `Document` chunks enriched with `source` and optional `gcs_uri`.
        processed_files: Ordered list of sanitized filenames or local paths processed.
        collection_name: Validated target Chroma collection identifier.
        embedding_model: Approved Vertex AI embedding model identifier.
    """

    chunks: List[Document]
    processed_files: List[str]
    collection_name: str
    embedding_model: str


def _parse_json_body(
    body: Any,
) -> Tuple[List[str], str, str]:
    """Validates a JSON `/ingest` payload with `IngestRequest` and extracts normalized fields.

    Args:
        body: Parsed JSON value from `await request.json()`.

    Returns:
        Tuple `(raw_server_paths, collection_name, embedding_model)`.

    Raises:
        HTTPException: HTTP 422 if `body` fails `IngestRequest` schema or guardrail validation.
    """
    try:
        parsed = IngestRequest.model_validate(body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail=exc.errors(include_url=False, include_context=False),
        ) from exc

    raw_items = [parsed.pdf_paths] if isinstance(parsed.pdf_paths, str) else parsed.pdf_paths
    raw_server_paths = [p.strip() for p in raw_items if p.strip()]
    return raw_server_paths, parsed.collection_name, parsed.embedding_model


def _validate_ingest_params(
    uid: str,
    collection_name: Optional[str],
    embedding_model: Optional[str],
) -> Tuple[str, str]:
    """Validates `collection_name` and `embedding_model` (HTTP 422) and enforces rate limits (HTTP 429) and collection quotas (HTTP 403).

    Args:
        uid: Verified tenant user identifier.
        collection_name: Candidate Chroma collection identifier.
        embedding_model: Optional candidate Vertex AI embedding model identifier.

    Returns:
        Tuple `(safe_collection_name, safe_embedding_model)`.

    Raises:
        HTTPException: HTTP 422/429/403 when parameter validation, rate-limit, or quota checks fail.
    """
    try:
        safe_col = validate_collection_name(collection_name)
        safe_emb = validate_embedding_model(embedding_model)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    enforce_ingest_rate_limit(uid)
    enforce_collection_quota(uid, safe_col)
    return safe_col, safe_emb


def _stage_uploaded_file(save_path: str, content: bytes) -> None:
    """Writes validated PDF bytes to an ephemeral per-request `/tmp` staging path.

    Args:
        save_path: Absolute path inside the request's temporary upload directory.
        content: Pre-validated PDF binary payload.
    """
    with open(save_path, "wb") as f:
        f.write(content)


def _process_and_optionally_archive(
    uid: str,
    uploaded_files_info: List[Tuple[str, str]],
    raw_server_paths: List[str],
) -> Tuple[List[Document], List[str]]:
    """Extracts, PII-redacts, chunks, and validates PDFs before optionally archiving to GCS or local uploads.

    Runs inside `asyncio.to_thread()` so blocking PDF parsing, Model Armor SDP RPCs, and
    storage I/O never stall the Uvicorn event loop. Defers `archive_upload()` until after
    `split_pdfs()`, `validate_chunk_count()`, and PII redaction succeed, and skips
    archiving altogether unless `ARCHIVE_UPLOADS_TO_GCS=true`.

    Args:
        uid: Verified tenant user identifier.
        uploaded_files_info: List of `(local_tmp_path, sanitized_filename)` upload pairs.
        raw_server_paths: List of validated local-dev filesystem PDF paths.

    Returns:
        Tuple `(all_chunks, processed_files)` ready for Chroma and FTS5 indexing.

    Raises:
        HTTPException: HTTP 400 if chunk count exceeds `MAX_CHUNKS_PER_INGEST`.
        FileNotFoundError: When a local-dev `pdf_paths` entry does not exist on disk.
        SecurityScreeningUnavailableError: If fail-closed PII redaction screening fails.
    """
    all_chunks: List[Document] = []
    processed_files: List[str] = []
    pending_upload_batches: List[Tuple[str, str, List[Document]]] = []

    for save_path, display_name in uploaded_files_info:
        file_chunks = split_pdfs([save_path])
        for chunk in file_chunks:
            chunk.metadata["source"] = display_name
        all_chunks.extend(file_chunks)
        validate_chunk_count(len(all_chunks))
        pending_upload_batches.append((save_path, display_name, file_chunks))
        processed_files.append(display_name)

    for server_path in raw_server_paths:
        file_chunks = split_pdfs([server_path])
        all_chunks.extend(file_chunks)
        validate_chunk_count(len(all_chunks))
        processed_files.append(server_path)

    if pending_upload_batches and is_archive_uploads_to_gcs_enabled():
        for save_path, display_name, file_chunks in pending_upload_batches:
            gcs_uri = archive_upload(uid, save_path, display_name)
            if gcs_uri:
                for chunk in file_chunks:
                    chunk.metadata["gcs_uri"] = gcs_uri

    return all_chunks, processed_files


async def prepare_payload(request: Request, uid: str) -> IngestPayload:
    """Parses JSON or multipart PDF uploads, enforces upload ceilings, redacts/splits chunks, and cleans `/tmp`.

    Args:
        request: Incoming FastAPI `Request` (`multipart/form-data` or `application/json`).
        uid: Verified tenant user identifier.

    Returns:
        `IngestPayload` containing PII-redacted, validated document chunks and collection metadata.

    Raises:
        HTTPException: HTTP 400/403/413/422/429 when validation, quota, rate-limit, or ceiling checks fail.
        FileNotFoundError: When a local-dev `pdf_paths` entry does not exist on disk.
        SecurityScreeningUnavailableError: When fail-closed Model Armor ingestion screening fails.
    """
    content_type = request.headers.get("content-type", "")
    raw_server_paths: List[str] = []
    uploaded_files_info: List[Tuple[str, str]] = []  # (local_path, display_name)
    collection_name: str = ""
    embedding_model: str = ""

    max_upload_bytes = get_max_upload_mb() * 1024 * 1024

    user_upload_dir = get_upload_user_dir(uid)
    request_upload_dir: Optional[str] = None

    try:
        if "application/json" in content_type:
            body = await request.json()
            raw_server_paths, raw_col, raw_emb = _parse_json_body(body)
            collection_name, embedding_model = await asyncio.to_thread(
                _validate_ingest_params, uid, raw_col, raw_emb
            )
        elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
            async with request.form() as form:
                raw_col = form.get("collection_name")
                if isinstance(raw_col, list):
                    raw_col = raw_col[0] if raw_col else None
                col_str = raw_col if isinstance(raw_col, str) else None

                raw_embedding = form.get("embedding_model")
                if isinstance(raw_embedding, list):
                    raw_embedding = raw_embedding[0] if raw_embedding else None
                emb_str = raw_embedding if isinstance(raw_embedding, str) else None

                collection_name, embedding_model = await asyncio.to_thread(
                    _validate_ingest_params, uid, col_str, emb_str
                )

                # Handle pdf_paths field if provided in form
                paths_param = form.getlist("pdf_paths")
                for p in paths_param:
                    if isinstance(p, str) and p.strip():
                        for single_p in p.replace("\r\n", "\n").split("\n"):
                            single_p = single_p.strip()
                            if single_p:
                                raw_server_paths.append(single_p)

                # Handle uploaded files in an isolated per-user, per-request /tmp directory
                files = form.getlist("files")
                if not files and "file" in form:
                    files = form.getlist("file")

                valid_uploads = [f for f in files if hasattr(f, "filename") and f.filename]
                validate_file_count(len(valid_uploads) + len(raw_server_paths))

                if valid_uploads:
                    request_upload_dir = os.path.join(user_upload_dir, uuid.uuid4().hex)
                    os.makedirs(request_upload_dir, exist_ok=True)

                    used_names = set()
                    for idx, file_item in enumerate(valid_uploads):
                        safe_name = sanitize_filename(file_item.filename)
                        save_name = f"{idx}_{safe_name}" if safe_name in used_names else safe_name
                        used_names.add(save_name)

                        # Bounded read: read at most max_upload_bytes + 1 so oversized uploads fail fast
                        content = validate_pdf_bytes(
                            await file_item.read(max_upload_bytes + 1),
                            safe_name,
                        )

                        save_path = os.path.join(request_upload_dir, save_name)
                        await asyncio.to_thread(_stage_uploaded_file, save_path, content)

                        uploaded_files_info.append((save_path, safe_name))
        else:
            try:
                body = await request.json()
                raw_server_paths, raw_col, raw_emb = _parse_json_body(body)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(
                    status_code=400,
                    detail="Unsupported Content-Type. Please send application/json or multipart/form-data.",
                )
            collection_name, embedding_model = await asyncio.to_thread(
                _validate_ingest_params, uid, raw_col, raw_emb
            )

        validate_server_pdf_paths(raw_server_paths, uid)
        validate_file_count(len(uploaded_files_info) + len(raw_server_paths))

        if not uploaded_files_info and not raw_server_paths:
            raise HTTPException(
                status_code=400,
                detail="No PDF files uploaded or PDF paths provided.",
            )

        all_chunks, processed_files = await asyncio.to_thread(
            _process_and_optionally_archive,
            uid,
            uploaded_files_info,
            raw_server_paths,
        )

        return IngestPayload(
            chunks=all_chunks,
            processed_files=processed_files,
            collection_name=collection_name,
            embedding_model=embedding_model,
        )
    finally:
        if request_upload_dir and os.path.exists(request_upload_dir):
            shutil.rmtree(request_upload_dir, ignore_errors=True)
        with contextlib.suppress(OSError):
            if os.path.exists(user_upload_dir) and not os.listdir(user_upload_dir):
                os.rmdir(user_upload_dir)


__all__ = ["IngestPayload", "prepare_payload"]
