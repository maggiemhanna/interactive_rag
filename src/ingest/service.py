"""ChromaDB batch indexing orchestration (`src.ingest.service`).

Coordinates multi-tenant vector storage writes inside `user_write_lock` with
collection quota enforcement and Vertex AI batch embedding spans.
"""

import os
from typing import List, Optional

from langchain_core.documents import Document

from src.core.ai_security.guardrails import validate_embedding_model
from src.core.compliance.policy import enforce_collection_quota
from src.core.logger import setup_logging
from src.core.observability.tracing import start_span
from src.core.storage import (
    add_documents_to_fts,
    get_vectorstore,
    resolve_collection_embedding_model,
    user_write_lock,
)

logger = setup_logging(name="ingest.service")


def ingest_documents(
    uid: str,
    documents: List[Document],
    collection_name: str,
    embedding_model: Optional[str] = None,
) -> None:
    """Indexes document chunks into `uid`'s ChromaDB (`chroma/`) and SQLite FTS5 (`fts/`) inside the write lock.

    Re-verifies `MAX_COLLECTIONS_PER_USER` inside `user_write_lock` to prevent concurrent
    multi-instance new-collection uploads from bypassing the tenant collection quota, indexes
    chunks in batches of 100 into ChromaDB, and appends the same chunks to the collection's
    persisted FTS5 inverted index (`fts/<collection_name>.sqlite3`).

    Args:
        uid: Verified tenant user identifier.
        documents: List of PII-redacted, split `Document` chunks to embed and store.
        collection_name: Validated target Chroma collection identifier.
        embedding_model: Optional approved Vertex AI embedding model identifier.

    Returns:
        None.

    Raises:
        ValueError: If `embedding_model` is unapproved or `collection_name` is invalid.
        HTTPException: HTTP 403 if the user collection quota is reached while holding the write lock.
        LockTimeoutError: If the distributed GCS write lock cannot be acquired in time.
    """
    safe_embedding_model = validate_embedding_model(embedding_model)
    with user_write_lock(uid) as persist_directory:
        enforce_collection_quota(
            uid=uid,
            collection_name=collection_name,
            persist_directory=persist_directory,
        )
        if not os.path.exists(persist_directory):
            os.makedirs(persist_directory)

        resolved_embedding_model = resolve_collection_embedding_model(
            persist_directory=persist_directory,
            collection_name=collection_name,
            embedding_model=safe_embedding_model,
        )

        with start_span(
            "ingest.ingest_documents",
            stage="embedding",
            collection_name=collection_name,
            chunks_count=len(documents),
        ):
            vectorstore = None
            try:
                vectorstore = get_vectorstore(
                    collection_name=collection_name,
                    persist_directory=persist_directory,
                    embedding_model=resolved_embedding_model,
                )

                batch_size = 100
                total_chunks = len(documents)
                for i in range(0, total_chunks, batch_size):
                    batch = documents[i : i + batch_size]
                    vectorstore.add_documents(documents=batch)
                    logger.info(
                        f"Ingested batch {i // batch_size + 1} / {(total_chunks - 1) // batch_size + 1} "
                        f"({len(batch)} chunks) into collection '{collection_name}'."
                    )

                try:
                    raw_col = getattr(vectorstore, "_collection", None)
                    if raw_col is not None and hasattr(raw_col, "modify"):
                        existing_meta = getattr(raw_col, "metadata", None) or {}
                        raw_col.modify(
                            metadata={
                                **(existing_meta if isinstance(existing_meta, dict) else {}),
                                "embedding_model": resolved_embedding_model,
                            }
                        )
                except Exception as meta_err:
                    logger.warning(
                        f"Unable to persist embedding_model metadata on collection '{collection_name}': {meta_err}"
                    )

                add_documents_to_fts(
                    user_dir=persist_directory,
                    collection_name=collection_name,
                    documents=documents,
                )

                logger.info(
                    f"Successfully added {total_chunks} documents to collection '{collection_name}' in '{persist_directory}'."
                )
            except Exception as e:
                logger.error(f"Error updating vectorstore: {e}")
                raise
            finally:
                del vectorstore


__all__ = ["ingest_documents"]
