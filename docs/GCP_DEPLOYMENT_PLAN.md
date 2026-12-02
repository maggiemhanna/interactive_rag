# Cloud Deployment & Multi-Tenant Persistence Plan (Cloud Run, 10-Module Terraform, Identity Platform & CMEK Storage)

This document outlines the architecture and implementation plan for the first foundational layer of **InteractiveRAG**: **Cloud Deployment & Multi-Tenant Persistence**.

It transforms the application from a single-user local prototype into a serverless, multi-tenant cloud platform on **Google Cloud Platform (GCP)** where multiple users can sign in, upload documents, manage vector collections, and chat with an AI agent simultaneously without ever seeing or affecting another user's data.

---

## 📑 Outline

- [1. Target Architecture (Before vs. After)](#1-target-architecture-before-vs-after)
- [2. Scope Boundaries (What We Implement vs. Exclude)](#2-scope-boundaries-what-we-implement-vs-exclude)
- [3. Key Design Decisions (In Plain English)](#3-key-design-decisions-in-plain-english)
  - [3.1 Fast In-Memory Vector Search Synchronized with CMEK-Encrypted Cloud Storage](#31-fast-in-memory-vector-search-synchronized-with-cmek-encrypted-cloud-storage)
  - [3.2 Zero-Trust Authentication, Revocation, RBAC & Secret-Free OAuth Binding](#32-zero-trust-authentication-revocation-rbac--secret-free-oauth-binding)
  - [3.3 Build-Once Frontend with Runtime Cloud Configuration](#33-build-once-frontend-with-runtime-cloud-configuration)
  - [3.4 10-Module Acyclic Terraform DAG & Zero-Downtime State Migrations](#34-10-module-acyclic-terraform-dag--zero-downtime-state-migrations)
- [4. End-to-End Architecture Overview Diagram](#4-end-to-end-architecture-overview-diagram)
- [5. Step-by-Step Implementation Phases](#5-step-by-step-implementation-phases)
  - [Phase 1: Containerization, CI Gates & 10-Module Terraform IaC (`infra/` & `Makefile`)](#phase-1-containerization-ci-gates--10-module-terraform-iac-infra--makefile)
  - [Phase 2: Backend Authentication, Revocation & RBAC (`src/core/auth.py` & `src/core/config.py`)](#phase-2-backend-authentication-revocation--rbac-srccoreauthpy--srccoreconfigpy)
  - [Phase 3: Per-User CMEK Cloud Storage ↔ ChromaDB Persistence (`src/core/storage/` & `src/manage/`)](#phase-3-per-user-cmek-cloud-storage--chromadb-persistence-srccorestorage--srcmanage)
  - [Phase 4: Multi-Tenant Backend Hardening (`src/ingest/`, `src/query/`, `src/agent/`, `src/core/`)](#phase-4-multi-tenant-backend-hardening-srcingest-srcquery-srcagent-srccore)
  - [Phase 5: Frontend Authentication & Runtime Configuration (`frontend/`)](#phase-5-frontend-authentication--runtime-configuration-frontend)
- [6. Deployment & Multi-Tenant Verification Playbook](#6-deployment--multi-tenant-verification-playbook)

---

It is organized around four pillars:

1. **Serverless Microservice Architecture** — Packages and runs the React web interface (`frontend`), the Document Ingestion service (`ingest-api`), and the Agentic RAG service (`agent-api`) as independent, auto-scaling Gen2 containers on **Google Cloud Run** with explicit HTTP `startup_probe` and `liveness_probe` checks and scale-to-zero support.
2. **Zero-Trust User Authentication & RBAC** — Defaults to **Google Sign-In (OAuth 2.0 / OIDC)** via **Google Cloud Identity Platform** (`enable_email_password_auth = false`), disables anonymous/phone auth, syncs OAuth client credentials strictly in memory (`make configure-oauth`, zero secrets in `.tfstate`), verifies RS256 ID tokens with `check_revoked=True`, enforces `email_verified`, optional email-domain allowlists, and RBAC (`viewer`, `user`, `admin`), and derives tenant identity strictly from verified token claims.
3. **Multi-Tenant Data & Memory Isolation** — Gives each authenticated user an isolated workspace for their vector database collections (`users/{uid}/chroma_db/`) and multi-turn conversation history (`{uid}:{thread_id}`), while keeping raw unredacted PDF archiving off by default (`ARCHIVE_UPLOADS_TO_GCS=false`).
4. **Durable CMEK-Encrypted Cloud Storage Synchronization** — Combines fast in-memory `/tmp` vector search with regional **Cloud KMS CMEK**-encrypted **Google Cloud Storage** (`90`-day key rotation), synchronized on demand via `version.json`, incremental MD5 delta uploads, and atomic distributed write locks (`if_generation_match=0`).

---

## 1. Target Architecture (Before vs. After)

### Before
- **Single-User Local Execution & Unauthenticated APIs:** Services ran locally with anonymous access, shared disk folders, and ephemeral in-memory state.
- **Flat Terraform & Secret-in-State Risk:** All GCP resources lived in flat root `.tf` files, OAuth client secrets were read into `.tfstate`, Cloud Storage used default Google-managed keys without Cloud KMS CMEK, Cloud Run lacked explicit Terraform HTTP probes, and Cloud Build pipelines did not run policy checks or unit tests.

### After
- **10-Module Acyclic Terraform Stack & Policy-Gated CI:** Infrastructure is organized into 10 modular Terraform child modules (`infra/terraform/modules/*`) across 6 acyclic dependency levels with zero-downtime `migrations.tf` state moves. Cloud Build (`build-images.yaml`, `run-terraform.yaml`) enforces `check_static_policies.py`, `check_region_policy.py`, and `python3 -m unittest discover -s tests -v` before pushing images or applying infrastructure.
- **Hardened Zero-Trust Identity & Secret-Free State:** Google OIDC defaults with `AUTH_CHECK_REVOKED=true`, `email_verified`, domain allowlists, RBAC (`viewer`/`user`/`admin`), least-privilege custom IAM role `backend_identity_operator`, and out-of-band `make configure-oauth` (`configure_google_idp.py`) with zero OAuth secrets in `.tfstate`.
- **CMEK-Encrypted, Coherent Multi-Tenant Persistence:** User vector databases live in a regional Cloud KMS CMEK-encrypted Cloud Storage bucket (`90`-day key rotation, `ARCHIVE_UPLOADS_TO_GCS=false` default) and sync into `/tmp` under distributed locks and incremental MD5 deltas, while all three Cloud Run services run explicit HTTP `startup_probe` and `liveness_probe` checks.

---

## 2. Scope Boundaries (What We Implement vs. Exclude)

To keep the deployment and persistence architecture cost-effective, fast, and reliable for serverless workloads, the table below summarizes what is implemented and what is intentionally excluded.

| Architecture Pillar | In Scope (Implemented) | Out of Scope (Intentionally Excluded) |
| :--- | :--- | :--- |
| **1. Serverless Cloud Infrastructure** | • Three auto-scaling **Cloud Run Gen2** services (`frontend`, `ingest-api`, `agent-api`) with explicit HTTP `startup_probe` / `liveness_probe` checks and scale-to-zero support<br>• **10-module acyclic Terraform DAG** + `migrations.tf` state preservation + Cloud Build CI gates (`build-images.yaml`, `run-terraform.yaml`)<br>• Single-pass runtime frontend configuration (`/env-config.js`) injected at container startup | • Always-on Kubernetes clusters (GKE) or dedicated virtual machines |
| **2. Authentication & Identity** | • **Google Cloud Identity Platform** defaulting to Google OIDC (`enable_email_password_auth = false`, anonymous/phone disabled)<br>• Out-of-band `configure_google_idp.py` OAuth binding (zero secrets in `.tfstate`)<br>• Mandatory `HTTPBearer` (`FirebaseBearerAuth`) verification with `check_revoked=True`, `email_verified`, domain allowlists, RBAC (`viewer`/`user`/`admin`), and `AUTH_DISABLED` blocked in Cloud Run | • Custom username/password database management inside the application |
| **3. Multi-Tenant Isolation** | • Per-user storage prefixes (`users/{uid}/`) and isolated `/tmp` directories<br>• Per-user `{uid}:{thread_id}` conversation memory namespacing<br>• Blocking server-filesystem `pdf_paths` in Cloud Run + `ARCHIVE_UPLOADS_TO_GCS=false` default | • Cross-user shared collections or team workspaces |
| **4. Vector Database Persistence** | • Per-user **ChromaDB** snapshots synchronized between **Cloud KMS CMEK**-encrypted **Cloud Storage** (`90`-day rotation) and `/tmp` RAM disk<br>• Distributed write locks (`if_generation_match=0`, `300s` stale-lock TTL), `version.json`, incremental MD5 delta sync, and LRU `/tmp` eviction | • Always-on managed vector database clusters (Cloud SQL / Vertex AI Vector Search endpoints) incurring continuous hourly idle fees<br>• Direct GCS FUSE mounting for live SQLite writes |

---

## 3. Key Design Decisions (In Plain English)

### 3.1 Fast In-Memory Vector Search Synchronized with CMEK-Encrypted Cloud Storage
- **Why Not Run SQLite Directly Over a Cloud Storage Mount:** ChromaDB stores metadata in SQLite and vector indexes in memory-mapped files, which require byte-range file locking that Cloud Storage object buckets do not provide.
- **On-Demand Per-User Synchronization & Regional CMEK:** Each user's vector database lives under `users/{uid}/chroma_db/` in a private regional GCS bucket encrypted by a dedicated auto-rotating regional Cloud KMS key (`90`-day rotation, `modules/storage/main.tf`). Read routes check `version.json` and download updated snapshots atomically into `/tmp`; write routes acquire an atomic distributed GCS lock (`if_generation_match=0`), sync locally, upload only changed files via MD5 comparison, write `version.json` last, and release the lock. When `/tmp` RAM fills up (`512 MiB` cap / `256 MiB` free floor), inactive user directories are evicted in LRU order.

### 3.2 Zero-Trust Authentication, Revocation, RBAC & Secret-Free OAuth Binding
- **Google OIDC Default & Secret-Free `.tfstate`:** Identity Platform defaults to Google Sign-In (`enable_email_password_auth = false`, anonymous and phone sign-in disabled). To prevent storing OAuth 2.0 `client_secret` values inside remote Terraform state, Terraform does not read Secret Manager or manage `default_supported_idp_config`; instead, operators run `make configure-oauth` (`infra/scripts/configure_google_idp.py`), which reads Secret Manager strictly in memory and PATCHes Identity Platform Admin v2 directly.
- **Strict Token Verification, Revocation & RBAC:** Backend endpoints require `Security(bearer_scheme)` (`FirebaseBearerAuth`), verify RS256 signatures and active session revocation (`AUTH_CHECK_REVOKED=true`), distinguish disabled accounts (`UserDisabledError` $\rightarrow$ `HTTP 403`) and upstream IdP outages (`FirebaseError`/`CertificateFetchError` $\rightarrow$ `HTTP 503`) from invalid tokens (`HTTP 401`), enforce `email_verified` and optional `AUTH_ALLOWED_EMAIL_DOMAINS`, and enforce RBAC roles (`viewer`, `user`, `admin`) via `require_roles()`. `backend_sa` uses a dedicated custom IAM role (`backend_identity_operator`) granting strictly `firebaseauth.users.get` and `firebaseauth.users.delete`.

### 3.3 Build-Once Frontend with Runtime Cloud Configuration
- **Separating Image Builds from Cloud Provisioning:** During container startup, `infra/docker/entrypoint-frontend.sh` writes `/env-config.js` from Cloud Run environment variables so one immutable frontend image works across `dev`, `staging`, and `prod`:
  - **API URLs (`INGESTION_API_URL`, `AGENT_API_URL`):** Set to `/api/ingest` and `/api/agent` behind the Load Balancer (or `http://localhost:8000` / `http://localhost:8001` locally).
  - **Firebase & Auth UI Toggles (`FIREBASE_API_KEY`, `ENABLE_EMAIL_AUTH`, `ALLOW_SELF_SIGNUP`):** Dynamically populated by Terraform (`enable_email_password_auth = false`, `disable_user_signup = false`), hiding disabled Email/Signup tabs in `AuthGate.jsx`.
  - **Approved Model Catalogs (`ALLOWED_LLM_MODELS`, `ALLOWED_EMBEDDING_MODELS`):** Synchronized between Terraform, backends, `/env-config.js`, and `GET /collections`.

### 3.4 10-Module Acyclic Terraform DAG & Zero-Downtime State Migrations
- **6-Level Cycle-Free Module Hierarchy:** Root `infra/terraform/main.tf` connects 10 cohesive child modules (`network`, `storage`, `security`, `compliance` $\rightarrow$ `iam`, `auth` $\rightarrow$ `cloud_run` $\rightarrow$ `load_balancer`, `observability` $\rightarrow$ `availability`), placing `lb_ip` in `modules/network` so no module dependency cycles exist.
- **In-Place Production Upgrade (`migrations.tf`):** Explicit `moved {}` blocks relocate existing flat resources into `module.*` addresses without recreating live Cloud Run services, static IPs, or CMEK storage buckets, while `removed { destroy = false }` cleanly detaches legacy OAuth IdP state.

---

## 4. End-to-End Architecture Overview Diagram

<p align="center">
  <img src="diagrams/architecture-overview.svg" alt="InteractiveRAG — Hardened Multi-Tenant GCP Architecture" />
  <br />
  <em>Editable Draw.io source: <a href="diagrams/architecture-overview.drawio"><code>docs/diagrams/architecture-overview.drawio</code></a></em>
</p>

---

## 5. Step-by-Step Implementation Phases

### Phase 1: Containerization, CI Gates & 10-Module Terraform IaC (`infra/` & `Makefile`)
**Goal:** Package the frontend and backend services, enforce automated CI policy/test gates, and provision all Google Cloud resources via modular Terraform.

- [x] **Docker Packaging (`infra/docker/` & `.dockerignore`):**
  - **`infra/docker/Dockerfile.backend`:** Shared non-root Python `3.12` image running either `src.ingest.app:app` or `src.agent.app:app`.
  - **`infra/docker/Dockerfile.frontend`, `nginx.conf.template`, `entrypoint-frontend.sh`:** Build the React app and serve via Nginx, generating `/usr/share/nginx/html/env-config.js` (`window.__ENV__`) including `ENABLE_EMAIL_AUTH` and `ALLOW_SELF_SIGNUP` at startup.
- [x] **10-Module Terraform Stack (`infra/terraform/`):**
  - **Root (`versions.tf`, `apis.tf`, `main.tf`, `migrations.tf`, `variables.tf`, `outputs.tf`, `terraform.tfvars.example`):** Enforce Terraform `>= 1.9.0`, Google `~> 6.0`, GCS state backend, Level 0 APIs (including `cloudkms.googleapis.com`), Artifact Registry, 6-level module DAG, and zero-downtime state `moved`/`removed` blocks.
  - **`modules/storage/main.tf`:** Provision regional Cloud KMS keyring/key (`90`-day rotation), GCS CMEK IAM binding, and CMEK-encrypted versioned `chroma_persistence` bucket (`uniform_bucket_level_access = true`, `public_access_prevention = "enforced"`).
  - **`modules/iam/main.tf`:** Provision `backend_sa`, `frontend_sa`, custom `backend_identity_operator` role (`firebaseauth.users.get`, `firebaseauth.users.delete`), and least-privilege role bindings.
  - **`modules/auth/main.tf` & `infra/scripts/configure_google_idp.py`:** Provision hardened Identity Platform (`enable_email_password_auth = false`, anonymous/phone disabled, `disable_user_signup`, optional `blocking_functions`) with zero secrets in `.tfstate`, paired with out-of-band `make configure-oauth`.
  - **`modules/cloud_run/main.tf`:** Provision `ingest_api`, `agent_api`, and `frontend` Gen2 services with HTTP `startup_probe` & `liveness_probe` blocks, Direct VPC Egress tags, session affinity on `agent_api`, and hardened auth/privacy env vars.
  - **`modules/{network,security,load_balancer,compliance,observability,availability}/main.tf`:** Provision the zero-internet VPC, `/24` subnets, firewalls, restricted VIP/PSC, Cloud Armor WAF, DLP/Model Armor, optional VPC-SC, HTTPS LB, regional audit/telemetry buckets, notification channels, hybrid prod uptime checks, and SLOs.
- [x] **Build, CI Gates & Deployment Automation (`Makefile`, `.gcloudignore`, `infra/cloudbuild/`):**
  - `make test`, `make openapi`, `make check-openapi`, `make bootstrap`, `make build-push`, `make policy-check`, `make plan`, `make deploy`, `make configure-oauth`, and `make outputs`.
  - Root `.gcloudignore` ensures Cloud Build receives `src/`, `tests/`, `infra/`, `docs/`, and `.env.example` so `build-images.yaml` runs `check_static_policies.py` + `unittest discover -s tests -v` before pushing images and `run-terraform.yaml` (`1.11.4`) runs `check_static_policies.py` + `check_region_policy.py` before Terraform plans/applies.

---

### Phase 2: Backend Authentication, Revocation & RBAC (`src/core/auth.py` & `src/core/config.py`)
**Goal:** Verify user identity, session revocation, verified email, domain allowlists, and RBAC on every API request while preserving OpenAPI security metadata.

- [x] **Hardened Firebase Admin Verification & RBAC (`src/core/auth.py` & `src/core/config.py`):**
  - Declare `bearer_scheme` (`HTTPBearer(auto_error=False, scheme_name="FirebaseBearerAuth", bearerFormat="JWT")`) and hide `X-Dev-User-Id` (`include_in_schema=False`).
  - Pass `check_revoked=is_auth_check_revoked_enabled()` (default `True`), map `UserDisabledError` to `HTTP 403` and `CertificateFetchError`/`FirebaseError` to `HTTP 503`, validate `uid` (`^[a-zA-Z0-9_-]{1,128}$`), enforce `AUTH_REQUIRE_EMAIL_VERIFIED` and `AUTH_ALLOWED_EMAIL_DOMAINS`, expose `require_roles("viewer", "user", "admin")`, provide `delete_identity_user()`, and block `AUTH_DISABLED=true` inside Cloud Run (`K_SERVICE` set).

---

### Phase 3: Per-User CMEK Cloud Storage ↔ ChromaDB & FTS5 Persistence (`src/core/storage/` & `src/manage/`)
**Goal:** Provide fast local ChromaDB + SQLite FTS5 reads and writes backed by durable, lock-protected per-user storage in CMEK-encrypted Cloud Storage.

- [x] **Isolated Tenant Paths, SQLite FTS5 Sidecar & Locks (`src/core/storage/`):**
  - `paths.py`: Map `/tmp/chroma_db/{uid}`, `/tmp/uploads/{uid}`, and `users/{uid}/{version.json, chroma/, fts/, uploads/, locks/write.lock}` GCS prefixes; manage `release_client_cache()`.
  - `fts.py`: Maintain persisted per-collection SQLite FTS5 inverted indexes (`fts/<collection>.sqlite3`) with hyphen-preserving `unicode61` tokenization and native `bm25()` scoring alongside dense vector search (`chroma.py`).
  - `gcs_sync.py`: Compare root `version.json`, pull/push `chroma/` and `fts/` incrementally via MD5 delta sync (`uploads/` and `locks/` untouched), and archive uploads locally or in GCS only when `ARCHIVE_UPLOADS_TO_GCS=true`.
  - `locks.py`: Coordinate `user_read_lock(uid)`, `user_write_lock(uid)` (`if_generation_match=0`, `300s` TTL), and `evict_tmp_cache()`.
- [x] **Collection & DSAR Routes (`src/manage/`):**
  - Expose OpenAPI-typed `GET /collections` (`CollectionListResponse`), `DELETE /collections/{collection_name}` (`CollectionDeleteResponse`), `GET /compliance/my-data` (`UserDataInventoryResponse`), and `DELETE /compliance/my-data` (`UserDataEraseResponse`) with RBAC guards on `agent-api`.

---

### Phase 4: Multi-Tenant Backend Hardening (`src/ingest/`, `src/query/`, `src/agent/`, `src/core/`)
**Goal:** Isolate every document upload, vector search, and agent conversation by authenticated user ID and harden server settings for production.

- [x] **Isolated Document Ingestion (`src/ingest/`):**
  - Require `require_roles("user", "admin")` on `POST /ingest`, block `pdf_paths` in Cloud Run (`HTTP 403`), redact extracted pages via `sanitize_ingestion_texts()` prior to chunking, offload blocking work with `asyncio.to_thread()`, defer/skip `archive_upload()` (`ARCHIVE_UPLOADS_TO_GCS=false` default), and clean `/tmp/uploads/{uid}/{request_uuid}` in `finally`.
- [x] **Isolated Search & Agent Chat (`src/query/` & `src/agent/`):**
  - Require `require_roles("viewer", "user", "admin")` on `POST /query`, `POST /agent`, and `POST /agent/stream`, namespace LangGraph memory via `{uid}:{thread_id}`, expose `async def health_check()` (`GET /health`), enforce explicit `ALLOWED_ORIGINS`, flush spans at request completion (`_RequestSpanFlushMiddleware`), and drain async audit/telemetry queues on shutdown (`_app_lifespan`).

---

### Phase 5: Frontend Authentication & Runtime Configuration (`frontend/`)
**Goal:** Enforce Google OIDC primary login (with optional toggled email/signup), attach Bearer tokens, surface HTTP 403 denials, and sign out after account erasure.

- [x] **Runtime Environment & Auth Gate (`frontend/index.html`, `frontend/src/firebase.js`, `frontend/src/AuthGate.jsx`):**
  - Load `/env-config.js` before React starts, configure `ENABLE_EMAIL_AUTH` / `ALLOW_SELF_SIGNUP` toggles (defaulting to Google Sign-In only), handle `auth/admin-restricted-operation` and `auth/user-disabled`, and inject `Authorization: Bearer <ID_TOKEN>` via `authFetch()`.
- [x] **Session Cleanup, 403 Banner & Account Erasure Sign-Out (`frontend/src/App.jsx`):**
  - Clear local collection and chat state on sign-out, display an explicit `Access Denied (403)` banner with Sign Out button on authorization denial, and sign the user out automatically (`logoutUser()`) after GDPR Art. 17 Identity account deletion.

---

## 6. Deployment & Multi-Tenant Verification Playbook

### 1. Reproducible Cloud Deployment Commands
Ensure the `gcloud` CLI is authenticated (`gcloud auth login` and `gcloud auth application-default login`), then run:

```bash
# 1. Run offline unit tests and OpenAPI contract checks
make test
make check-openapi

# 2. Create your Terraform variables file from the template and set project_id, region, environment & alert emails
cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars

# 3. Enable required GCP APIs (incl. Cloud KMS), create the Terraform state bucket, configure deployer SA & Artifact Registry
make bootstrap PROJECT_ID="${PROJECT_ID}" REGION="${REGION}"

# 4. Run static policy check + build + full unittest discover in Cloud Build and push linux/amd64 images
make build-push PROJECT_ID="${PROJECT_ID}" REGION="${REGION}"

# 5. Run pre-deploy Org Policy + static policy + validate gates, then deploy the 10-module Terraform stack
make deploy PROJECT_ID="${PROJECT_ID}" REGION="${REGION}"

# 6. Sync Google OAuth Web Client credentials from Secret Manager into Identity Platform strictly in memory
make configure-oauth PROJECT_ID="${PROJECT_ID}"

# 7. View the deployed Load Balancer URL, WAF policy IDs, KMS key ID, and SLO outputs
make outputs PROJECT_ID="${PROJECT_ID}" REGION="${REGION}"
```

### 2. Run the Automated Offline Test Suites
Verify authentication, revocation, RBAC, storage sync/locking, multi-tenant isolation, and OpenAPI contracts offline:

```bash
# Run authentication, storage, multi-tenant isolation, and OpenAPI contract tests
.venv/bin/python -m unittest tests.test_auth tests.test_storage tests.test_multi_tenant_api tests.test_openapi -v

# Or run the entire discoverable test suite via Makefile
make test
```

### 3. Live Multi-Tenant Verification Checks

```bash
# 1. Verify Unauthenticated Requests Are Rejected (HTTP 401 Unauthorized)
curl -i "${AGENT_URL}/collections"
curl -i -X POST "${AGENT_URL}/agent" \
  -H "Content-Type: application/json" \
  -d '{"query": "Hello", "collection_name": "test_col"}'
# Expect on both: HTTP/2 401 Unauthorized

# 2. Verify Strict Tenant Data & Conversation Isolation
# - Sign in as User A (TOKEN_A) and upload a PDF into collection `confidential_docs` on `ingest-api` (`/api/ingest`):
curl -s -X POST "${INGEST_URL}/ingest" \
  -H "Authorization: Bearer ${TOKEN_A}" \
  -F "collection_name=confidential_docs" \
  -F "files=@sample.pdf;type=application/pdf" | jq .

# - Sign in as User B (TOKEN_B) and list collections on `agent-api` (`/api/agent`):
curl -s "${AGENT_URL}/collections" \
  -H "Authorization: Bearer ${TOKEN_B}" | jq .
# Expect: {"collections": [], ...} (User A's collection is completely invisible to User B)

# - Attempt to query or delete User A's collection using User B's token on `agent-api` (`/api/agent`):
curl -i -X POST "${AGENT_URL}/query" \
  -H "Authorization: Bearer ${TOKEN_B}" \
  -H "Content-Type: application/json" \
  -d '{"query": "revenue", "collection_name": "confidential_docs"}'
curl -i -X DELETE "${AGENT_URL}/collections/confidential_docs" \
  -H "Authorization: Bearer ${TOKEN_B}"
# Expect on both: HTTP/2 404 Not Found (User A's collection remains untouched)

# 3. Verify Cross-Service Synchronization & Scale-to-Zero Durability
# - Immediately query `confidential_docs` on `agent-api` as User A (proves `agent-api` pulls the latest `version.json` snapshot written by `ingest-api`):
curl -s -X POST "${AGENT_URL}/agent" \
  -H "Authorization: Bearer ${TOKEN_A}" \
  -H "Content-Type: application/json" \
  -d '{"query": "Summarize the document.", "collection_name": "confidential_docs", "stream": false}' | jq .
```
