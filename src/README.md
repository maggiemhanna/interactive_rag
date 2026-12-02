# InteractiveRAG - Source Module Documentation (`/src`)

This directory contains the Python backend packages for **InteractiveRAG**, a multi-tenant, compliance-aware Agentic Retrieval-Augmented Generation platform powered by **LangGraph**, **Google Cloud Vertex AI** (`gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-2.5-flash-lite`, `gemini-embedding-001`, `text-embedding-004`, `text-embedding-005`), **Google Cloud Model Armor + Cloud DLP**, **ChromaDB**, **Google Cloud Storage**, and **FastAPI**.

To prevent CPU- and memory-intensive PDF ingestion from blocking interactive queries or agent chat, the backend is organized into **4 modular domain packages** (`src/ingest`, `src/manage`, `src/query`, `src/agent`) plus shared platform infrastructure (`src/core`), deployed across **2 specialized backend Cloud Run services**:
1. **`ingest-api` (`src.ingest.app:app`, Port 8000)**: Mounts **only** `src/ingest` (`POST /ingest` + `GET /health`) with low concurrency (`4`) and heavy vertical resources (`2 vCPU / 4Gi RAM`), offloading blocking PDF parsing, pre-embedding PII redaction, and vector indexing via `asyncio.to_thread` so `/health` liveness probes stay responsive.
2. **`agent-api` (`src.agent.app:app`, Port 8001)**: Mounts `src/query` (`POST /query`), `src/manage` (`GET /collections`, `DELETE /collections/{collection_name}`, `GET/DELETE /compliance/my-data`), and `src/agent` (`POST /agent`, `POST /agent/stream`, `GET /health`) with high concurrency (`32`), sharing a single warm `/tmp/chroma_db/{uid}` cache and unified per-UID rate limiter.

Both microservices publish deterministic OpenAPI 3.1 contracts (`docs/openapi/ingest-api.openapi.json` and `docs/openapi/agent-api.openapi.json`) enforced in CI via `make check-openapi` and `tests/test_openapi.py`.

---

## Table of Contents

- [1. `src/core/` - Shared Platform, Storage, AI Security, Compliance & Observability](#1-srccore---shared-platform-storage-ai-security-compliance--observability)
  - [Core Infrastructure](#core-infrastructure)
  - [`src/core/storage/` - Multi-Tenant Persistence, Incremental Delta Sync & Distributed Locking](#srccorestorage---multi-tenant-persistence-incremental-delta-sync--distributed-locking)
  - [`src/core/ai_security/` - Model Armor, Chunk Quarantine, Pre-Embedding DLP & Guardrails](#srccoreai_security---model-armor-chunk-quarantine-pre-embedding-dlp--guardrails)
  - [`src/core/compliance/` - Data Residency, Async Audit Logging, Provenance & DSAR](#srccorecompliance---data-residency-async-audit-logging-provenance--dsar)
  - [`src/core/observability/` - Observability, Batched Cloud Trace & Async Telemetry](#srccoreobservability---observability-batched-cloud-trace--async-telemetry)
- [2. `src/ingest/` - Dedicated Document Ingestion Service (`ingest-api`, Port 8000)](#2-srcingest---dedicated-document-ingestion-service-ingest-api-port-8000)
  - [Core Responsibilities](#core-responsibilities)
  - [Ingestion & Privacy Flow Diagram](#ingestion--privacy-flow-diagram)
  - [API Endpoints Reference (`http://localhost:8000`)](#api-endpoints-reference-httplocalhost8000)
  - [Usage & Examples](#usage--examples)
- [3. `src/manage/` - Collection Management & GDPR Self-Service Package](#3-srcmanage---collection-management--gdpr-self-service-package)
- [4. `src/query/` - Direct Vector Similarity Search Package](#4-srcquery---direct-vector-similarity-search-package)
- [5. `src/agent/` - Unified Interactive Agent, Query & Management Service (`agent-api`, Port 8001)](#5-srcagent---unified-interactive-agent-query--management-service-agent-api-port-8001)
  - [Core Responsibilities](#core-responsibilities-1)
  - [Auth & Agentic RAG Request Sequence Diagram](#auth--agentic-rag-request-sequence-diagram)
  - [LangGraph Agent Workflow](#langgraph-agent-workflow)
  - [API Endpoints Reference (`http://localhost:8001`)](#api-endpoints-reference-httplocalhost8001)
  - [Streaming & Provenance Events](#streaming--provenance-events)
  - [Usage & Examples](#usage--examples-1)
- [6. OpenAPI Specifications & Contract Verification](#6-openapi-specifications--contract-verification)
- [Prerequisites & Environment Setup](#prerequisites--environment-setup)
- [Directory & Module Reference](#directory--module-reference)

---

## 1. `src/core/` - Shared Platform, Storage, AI Security, Compliance & Observability

`src/core/` centralizes cross-cutting platform infrastructure and domain packages shared by both Cloud Run backend services (`ingest-api` and `agent-api`). In plain English, every security check, storage lock, audit log, and performance metric passes through one shared core so both microservices behave consistently and never drift out of sync.

### Core Infrastructure
- **`config.py`**: Single canonical source of truth for loading root `.env` settings (matching [`.env.example`](../.env.example)) and parsing all environment variables via typed runtime getters—including single-region pinning (`get_google_cloud_project`, `get_google_cloud_location`, `get_model_armor_location`), strict auth controls (`is_auth_check_revoked_enabled`, `is_auth_require_email_verified`, `get_auth_allowed_email_domains`, `is_auth_require_explicit_role`), ingestion privacy flags (`is_archive_uploads_to_gcs_enabled` defaulting to `False`, `is_chunk_block_on_rai_enabled` defaulting to `False`), async dispatcher bounds (`get_audit_queue_maxsize`, `get_audit_batch_max_size`), model allowlists, `/tmp` cache caps, and automatic `unittest`/`pytest` safeguards disabling live Cloud Logging/Cloud Trace calls during offline test runs.
- **`context.py`**: Manages per-request `contextvars` correlation state (`RequestContext`, `RequestCorrelationMiddleware`, `hash_query`, `scrub_query_fields`) tracking sanitized `X-Request-Id`, Cloud Trace ID, active span ID, authenticated `uid`, and a thread-safe `data` store for domain modules.
- **`auth.py`**: Verifies Google Identity Platform / Firebase RS256 Bearer JWTs via `HTTPBearer` (`bearer_scheme` declaring `FirebaseBearerAuth` in OpenAPI while hiding local-only `X-Dev-User-Id` with `include_in_schema=False`). Enforces `check_revoked=is_auth_check_revoked_enabled()` (default `True`), classifies `UserDisabledError` as `HTTP 403` and upstream `CertificateFetchError` / `FirebaseError` outages as `HTTP 503` (avoiding 401 refresh storms), validates `email_verified`, `AUTH_ALLOWED_EMAIL_DOMAINS`, and RBAC role claims (`VALID_ROLES = {"viewer", "user", "admin"}` via `require_roles(*allowed_roles)`), enforces path-safe `uid` validation (`validate_uid`), blocks `AUTH_DISABLED` bypasses inside Cloud Run, and provides idempotent `delete_identity_user(uid)` for GDPR Art. 17 account erasure.
- **`logger.py`**: Configures structured ANSI-colored console logs locally and single-line GCP JSON logging in Cloud Run (`setup_logging`, `format_dict_for_logs`).
- **`app_factory.py`**: Provides `create_app()` to assemble OpenAPI metadata (`version="1.0.0"`, `description`, `openapi_tags`, `servers`), shared `ErrorResponse` and `HealthResponse` schemas, CORS middleware, `RequestCorrelationMiddleware`, `_RequestSpanFlushMiddleware` (flushing per-request Cloud Trace spans in `finally:` while request CPU is active), `_app_lifespan` shutdown hooks (draining queued audit and telemetry events before SIGTERM), `async def health_check()` (`GET /health`), and an explicit `routers` sequence (`[ingest_router]` on `ingest-api`; `[agent_router, query_router, manage_router]` on `agent-api`).

### `src/core/storage/` - Multi-Tenant Persistence, SQLite FTS5, Delta Sync & Distributed Locking
- **`paths.py`**: Isolates per-user local directories (`users/{uid}/{version.json, uploads/, chroma/, fts/}`, ephemeral `/tmp/uploads/{uid}`), constructs GCS object prefixes, checkpoints `chroma/chroma.sqlite3` WAL files, reads local snapshot `workspace_id`, and evicts cached Chroma `SharedSystemClient` registries (`release_client_cache`).
- **`fts.py`**: Manages per-collection persisted SQLite FTS5 inverted indexes (`fts/<collection_name>.sqlite3`) with hyphen-preserving `unicode61` tokenization and read-only native `bm25()` lexical queries (`add_documents_to_fts`, `search_fts`, `remove_fts_index`).
- **`gcs_sync.py`**: Pulls and pushes per-user `chroma/`, `fts/`, and root `version.json` snapshots between `/tmp` and `gs://<bucket>/users/{uid}/` (leaving `uploads/` and `locks/` untouched) with incremental MD5 delta sync (`_compute_file_md5_base64`), `version.json` invalidation, and opt-in PDF archiving via `archive_upload` (disabled by default when `ARCHIVE_UPLOADS_TO_GCS=false`; archives to GCS or `<user_dir>/uploads/` when `ARCHIVE_UPLOADS_TO_GCS=true`).
- **`locks.py`**: Coordinates per-user `threading.RLock` instances, distributed `if_generation_match=0` GCS write locks (`write.lock`) with TTL stale-lock recovery (`user_write_lock`, `user_read_lock`), and bounded `/tmp` `tmpfs` LRU cache eviction (`evict_tmp_cache` enforcing `CHROMA_TMP_MAX_BYTES=512 MiB` and `CHROMA_TMP_MIN_FREE_BYTES=256 MiB`).
- **`chroma.py`**: Instantiates regional Vertex AI `GoogleGenerativeAIEmbeddings`, persists and resolves each collection's bound `embedding_model` in Chroma collection metadata (`get_collection_embedding_model`, `resolve_collection_embedding_model`), executes normalized hybrid search combining dense Chroma vector similarity (`chroma/`) and persisted SQLite FTS5 (`fts/<collection_name>.sqlite3`, with single-pass `BM25Retriever` fallback when absent) via Reciprocal Rank Fusion (`similarity_search_with_scores`), and manages per-user collections (`get_vectorstore`, `require_collection`, `list_collections`, `remove_collection`).

### `src/core/ai_security/` - Model Armor, Chunk Quarantine, Pre-Embedding DLP & Guardrails
- **`armor.py`**: Executes regional Google Cloud Model Armor + Cloud Data Loss Prevention (SDP) screening across all four stages:
  1. **User Prompts (`screen_user_prompt`)**: Blocks prompt injections, jailbreaks, malicious URIs, and unsafe content before Gemini runs.
  2. **Ingestion Page Redaction (`sanitize_ingestion_texts`)**: Redacts sensitive PII/secrets on extracted PDF page text **before** chunk splitting and embedding (with whitespace-safe `<= 32 KB` segmentation and `ThreadPoolExecutor(max_workers=8)`), preventing entities split across chunk boundaries from leaking into Vertex AI embeddings or ChromaDB.
  3. **Retrieved-Chunk Screening & Quarantine (`screen_chunk_text`, `sanitize_chunk_text`, `sanitize_retrieved_documents`)**: Calls Model Armor's **`sanitize_user_prompt`** RPC (instead of `sanitize_model_response`) so untrusted retrieved passages evaluate `pi_and_jailbreak`, `malicious_uri`, `csam`, and SDP concurrently, failing closed on `EXECUTION_SKIPPED` or inspect-only templates. Poisoned chunks are quarantined (`security.chunk_blocked`, recorded with `action="quarantined"`, `stage="retrieval"`) while clean chunks remain available (and `CHUNK_BLOCK_ON_RAI` remains `false` by default to prevent false positives on domain PDFs).
  4. **Final Model Outputs (`sanitize_model_output`)**: Redacts PII/credentials and blocks unsafe replies prior to returning JSON or SSE events.
- **`safety.py`**: Standardized user-safe refusal and fallback error messages shared across Model Armor screening, bounded agent execution, and REST/SSE error responses (`PROMPT_BLOCKED_MESSAGE`, `SAFETY_REFUSAL_MESSAGE`, `RECURSION_LIMIT_MESSAGE`, `SCREENING_UNAVAILABLE_MESSAGE`, `INTERNAL_ERROR_MESSAGE`).
- **`guardrails.py`**: Server-enforced LLM and embedding model allowlists (`validate_llm_model`, `validate_embedding_model`), collection and tool identifier sanitization (`validate_collection_name`, `safe_tool_name`), query/upload/chunk ceilings (`validate_query_text`, `validate_file_count`, `validate_chunk_count`), PDF file-signature and upload path guardrails (`sanitize_filename`, `validate_pdf_bytes`, `validate_server_pdf_paths`), and XML spotlighting for retrieved chunks (`EMPTY_RETRIEVAL_MARKER`, `format_retrieved_chunks`).

### `src/core/compliance/` - Data Residency, Async Audit Logging, Provenance & DSAR
- **`residency.py`**: Enforces single-region GCP locations (`validate_gcp_region`), rejecting `global` and multi-region specifiers (`us`, `eu`, `asia`, `nam4`, `eur4`) before any Vertex AI or Model Armor client call.
- **`state.py`**: Manages per-request compliance guardrail and retrieval state (`GUARDRAIL_FILTER_LABELS`, `mark_pii_filtered`, `mark_model_armor_active`, `record_guardrail_action`, `record_retrieved_chunks`) stored on `RequestContext`.
- **`audit.py`**: Emits PII-free, SHA-256 query-scrubbed audit records (`emit_audit_event`) asynchronously via a bounded background `queue.Queue` (`AUDIT_QUEUE_MAXSIZE=1000`, `AUDIT_BATCH_MAX_SIZE=50`) with a lazy daemon thread, 0 ms linger batch drain (safe under Cloud Run `cpu_idle=true`), `log_struct`/`batch` Cloud Logging publishing to `interactiverag-audit-<env>`, immediate `AUDIT_EVENT <json>` stdout fallback on `queue.Full` or publish failure, synchronous `_audit_listeners` for tests, and `flush_audit_events()` / `shutdown_audit_dispatcher()` registered on FastAPI lifespan and `atexit`.
- **`policy.py`**: Enforces per-user sliding-window rate limiters (`enforce_ingest_rate_limit`, `enforce_query_rate_limit`) and collection count quotas (`enforce_collection_quota`).
- **`provenance.py`**: Extracts inline `[source, p.X]` citations (`count_inline_citations`) and builds EU AI Act Article 50 transparency, citation grounding, and Model Armor provenance metadata (`ComplianceMetadata`, `GuardrailAction`, `build_compliance_metadata`). Retrieval-stage chunk quarantines (`action="quarantined"`, `stage="retrieval"`) are distinguished from terminal blocks (`stage in {"input", "model", "output"}`) so grounded answers derived from clean remaining chunks stay accurately marked `ai_generated=True` and `grounded=True`.
- **`dsar.py`**: Executes GDPR Article 15 data inventory (`get_user_data_inventory`), Article 17 hard erasure (`purge_all_user_data`) wiping live + noncurrent versioned GCS blobs, local `/tmp` caches, and `{uid}:*` memory threads **first** before calling `delete_identity_user(uid)` **last** (preserving the user's ability to retry if a storage lock fails, and emitting `status="partial_failure"` if storage succeeds but Identity deletion fails), plus dependency-injected memory thread inspection/cleanup (`list_user_memory_threads`, `clear_user_memory`).

### `src/core/observability/` - Observability, Batched Cloud Trace & Async Telemetry
- **`logging.py`**: Enriches `LogRecord` instances from `RequestContext`, scrubs raw queries into `query_sha256` / `query_chars` (`RequestContextLogFilter`), and formats single-line Cloud Logging JSON (`GCPJsonFormatter`).
- **`state.py`**: Manages per-request observability state accumulators (`get_elapsed_latency_ms`, `record_ttft`, `record_token_usage`, `record_retrieval_scores`, `record_tool_call`, `record_quarantined_chunks`, `record_span`, `get_stage_latency_ms`) stored on `RequestContext`.
- **`tracing.py`**: Provides `start_span(name, stage=None, **attributes)` for hierarchical per-stage span timing, reusing a thread-safe cached `TraceServiceClient` singleton (`_get_trace_client()`, `reset_trace_client()`) with scrubbed bounded attributes (`<= 32` keys) and error `status` fields, and flushing completed request spans once per request via `client.batch_write_spans` (`flush_request_spans()`).
- **`telemetry.py`**: Captures LLM token usage (`record_llm_usage`), retrieval similarity scores (`record_retrieval_metrics`), and quarantined chunk counts (`quarantined_chunks`), publishing per-request AI telemetry records (`emit_telemetry_event`) asynchronously via a bounded background `queue.Queue` dispatcher (`TELEMETRY_QUEUE_MAXSIZE=1000`, `TELEMETRY_BATCH_MAX_SIZE=50`, 0 ms linger drain, `TELEMETRY_EVENT <json>` stdout fallback, `flush_telemetry_events()`, `shutdown_telemetry_dispatcher()`) to `interactiverag-telemetry-<env>`.

---

## 2. `src/ingest/` - Dedicated Document Ingestion Service (`ingest-api`, Port 8000)

### Core Responsibilities
`src/ingest/` isolates CPU- and memory-heavy PDF parsing, pre-embedding PII redaction, text splitting, batch embedding, and ChromaDB HNSW indexing into a dedicated Cloud Run service (`ingest-api`) so uploads never block interactive queries or agent chat:
1. **Upload Staging & Deferred Archiving (`upload_parser.py`)**: Parses JSON or multipart `/ingest` payloads, enforces `require_roles("user", "admin")`, per-user ingestion rate limits, and collection quotas, delegates `%PDF-` magic-byte checks, filename sanitization, server path validation (blocked in Cloud Run), `MAX_UPLOAD_MB` (`413`), `MAX_FILES_PER_REQUEST` (`400`), and `MAX_CHUNKS_PER_INGEST` (`400`) to `src/core/ai_security/guardrails.py`, stages uploads inside `/tmp/uploads/{uid}/{request_id}`, and guarantees cleanup. Raw PDF archiving (`archive_upload`) is deferred until after chunk-limit validation and PII redaction pass, and is disabled by default (`ARCHIVE_UPLOADS_TO_GCS=false`).
2. **Page-Level Pre-Embedding PII Redaction & Chunking (`splitter.py`)**: Loads PDFs page-by-page via `PyPDFLoader`, masks sensitive personal information on full page text via `sanitize_ingestion_texts()` (Model Armor SDP, fail-closed `HTTP 503` in production) **before** splitting into overlapping chunks (`chunk_size=1000`, `chunk_overlap=200`) with `RecursiveCharacterTextSplitter`—so sensitive identifiers straddling chunk boundaries are caught cleanly before Vertex AI embedding.
3. **Batched Vector Indexing (`service.py`)**: Indexes redacted chunks in batches of `100` inside `user_write_lock(uid)` (`ingest_documents`) and pushes incremental MD5 deltas + `version.json` last to CMEK-encrypted GCS.
4. **Dedicated FastAPI Service (`routes.py`, `app.py`, `schemas.py`)**: Exposes **only** `POST /ingest` (returning `IngestResponse`, offloading blocking work via `asyncio.to_thread()` so `/health` remains responsive) and `GET /health` (`HealthResponse`).

### Ingestion & Privacy Flow Diagram

<p align="center">
  <img src="../docs/diagrams/ingestion-pii-encryption-flow.svg" alt="Document Ingestion, Pre-Embedding PII Redaction, KMS CMEK &amp; GDPR Art. 17 Erasure" />
  <br />
  <em>Editable Draw.io source: <a href="../docs/diagrams/ingestion-pii-encryption-flow.drawio"><code>docs/diagrams/ingestion-pii-encryption-flow.drawio</code></a></em>
</p>

### API Endpoints Reference (`http://localhost:8000`)

| Method | Path | Auth / Roles | Content-Type | Response Model | Description |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | N/A | `HealthResponse` | Shallow unauthenticated liveness/readiness probe (`ingest-api`). |
| `POST` | `/ingest` | `FirebaseBearerAuth` (`user`, `admin`) | `multipart/form-data` or `application/json` | `IngestResponse` | Parses, PII-redacts, chunks, and indexes PDFs into a tenant Chroma collection. |

### Usage & Examples

#### Starting the Service
```bash
python -m src.ingest
# Or via uvicorn directly:
uvicorn src.ingest.app:app --host 0.0.0.0 --port 8000 --reload
```

#### Multipart PDF Upload
```bash
curl -X POST "http://localhost:8000/ingest" \
  -F "files=@./data/Stock_Market_Performance_2024.pdf" \
  -F "collection_name=stock_market_vs"
```

---

## 3. `src/manage/` - Collection Management & GDPR Self-Service Package

`src/manage/` encapsulates tenant collection lifecycle management and GDPR Articles 15 & 17 self-service rights with typed OpenAPI contracts, mounted onto `agent-api`:
- **`schemas.py`**: Defines OpenAPI response schemas (`CollectionDetail`, `CollectionListResponse`, `CollectionDeleteResponse`, `DSARCollectionSummary`, `DSARUploadedPDF`, `UserDataInventoryResponse`, `UserDataEraseResponse`).
- **`collections.py`**: Defines `collections_router`:
  - `GET /collections` (`require_roles("viewer", "user", "admin")`, `response_model=CollectionListResponse`, `response_model_exclude_none=True`): Returns collection names, chunk counts, each collection's bound `embedding_model`, and approved LLM/embedding model catalogs.
  - `DELETE /collections/{collection_name}` (`require_roles("user", "admin")`, `response_model=CollectionDeleteResponse`): Validates collection name inside the handler (preserving `collection.delete` audit events) and deletes the collection locally and in GCS.
- **`compliance.py`**: Defines `compliance_router`:
  - `GET /compliance/my-data` (`require_roles("viewer", "user", "admin")`, `response_model=UserDataInventoryResponse`): Passes `MEMORY_SAVER` into `get_user_data_inventory()`.
  - `DELETE /compliance/my-data` (`require_roles("user", "admin")`, `response_model=UserDataEraseResponse`): Passes `MEMORY_SAVER` into `purge_all_user_data()`, erasing GCS versions, local caches, and memory threads before deleting the user's Identity Platform account.
- **`routes.py`**: Defines `manage_router`, combining `collections_router` and `compliance_router` onto `agent-api`.

---

## 4. `src/query/` - Direct Vector Similarity Search Package

`src/query/` encapsulates direct top-$k$ hybrid search (dense vector similarity + sparse BM25 lexical matching via Reciprocal Rank Fusion) against a user's ChromaDB collection, mounted onto `agent-api`:
- **`schemas.py`**: Defines `QueryRequest` (validating collection name, query text, `k`, and embedding model allowlist), `QueryResultItem`, and `QueryResponse`.
- **`service.py`**: Implements `search_collection(uid, query, collection_name, k, embedding_model)` inside `user_read_lock(uid)`, automatically resolving the collection's bound `embedding_model`, screening retrieved chunks concurrently via `sanitize_retrieved_documents()` (quarantining prompt-injection/malicious-URI/CSAM chunks and masking PII), and recording retrieval scores and quarantined chunk telemetry.
- **`routes.py`**: Exposes `POST /query` (`query_router`, `require_roles("viewer", "user", "admin")`, `response_model=QueryResponse`, `LockTimeoutError` mapped to `HTTP 409`), sharing `agent-api`'s warm `/tmp/chroma_db/{uid}` cache and `_QUERY_RATE_LIMITER`.

---

## 5. `src/agent/` - Unified Interactive Agent, Query & Management Service (`agent-api`, Port 8001)

### Core Responsibilities
`src/agent/` runs the stateful, safety-screened LangGraph RAG workflow and mounts `src/query` + `src/manage` + `src/agent` onto `agent-api`:
1. **XML-Spotlighted & Threat-Screened Retriever Tool (`tools.py`)**: Queries the user's Chroma collection via hybrid RRF search using its bound `embedding_model`, quarantines poisoned chunks and masks PII concurrently via `sanitize_retrieved_documents()`, records `retrieved_chunks` and `quarantined_chunks` telemetry, and formats clean chunks into `<retrieved_chunk source="..." page="...">` tags via `format_retrieved_chunks` and `safe_tool_name` (`get_retriever_tool`).
2. **Tenant-Isolated Memory (`memory.py`)**: Owns `TenantMemorySaver` (`MEMORY_SAVER`, extending `InMemorySaver`), namespaces checkpoint threads under `{uid}:{thread_id}` (`make_user_thread_id`), invalidates cached user threads across Cloud Run instances whenever `version.json`'s `workspace_id` changes (`sync_user_workspace`), and evicts idle threads after `MEMORY_TTL_SECONDS` (`1800`s default).
3. **Safety-Screened LangGraph StateGraph (`graph.py`)**: Compiles `input_guard` $\rightarrow$ `model_call` $\leftrightarrow$ `tools` $\rightarrow$ `output_guard` with regional `ChatGoogleGenerativeAI` and `[source, p.X]` citation rules.
4. **SSE Streaming & Audit Publishing (`service.py`, `display.py`)**: Streams sanitized message events, tool traces, and EU AI Act Art. 50 `compliance` frames over SSE (`stream_sse`), emits canonical `agent.query` async audit and telemetry events (`emit_agent_query_events`), and optionally renders rich terminal panels when `AGENT_CONSOLE_TRACE=true`.
5. **Unified Interactive FastAPI Service (`routes.py`, `app.py`, `schemas.py`)**: Defines `agent_router` (`POST /agent` with `response_model=AgentResponse` + SSE `responses`, and `POST /agent/stream` with `response_class=StreamingResponse`) and mounts `agent_router`, `query_router`, and `manage_router` plus `GET /health` in `app.py`.

### Auth & Agentic RAG Request Sequence Diagram

<p align="center">
  <img src="../docs/diagrams/auth-request-sequence.svg" alt="Zero-Trust Auth &amp; Hardened Agentic RAG Request Sequence" />
  <br />
  <em>Editable Draw.io source: <a href="../docs/diagrams/auth-request-sequence.drawio"><code>docs/diagrams/auth-request-sequence.drawio</code></a></em>
</p>

### LangGraph Agent Workflow
- **`input_guard` (`graph.py`)**: Screens the latest user turn via Model Armor (`screen_user_prompt`) before any LLM call.
- **`model_call` (`graph.py`)**: Prepends `SYSTEM_PROMPT`, binds the user's retriever tool, and invokes regional Vertex AI Gemini.
- **`tools` (`graph.py`)**: Executes `ToolNode` retrieval against the user's synced ChromaDB snapshot, quarantining `pi_and_jailbreak`/`malicious_uri`/`csam` chunks and masking PII via SDP.
- **`output_guard` (`graph.py`)**: Screens final `AIMessage` text via Model Armor + Cloud DLP (`sanitize_model_output`).

### API Endpoints Reference (`http://localhost:8001`)

| Method | Path | Auth / Roles | Content-Type | Response Model | Description |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | N/A | `HealthResponse` | Shallow unauthenticated probe (`agent-api`). |
| `POST` | `/query` | `FirebaseBearerAuth` (`viewer`, `user`, `admin`) | `application/json` | `QueryResponse` | Top-$k$ hybrid similarity search with chunk quarantine & DLP masking (`src/query`). |
| `GET` | `/collections` | `FirebaseBearerAuth` (`viewer`, `user`, `admin`) | N/A | `CollectionListResponse` | Lists user collections, chunk counts, bound `embedding_model`, and approved models (`src/manage`). |
| `DELETE` | `/collections/{collection_name}` | `FirebaseBearerAuth` (`user`, `admin`) | N/A | `CollectionDeleteResponse` | Deletes a ChromaDB collection from local cache and GCS (`src/manage`). |
| `GET` | `/compliance/my-data` | `FirebaseBearerAuth` (`viewer`, `user`, `admin`) | N/A | `UserDataInventoryResponse` | GDPR Art. 15 personal data inventory across GCS, Chroma, and memory threads (`src/manage`). |
| `DELETE` | `/compliance/my-data` | `FirebaseBearerAuth` (`user`, `admin`) | N/A | `UserDataEraseResponse` | GDPR Art. 17 hard erasure across GCS, `/tmp`, memory threads, and Identity Platform account (`src/manage`). |
| `POST` | `/agent` | `FirebaseBearerAuth` (`viewer`, `user`, `admin`) | `application/json` | `AgentResponse` / SSE | Runs agent query (`stream: false` JSON with `compliance`, or `stream: true` SSE). |
| `POST` | `/agent/stream` | `FirebaseBearerAuth` (`viewer`, `user`, `admin`) | `application/json` | `text/event-stream` | Dedicated Server-Sent Events (`text/event-stream`) endpoint. |

### Streaming & Provenance Events

When streaming via `/agent/stream` (or `/agent` with `"stream": true`), the server emits sanitized message frames followed by a `compliance` frame and `[DONE]`:
```text
data: {"event": "message", "message": {"type": "ai", "content": "", "tool_calls": [{"name": "stock_market_vs_retriever", "args": {"query": "ARM Holdings"}}]}}

data: {"event": "message", "message": {"type": "tool", "name": "stock_market_vs_retriever", "content": "<retrieved_chunk source=\"report.pdf\" page=\"1\">...</retrieved_chunk>"}}

data: {"event": "message", "message": {"type": "ai", "content": "ARM Holdings is a semiconductor design company [report.pdf, p.1]."}}

data: {"event": "compliance", "message": {"type": "compliance", "content": ""}, "compliance": {"ai_generated": true, "model": "gemini-2.5-flash", "region": "us-central1", "grounding_enforced": true, "grounded": true, "citation_count": 1, "retrieved_chunks": 1, "pii_filtered": false, "model_armor_active": true, "filters_checked": ["pi_and_jailbreak", "malicious_uri", "rai", "sdp"], "guardrail_actions": [], "request_id": "req-..."}}

data: [DONE]
```

### Usage & Examples

#### Starting the Service
```bash
python -m src.agent
# Or via uvicorn directly:
uvicorn src.agent.app:app --host 0.0.0.0 --port 8001 --reload
```

#### Vector Store Similarity Query
```bash
curl -X POST "http://localhost:8001/query" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "What are the key financial performance metrics?",
    "collection_name": "stock_market_vs",
    "k": 5
  }'
```

#### Synchronous JSON Agent Request
```bash
curl -X POST "http://localhost:8001/agent" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "What is ARM Holdings?",
    "collection_name": "stock_market_vs",
    "thread_id": "session-123",
    "stream": false
  }'
```

#### Streaming Agent Request (SSE)
```bash
curl -N -X POST "http://localhost:8001/agent/stream" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Summarize the 2024 stock market performance for tech companies.",
    "collection_name": "stock_market_vs",
    "thread_id": "session-123"
  }'
```

---

## 6. OpenAPI Specifications & Contract Verification

Machine-readable OpenAPI 3.1 contracts are generated offline directly from the live FastAPI `app.openapi()` schemas and checked into version control:
- [`docs/openapi/ingest-api.openapi.json`](../docs/openapi/ingest-api.openapi.json) (`ingest-api` contract, including `multipart/form-data` + `IngestRequest` request bodies and `IngestResponse` / `HealthResponse` / `ErrorResponse` schemas)
- [`docs/openapi/agent-api.openapi.json`](../docs/openapi/agent-api.openapi.json) (`agent-api` contract covering `/query`, `/collections`, `/collections/{collection_name}`, `/compliance/my-data`, `/agent`, `/agent/stream` SSE schema, and `/health`)

Key contract guarantees verified automatically by [`infra/scripts/export_openapi.py`](../infra/scripts/export_openapi.py) and [`tests/test_openapi.py`](../tests/test_openapi.py):
- `components.securitySchemes.FirebaseBearerAuth` declares `type: http`, `scheme: bearer`, `bearerFormat: JWT`.
- Every protected route requires `security: [{"FirebaseBearerAuth": []}]`, while `GET /health` remains unauthenticated for Cloud Run startup/liveness probes.
- Local development bypass header `X-Dev-User-Id` is hidden from public OpenAPI schemas (`include_in_schema=False`).

Regenerate or verify OpenAPI specs locally:
```bash
make openapi        # Regenerate docs/openapi/{ingest-api,agent-api}.openapi.json
make check-openapi  # Exit non-zero if committed specs drift from live FastAPI apps
```

---

## Prerequisites & Environment Setup

1. **Google Cloud ADC**:
   ```bash
   gcloud auth application-default login
   ```
2. **Environment Variables (`.env`)**:
   Copy [`.env.example`](../.env.example) to `.env` and set your project and single-region settings:
   ```bash
   cp .env.example .env
   # Ensure GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION (concrete single region, never "global"),
   # ALLOWED_LLM_MODELS, and ALLOWED_EMBEDDING_MODELS are configured.
   # Note: ARCHIVE_UPLOADS_TO_GCS defaults to "false"; AUTH_DISABLED="true" only applies locally.
   ```
3. **Dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

---

## Directory & Module Reference

```text
src/
├── __init__.py
├── README.md
├── core/
│   ├── __init__.py
│   ├── config.py              # Single source of truth for env vars, auth/privacy flags, /tmp caps & allowlists
│   ├── context.py             # Shared RequestContext & RequestCorrelationMiddleware
│   ├── auth.py                # HTTPBearer Firebase JWT verification, check_revoked, RBAC & delete_identity_user
│   ├── logger.py              # ANSI-colored & structured GCP logging setup
│   ├── app_factory.py         # FastAPI factory (OpenAPI metadata, CORS, span flush & lifespan shutdown hooks)
│   ├── storage/
│   │   ├── __init__.py
│   │   ├── paths.py           # Per-user /tmp & GCS paths, SQLite WAL, workspace_id & cache helpers
│   │   ├── fts.py             # Persisted per-collection SQLite FTS5 lexical search index
│   │   ├── gcs_sync.py        # Incremental MD5 delta GCS snapshot pull/push & opt-in PDF archiving
│   │   ├── locks.py           # Per-user thread RLocks, distributed write.lock & /tmp LRU eviction
│   │   └── chroma.py          # Regional Vertex AI embeddings, ChromaDB helpers & FTS5/BM25 RRF search
│   ├── ai_security/
│   │   ├── __init__.py
│   │   ├── armor.py           # Model Armor + Cloud DLP pre-embedding page redaction, chunk quarantine & output screening
│   │   ├── safety.py          # Standardized user-safe refusal & fallback error messages
│   │   └── guardrails.py      # Model allowlists, query/upload/chunk ceilings, XML spotlighting & tool-name sanitization
│   ├── compliance/
│   │   ├── __init__.py
│   │   ├── residency.py       # Single-region GCP location enforcement
│   │   ├── state.py           # Per-request compliance guardrail & retrieval state helpers
│   │   ├── audit.py           # Bounded async Cloud Logging queue, SHA-256 query hashing & stdout fallback
│   │   ├── policy.py          # Per-user sliding-window rate limiters & collection quotas
│   │   ├── provenance.py      # EU AI Act Art. 50 transparency & citation grounding metadata
│   │   └── dsar.py            # GDPR Art. 15 inventory, Art. 17 versioned erasure, memory & Identity deletion
│   └── observability/
│       ├── __init__.py
│       ├── logging.py         # Structured GCP JSON formatter & request correlation filter
│       ├── state.py           # Per-request latency, TTFT, token, score, quarantine & span state accumulators
│       ├── telemetry.py       # Bounded async AI telemetry publisher (`interactiverag-telemetry`)
│       └── tracing.py         # Hierarchical span tracer, cached TraceServiceClient & batch_write_spans flush
├── ingest/                    # Package 1: Dedicated Document Ingestion Service (`ingest-api`)
│   ├── __init__.py
│   ├── __main__.py            # Entrypoint (`python -m src.ingest`)
│   ├── splitter.py            # PyPDFLoader, pre-chunk SDP page redaction & RecursiveCharacterTextSplitter
│   ├── upload_parser.py       # Multipart/JSON upload staging, quota checks & deferred GCS archiving
│   ├── schemas.py             # IngestRequest & IngestResponse Pydantic models
│   ├── service.py             # Batch Chroma indexing inside distributed GCS write lock
│   ├── routes.py              # FastAPI router (`POST /ingest` with asyncio.to_thread offloading & RBAC)
│   └── app.py                 # Ingestion FastAPI service (`POST /ingest`, `GET /health`)
├── manage/                    # Package 2: Collection Management & GDPR Self-Service (`agent-api`)
│   ├── __init__.py
│   ├── schemas.py             # OpenAPI response models for /collections and /compliance/my-data
│   ├── collections.py         # `GET /collections` & `DELETE /collections/{collection_name}`
│   ├── compliance.py          # `GET /compliance/my-data` & `DELETE /compliance/my-data`
│   └── routes.py              # Combined management router builder
├── query/                     # Package 3: Direct Vector Similarity Search (`agent-api`)
│   ├── __init__.py
│   ├── schemas.py             # Validated QueryRequest, QueryResultItem & QueryResponse models
│   ├── service.py             # Chunk-quarantining & DLP-sanitized top-k Chroma hybrid search
│   └── routes.py              # FastAPI router (`POST /query` with RBAC & 409 lock handling)
└── agent/                     # Package 4: Unified Interactive Agent, Query & Management Service (`agent-api`)
    ├── __init__.py
    ├── __main__.py            # Entrypoint (`python -m src.agent`)
    ├── schemas.py             # AgentRequest, AgentResponse & AgentState models
    ├── memory.py              # Tenant-namespaced InMemorySaver checkpointer (`MEMORY_SAVER`)
    ├── tools.py               # Threat-quarantining, DLP-masked Chroma retriever tool with XML spotlighting
    ├── graph.py               # Safety-screened LangGraph StateGraph builder
    ├── service.py             # Agent event runner & SSE frame generator
    ├── display.py             # Rich terminal message rendering
    ├── routes.py              # FastAPI router (`POST /agent`, `POST /agent/stream` with RBAC & SSE schema)
    └── app.py                 # Agent FastAPI service (`agent_router`, `query_router`, `manage_router`)
