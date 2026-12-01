# Scalability & Elasticity Plan (Horizontal & Vertical Scaling, Autoscaling, Load Balancing, API Throughput & Scalable Inference)

This document outlines the architecture and implementation plan for the sixth architectural layer of **InteractiveRAG**: **Scalability & Elasticity (Performance & Cost Optimization)**.

While earlier layers establish serverless cloud deployment, private zero-internet networking, AI safety guardrails, regulatory compliance, and real-time observability, this layer ensures that the platform scales smoothly under concurrent multi-user load while keeping cloud infrastructure and AI inference costs strictly bounded.

---

## 📑 Outline

- [1. Target Architecture (Before vs. After)](#1-target-architecture-before-vs-after)
- [2. Scope Boundaries (Already Implemented vs. Added)](#2-scope-boundaries-already-implemented-vs-added)
- [3. Key Design Decisions (In Plain English)](#3-key-design-decisions-in-plain-english)
  - [3.1 API Throughput Design](#31-api-throughput-design)
  - [3.2 Horizontal Scaling](#32-horizontal-scaling)
  - [3.3 Vertical Scaling](#33-vertical-scaling)
  - [3.4 Autoscaling Policies & Hybrid Prod Uptime Strategy](#34-autoscaling-policies--hybrid-prod-uptime-strategy)
  - [3.5 Load Balancing](#35-load-balancing)
  - [3.6 Scalable Inference (vs. HPC/GPU Cluster Scaling)](#36-scalable-inference-vs-hpcgpu-cluster-scaling)
- [4. End-to-End Scalable Architecture Diagram](#4-end-to-end-scalable-architecture-diagram)
- [5. Step-by-Step Implementation Phases](#5-step-by-step-implementation-phases)
  - [Phase 1: Four-Package Modular Backend Split & Two-Service Topology (`src/` & `frontend/`)](#phase-1-four-package-modular-backend-split--two-service-topology-src--frontend)
  - [Phase 2: Concurrency Tuning, Vertical Sizing, `/24` Subnets, Async Offloading & `/tmp` Quotas (`infra/terraform/` & `src/`)](#phase-2-concurrency-tuning-vertical-sizing-24-subnets-async-offloading--tmp-quotas-infraterraform--src)
  - [Phase 3: Incremental MD5 Delta Sync, Hybrid Uptime Scale-to-Zero, Scaling Alerts & Offline Suite (`src/`, `infra/`, `tests/`)](#phase-3-incremental-md5-delta-sync-hybrid-uptime-scale-to-zero-scaling-alerts--offline-suite-src-infra-tests)
- [6. Scalability & Elasticity Verification Playbook](#6-scalability--elasticity-verification-playbook)

---

It is organized around six pillars:

1. **API Throughput Design** — Prevents heavy document uploads from slowing down interactive searches and chat turns by splitting the backend into four modular domain packages deployed across two specialized Cloud Run services, offloading blocking PDF/DLP/indexing work in `ingest-api` via `asyncio.to_thread()` (keeping `/health` probes instant), dispatching audit/telemetry logs and batched Cloud Trace spans asynchronously, screening chunks concurrently in parallel threads, and uploading only MD5-changed database blobs to GCS.
2. **Horizontal Scaling** — Scales **out** and **in** by adding or removing independent, stateless container instances as traffic fluctuates. Each user's vector database is stored in an isolated Cloud Storage prefix and synchronized on demand into local container memory using distributed write locks (`300s` TTL), in-process thread locks, session affinity, and `/24` private VPC subnets (`251` usable IPs each).
3. **Vertical Scaling** — Tunes the CPU, memory, and in-memory disk capacity of each individual container to match its specific workload—allocating `2 vCPU / 4 GiB` RAM to document parsing and vector indexing while keeping interactive chat (`2 vCPU / 2 GiB`) and static web server (`1 vCPU / 512 MiB`) instances lean and enforcing configurable `/tmp` RAM-disk cache quotas.
4. **Autoscaling Policies & Hybrid Scale-to-Zero** — Automatically adjusts running container counts from zero when idle up to service-specific maximum instance caps (`5` on `ingest-api`, `10` on `agent-api`, `5` on `frontend`), uses hybrid prod uptime probing (`frontend` + `agent_api` in `prod`, `ingest_api` omitted so the `4 GiB` ingestion tier scales to zero), and monitors saturation via service-filtered dashboard panels and notification-wired alerts.
5. **Load Balancing** — Routes all external HTTPS traffic through a single **Global External Application Load Balancer** protected by **Cloud Armor WAF** to serverless backend endpoint groups with workload-isolated URL path routing, `300s` backend timeouts, disabled edge caching, and strict internal-only container ingress.
6. **Scalable Inference (vs. HPC/GPU Cluster Management)** — Delegates foundation model generation and vector embedding calculations to regional serverless **Google Cloud Vertex AI** endpoints with tiered model selection, sequential batched embedding calls, and bounded reasoning loops—achieving elastic AI inference without managing dedicated GPU clusters.

---

## 1. Target Architecture (Before vs. After)

### Before
- **Single Service Sharing Heavy Uploads and Fast Queries:** Document uploads, direct vector searches, collection management, and privacy data requests all ran inside the same FastAPI service, stalling interactive requests during heavy PDF indexing.
- **Synchronous Event-Loop Blocking & Logging/Trace Overhead:** Ingestion blocked Uvicorn's async event loop, synchronous per-span Cloud Trace and Cloud Logging RPCs added tail latency, and `60s` global uptime checks kept even `4 GiB` `ingest-api` instances warm 24/7.
- **Default High Concurrency, Undersized Subnets & Full Re-Uploads:** Cloud Run defaulted to `80` concurrent requests even on heavy compute containers, private subnets lacked scale-out IP headroom, writes re-uploaded unchanged vector segments, and saturation alerts had no notification channels or service-name filtering.

### After
- **Four Modular Packages Across Two Workload-Isolated Services + Non-Blocking I/O:** `ingest-api` mounts only `src/ingest` (`POST /ingest` + `async def health_check`), offloading blocking PDF/DLP/indexing work via `asyncio.to_thread()`; `agent-api` mounts `src/manage`, `src/query`, and `src/agent` sharing one warm `/tmp` cache and query rate limiter; audit/telemetry loggers use bounded async `queue.Queue` dispatchers; and Cloud Trace batches spans once per request.
- **Explicit Per-Service Concurrency, Vertical Sizing & `/24` Subnets:** `ingest-api` (`2 vCPU / 4 GiB`, concurrency `4`, max `5` instances $\rightarrow$ `20` concurrent uploads), `agent-api` (`2 vCPU / 2 GiB`, concurrency `32`, max `10` instances $\rightarrow$ `320` concurrent requests), and `frontend` (`1 vCPU / 512 MiB`, concurrency `80`, max `5` instances $\rightarrow$ `400` concurrent requests), backed by `/24` subnets (`10.10.1.0/24` and `10.10.2.0/24`).
- **Incremental MD5 Delta Sync, Hybrid Scale-to-Zero & Service-Filtered Alerts:** Writes upload only changed files via MD5 digests, `/tmp` caches enforce `512 MiB` max / `256 MiB` free RAM LRU eviction, hybrid prod uptime probes omit `ingest_api` so the `4 GiB` ingestion tier scales cleanly to zero, and 12-widget scaling dashboards + notification-wired saturation alerts track fleet health.

---

## 2. Scope Boundaries (Already Implemented vs. Added)

The table below distinguishes foundational scaling mechanisms from the elasticity enhancements implemented across the platform.

| Pillar | In Scope (Foundational) | In Scope (Added / Hardened) |
| :--- | :--- | :--- |
| **1. API Throughput Design** | • Real-time SSE step streaming (`POST /agent/stream`) delivering screened workflow events<br>• Parallel privacy screening across up to `8` worker threads (pre-embedding page DLP & retrieved chunks)<br>• Per-user sliding-window rate limiters (`10` uploads/min, `30` queries/min) & payload ceilings | • 4 modular packages (`src/ingest`, `src/manage`, `src/query`, `src/agent`) across 2 Cloud Run services<br>• `asyncio.to_thread()` ingestion offloading & `async def health_check()`<br>• Incremental MD5 delta sync + bounded async audit/telemetry queues + batched Cloud Trace |
| **2. Horizontal Scaling** | • Stateless Cloud Run Gen2 containers scaling automatically<br>• Per-user GCS partitioning (`users/{uid}/chroma_db/`)<br>• Atomic GCS distributed write locks (`if_generation_match=0`, `300s` stale-lock TTL) + per-user `threading.RLock` pool<br>• Session affinity (`session_affinity = true`) on `agent-api` | • `/24` private VPC subnets (`251` usable IPs each)<br>• `agent-api` max scale-out raised to `10` instances (`320` concurrent requests) & `frontend` max `5` instances (`400` concurrent requests) |
| **3. Vertical Scaling** | • Per-service CPU/RAM profiles (`frontend`, `ingest-api`, `agent-api`)<br>• Fast in-memory `/tmp` RAM disk (`tmpfs`) on Cloud Run Gen2<br>• Active-user-pinned LRU cache eviction in `/tmp` | • Ingestion memory upgraded from `2 GiB` to `4 GiB` RAM (`2 vCPU`)<br>• Configurable `/tmp` cache quotas (`512 MiB` max usage, `256 MiB` min free RAM) |
| **4. Autoscaling Policies** | • Scale-to-zero (`min_instances = 0`) & request-scoped CPU billing (`cpu_idle = true`)<br>• Billing-safe `max_instances` caps & `startup_cpu_boost = true` | • Explicit concurrency caps (`4` Ingestion, `32` Agent, `80` Frontend)<br>• Hybrid prod uptime probing (`frontend` + `agent_api`, `300s`, 3 US regions) keeping `ingest-api` scale-to-zero<br>• 4 service-filtered scaling widgets + 3 notification-wired saturation alerts |
| **5. Load Balancing** | • Single **Global External Application Load Balancer** with static IP, managed TLS, `:80` $\rightarrow$ `301` redirect, Serverless NEGs, internal-only ingress, `300s` timeouts & `enable_cdn = false` | • Cloud Armor WAF (`waf` & `ingest_waf`) protecting all 3 backends<br>• Path routing separating `/api/ingest/*` (`POST /ingest`) from `/api/agent/*` (search, management, privacy, chat) |
| **6. Scalable Inference (vs. HPC/GPU)** | • Serverless regional **Vertex AI** endpoints for Gemini and embeddings<br>• Tiered model catalog (`gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-2.5-flash-lite`)<br>• Sequential batched embeddings (`100` chunks/call), `6`-step recursion limit & token telemetry | • Architectural documentation of serverless Vertex AI elasticity vs. self-hosted GPU clusters |

> **Out of Scope (Intentionally Excluded — HPC / Self-Managed GPU Clusters):**
> Provisioning and autoscaling dedicated GPU clusters—such as **Google Kubernetes Engine (GKE)** GPU node pools (NVIDIA L4, A100, or H100), **Slurm** HPC clusters, multi-node **vLLM / TGI** inference servers, or custom model training pipelines—is intentionally excluded. InteractiveRAG calls foundation models and embedding models via regional **Google Cloud Vertex AI** APIs on a pay-per-token basis (with optional **Vertex AI Provisioned Throughput** if reserved capacity is ever required), avoiding continuous hourly GPU cluster costs.

---

## 3. Key Design Decisions (In Plain English)

### 3.1 API Throughput Design

- **Four-Package Modular Architecture Across Two Workload-Isolated Services:**
  - **The Problem (Head-of-Line Blocking):** Previously, heavy PDF parsing, chunking, embedding, and indexing shared the same service as interactive search, collection listings, and chat.
  - **Why Two Backend Services + `asyncio.to_thread()`:** Keeping `src/ingest` isolated on **`ingest-api`** (`2 vCPU`, `4 GiB RAM`, concurrency `4`) prevents PDF processing from competing for Python GIL, CPU cores, or `/tmp` RAM with interactive users on **`agent-api`**. Inside `ingest-api`, `POST /ingest` remains `async def` and offloads blocking PDF loading, Model Armor page PII redaction, Chroma indexing, and optional GCS archiving via `asyncio.to_thread()` (`src/ingest/routes.py` & `upload_parser.py`) so `async def health_check()` (`GET /health`) responds immediately even during multi-PDF uploads—never triggering false `liveness_probe` restarts.
  - **Co-Locating `src/manage`, `src/query`, and `src/agent` on `agent-api`:** Shares one warm `/tmp/chroma_db/{uid}` vector cache, one per-user sliding-window query rate limiter (`30/min`), and atomic DSAR inventory/erasure across ChromaDB and `MEMORY_SAVER`.
- **Incremental MD5 Delta Synchronization to Cloud Storage:** Before pushing updates, `_push_user_dir_to_gcs()` compares local file MD5 digests against GCS object hashes, uploading only new or changed blobs, deleting stale remote blobs, and updating `version.json` last—minimizing transfer bytes and lock hold duration.
- **Non-Blocking Audit/Telemetry Queues & Batched Trace Export:** Instead of blocking requests on per-event Cloud Logging or per-span Cloud Trace RPCs, `audit.py` and `telemetry.py` enqueue records to bounded `queue.Queue` dispatchers (0 ms linger drain, FastAPI lifespan flush), and `tracing.py` exports all request spans in one `batch_write_spans()` call at request completion.
- **Parallel Pre-Embedding & Retrieval Privacy Screening (`ThreadPoolExecutor(max_workers=8)`):** Both pre-embedding page PII redaction (`sanitize_ingestion_texts`) and retrieval-time chunk threat/PII screening (`sanitize_retrieved_documents`) run concurrently across up to `8` worker threads with `contextvars` propagation.
- **Real-Time SSE Step Streaming (`POST /agent/stream`) & Payload Ceilings:** Streams completed workflow steps after `output_guard` redaction while enforcing `20 MB` file size, `10` files, `1,000` chunks, `1..50` top-$k$, and `4,000`-char query limits.

### 3.2 Horizontal Scaling

- **Stateless Containers with Version-Checked Per-User Snapshots:** Each user's vector database lives in `users/{uid}/chroma_db/`. Containers check `version.json` and reuse warm local `/tmp` caches when current or swap snapshots atomically on update.
- **Cross-Container Distributed GCS Write Locks (`300s` TTL) & In-Process `RLock` Pool:** Concurrent writes across instances coordinate via atomic GCS lock objects (`if_generation_match=0`, exponential backoff `0.25s..2.0s` + jitter, `60s` wait timeout, `300s` stale-lock recovery TTL), paired with an in-process per-user `threading.RLock` LRU pool (up to `512` locks).
- **Session Affinity on `agent-api`:** `session_affinity = true` routes consecutive interactive turns to the same warm `agent-api` container (maximizing `/tmp` cache and `InMemorySaver` reuse), while `ingest-api` disables affinity to spread uploads evenly.
- **Service-Specific Scale-Out Ceilings & `/24` VPC Subnets:**
  - `agent_max_instances = 10` $\times$ `32` concurrency = **`320` concurrent interactive requests**.
  - `ingest_max_instances = 5` $\times$ `4` concurrency = **`20` concurrent multi-PDF uploads**.
  - `frontend_max_instances = 5` $\times$ `80` concurrency = **`400` concurrent static web requests**.
  - `ingest-subnet` (`10.10.1.0/24`) and `agent-subnet` (`10.10.2.0/24`) provide **251 usable IPs each** for Direct VPC Egress headroom.

### 3.3 Vertical Scaling

- **Right-Sized Per-Service CPU & Memory Profiles:** `frontend` (`1 vCPU / 512 MiB`), `agent-api` (`2 vCPU / 2 GiB`), and upgraded **`ingest-api` (`2 vCPU / 4 GiB`)** for multi-PDF parsing and Rust HNSW index builds.
- **In-Memory `/tmp` RAM Disk (`tmpfs`) with Configurable Quotas & LRU Eviction:** Both backends cap cached `/tmp/chroma_db` usage at `CHROMA_TMP_MAX_BYTES` (`512 MiB`) and maintain at least `CHROMA_TMP_MIN_FREE_BYTES` (`256 MiB`) free container RAM, evicting oldest inactive user directories while pinning active readers/writers.

### 3.4 Autoscaling Policies & Hybrid Prod Uptime Strategy

- **Explicit Concurrency Targets (`4` / `32` / `80`) & `cpu_idle = true`:** Tailored `max_instance_request_concurrency` triggers early scale-out before CPU/RAM saturation, while `cpu_idle = true` and `startup_cpu_boost = true` minimize idle compute charges and cold-start latency.
- **Hybrid Prod Uptime Probing Preserving `ingest-api` Scale-to-Zero:** Cloud Monitoring HTTP uptime checks must run every `<= 900s` (`15 min`), which falls inside Cloud Run's ~15-minute idle timeout and prevents probed services from scaling to zero. Therefore, `infra/terraform/modules/availability/main.tf` implements a **Hybrid Prod** policy:
  - In `dev` and `staging`, `enable_uptime_checks` resolves to `false` so **all three services** truly scale to zero.
  - In `prod`, uptime checks probe `frontend` (`/healthz`) and `agent_api` (`/api/agent/health`) every `300s` across 3 US regions (`USA_OREGON`, `USA_IOWA`, `USA_VIRGINIA`), while **omitting `ingest_api` by default** so the heavy `4 GiB` ingestion tier scales completely to zero when idle (while remaining opt-in via `uptime_check_services`).
- **Service-Filtered Scaling Widgets & Notification-Wired Saturation Alerts:** Widgets 9–12 in `modules/observability/main.tf` track active/idle instances, `p95` CPU/memory, `p95` concurrent requests/instance, and `p50`/`p95` latencies filtered strictly to the active environment's service names, paired with 3 notification-wired alert policies (`agent_high_latency_alert` `p95 > 15,000 ms` / 5 min, `cloud_run_memory_saturation_alert` `p95 > 85%` / 3 min, `cloud_run_5xx_error_rate_alert` `> 0.05 req/s` / 2 min).

### 3.5 Load Balancing

- **Single Global External HTTPS Load Balancer with Cloud Armor WAF:** Terminates TLS with a Google-managed SSL certificate, redirects port `80` $\rightarrow$ `443` (`301`), attaches Cloud Armor WAF policies (`waf` and `ingest_waf`), disables edge caching (`enable_cdn = false`), configures `300s` backend timeouts for uploads and SSE streams, locks Cloud Run ingress (`INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`), and routes `/api/ingest/*`, `/api/agent/*`, and `/*` cleanly.

### 3.6 Scalable Inference (vs. HPC/GPU Cluster Scaling)

- **Serverless Regional Vertex AI Endpoints:** Delegates all LLM inference and embeddings to Vertex AI over private Google networking with model tiering (`gemini-2.5-flash`, `gemini-2.5-pro`, `gemini-2.5-flash-lite`), sequential `100`-chunk embedding batches, bounded `6`-step LangGraph loops, and per-turn token accounting.

---

## 4. End-to-End Scalable Architecture Diagram

<p align="center">
  <img src="diagrams/architecture-overview.svg" alt="InteractiveRAG — Hardened Multi-Tenant GCP Architecture" />
  <br />
  <em>Editable Draw.io source: <a href="diagrams/architecture-overview.drawio"><code>docs/diagrams/architecture-overview.drawio</code></a></em>
</p>

---

## 5. Step-by-Step Implementation Phases

### Phase 1: Four-Package Modular Backend Split & Two-Service Topology (`src/` & `frontend/`)
**Goal:** Isolate CPU-heavy PDF ingestion (`src/ingest`) onto `ingest-api` while consolidating interactive search (`src/query`), management (`src/manage`), and LangGraph chat (`src/agent`) onto `agent-api`.

- [x] **Four Domain Packages & Typed OpenAPI Contracts (`src/ingest`, `src/manage`, `src/query`, `src/agent`):**
  - `src/manage/`: `schemas.py`, `collections.py`, `compliance.py`, `routes.py` (`GET /collections`, `DELETE /collections/{collection_name}`, `GET/DELETE /compliance/my-data` wired with `MEMORY_SAVER`).
  - `src/query/`: `schemas.py`, `service.py`, `routes.py` (`POST /query`).
  - `src/ingest/`: `schemas.py`, `splitter.py`, `upload_parser.py`, `service.py`, `routes.py`, `app.py` (mounts **only** `ingest_router` + `GET /health` on `ingest-api`, port `8000`).
  - `src/agent/`: `app.py` mounts `agent_router`, `query_router`, and `manage_router` on `agent-api`, port `8001`.
  - Update `frontend/src/api.js` and `infra/docker/Dockerfile.backend` for workload-isolated routing.

---

### Phase 2: Concurrency Tuning, Vertical Sizing, `/24` Subnets, Async Offloading & `/tmp` Quotas (`infra/terraform/` & `src/`)
**Goal:** Align Cloud Run concurrency, memory limits, instance scale-out ceilings, VPC subnet capacity, non-blocking event-loop execution, and `/tmp` quotas with each service's workload profile.

- [x] **Explicit Per-Service Concurrency, Sizing & Scale-Out Caps (`infra/terraform/variables.tf`, `modules/cloud_run/main.tf`, `terraform.tfvars.example`):**
  - Configure `ingest_concurrency = 4` (`2 vCPU / 4 GiB`, max `5`), `agent_concurrency = 32` (`2 vCPU / 2 GiB`, max `10`), and `frontend_concurrency = 80` (`1 vCPU / 512 MiB`, max `5`), plus explicit HTTP `startup_probe` & `liveness_probe` blocks on all 3 services.
- [x] **Non-Blocking Ingestion & Async Health Probes (`src/ingest/routes.py`, `src/ingest/upload_parser.py`, `src/core/app_factory.py`):**
  - Offload blocking `split_pdfs`, `sanitize_ingestion_texts`, `ingest_documents`, and optional `archive_upload` work via `asyncio.to_thread()`, convert `/health` to `async def health_check()`, and flush Cloud Trace spans (`flush_request_spans`) and async audit/telemetry queues on shutdown.
- [x] **Expand Private VPC Subnets to `/24` (`infra/terraform/variables.tf`, `modules/network/main.tf`, `terraform.tfvars.example`):**
  - Set `ingest_subnet_cidr = "10.10.1.0/24"` and `agent_subnet_cidr = "10.10.2.0/24"` (`251` usable IPs per subnet).
- [x] **Configurable `/tmp` Cache Eviction Quotas (`src/core/config.py`, `src/core/storage/locks.py`, `modules/cloud_run/main.tf`):**
  - Enforce `CHROMA_TMP_MAX_BYTES` (`512 MiB`) and `CHROMA_TMP_MIN_FREE_BYTES` (`256 MiB`) across both backend services.

---

### Phase 3: Incremental MD5 Delta Sync, Hybrid Uptime Scale-to-Zero, Scaling Alerts & Offline Suite (`src/`, `infra/`, `tests/`)
**Goal:** Eliminate redundant GCS uploads, preserve `ingest-api` scale-to-zero under prod monitoring, wire scaling alerts to notification channels, and verify invariants offline.

- [x] **Incremental MD5 Delta Push (`src/core/storage/gcs_sync.py`):**
  - Compare local file MD5 digests against GCS blob `md5_hash` values—uploading only changed blobs, deleting stale blobs, and recording `uploaded_files`/`skipped_files`/`deleted_files` on `storage.gcs_push`.
- [x] **Hybrid Uptime Probing, Dashboard Widgets 9–12 & Notification-Wired Alerts (`modules/observability/main.tf`, `modules/availability/main.tf`):**
  - Service-filter Widgets 9–12, wire `notification_channels` and `documentation` onto `agent_high_latency_alert`, `cloud_run_memory_saturation_alert`, and `cloud_run_5xx_error_rate_alert`, and configure Hybrid Prod uptime checks (`frontend` + `agent_api`, `300s`, 3 US regions, `ingest_api` scale-to-zero).
- [x] **Recursive Static Policy Gate & Automated Tests (`infra/scripts/check_static_policies.py`, `tests/test_scalability_elasticity.py`, `tests/test_availability.py`):**
  - Enforce modular scaling, `/24` subnets, `4Gi` ingestion memory, `/tmp` quotas, HTTP probes, and alert notification channels via `make check-static-policy` and `make test` (`unittest discover -s tests -v`).

---

## 6. Scalability & Elasticity Verification Playbook

### 1. Run the Offline Static Policy Gate & Unit Test Suite
Verify all infrastructure scaling policies, probes, and the Scalability & Elasticity unit test suite completely offline:

```bash
# 1. Run the recursive static infrastructure & security policy gate
make check-static-policy

# 2. Run the dedicated Scalability & Elasticity test suite
.venv/bin/python -m unittest tests.test_scalability_elasticity -v

# 3. Run the entire discoverable offline test suite (matches Cloud Build CI)
make test
# Or directly:
.venv/bin/python -m unittest discover -s tests -v
```

### 2. Live API Verification Commands (Workload Isolation & Shared Cache)

```bash
# 1. Upload a PDF to the dedicated Ingestion Service (`ingest-api` via `/api/ingest`)
curl -s -X POST "${LB_URL}/api/ingest/ingest" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -F "files=@./data/Stock_Market_Performance_2024.pdf" \
  -F "collection_name=market_reports" | jq .
# Expect: HTTP 200 OK with {"status": "success", "chunks_added": ..., "collection_name": "market_reports"}

# 2. Verify interactive endpoints (/collections, /query, /compliance/my-data, /agent) are served by `agent-api` (`/api/agent`)
curl -s "${LB_URL}/api/agent/collections" \
  -H "Authorization: Bearer ${ID_TOKEN}" | jq .

curl -s -X POST "${LB_URL}/api/agent/query" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "What was the S&P 500 return?", "collection_name": "market_reports", "k": 4}' | jq .

curl -s "${LB_URL}/api/agent/compliance/my-data" \
  -H "Authorization: Bearer ${ID_TOKEN}" | jq .
```

### 3. Inspect Incremental Delta Sync & Scaling Telemetry in Google Cloud Console
Open **Google Cloud Console → Logging → Logs Explorer** or **Monitoring → Dashboards** and use these filters (replacing `${ENV}` with your environment such as `prod`):

```text
# 1. Inspect incremental Cloud Storage delta sync metrics (uploaded_files vs. skipped_files) on ingestion
logName="projects/${PROJECT_ID}/logs/run.googleapis.com%2Fstdout"
AND jsonPayload.message:"Synced ChromaDB to GCS"

# 2. Compare stage latencies (gcs_sync_ms, chunking_ms, embedding_ms, retrieval_ms, llm_ms) across services
logName="projects/${PROJECT_ID}/logs/interactiverag-telemetry-${ENV}"
AND (jsonPayload.service="ingest-api" OR jsonPayload.service="agent-api")
```
