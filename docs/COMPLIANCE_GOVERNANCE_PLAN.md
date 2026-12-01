# Compliance & Governance Plan (Data Residency, Async Audit Logging, CMEK, GDPR & Policy Enforcement)

This document outlines the architecture and implementation plan for the fourth defense-in-depth layer of **InteractiveRAG**: **Compliance & Governance**.

While earlier security layers protect authentication, network boundaries, and AI prompts/outputs, this layer ensures that the platform handles user data responsibly, transparently, and within strict geographic and operational rules.

---

## 📑 Outline

- [1. Target Architecture (Before vs. After)](#1-target-architecture-before-vs-after)
- [2. Scope Boundaries (What We Implement vs. Exclude)](#2-scope-boundaries-what-we-implement-vs-exclude)
- [3. Key Design Decisions (In Plain English)](#3-key-design-decisions-in-plain-english)
  - [3.1 Data Residency via Organization Policy Adherence, Single-Region Pinning & Cloud KMS CMEK](#31-data-residency-via-organization-policy-adherence-single-region-pinning--cloud-kms-cmek)
  - [3.2 Non-Blocking Privacy-Safe Audit Logging & End-to-End Traceability](#32-non-blocking-privacy-safe-audit-logging--end-to-end-traceability)
  - [3.3 Regulatory Compliance (GDPR Self-Service Rights + Identity Deletion & EU AI Act Transparency)](#33-regulatory-compliance-gdpr-self-service-rights--identity-deletion--eu-ai-act-transparency)
  - [3.4 Fail-Closed Security, Access Control, Abuse Prevention & Deployment Guardrails](#34-fail-closed-security-access-control-abuse-prevention--deployment-guardrails)
- [4. Ingestion, Encryption & GDPR Erasure Flow Diagram](#4-ingestion-encryption--gdpr-erasure-flow-diagram)
- [5. Step-by-Step Implementation Phases](#5-step-by-step-implementation-phases)
  - [Prerequisite: Organization Location Policy](#prerequisite-organization-location-policy)
  - [Phase 1: Data Residency, Regional Pinning & Cloud KMS CMEK](#phase-1-data-residency-regional-pinning--cloud-kms-cmek)
  - [Phase 2: Non-Blocking Privacy-Safe Audit Logging & Trace Correlation](#phase-2-non-blocking-privacy-safe-audit-logging--trace-correlation)
  - [Phase 3: Regulatory Requirements (GDPR Self-Service + Identity Account Erasure & EU AI Act Transparency)](#phase-3-regulatory-requirements-gdpr-self-service--identity-account-erasure--eu-ai-act-transparency)
  - [Phase 4: Policy Enforcement (Fail-Closed Screening, RBAC/Domain Rules, Quotas & Deployment Guardrails)](#phase-4-policy-enforcement-fail-closed-screening-rbacdomain-rules-quotas--deployment-guardrails)
  - [Phase 5: Automated Compliance Test Suite, CI Policy Gates & Documentation](#phase-5-automated-compliance-test-suite-ci-policy-gates--documentation)
- [6. Compliance & Governance Verification Playbook](#6-compliance--governance-verification-playbook)

---

It is organized around four pillars:

1. **Data Residency & Customer-Managed Encryption (CMEK)** — Ensures that all vector embeddings, application logs, Cloud KMS encryption keys, and AI model requests stay within approved single-region boundaries. The platform verifies adherence to the Google Cloud Organization's location policy automatically both locally and inside Cloud Build CI, pins every storage, compute, KMS, and AI service to a single configured region, encrypts tenant Cloud Storage data with a rotating regional Cloud KMS key, and keeps unredacted raw PDF archiving disabled by default (`ARCHIVE_UPLOADS_TO_GCS=false`).
2. **Non-Blocking Privacy-Safe Audit Logging** — Maintains a complete, privacy-safe record of system activity—capturing **who** performed **what** action and **when**—without ever logging raw user questions or personal data. Application audit records are dispatched asynchronously via a bounded background queue (`queue.Queue`) with FastAPI lifespan flushing and stdout fallback so Cloud Logging latency never slows down user requests, linked by shared request and trace IDs across Load Balancer, Cloud Armor WAF, Cloud Run, and GCP Data Access Audit Logs.
3. **Regulatory Requirements (GDPR & EU AI Act)** — Gives users direct control over their personal data and clear visibility into how AI responses are produced:
   - **Right of Access (GDPR Art. 15):** Users can view a complete inventory of their stored collections, archived PDFs (if opted in), storage footprint, and active chat sessions.
   - **Right to Erasure (GDPR Art. 17):** Users can permanently erase all of their data—wiping live and archived Cloud Storage object versions, local vector caches, and conversation history **first**, followed by permanently deleting their **Identity Platform** user account **last**.
   - **AI Transparency (EU AI Act Art. 50):** Every assistant reply includes clear provenance metadata and visual badges indicating that the response is AI-generated, which model and region produced it, whether it is grounded in cited source documents, and which safety filters or chunk quarantines ran.
4. **Policy Enforcement** — Protects system reliability, access control, and compliance through automated guardrails:
   - **Fail-Closed Security Screening & Strict Auth Policies:** Production safety screening fails closed (`HTTP 503`), sessions enforce revocation (`AUTH_CHECK_REVOKED=true`), verified emails (`AUTH_REQUIRE_EMAIL_VERIFIED=true`), optional email-domain allowlists (`AUTH_ALLOWED_EMAIL_DOMAINS`), and route-level RBAC roles (`viewer`, `user`, `admin`).
   - **Per-User Rate Limits & Quotas:** Sliding-window request rate limits and per-user collection caps prevent abuse and runaway cloud costs.
   - **Deployment & Infrastructure Guardrails:** Production services enforce deletion protection, Terraform state contains zero OAuth secrets (`configure_google_idp.py`), and pre-deploy + Cloud Build CI checks block any non-compliant configuration.

---

## 1. Target Architecture (Before vs. After)

### Before
- **Data Residency & Encryption:** AI model calls could route through global or multi-regional endpoints by default, Cloud Storage relied solely on Google-managed keys without Cloud KMS CMEK, raw PDFs were archived prior to chunk validation, and deployments did not enforce regional Org Policy checks inside Cloud Build.
- **Audit Logging:** Application logs were unstructured, recorded raw queries, or called Cloud Logging synchronously on request threads without queue bounds or lifespan shutdown flushes.
- **Regulatory Requirements:** Deleting data left behind Identity Platform user accounts (email, display name, OAuth linkage) and lacked pre-embedding page PII redaction.
- **Policy Enforcement:** Temporary screening outages could fail open, token revocation (`check_revoked`) and RBAC/domain controls were absent, and static policy scripts only scanned flat `infra/terraform/*.tf` files.

### After
- **Data Residency & Regional CMEK:** Every storage bucket, backend service, security filter, embedding model, Cloud KMS key ring/key (`90`-day rotation), and generative AI call is locked to a single concrete region verified against `constraints/gcp.resourceLocations` both locally and inside Cloud Build. Extracted PDF pages are PII-redacted before embedding, and `ARCHIVE_UPLOADS_TO_GCS` defaults to `false`.
- **Non-Blocking Async Audit Archive:** Structured JSON audit events flow through a bounded async queue (`AUDIT_QUEUE_MAXSIZE=1000`, `AUDIT_BATCH_MAX_SIZE=50`, 0 ms linger drain, lifespan shutdown flush, immediate stdout fallback) to env-scoped `interactiverag-audit-<env>` alongside Cloud Audit Logs (including `cloudkms.googleapis.com`) and Cloud Armor/LB HTTP logs in a 365-day regional compliance bucket.
- **Complete GDPR Rights & EU AI Act Transparency:** Self-service `GET /compliance/my-data` and `DELETE /compliance/my-data` inspect and permanently wipe all GCS object versions, local caches, memory threads, and the user's Identity Platform account (storage-first, identity-last for safe retry) with automatic frontend sign-out. EU AI Act Art. 50 provenance distinguishes retrieval chunk quarantines from terminal output blocks.
- **Defense-in-Depth Policy Enforcement:** Fail-closed `HTTP 503` screening, `AUTH_CHECK_REVOKED=true`, verified-email/domain/RBAC checks (`viewer`/`user`/`admin`), per-user rate/collection quotas, production deletion protection, zero-secret Terraform state, and recursive CI policy gates protect every layer.

---

## 2. Scope Boundaries (What We Implement vs. Exclude)

To keep the governance layer practical, maintainable, and aligned with cloud security best practices, the table below summarizes what is implemented in this architecture and what is intentionally left out of scope.

| Governance Pillar | In Scope (Implemented) | Out of Scope (Intentionally Excluded) |
| :--- | :--- | :--- |
| **1. Data Residency & Encryption** | • Adherence to live GCP Org Policy (`constraints/gcp.resourceLocations`), verified both locally and in Cloud Build CI<br>• Concrete single-region pinning across compute, storage, KMS, DLP, Model Armor, PSC, and Vertex AI<br>• **Regional Cloud KMS CMEK** (`90`-day auto-rotation, `30`-day soft-delete window) encrypting `chroma_persistence`<br>• Pre-embedding page-level PII redaction + `ARCHIVE_UPLOADS_TO_GCS=false` default | • Application-layer per-tenant envelope encryption (beyond bucket-level regional Cloud KMS CMEK)<br>• Multi-region active-active cross-region replication |
| **2. Audit Logging** | • Non-blocking bounded async `queue.Queue` dispatcher publishing PII-free SHA-256-hashed audit events to `interactiverag-audit-<env>` with lifespan flush & stdout fallback<br>• Request/trace ID correlation across Load Balancer, Cloud Armor WAF, Cloud Run, and backend streams<br>• Cloud Audit Logs (`ADMIN_READ`, `DATA_READ`, `DATA_WRITE`) for Storage, Vertex AI, DLP, Model Armor, and Cloud KMS<br>• Dedicated regional Cloud Logging audit bucket with 365-day retention (optional WORM lock) | — |
| **3. Regulatory Requirements** | • **GDPR Art. 15:** Self-service inventory of collections, archived PDFs (when opted in), GCS versions, bytes, and threads<br>• **GDPR Art. 17:** Storage-first / identity-last hard erasure deleting live & noncurrent GCS versions, `/tmp` caches, `{uid}:*` memory threads, and the **Identity Platform user account** (`delete_identity_user`), plus automatic frontend sign-out<br>• **Storage Hygiene:** GCS lifecycle rules pruning archived versions after 7 days / 3 newer versions<br>• **EU AI Act Art. 50:** Provenance metadata and UI badges distinguishing retrieval `quarantined` actions from terminal `blocked` refusals | • Automatic time-based expiration of active user collections (users manage and delete active collections on demand) |
| **4. Policy Enforcement** | • Fail-closed AI screening (`HTTP 503`) across ingestion, retrieval, and output<br>• `AUTH_CHECK_REVOKED=true`, `AUTH_REQUIRE_EMAIL_VERIFIED=true`, `AUTH_ALLOWED_EMAIL_DOMAINS`, and **RBAC roles (`viewer`, `user`, `admin`)** via `require_roles`<br>• Per-user sliding-window rate limits (`HTTP 429` + `Retry-After`) and collection quotas (`HTTP 403`)<br>• Production `deletion_protection = true`, secret-free Terraform state, and automated `make policy-check` + Cloud Build CI gates | • Cross-user shared team workspaces (tenant data remains strictly per-user isolated) |

---

## 3. Key Design Decisions (In Plain English)

### 3.1 Data Residency via Organization Policy Adherence, Single-Region Pinning & Cloud KMS CMEK
- **Adhering to Organization-Level Location Rules (Locally & in Cloud Build):** Allowed geographic regions are governed at the Google Cloud Organization level (`constraints/gcp.resourceLocations`). Both `make policy-check` and the Cloud Build Terraform pipeline (`infra/cloudbuild/run-terraform.yaml`) run `check_region_policy.py` using read-only `roles/orgpolicy.policyViewer` (preserving Separation of Duties by withholding `roles/orgpolicy.policyAdmin`) to confirm that an active allowlist policy exists and permits the target deployment region.
- **Strict Single-Region Enforcement:** Both Terraform (`infra/terraform/variables.tf` + `precondition` blocks across child modules) and the Python backend (`src/core/compliance/residency.py`) reject `"global"` and multi-regional specifiers (`"us"`, `"eu"`, `"asia"`, `"nam4"`, `"eur4"`), pinning Cloud Run, Cloud KMS, Cloud Storage, Cloud DLP, Model Armor, PSC endpoints, and Vertex AI clients to one concrete region.
- **Regional Cloud KMS CMEK with 90-Day Automatic Rotation:** Rather than relying only on Google-managed storage keys, `infra/terraform/modules/storage/main.tf` provisions a regional Cloud KMS key ring and symmetric key rotating every `90` days (`kms_key_rotation_days`, with a `30`-day recovery window), grants `roles/cloudkms.cryptoKeyEncrypterDecrypter` to the GCS service agent, and binds `default_kms_key_name` onto `google_storage_bucket.chroma_persistence`. Cloud KMS data access is also captured in Cloud Audit Logs (`modules/compliance/main.tf`).

### 3.2 Non-Blocking Privacy-Safe Audit Logging & End-to-End Traceability
- **Bounded Async Queue Dispatcher (Zero Request-Path Blocking):** Writing audit records synchronously to Cloud Logging on every HTTP call—especially inside multi-threaded chunk retrieval—adds unnecessary tail latency. Instead, `emit_audit_event()` in `src/core/compliance/audit.py` runs synchronous test listeners on the caller thread, then enqueues the record into a bounded FIFO `queue.Queue` (`AUDIT_QUEUE_MAXSIZE=1000`). A lazily started daemon worker drains up to `AUDIT_BATCH_MAX_SIZE=50` records immediately with **0 ms artificial linger** (safe under Cloud Run's `cpu_idle = true` throttling), publishes via `log_struct()` or `batch()` to `interactiverag-audit-<env>`, and flushes cleanly during FastAPI lifespan shutdown (`src/core/app_factory.py`) and `atexit`. If the queue is full (`queue.Full`) or Cloud Logging fails, the event is immediately written as `AUDIT_EVENT <json>` to stdout so no audit record is ever silently dropped.
- **Connecting Every Step of a Request:** `RequestCorrelationMiddleware` assigns/forwards `X-Request-Id` and extracts Google Cloud's `X-Cloud-Trace-Context` (`trace_id`), linking Load Balancer/Cloud Armor logs, Cloud Run logs, application audit events, and GCP `DATA_READ`/`DATA_WRITE` audit logs in Logs Explorer.
- **Protecting User Privacy in Logs:** Raw user questions are never written to logs; prompts are replaced with one-way SHA-256 hashes (`query_sha256`) and character counts (`query_chars`).
- **Long-Term Regional Audit Archive:** `infra/terraform/modules/compliance/main.tf` enables `ADMIN_READ`, `DATA_READ`, and `DATA_WRITE` Cloud Audit Logs for Cloud Storage, Vertex AI, Cloud DLP, Model Armor, and Cloud KMS, routing them together with `interactiverag-audit-<env>` and Load Balancer/WAF HTTP logs into a regional Cloud Logging bucket (`365`-day default retention, optional WORM lock).

### 3.3 Regulatory Compliance (GDPR Self-Service Rights + Identity Deletion & EU AI Act Transparency)
- **Complete GDPR Art. 17 Erasure (Storage-First, Identity-Last):** Because Cloud Storage object versioning retains older generations, deleting a collection alone leaves historical objects behind—and deleting only storage leaves the user's authentication profile in Identity Platform. When a user invokes `DELETE /compliance/my-data` (`src/core/compliance/dsar.py`), the backend executes erasure in a strict safe order:
  1. **Storage & Memory First:** Under `user_thread_lock` and the distributed GCS write lock, deletes every live and noncurrent Cloud Storage object generation (`versions=True`) under `users/{uid}/`, wipes local `/tmp/chroma_db/{uid}` and `/tmp/uploads/{uid}` directories, and clears all `{uid}:*` checkpoints from `MEMORY_SAVER`. If a lock timeout (`HTTP 409`) or storage error occurs here, the user's Identity account stays intact so they remain authenticated and can retry safely.
  2. **Identity Platform Account Last:** Calls `delete_identity_user(uid)` in `src/core/auth.py` (authorized via the least-privilege `backend_identity_operator` custom role). `UserNotFoundError` is treated as idempotent (`"not_found"`). If storage erasure succeeds but Identity deletion fails, `dsar.py` emits a `status="partial_failure"` audit record and returns `HTTP 500` so retries remain idempotent.
  3. **Automatic Frontend Sign-Out:** `PrivacyDataModal` in `frontend/src/App.jsx` warns that account deletion is permanent and calls `logoutUser()` immediately upon success.
- **Clear AI Provenance & Chunk-Quarantine Accuracy (EU AI Act Art. 50):** Every `/agent` JSON response and `/agent/stream` SSE completion event includes `ComplianceMetadata`. Retrieval-stage chunk quarantines (`action="quarantined"`, `stage="retrieval"`) are recorded distinctly from terminal blocks (`stage in {"input", "model", "output"}`) so answers synthesized from clean remaining chunks stay accurately marked `ai_generated=True` and `grounded=True`.

### 3.4 Fail-Closed Security, Access Control, Abuse Prevention & Deployment Guardrails
- **Fail-Closed Screening & Identity Verification:** `MODEL_ARMOR_FAIL_CLOSED=true` rejects unscreened requests (`HTTP 503`), while `AUTH_CHECK_REVOKED=true` verifies session revocation, `AUTH_REQUIRE_EMAIL_VERIFIED=true` blocks unverified emails, `AUTH_ALLOWED_EMAIL_DOMAINS` restricts corporate/institutional domains, and `require_roles("viewer" | "user" | "admin")` restricts mutating/erasure actions (`POST /ingest`, `DELETE /collections/*`, `DELETE /compliance/my-data`) to `user`/`admin` (`HTTP 403` on insufficient role).
- **Fair-Use Rate Limits & Quotas:** Independent per-user sliding-window rate limiters cap uploads (`10/minute`) and queries (`30/minute`, returning `HTTP 429` with `Retry-After`) while collection quotas cap each user at `20` collections (`HTTP 403` on new collection creation over cap).
- **Production Deletion Protection, Secret-Free State & Policy Gates:** Production Cloud Run services enforce `deletion_protection = true`. OAuth client credentials are never stored in `.tfstate` (enforced by `check_static_policies.py` and synced out-of-band via `configure_google_idp.py`), and both local `make policy-check` and Cloud Build CI block non-compliant configurations.

---

## 4. Ingestion, Encryption & GDPR Erasure Flow Diagram

<p align="center">
  <img src="diagrams/ingestion-pii-encryption-flow.svg" alt="Document Ingestion, Pre-Embedding PII Redaction, KMS CMEK &amp; GDPR Art. 17 Erasure" />
  <br />
  <em>Editable Draw.io source: <a href="diagrams/ingestion-pii-encryption-flow.drawio"><code>docs/diagrams/ingestion-pii-encryption-flow.drawio</code></a></em>
</p>

---

## 5. Step-by-Step Implementation Phases

### Prerequisite: Organization Location Policy
**Goal:** Establish a cloud-level boundary so resources can only be created in approved single regions.
- [x] Configure the **Google Cloud Resource Location Restriction** policy (`constraints/gcp.resourceLocations`) in Google Cloud Console on the target project (or parent folder/organization) to allow only your approved single-region location groups.

---

### Phase 1: Data Residency, Regional Pinning & Cloud KMS CMEK
**Goal:** Ensure that every infrastructure resource, KMS key, storage bucket, and AI model call is locked to a single concrete region and verified against the Organization Policy before deployment.

- [x] **Infrastructure Regional Validation & Cloud KMS CMEK (`infra/terraform/`):**
  - **`infra/terraform/variables.tf`:** Enforce single-region validation on `var.region` (`^[a-z]+-[a-z]+[0-9]+$`), `kms_key_rotation_days = 90`, `kms_destroy_scheduled_duration_days = 30`, and `length(var.app_name) + length(var.environment) <= 24`.
  - **`infra/terraform/modules/storage/main.tf`:** Provision regional `google_kms_key_ring.storage`, rotating `google_kms_crypto_key.chroma_bucket`, `roles/cloudkms.cryptoKeyEncrypterDecrypter` for the GCS service agent, and CMEK `encryption { default_kms_key_name }` on `google_storage_bucket.chroma_persistence` with single-region `precondition` blocks.
  - **`infra/terraform/modules/cloud_run/main.tf`, `modules/security/main.tf`, `modules/network/main.tf`, `modules/compliance/main.tf`, `modules/observability/main.tf`:** Pin Cloud Run services, Cloud DLP templates, Model Armor templates, PSC endpoints, and log buckets to `var.region` with single-region preconditions.
- [x] **Automated Organization Policy Gate (`Makefile`, `infra/scripts/check_region_policy.py`, `infra/cloudbuild/run-terraform.yaml`):**
  - Query effective `gcp.resourceLocations` via `gcloud` before `plan`/`deploy` locally and inside Cloud Build (`region-policy-check`) using `TF_DEPLOYER_SA`'s read-only `roles/orgpolicy.policyViewer`.
- [x] **Backend Regional Binding (`src/`):**
  - **`src/core/config.py` & `src/core/compliance/residency.py`:** Enforce `validate_gcp_region()` at runtime, rejecting `"global"` or multi-regions.
  - **`src/core/storage/chroma.py`, `src/agent/graph.py` & `src/core/ai_security/armor.py`:** Bind Vertex AI embeddings, Gemini models, and Model Armor clients strictly to the validated region.

---

### Phase 2: Non-Blocking Privacy-Safe Audit Logging & Trace Correlation
**Goal:** Create an end-to-end, PII-free audit trail published asynchronously without blocking request threads and archived in a regional compliance bucket.

- [x] **Request Correlation & Bounded Async Audit Dispatcher (`src/core/context.py`, `src/core/compliance/audit.py`, `src/core/app_factory.py`):**
  - **`src/core/context.py`:** Manage `RequestContext` (`request_id`, `trace_id`, `active_span_id`, `service_name`, `uid`, `method`, `path`) via `contextvars` and `RequestCorrelationMiddleware`.
  - **`src/core/compliance/audit.py` & `src/core/config.py`:** Centralize `get_audit_log_name()`, `get_audit_queue_maxsize()` (`1000`), `get_audit_batch_max_size()` (`50`), and `is_audit_cloud_logging_enabled()`. Implement bounded `queue.Queue` async dispatching with 0 ms linger batch drain, `log_struct`/`batch` Cloud Logging calls, `queue.Full` and error `AUDIT_EVENT` stdout fallback, `flush_audit_events()`, and `shutdown_audit_dispatcher()` wired into `_app_lifespan` in `src/core/app_factory.py` and `atexit`.
- [x] **Application-Wide Audit Coverage & PII Scrubbing (`src/`):**
  - Emit structured SHA-256-scrubbed audit events across authentication/RBAC denials (`src/core/auth.py`), collection management (`src/manage/collections.py`), DSAR inventory/erasure (`src/manage/compliance.py`, `src/core/compliance/dsar.py`), ingestion & pre-embedding DLP (`src/ingest/routes.py`, `src/ingest/splitter.py`), vector search (`src/query/routes.py`), agent chat/SSE (`src/agent/routes.py`, `src/agent/service.py`), and Model Armor / chunk quarantine events (`src/core/ai_security/armor.py`, `src/agent/graph.py`).
- [x] **Cloud Audit Logs, LB/WAF Logs & Regional Audit Bucket (`infra/terraform/`):**
  - **`infra/terraform/apis.tf`, `infra/terraform/modules/iam/main.tf`, `Makefile`:** Enable `logging.googleapis.com` and `cloudkms.googleapis.com`; grant `roles/logging.configWriter` and `roles/cloudkms.admin` to `TF_DEPLOYER_SA` and `roles/logging.logWriter` to `backend_sa`.
  - **`infra/terraform/modules/compliance/main.tf`:** Enable `ADMIN_READ`, `DATA_READ`, and `DATA_WRITE` Cloud Audit Logs for Cloud Storage, Vertex AI, Cloud DLP, Model Armor, and Cloud KMS; provision regional `compliance_audit` bucket (`365` days default) and env-scoped `compliance_audit_sink` (`interactiverag-audit-${var.environment}`).
  - **`infra/terraform/modules/load_balancer/main.tf` & `modules/security/main.tf`:** Enable HTTP access `log_config` on all three backend services (`frontend_backend`, `ingest_backend`, `agent_backend`) and `VERBOSE` Cloud Armor WAF logging.

---

### Phase 3: Regulatory Requirements (GDPR Self-Service + Identity Account Erasure & EU AI Act Transparency)
**Goal:** Empower users to inspect or permanently erase all stored personal data and their Identity Platform account (GDPR Art. 15 & 17) and provide clear AI transparency badges (EU AI Act Art. 50).

- [x] **GDPR Data Inventory & Storage-First / Identity-Last Erasure (`src/`):**
  - **`src/core/auth.py` & `infra/terraform/modules/iam/main.tf`:** Provision custom role `backend_identity_operator` (`firebaseauth.users.get`, `firebaseauth.users.delete`) on `backend_sa` and implement idempotent `delete_identity_user(uid)` (`"deleted"`, `"not_found"`, `"skipped_local_bypass"`).
  - **`src/core/compliance/dsar.py`:** Implement `get_user_data_inventory()` and update `purge_all_user_data()` to wipe live + noncurrent GCS versions (`versions=True`), local `/tmp` caches, and `{uid}:*` `MEMORY_SAVER` threads **first**, then call `delete_identity_user(uid)` **last** (`status="partial_failure"` on identity error).
  - **`src/manage/compliance.py` & `src/manage/schemas.py`:** Expose typed `UserDataInventoryResponse` and `UserDataEraseResponse` contracts (`GET` requires `viewer`/`user`/`admin`; `DELETE` requires `user`/`admin`).
- [x] **EU AI Act Provenance Metadata & Frontend Privacy Controls (`src/` & `frontend/`):**
  - **`src/core/compliance/provenance.py`, `src/core/compliance/state.py`:** Distinguish retrieval-stage chunk quarantines (`action="quarantined"`, `stage="retrieval"`) from terminal blocks (`stage in {"input", "model", "output"}`).
  - **`frontend/src/App.jsx`:** Update `PrivacyDataModal` warning text to disclose permanent Identity Platform account deletion and call `logoutUser()` automatically after erasure.

---

### Phase 4: Policy Enforcement (Fail-Closed Screening, RBAC/Domain Rules, Quotas & Deployment Guardrails)
**Goal:** Enforce fail-closed screening, token revocation, email/domain/RBAC policies, quotas, secret-free Terraform state, and CI policy gates.

- [x] **Auth Hardening & Fail-Closed Screening (`src/core/auth.py`, `src/core/ai_security/armor.py`, `src/core/config.py`):**
  - Pin `AUTH_CHECK_REVOKED="true"`, `AUTH_REQUIRE_EMAIL_VERIFIED=true`, `MODEL_ARMOR_FAIL_CLOSED=true`, optional `AUTH_ALLOWED_EMAIL_DOMAINS`, and RBAC `require_roles(...)` across routes and Cloud Run envs.
  - Externalize Google OAuth IdP binding to `infra/scripts/configure_google_idp.py` (`make configure-oauth`) and detach legacy OAuth state via `infra/terraform/migrations.tf` (`removed {}`).
- [x] **Per-User Rate Limits & Collection Quotas (`src/core/compliance/policy.py`):**
  - Enforce `RATE_LIMIT_INGEST_PER_MINUTE` (`10`), `RATE_LIMIT_QUERY_PER_MINUTE` (`30`), and `MAX_COLLECTIONS_PER_USER` (`20`).
- [x] **Infrastructure Protection & Recursive Pre-Deploy / CI Policy Gates (`infra/`, `Makefile`):**
  - **`infra/terraform/modules/cloud_run/main.tf`:** Set `deletion_protection = var.environment == "prod"` on all three Cloud Run services.
  - **`infra/scripts/check_static_policies.py`, `infra/cloudbuild/build-images.yaml`, `infra/cloudbuild/run-terraform.yaml`:** Recursively verify `infra/terraform/**/*.tf` and `src/core/config.py` (enforcing residency, secret-free state, CMEK, WAF, firewalls, probes, `AUTH_CHECK_REVOKED`, env-scoped metrics/logs, and notification channels) locally (`make policy-check`) and inside Cloud Build CI.

---

### Phase 5: Automated Compliance Test Suite, CI Policy Gates & Documentation
**Goal:** Continuously verify all compliance, residency, privacy, and policy guardrails offline before code reaches production.

- [x] **`tests/test_compliance.py`, `tests/test_auth.py`, `tests/test_openapi.py`, `tests/policy_helpers.py`:** Discoverable offline `unittest` suites executed via `make test` and Cloud Build CI covering:
  - `.env.example` compliance, single-region validation, Org Policy evaluation, and model allowlists.
  - Bounded async audit queue batching, `queue.Full` / error stdout fallbacks, `flush_audit_events()`, and `shutdown_audit_dispatcher()`.
  - GDPR Art. 15 inventory and Art. 17 storage-first / identity-last erasure (including `UserNotFoundError` idempotency, `partial_failure` `500`, and local bypass), plus EU AI Act provenance (`quarantined` vs. `blocked`).
  - Modular Terraform static checks (`migrations.tf`, zero secrets in state, CMEK, custom IAM role `backend_identity_operator`).
- [x] **`README.md` & `docs/COMPLIANCE_GOVERNANCE_PLAN.md`:** Synchronized architecture documentation, clickable TOCs, and embedded Draw.io/SVG flow diagram.

---

## 6. Compliance & Governance Verification Playbook

### 1. Pre-Deploy Organization Policy & Static Governance Checks
Verify that the target Google Cloud project has an active resource location policy, that your configured region is permitted, and that all Terraform and Python policy invariants pass:

```bash
# 1. Inspect the live effective GCP Organization Policy on your project
gcloud resource-manager org-policies describe gcp.resourceLocations \
  --project="${PROJECT_ID}" --effective

# 2. Run the live Organization Policy adherence check
make check-region-policy PROJECT_ID="${PROJECT_ID}" REGION="${REGION}"

# 3. Run recursive offline static policy checks (single-region, secret-free state, CMEK, WAF, firewalls, probes, auth)
make check-static-policy

# 4. Run the full pre-deploy governance gate (runs automatically before `make plan` and `make deploy`)
make policy-check PROJECT_ID="${PROJECT_ID}" REGION="${REGION}"
```

### 2. Run the Automated Offline Test Suite
Run the compliance test suite (or the full discoverable repository test suite) completely offline without requiring live cloud credentials:

```bash
# Run the dedicated Compliance & Governance test suite
.venv/bin/python -m unittest tests.test_compliance -v

# Run the entire discoverable repository suite (matches Cloud Build CI)
make test
# Or directly:
.venv/bin/python -m unittest discover -s tests -v
```

### 3. Live API Verification Commands

```bash
# 1. End-to-End Trace Correlation & EU AI Act Art. 50 Provenance Metadata (JSON)
curl -i -X POST "${AGENT_URL}/agent" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -H "X-Request-Id: req-audit-demo-001" \
  -H "Content-Type: application/json" \
  -d '{"query": "Summarize key findings.", "collection_name": "financial_reports", "stream": false}'
# Expect:
# - HTTP response header: X-Request-Id: req-audit-demo-001
# - JSON body includes "compliance": {
#     "ai_generated": true, "model": "gemini-2.5-flash", "region": "us-central1",
#     "grounding_enforced": true, "grounded": true, "citation_count": ...,
#     "pii_filtered": false, "model_armor_active": true,
#     "filters_checked": ["pi_and_jailbreak", "malicious_uri", "rai", "sdp"],
#     "guardrail_actions": [], "request_id": "req-audit-demo-001"
#   }

# 2. Streaming SSE Provenance Metadata
curl -N -X POST "${AGENT_URL}/agent/stream" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -H "X-Request-Id: req-audit-stream-001" \
  -H "Content-Type: application/json" \
  -d '{"query": "Summarize key findings.", "collection_name": "financial_reports"}'
# Expect: Final SSE frame before [DONE] with {"event": "compliance", "compliance": {...}}

# 3. GDPR Art. 15 — Self-Service Data Inventory (Right of Access)
curl -s "${AGENT_URL}/compliance/my-data" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -H "X-Request-Id: req-dsar-inventory-001" | jq .
# Expect: JSON inventory of collections, total_chunks, uploaded_pdfs,
#         gcs_live_object_count, gcs_noncurrent_version_count, total_bytes, and memory_thread_count.

# 4. GDPR Art. 17 — Complete Right to Erasure (Storage + Memory + Identity Platform Account)
curl -s -X DELETE "${AGENT_URL}/compliance/my-data" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -H "X-Request-Id: req-dsar-erase-001" | jq .
# Expect: {"status": "success", ..., "deleted_gcs_live_objects": ..., "deleted_gcs_noncurrent_versions": ...,
#          "deleted_memory_threads": ..., "deleted_identity_account": true, "identity_deletion_status": "deleted"}
# Subsequent requests with the old token fail authentication because the Identity Platform account has been deleted.

# 5. Policy Enforcement — Per-User Rate Limiting (HTTP 429 + Retry-After)
# Sending more than RATE_LIMIT_QUERY_PER_MINUTE (default 30) queries within 60 seconds returns:
# HTTP/2 429 Too Many Requests with header `Retry-After: <seconds>`

# 6. Policy Enforcement — Per-User Collection Quota (HTTP 403)
# Attempting to create a new collection once MAX_COLLECTIONS_PER_USER (default 20) is reached returns:
# HTTP/2 403 Forbidden (while uploading additional PDFs into an existing collection continues to succeed with HTTP 200).
```

### 4. Inspect Audit Records in Google Cloud Logging (Logs Explorer & CLI)
Open **Google Cloud Console → Logging → Logs Explorer** for your project and use these filters (replacing `${ENV}` with your deployed environment such as `prod`):

```text
# 1. View all structured InteractiveRAG application audit events for an environment
#    (ingest, pre-embedding DLP, chunk quarantine, agent chat, collection delete, DSAR inventory/erasure, rate/quota blocks)
logName="projects/${PROJECT_ID}/logs/interactiverag-audit-${ENV}"

# 2. Trace a single request end-to-end across all services by X-Request-Id
#    (verifies user questions are hashed as query_sha256 with zero plaintext PII)
jsonPayload.request_id="req-audit-demo-001"

# 3. View only security blocks, chunk quarantines, PII redactions, or policy/auth rejections
logName="projects/${PROJECT_ID}/logs/interactiverag-audit-${ENV}" AND (jsonPayload.event_type:"security." OR jsonPayload.event_type:"policy." OR jsonPayload.event_type:"auth.")

# 4. View GDPR Art. 15 & Art. 17 self-service DSAR audit events
logName="projects/${PROJECT_ID}/logs/interactiverag-audit-${ENV}" AND jsonPayload.event_type:"dsar."

# 5. View Google Cloud DATA_READ / DATA_WRITE Audit Logs (Cloud Storage, Vertex AI, Cloud DLP, Model Armor, Cloud KMS)
logName="projects/${PROJECT_ID}/logs/cloudaudit.googleapis.com%2Fdata_access"

# 6. View Global External HTTPS Load Balancer & Cloud Armor WAF logs
resource.type="http_load_balancer"
```

Or query the audit stream directly from your terminal:

```bash
gcloud logging read "logName=\"projects/${PROJECT_ID}/logs/interactiverag-audit-${ENV}\"" \
  --project="${PROJECT_ID}" --limit=10 --format=json
```
