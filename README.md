# InteractiveRAG

**InteractiveRAG** is a production-hardened, multi-tenant **Agentic Retrieval-Augmented Generation (RAG)** platform built with **LangGraph**, **Google Cloud Vertex AI**, **ChromaDB**, **FastAPI**, and **React**.

Instead of combining unrelated documents into a single shared database, InteractiveRAG gives every signed-in user an isolated workspace where they can organize PDFs into domain-specific vector collections (for example, separating annual financial reports from clinical research). Through the web dashboard or REST APIs (backed by versioned OpenAPI 3.1 contracts), users can:

- **Ingest PDF Documents (`POST /ingest`)**: Upload PDF documents that are parsed page-by-page, redacted for sensitive personal data prior to chunking, split into overlapping text chunks, converted into semantic vector embeddings using Vertex AI, and indexed into a named vector collection bound to the chosen embedding model.
- **Run Direct Hybrid Search (`POST /query`)**: Perform hybrid searches combining dense semantic vector similarity with keyword matching via Reciprocal Rank Fusion (RRF), scoped strictly to a selected collection with threat quarantine and PII masking to inspect relevant document chunks, similarity scores, and page numbers directly.
- **Chat with a Grounded AI Agent (`POST /agent`, `POST /agent/stream`)**: Ask questions in a multi-turn conversation with a stateful LangGraph agent that dynamically searches the user's chosen collection, quarantines indirect prompt-injection or malicious-URI passages, grounds every factual statement in retrieved evidence with inline `[filename.pdf, p.X]` citations, and streams each workflow step in real time over Server-Sent Events (SSE).
- **Manage Document Collections (`GET /collections`, `DELETE /collections/{collection_name}`)**: List all vector collections in the user's workspace along with their indexed chunk counts, bound embedding model, and server-approved model catalogs, or delete a collection when it is no longer needed.
- **Exercise Self-Service Privacy Controls (`GET /compliance/my-data`, `DELETE /compliance/my-data`)**: Export a complete inventory of stored collections, uploaded PDFs, storage bytes, and active conversation threads, or permanently erase all personal data—including live and archived Cloud Storage object versions, local vector caches, conversation memory, and the user's Identity Platform account—in a single action.

---

## 📑 Outline

- [**Core Agentic RAG Architecture & Retrieval Pipeline**](#-core-agentic-rag-architecture--retrieval-pipeline)
  - [1. PDF Document Parsing, Pre-Embedding PII Redaction & Chunking Strategy](#1-pdf-document-parsing-pre-embedding-pii-redaction--chunking-strategy)
  - [2. Embedding Models, Hybrid Search & Domain-Scoped Vector Databases](#2-embedding-models-hybrid-search--domain-scoped-vector-databases)
  - [3. Agentic RAG Architecture Pattern (Stateful LangGraph Pipeline)](#3-agentic-rag-architecture-pattern-stateful-langgraph-pipeline)
  - [4. Document Grounding & Inline Page Citations](#4-document-grounding--inline-page-citations)
- [**Cloud Architecture & Production Engineering Layers**](#-cloud-architecture--production-engineering-layers)
  - [**I. Cloud Architecture & Multi-Tenant Foundation**](#i-cloud-architecture--multi-tenant-foundation)
    - [1. Cloud Deployment (Cloud Architecture & Google Cloud Services Used)](#1-cloud-deployment-cloud-architecture--google-cloud-services-used)
    - [2. Multi-Tenant Persistence](#2-multi-tenant-persistence)
  - [**II. Operational Excellence**](#ii-operational-excellence)
    - [1. Infrastructure as Code (IaC)](#1-infrastructure-as-code-iac)
    - [2. CI/CD & Deployment](#2-cicd--deployment)
    - [3. Testing & Quality Engineering](#3-testing--quality-engineering)
  - [**III. Designing for Change**](#iii-designing-for-change)
    - [1. Configuration Management](#1-configuration-management)
    - [2. Modularity & Abstraction](#2-modularity--abstraction)
  - [**IV. Performance & Cost Optimization**](#iv-performance--cost-optimization)
    - [1. Scalability & Elasticity](#1-scalability--elasticity)
    - [2. Resource Efficiency](#2-resource-efficiency)
  - [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance)
    - [1. Authentication & Authorization](#1-authentication--authorization)
    - [2. Infrastructure & Network Security](#2-infrastructure--network-security)
    - [3. Data Protection & Privacy](#3-data-protection--privacy)
    - [4. AI-Specific Security](#4-ai-specific-security)
    - [5. Compliance & Governance](#5-compliance--governance)
  - [**VI. Reliability & Resilience**](#vi-reliability--resilience)
    - [1. Observability](#1-observability)
    - [2. Graceful Degradation](#2-graceful-degradation)
    - [3. Availability Design](#3-availability-design)
- [**Repository Structure**](#-repository-structure)
- [**Local Setup & Prerequisites**](#-local-setup--prerequisites)
  - [1. Authenticate with Google Cloud & Configure `.env`](#1-authenticate-with-google-cloud--configure-env)
  - [2. Install Python Dependencies](#2-install-python-dependencies)
  - [3. Install Frontend Dependencies](#3-install-frontend-dependencies)
- [**Running Locally**](#-running-locally)
- [**Deploying to Google Cloud (Terraform + Cloud Build)**](#-deploying-to-google-cloud-terraform--cloud-build)
- [**Testing & Verification**](#-testing--verification)
  - [1. Automated Offline Test Suite, OpenAPI Contract Checks & Policy Gates](#1-automated-offline-test-suite-openapi-contract-checks--policy-gates)
  - [2. Live Local Smoke Scripts](#2-live-local-smoke-scripts)
  - [3. Manual API Testing via `curl`](#3-manual-api-testing-via-curl)
  - [4. Interactive Web Dashboard Workflow](#4-interactive-web-dashboard-workflow)

---

## 🧠 Core Agentic RAG Architecture & Retrieval Pipeline

### 1. PDF Document Parsing, Pre-Embedding PII Redaction & Chunking Strategy
- **Page-Aware PDF Text Extraction:** Uploaded PDFs are read page-by-page, preserving the original document filename and page number on every extracted page so downstream answers can cite exact pages.  
  — *Implemented in [`src/ingest/splitter.py`](src/ingest/splitter.py)*  
  — *Called in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py) & [`src/ingest/service.py`](src/ingest/service.py)*
- **Page-Level Pre-Embedding PII Redaction (`Model Armor + Cloud DLP`):** Before pages are split into chunks or embedded into vectors, extracted page text is screened concurrently via `sanitize_ingestion_texts()` (`ThreadPoolExecutor(max_workers=8)`, whitespace-safe `<= 32 KB` segmentation) so personal data spanning chunk boundaries is masked with `[INFO_TYPE]` placeholders before reaching Vertex AI embeddings or ChromaDB, while `ARCHIVE_UPLOADS_TO_GCS` defaults to `"false"` to avoid storing raw unredacted PDF binaries.  
  — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py) & [`src/ingest/splitter.py`](src/ingest/splitter.py)*  
  — *Called in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py)*
- **Overlapping Text Chunking:** Redacted pages are split into 1,000-character chunks with a 200-character sliding overlap along natural paragraph and sentence boundaries so key facts or tables near a split point are never cut in half.  
  — *Implemented in [`src/ingest/splitter.py`](src/ingest/splitter.py)*  
  — *Called in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py)*
- **Sequential Batched Vector Indexing:** Redacted text chunks are converted into embeddings and written into the target ChromaDB collection sequentially in batches of 100 chunks per operation (offloaded via `asyncio.to_thread` so `/health` stays responsive) and persisted to CMEK-encrypted Google Cloud Storage.  
  — *Implemented in [`src/ingest/service.py`](src/ingest/service.py) & [`src/ingest/routes.py`](src/ingest/routes.py)*

<p align="center">
  <img src="docs/diagrams/ingestion-pii-encryption-flow.svg" alt="Document Ingestion, Pre-Embedding PII Redaction, KMS CMEK &amp; GDPR Art. 17 Erasure" />
  <br />
  <em>Editable Draw.io source: <a href="docs/diagrams/ingestion-pii-encryption-flow.drawio"><code>docs/diagrams/ingestion-pii-encryption-flow.drawio</code></a></em>
</p>

### 2. Embedding Models, Hybrid Search & Domain-Scoped Vector Databases
- **Vertex AI Dense Vector Embeddings:** Document chunks (during upload) and user questions (during search) are converted into numerical semantic vectors using Google Cloud Vertex AI embedding models (`gemini-embedding-001` by default, `text-embedding-004`, or `text-embedding-005`).  
  — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*  
  — *Called in [`src/ingest/service.py`](src/ingest/service.py), [`src/query/service.py`](src/query/service.py) & [`src/agent/tools.py`](src/agent/tools.py)*
- **Collection-Bound Embedding Consistency:** When a collection is first created, its chosen embedding model is saved in the collection's metadata. All future document uploads, direct similarity searches, and agent searches on that collection automatically look up and use that same embedding model so vectors in a collection never mix incompatible formats.  
  — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*  
  — *Called in [`src/ingest/service.py`](src/ingest/service.py), [`src/query/service.py`](src/query/service.py), [`src/agent/tools.py`](src/agent/tools.py) & [`src/manage/collections.py`](src/manage/collections.py)*
- **Domain-Scoped Named Collections:** Instead of pooling all uploaded files into a single flat index (which lowers accuracy when documents cover different topics), documents are organized into separate named ChromaDB collections that can be queried, listed, or deleted independently.  
  — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*  
  — *Called in [`src/ingest/service.py`](src/ingest/service.py), [`src/query/service.py`](src/query/service.py) & [`src/manage/collections.py`](src/manage/collections.py)*
- **SQLite Metadata & HNSW Vector Index Storage:** Each collection stores its chunk text and page metadata in a local SQLite catalog paired with a Hierarchical Navigable Small World (HNSW) vector index for fast nearest-neighbor similarity lookups.  
  — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*  
  — *Called in [`src/ingest/service.py`](src/ingest/service.py) & [`src/query/service.py`](src/query/service.py)*
- **Hybrid Search via Reciprocal Rank Fusion (Semantic + Keyword Matching):** Every search combines dense semantic vector similarity with BM25 keyword matching using Reciprocal Rank Fusion (RRF), filtering out zero-score keyword results and normalizing final scores between 0.0 and 1.0 so both conceptual meaning and exact terms (such as product codes or acronyms) are matched accurately.  
  — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*  
  — *Called in [`src/query/service.py`](src/query/service.py) & [`src/agent/tools.py`](src/agent/tools.py)*
- **Single-Collection Targeted Retrieval:** Every direct search and agent conversation targets one explicitly chosen collection at a time to keep retrieval focused and free of cross-topic noise.  
  — *Implemented in [`src/query/service.py`](src/query/service.py) & [`src/agent/tools.py`](src/agent/tools.py)*  
  — *Called in [`src/query/routes.py`](src/query/routes.py), [`src/agent/graph.py`](src/agent/graph.py) & [`src/agent/routes.py`](src/agent/routes.py)*

### 3. Agentic RAG Architecture Pattern (Stateful LangGraph Pipeline)
- **Stateful Agentic Workflow vs. Fixed Single-Shot Retrieval:** Traditional RAG pipelines run a single search using the user's raw prompt, which often fails on conversational follow-ups or multi-part questions. InteractiveRAG uses **LangGraph** and **Vertex AI Gemini** (configured with deterministic temperature zero) to orchestrate a multi-step reasoning and tool-calling workflow.  
  — *Implemented in [`src/agent/graph.py`](src/agent/graph.py)*  
  — *Called in [`src/agent/routes.py`](src/agent/routes.py) & [`src/agent/service.py`](src/agent/service.py)*
- **Dynamic Collection-Scoped Search Tool with Threat Quarantine:** On each request, the backend constructs a dedicated search tool bound strictly to the user's selected collection that fetches top-$k$ chunks, screens them concurrently via Model Armor `sanitize_user_prompt` (quarantining indirect prompt-injection, malicious-URI, and CSAM chunks and masking PII), and wraps clean passages in escaped XML tags.  
  — *Implemented in [`src/agent/tools.py`](src/agent/tools.py) & [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*  
  — *Called in [`src/agent/graph.py`](src/agent/graph.py)*
- **Iterative Query Formulation & Multi-Step Search:** The Gemini agent autonomously decides when to search, writes targeted search queries based on the conversation history, evaluates the returned chunks, and can run additional searches with refined terms if the initial results are incomplete before writing its final answer.  
  — *Implemented in [`src/agent/graph.py`](src/agent/graph.py)*  
  — *Called in [`src/agent/routes.py`](src/agent/routes.py) & [`src/agent/service.py`](src/agent/service.py)*
- **Multi-Turn Conversation Memory:** Conversation history is preserved across turns in an in-memory checkpointer keyed by `{uid}:{thread_id}` so users can ask natural follow-up questions without repeating earlier context.  
  — *Implemented in [`src/agent/memory.py`](src/agent/memory.py)*  
  — *Called in [`src/agent/graph.py`](src/agent/graph.py), [`src/agent/routes.py`](src/agent/routes.py) & [`src/agent/service.py`](src/agent/service.py)*
- **Real-Time Step-by-Step Event Streaming:** During execution, the streaming engine streams each completed workflow step—search tool calls, retrieved evidence chunks, the final AI answer, and EU AI Act provenance metadata—to the browser in real time over Server-Sent Events (SSE).  
  — *Implemented in [`src/agent/service.py`](src/agent/service.py)*  
  — *Called in [`src/agent/routes.py`](src/agent/routes.py)*

<p align="center">
  <img src="docs/diagrams/auth-request-sequence.svg" alt="Zero-Trust Auth &amp; Hardened Agentic RAG Request Sequence" />
  <br />
  <em>Editable Draw.io source: <a href="docs/diagrams/auth-request-sequence.drawio"><code>docs/diagrams/auth-request-sequence.drawio</code></a></em>
</p>

### 4. Document Grounding & Inline Page Citations
- **Human-Readable Page Number Normalization:** PDF readers internally number pages starting at 0, which causes off-by-one confusion when cited directly. Before chunks are shown to the AI model, page numbers are converted into human-readable 1-based page numbers (`p.1`, `p.2`, ...) paired with the source filename.  
  — *Implemented in [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py)*  
  — *Called in [`src/agent/tools.py`](src/agent/tools.py)*
- **Mandatory Document Grounding:** The agent's system instructions require it to search the user's collection before answering factual questions and base every factual claim exclusively on the retrieved document chunks rather than outside knowledge or assumptions.  
  — *Implemented in [`src/agent/graph.py`](src/agent/graph.py)*  
  — *Called in [`src/agent/routes.py`](src/agent/routes.py) & [`src/agent/service.py`](src/agent/service.py)*
- **Explicit Abstention When Evidence Is Missing:** Whenever a search returns no matching chunks (or all retrieved chunks are quarantined by security filters) or the retrieved text lacks enough information to answer the question, the agent clearly states that the answer cannot be found in the uploaded documents rather than guessing.  
  — *Implemented in [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py) & [`src/agent/graph.py`](src/agent/graph.py)*  
  — *Called in [`src/agent/tools.py`](src/agent/tools.py), [`src/agent/routes.py`](src/agent/routes.py) & [`src/agent/service.py`](src/agent/service.py)*
- **Inline Source and Page Citations:** Every factual statement in the agent's response includes an inline citation showing the exact PDF filename and page number of the supporting chunk (for example, `[annual_report.pdf, p.4]`) so users can verify every claim against the original document.  
  — *Implemented in [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py) & [`src/agent/graph.py`](src/agent/graph.py)*  
  — *Called in [`src/agent/tools.py`](src/agent/tools.py), [`src/core/compliance/provenance.py`](src/core/compliance/provenance.py) & [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py)*

---

## 🏗 Cloud Architecture & Production Engineering Layers

InteractiveRAG is engineered for reproducible deployment on **Google Cloud Platform (GCP)** across **6 architectural domains (`I`–`VI`) and 17 defense-in-depth engineering layers**, verified by the automated test, OpenAPI contract, and policy suites in [`tests/`](tests/) and [`infra/scripts/`](infra/scripts/):

| Domain | Layer | Pillars & Focus Areas |
| :--- | :--- | :--- |
| [**I. Cloud Architecture & Multi-Tenant Foundation**](#i-cloud-architecture--multi-tenant-foundation) | [**1. Cloud Deployment**](#1-cloud-deployment-cloud-architecture--google-cloud-services-used) | End-to-end Google Cloud request routing topology across a 10-module Terraform DAG and inventory of managed compute, AI, KMS/storage, identity, WAF/VPC-SC, CI/CD & observability services |
| [**I. Cloud Architecture & Multi-Tenant Foundation**](#i-cloud-architecture--multi-tenant-foundation) | [**2. Multi-Tenant Persistence**](#2-multi-tenant-persistence) | Per-user Chroma vector + SQLite FTS5 sidecar database (`chroma/`, `fts/`), opt-in PDF archive & `workspace_id`/`MEMORY_TTL_SECONDS` conversation memory isolation, authoritative GCS snapshot sync, and distributed `write.lock` locks |
| [**II. Operational Excellence**](#ii-operational-excellence) | [**1. Infrastructure as Code (IaC)**](#1-infrastructure-as-code-iac) | 6-level acyclic 10-module Terraform DAG, zero-downtime `moved`/`removed` state migrations, remote versioned GCS state, Cloud Build Terraform runner (`1.11.4`), and cross-env parity |
| [**II. Operational Excellence**](#ii-operational-excellence) | [**2. CI/CD & Deployment**](#2-cicd--deployment) | Automated bootstrap/build/policy-gate/deploy/OAuth pipeline, Cloud Build static policy + `unittest discover` gates before image push, HTTP probe-gated Cloud Run rollouts, and Git-SHA rollbacks |
| [**II. Operational Excellence**](#ii-operational-excellence) | [**3. Testing & Quality Engineering**](#3-testing--quality-engineering) | Discoverable `tests/test_*.py` suites (`make test`), OpenAPI contract verification (`tests/test_openapi.py`, `make check-openapi`), live smoke scripts, recursive HCL policy checks & mutation testing |
| [**III. Designing for Change**](#iii-designing-for-change) | [**1. Configuration Management**](#1-configuration-management) | Externalized backend `.env.example` & Terraform variables, startup frontend `/env-config.js` generation (including auth UI toggles), cloud vs. local separation, and runtime/IaC feature flags |
| [**III. Designing for Change**](#iii-designing-for-change) | [**2. Modularity & Abstraction**](#2-modularity--abstraction) | Loose coupling across 4 domain packages + shared core, typed Pydantic OpenAPI contracts (`ingest-api` & `agent-api`), swappable LLM/embedding catalogs, and dependency injection |
| [**IV. Performance & Cost Optimization**](#iv-performance--cost-optimization) | [**1. Scalability & Elasticity**](#1-scalability--elasticity) | Workload-isolated microservices (`ingest-api` w/ `asyncio.to_thread` vs. `agent-api`), autoscaling & concurrency ceilings, `/24` subnets, parallel DLP threads & async audit/telemetry/trace queues |
| [**IV. Performance & Cost Optimization**](#iv-performance--cost-optimization) | [**2. Resource Efficiency**](#2-resource-efficiency) | Per-service CPU/RAM right-sizing, scale-to-zero (`ingest-api` excluded from synthetic probes), session affinity & `version.json` cache reuse, `/tmp` LRU eviction, `_Default` sink exclusions, and MD5 delta & lifecycle rules |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**1. Authentication & Authorization**](#1-authentication--authorization) | Dedicated SAs & custom `backend_identity_operator` role, Google OIDC default, out-of-band `configure_google_idp.py` (zero secrets in `.tfstate`), `AUTH_CHECK_REVOKED=true`, domain allowlist & RBAC (`viewer`/`user`/`admin`) |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**2. Infrastructure & Network Security**](#2-infrastructure--network-security) | Cloud Armor WAF (OWASP CRS v33 + rate limit + ingest carve-out), internal-only Cloud Run ingress, zero-internet VPC, explicit deny-all/allow VPC firewalls, `restricted.googleapis.com`, PSC & toggleable VPC-SC |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**3. Data Protection & Privacy**](#3-data-protection--privacy) | TLS edge + internal backbone encryption, regional 90-day rotating Cloud KMS CMEK on GCS, `ARCHIVE_UPLOADS_TO_GCS=false` default, ephemeral `/tmp` RAM disk, 4-tier segregation & secret-free `.tfstate` |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**4. AI-Specific Security**](#4-ai-specific-security) | Three-stage Model Armor + Cloud DLP (pre-embedding page PII redaction, `sanitize_user_prompt` retrieved-chunk quarantine + XML spotlighting, output redaction), model allowlists, upload/query ceilings & refusal fallbacks |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**5. Compliance & Governance**](#5-compliance--governance) | Single-region residency & live Org Policy verification, non-blocking async SHA-256 audit stream + Data Access logs (`_Default`-excluded), GDPR Art. 15/17 full erasure (Identity account + `workspace_id` memory invalidation), EU AI Act provenance & quotas |
| [**VI. Reliability & Resilience**](#vi-reliability--resilience) | [**1. Observability**](#1-observability) | Structured JSON logs & correlation, 10 env-scoped metrics (`_Default`-excluded telemetry), 12-widget service-filtered dashboard, Alert Notification Channels, cached batched Cloud Trace (`batch_write_spans`) & async AI telemetry queue |
| [**VI. Reliability & Resilience**](#vi-reliability--resilience) | [**2. Graceful Degradation**](#2-graceful-degradation) | FTS5-to-dense search & bounded-agent fallbacks, mid-stream SSE error recovery, `queue.Full`/API stdout fallbacks, `403`/`503` auth isolation, exponential jitter locks & stale-lock crash recovery |
| [**VI. Reliability & Resilience**](#vi-reliability--resilience) | [**3. Availability Design**](#3-availability-design) | Explicit Cloud Run HTTP `startup_probe` & `liveness_probe` blocks, async `/health` & `/healthz`, collection-bound model consistency, Hybrid Prod Uptime Checks (`frontend` + `agent_api`, 300s, 3 checker regions) & 28-day SLO burn alerts |

---

## I. Cloud Architecture & Multi-Tenant Foundation

### 1. Cloud Deployment (Cloud Architecture & Google Cloud Services Used)

InteractiveRAG is deployed as a serverless, single-region, private-networked architecture on **Google Cloud Platform (GCP)**. External browser and API requests enter through a single global front door protected by **Cloud Armor WAF** and are routed by URL path to serverless Cloud Run microservices that communicate with managed Google Cloud AI, KMS, storage, identity, security, and observability services over Google's private internal network (`restricted.googleapis.com` and Regional Private Service Connect).

<p align="center">
  <img src="docs/diagrams/architecture-overview.svg" alt="InteractiveRAG — Hardened Multi-Tenant GCP Architecture" />
  <br />
  <em>Editable Draw.io source: <a href="docs/diagrams/architecture-overview.drawio"><code>docs/diagrams/architecture-overview.drawio</code></a></em>
</p>

- **1.1 End-to-End Cloud Architecture & Path-Based Request Routing**
  - **Path-Based Routing to Serverless Microservices:** A single Global External Application Load Balancer (protected by Cloud Armor security policies) routes incoming requests by URL path across three serverless backend groups without exposing individual container URLs:
    - `/*` routes to the **Web Frontend Service (`frontend`)** serving the React web application.
    - `/api/ingest/*` routes to the **Document Ingestion Service (`ingest-api`)** for PDF uploads, pre-embedding PII redaction, and vector indexing.
    - `/api/agent/*` routes to the **Interactive Agent, Search & Management Service (`agent-api`)** for collection management, direct search, DSAR privacy endpoints, and live AI chat.  
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **1.2 Managed Google Cloud Services Used**
  - **Google Cloud Run (Gen2 Serverless Compute):** Hosts the three containerized microservices (`frontend`, `ingest-api`, and `agent-api`) with explicit HTTP `startup_probe` and `liveness_probe` health checks and Direct VPC Egress.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Global External Application Load Balancer:** Provides the static public IPv4 entry point (`lb_ip` provisioned in `modules/network`) and Serverless Network Endpoint Group (NEG) routing to Cloud Run with HTTP access logging enabled across all three backend services.  
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf) & [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*
  - **Google Cloud Armor (Edge WAF):** Protects all three backend services with 9 OWASP CRS v3.3 rules (`sensitivity = 1`), per-IP rate limiting (`deny(429)`), a binary multipart carve-out for `/api/ingest`, and verbose WAF logging.  
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf) & [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*
  - **Google-Managed SSL Certificates:** Automatically provisions and renews the public TLS certificate for the Load Balancer's `<IP-with-dashes>.sslip.io` domain.  
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*
  - **Google Cloud Vertex AI (Gemini Generative Models):** Provides regionally bound `gemini-2.5-flash`, `gemini-2.5-pro`, and `gemini-2.5-flash-lite` language models for agent reasoning, tool calling, and grounded answer generation.  
    — *Provisioned in [`infra/terraform/apis.tf`](infra/terraform/apis.tf), [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/agent/graph.py`](src/agent/graph.py)*
  - **Google Cloud Vertex AI (Text Embedding Models):** Provides regionally bound `gemini-embedding-001`, `text-embedding-004`, and `text-embedding-005` models for dense semantic vector generation.  
    — *Provisioned in [`infra/terraform/apis.tf`](infra/terraform/apis.tf), [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*
  - **Google Cloud Model Armor:** Screens incoming user prompts, retrieved RAG chunks (`sanitize_user_prompt`), and outgoing AI responses against a regional security policy template, while powering pre-embedding page PII redaction via Advanced SDP.  
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*
  - **Google Cloud Sensitive Data Protection (Cloud DLP):** Provides regional inspection and de-identification templates invoked during PDF page ingestion, chunk retrieval, and final response generation.  
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*
  - **Google Cloud KMS (Customer-Managed Encryption Keys / CMEK):** Provisions a regional key ring and symmetric encryption key (`90`-day automatic rotation, `30`-day soft-delete recovery window) protecting the multi-tenant Cloud Storage bucket.  
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*
  - **Google Cloud Storage (CMEK-Encrypted Tenant Persistence Bucket):** Stores each user's authoritative ChromaDB vector database snapshots, optional PDF archives (when opted in), and distributed per-user write-lock files encrypted with Cloud KMS CMEK.  
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*  
    — *Implemented in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py) & [`src/core/storage/locks.py`](src/core/storage/locks.py)*
  - **Google Cloud Storage (Terraform State & Build Logs Bucket):** Stores remote versioned Terraform infrastructure state files and archived Cloud Build container build logs.  
    — *Provisioned in [`infra/terraform/versions.tf`](infra/terraform/versions.tf)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/build-images.yaml`](infra/cloudbuild/build-images.yaml)*
  - **Google Cloud Identity Platform (Firebase Authentication):** Provides managed user authentication defaulting to Google Sign-In (OAuth 2.0 / OIDC) with optional email/password login, disabled anonymous/phone providers, and server-side session revocation checks.  
    — *Provisioned in [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf) & [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py)*  
    — *Implemented in [`src/core/auth.py`](src/core/auth.py) & [`frontend/src/firebase.js`](frontend/src/firebase.js)*
  - **Google Cloud IAM:** Governs machine-to-machine permissions across dedicated service accounts (`backend_sa`, `frontend_sa`, `TF_DEPLOYER_SA`, `modelarmor_sa`) and a least-privilege custom `backend_identity_operator` role.  
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*
  - **Google Cloud Secret Manager:** Stores sensitive OAuth 2.0 client credentials outside of source code, Terraform state, and variable files; read strictly in memory by `make configure-oauth` (`configure_google_idp.py`).  
    — *Called in [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py) & [`Makefile`](Makefile)*
  - **Google Cloud Virtual Private Cloud (VPC) & VPC Service Controls:** Provides the zero-internet private VPC, dedicated `/24` backend subnets, logged default-deny/explicit-allow firewalls, and optional declarative VPC-SC service perimeter.  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*
  - **Cloud Run Direct VPC Egress:** Routes 100% of outbound traffic (`ALL_TRAFFIC`) from backend Cloud Run containers directly into the private VPC subnets with firewall network tags.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Private Google Access (`restricted.googleapis.com`) & Cloud DNS:** Routes backend calls to VPC-SC-compatible Google APIs over `199.36.153.4/30`, with a narrow `www.googleapis.com` override over `199.36.153.8/30` for Firebase x509 signing key fetches.  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*
  - **Regional Private Service Connect (PSC):** Provisions a `/28` private internal IP endpoint and private DNS zone inside the VPC for regional Model Armor calls (`modelarmor.<region>.rep.googleapis.com`).  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*
  - **Google Artifact Registry:** Hosts the private regional Docker container repository for backend and frontend images.  
    — *Provisioned in [`infra/terraform/apis.tf`](infra/terraform/apis.tf)*
  - **Google Cloud Build:** Executes static policy gates, container builds, offline unit tests (`unittest discover`), live Org Policy checks, and remote Terraform (`1.11.4`) deployments inside cloud runners.  
    — *Provisioned in [`infra/terraform/apis.tf`](infra/terraform/apis.tf)*  
    — *Implemented in [`infra/cloudbuild/build-images.yaml`](infra/cloudbuild/build-images.yaml) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*
  - **Google Cloud Logging:** Collects structured JSON logs and routes environment-scoped streams (`interactiverag-audit-<env>`, `interactiverag-telemetry-<env>`) into separate regional compliance and operational log buckets.  
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf) & [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)*  
    — *Implemented in [`src/core/compliance/audit.py`](src/core/compliance/audit.py) & [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py)*
  - **Google Cloud Audit Logs:** Records administrative actions, data reads, and data writes across Cloud Storage, Vertex AI, Cloud DLP, Model Armor, and Cloud KMS.  
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf)*
  - **Google Cloud Monitoring:** Extracts 10 env-scoped log-based metrics, powers a 12-widget dashboard, evaluates 28-day SLOs and hybrid uptime probes, and routes alert policies to configured Notification Channels (`email`, `pubsub`, or external IDs).  
    — *Provisioned in [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf) & [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*
  - **Google Cloud Trace:** Captures distributed per-stage execution timelines exported in a single batched `batch_write_spans` call per request via a cached gRPC client.  
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/observability/tracing.py`](src/core/observability/tracing.py)*
  - **Google Cloud Organization Policy Service:** Enforces project-wide geographic resource location restrictions (`constraints/gcp.resourceLocations`).  
    — *Implemented in [`infra/scripts/check_region_policy.py`](infra/scripts/check_region_policy.py)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*

---

### 2. Multi-Tenant Persistence

Multiple users can sign in and use the cloud platform simultaneously—each person gets their own strictly isolated document collections, vector database snapshots, and chat history, backed by durable CMEK-encrypted Cloud Storage synchronization.

- **2.1 Multi-Tenant Data & Conversation Isolation**
  - **Per-User Vector & FTS5 Database Isolation:** Each user's ChromaDB and SQLite FTS5 files are stored under dedicated Cloud Storage prefixes (`users/{uid}/chroma/` and `users/{uid}/fts/`) and an isolated local container folder (`/tmp/chroma_db/{uid}`). Two users can create, query, or delete collections with the exact same name without ever seeing or overwriting each other's documents.<br />
    — *Implemented in [`src/core/storage/paths.py`](src/core/storage/paths.py) & [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*<br />
    — *Called in [`src/ingest/service.py`](src/ingest/service.py), [`src/query/service.py`](src/query/service.py) & [`src/manage/collections.py`](src/manage/collections.py)*
  - **Per-Request PDF Upload Staging & Zero-Raw-Archive Privacy Default:** Uploaded PDFs are staged in an isolated temporary directory unique to that user and request (`/tmp/uploads/{uid}/{request_id}`), validated and PII-redacted page-by-page before chunking, and wiped in a `finally` block as soon as processing finishes. Raw PDF archiving to `users/{uid}/uploads/` is disabled by default (`ARCHIVE_UPLOADS_TO_GCS=false`) and, if explicitly enabled, is deferred until after chunk limits and PII screening succeed.  
    — *Implemented in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py) & [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py)*  
    — *Called in [`src/ingest/routes.py`](src/ingest/routes.py)*
  - **Tenant-Namespaced Conversation Memory:** Every multi-turn chat thread is prefixed with the user's unique ID (`{uid}:{thread_id}`) inside the conversation memory store so one user can never read, resume, or erase another user's conversation history.  
    — *Implemented in [`src/agent/memory.py`](src/agent/memory.py) & [`src/core/compliance/dsar.py`](src/core/compliance/dsar.py)*  
    — *Called in [`src/agent/routes.py`](src/agent/routes.py), [`src/agent/service.py`](src/agent/service.py) & [`src/manage/compliance.py`](src/manage/compliance.py)*

- **2.2 Durable Cloud Storage & Container Memory Synchronization**
  - **Why Snapshots Are Synchronized Instead of Directly Mounted:** ChromaDB relies on SQLite and memory-mapped vector index files, whereas Cloud Storage object buckets do not support the byte-range file locking that SQLite requires. Synchronizing snapshots between Cloud Storage and fast local container memory avoids database corruption across concurrent containers while ensuring data survives when serverless instances scale down to zero.
  - **Authoritative CMEK-Encrypted Cloud Storage Persistence:** Each user's vector database snapshots (and optional archived PDFs when opted in) are persisted in a dedicated regional Google Cloud Storage bucket (`users/{uid}/`) encrypted at rest with a rotating Cloud KMS key so state is durable across ephemeral container lifecycles.  
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*  
    — *Called in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Atomic Local Staging & Snapshot Swap on Read:** When synchronizing a user's vector database from Cloud Storage into a container, files are downloaded into a temporary local staging directory and atomically swapped into `/tmp/chroma_db/{uid}` so readers never observe a partially downloaded SQLite index.  
    — *Implemented in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py)*  
    — *Called in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*
  - **Distributed Per-User Write Locks:** Before modifying a user's vector database, the backend acquires an exclusive per-user lock file in Cloud Storage (`users/{uid}/locks/write.lock`) using atomic generation preconditions (`if_generation_match=0`) paired with an in-process thread lock and active-user reference pinning so two simultaneous uploads or deletions for the same user cannot overwrite each other.<br />
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py)*  
    — *Called in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py), [`src/ingest/service.py`](src/ingest/service.py) & [`src/manage/collections.py`](src/manage/collections.py)*

---

## II. [OPERATIONAL EXCELLENCE]

### 1. Infrastructure as Code (IaC)

All cloud infrastructure, security policies, networking, and monitoring resources are managed declaratively as version-controlled modules rather than through manual Google Cloud Console changes:

- **1.1 Pillar 1 — 10-Module Acyclic Terraform Stack, Zero-Downtime Migrations & Remote State**
  - **6-Level Acyclic Module DAG (`infra/terraform/main.tf` + `modules/*`):** Root [`infra/terraform/apis.tf`](infra/terraform/apis.tf) provisions Level 0 APIs (including `cloudkms.googleapis.com` and conditional `accesscontextmanager.googleapis.com`) and the Artifact Registry repository, then wires **10 cohesive child modules** under `infra/terraform/modules/<name>/{main,variables,outputs,versions}.tf` across 6 cycle-free dependency levels (`lb_ip` sits in `modules/network` to break the `load_balancer` $\rightarrow$ `cloud_run` $\rightarrow$ `auth` $\rightarrow$ `load_balancer` cycle):
    - Level 1: [`modules/network`](infra/terraform/modules/network/main.tf), [`modules/storage`](infra/terraform/modules/storage/main.tf), [`modules/security`](infra/terraform/modules/security/main.tf), [`modules/compliance`](infra/terraform/modules/compliance/main.tf)
    - Level 2: [`modules/iam`](infra/terraform/modules/iam/main.tf), [`modules/auth`](infra/terraform/modules/auth/main.tf)
    - Level 3: [`modules/cloud_run`](infra/terraform/modules/cloud_run/main.tf)
    - Level 4: [`modules/load_balancer`](infra/terraform/modules/load_balancer/main.tf), [`modules/observability`](infra/terraform/modules/observability/main.tf)
    - Level 5: [`modules/availability`](infra/terraform/modules/availability/main.tf)  
    — *Orchestrated in [`infra/terraform/main.tf`](infra/terraform/main.tf), [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/outputs.tf`](infra/terraform/outputs.tf) & [`infra/terraform/versions.tf`](infra/terraform/versions.tf)*
  - **Zero-Downtime State Migrations (`migrations.tf`):** Explicit `moved {}` blocks migrate existing live `prod` resources from flat root addresses into their corresponding `module.<name>` paths without recreating Cloud Run services, IPs, or storage buckets, while a `removed { destroy = false }` block detaches legacy OAuth secret state cleanly.  
    — *Provisioned in [`infra/terraform/migrations.tf`](infra/terraform/migrations.tf)*
  - **Remote Versioned Cloud Storage State Backend:** Terraform stores its infrastructure state in a dedicated, versioned Google Cloud Storage bucket. Bucket and prefix parameters are passed dynamically at initialization time so the Terraform files remain portable across projects and environments without hardcoded bucket names.  
    — *Provisioned in [`infra/terraform/versions.tf`](infra/terraform/versions.tf)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*

- **1.2 Pillar 2 — Cloud-Native Terraform Execution (`Cloud Build`)**
  - **Hybrid Local and Cloud Build Terraform Runner:** The project automation automatically detects whether Terraform is installed locally and, if not, executes static policy verification, live Organization Policy verification, and Terraform (`1.11.4` inside `dir: infra/terraform`) initialization, validation, planning, deployment, output inspection, and teardown remotely inside Google Cloud Build using a dedicated least-privilege deployer service account.  
    — *Implemented in [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml) & [`.gcloudignore`](.gcloudignore)*  
    — *Called in [`Makefile`](Makefile)*

- **1.3 Pillar 3 — Reproducible Environments**
  - **Upfront Hostname Calculation for Single-Pass Deployment:** `modules/network` allocates the Load Balancer IP and derives `<IP-with-dashes>.sslip.io` upfront, avoiding circular dependencies between Cloud Run, Identity Platform authorized domains, and backend CORS origin lists so the entire stack deploys cleanly in a single pass.  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf), [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Pinned Container & Terraform Versions:** All Dockerfiles pin exact base operating system and runtime versions (`python:3.12-slim`, `node:22-slim`, `nginx:1.27-alpine`), [`infra/terraform/versions.tf`](infra/terraform/versions.tf) requires `>= 1.9.0`, and [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml) pins Terraform `1.11.4` so builds behave identically over time.  
    — *Implemented in [`infra/docker/Dockerfile.backend`](infra/docker/Dockerfile.backend), [`infra/docker/Dockerfile.frontend`](infra/docker/Dockerfile.frontend) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*
  - **Pre-Plan Terraform Input & Cross-Variable Validation Rules:** Built-in Terraform variable validation blocks reject out-of-range scaling, concurrency, subnet CIDR, KMS rotation, notification channel, or retention settings—and enforce `length(var.app_name) + length(var.environment) <= 24` so service account IDs never truncate the environment suffix—before any cloud resources are modified.  
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*

- **1.4 Pillar 4 — Environment Parity**
  - **Single Parameterized Terraform Codebase Across Environments:** Development, staging, and production environments share the exact same modular Terraform codebase, explicitly passing `-var="app_name=$(APP_NAME)" -var="environment=$(ENV)"` from `Makefile` and `run-terraform.yaml` to namespace resources, log streams (`interactiverag-audit-<env>`, `interactiverag-telemetry-<env>`), metrics (`<app>-<env>/<metric>`), and remote state prefixes (`<app>/<env>/state`), enable `prod`-only `deletion_protection = true`, toggle hybrid uptime checks for `prod` only, and gate project-wide singletons behind `manage_project_singletons`.  
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/apis.tf`](infra/terraform/apis.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*
  - **Shared Backend Container Image:** A single compiled backend container image runs both `ingest-api` and `agent-api` by selecting which service entrypoint (`APP_MODULE`) to launch via an environment variable, guaranteeing identical Python libraries and security patches across both services.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`infra/docker/Dockerfile.backend`](infra/docker/Dockerfile.backend)*
  - **Build-Once, Run-Anywhere Frontend Image:** The compiled frontend image contains no hardcoded environment URLs and can be promoted unchanged across development, staging, and production environments.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`infra/docker/Dockerfile.frontend`](infra/docker/Dockerfile.frontend)*

> **Note on Unimplemented / Non-Relevant Pillars:**
> - **Pulumi (*Not Implemented — Not Relevant*):** Pulumi is not used because 100% of our Google Cloud infrastructure is already declaratively defined and managed with **Terraform** ([`infra/terraform/`](infra/terraform/)), which provides first-party Google Cloud support and integrates directly with our remote Cloud Storage state backend and Cloud Build runner.

---

### 2. CI/CD & Deployment

Container builds, unit tests, compliance verification, infrastructure rollouts, and secret-free OAuth binding are orchestrated through an automated, policy-gated deployment pipeline:

- **2.1 Pillar 1 — Pipeline Design**
  - **Stage 1 — Project & State Bootstrap (`make bootstrap`):** Enables initial Google Cloud APIs (including `cloudkms.googleapis.com`), creates the versioned Terraform state bucket, provisions the least-privilege deployer service account (`TF_DEPLOYER_SA` with `roles/cloudkms.admin`, `roles/iam.roleAdmin`, and read-only `roles/orgpolicy.policyViewer`), and initializes the Artifact Registry container repository so a brand-new Google Cloud project can be bootstrapped in one command.  
    — *Implemented in [`Makefile`](Makefile) & [`infra/terraform/apis.tf`](infra/terraform/apis.tf)*
  - **Stage 2 — Gated Container Build, Static Policy Check & Unit Tests (`make build-push`):** Submits the full repository context via root [`.gcloudignore`](.gcloudignore) (preserving `src/`, `tests/`, `infra/`, `docs/`, and `.env.example` while excluding `.env`, `*.tfvars`, `*.tfstate*`, `data/`, and `node_modules/`), runs `check_static_policies.py` in parallel with `build-backend` and `build-frontend`, executes the full `python3 -m unittest discover -s tests -v` suite (including OpenAPI contract checks) inside the freshly built backend container, and aborts before pushing `images:` to Artifact Registry if any check fails.  
    — *Implemented in [`Makefile`](Makefile), [`.gcloudignore`](.gcloudignore), [`infra/cloudbuild/build-images.yaml`](infra/cloudbuild/build-images.yaml), [`infra/docker/Dockerfile.backend`](infra/docker/Dockerfile.backend) & [`infra/docker/Dockerfile.frontend`](infra/docker/Dockerfile.frontend)*
  - **Stage 3 — Mandatory Pre-Deployment Policy Gate (`make policy-check` & Cloud Build Gates):** Chains active Google Cloud credential verification, live Organization Policy residency verification (`check_region_policy.py`), offline static policy verification across all recursive `infra/terraform/**/*.tf` modules (`check_static_policies.py`), OpenAPI contract verification (`make check-openapi`), and `terraform validate` locally—and also runs `static-policy-check` and `region-policy-check` directly inside Cloud Build before Terraform runs.  
    — *Implemented in [`Makefile`](Makefile), [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml), [`infra/scripts/check_region_policy.py`](infra/scripts/check_region_policy.py) & [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py)*
  - **Stage 4 — Infrastructure Plan, Rollout & Out-of-Band OAuth Binding (`make plan`, `make deploy`, `make configure-oauth`):** Previews and applies the 10-module Terraform stack (automatically importing `module.auth.google_identity_platform_config.auth[0]` when needed without ever touching OAuth secrets), followed by `make configure-oauth` (`infra/scripts/configure_google_idp.py`), which reads Secret Manager credentials strictly in memory and PATCHes Identity Platform's `google.com` IdP config without writing secrets to `.tfstate`.  
    — *Implemented in [`Makefile`](Makefile), [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml) & [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py)*

- **2.2 Pillar 2 — Deployment Strategies**
  - **Immutable Cloud Run Revision Rollouts:** Deploying a new container image tag creates a brand-new, immutable Cloud Run revision for `ingest-api`, `agent-api`, and `frontend` without modifying running containers in place.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **HTTP Probe-Gated Zero-Downtime Traffic Shifting:** Cloud Run enforces explicit Terraform HTTP `startup_probe` and `liveness_probe` checks (`GET /health` on `ingest-api` and `agent-api`, `GET /healthz` on `frontend`), with `async def health_check()` and `asyncio.to_thread()` ingestion offloading ensuring health probes respond immediately without queuing behind PDF processing.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/ingest/routes.py`](src/ingest/routes.py) & [`infra/docker/nginx.conf.template`](infra/docker/nginx.conf.template)*
  - **Zero-Downtime SSL Certificate Replacement:** The Load Balancer's Google-managed SSL certificate is configured with `create_before_destroy = true` to provision and attach any replacement certificate before removing the old one so HTTPS traffic is never interrupted during domain or certificate updates.  
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*

- **2.3 Pillar 3 — Rollback Support**
  - **Git-Commit Image Tag Rollbacks:** Because every container build tags images in Artifact Registry with the exact Git commit hash alongside `latest`, operators can roll back any service to a previously tested release in one command (`make deploy IMAGE_TAG=<previous-git-sha>`).  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/build-images.yaml`](infra/cloudbuild/build-images.yaml)*
  - **Versioned Infrastructure State & Tenant Data Recovery:** Object versioning is enabled on both the Terraform state bucket and the CMEK-encrypted tenant vector database bucket, retaining previous file versions so operators can recover from an unintended infrastructure change or data write.  
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf) & [`infra/terraform/versions.tf`](infra/terraform/versions.tf)*  
    — *Called in [`Makefile`](Makefile)*

> **Note on Unimplemented Pillars:**
> - **Automated Git-Webhook PR Triggers, Progressive Traffic Splitting (Blue/Green & Canary) & Automated Rollback Triggers (*Not Implemented — Relevant*):** While Cloud Build now executes `check_static_policies.py`, `check_region_policy.py`, and full `unittest discover -s tests -v` before image push/deploy and Cloud Run performs probe-gated zero-downtime revision swaps, automated Git-push webhook triggers (e.g., GitHub Actions or Cloud Build Triggers on pull requests), percentage-based blue/green or canary traffic splitting, and automated rollback triggers tied to Cloud Monitoring alerts ([`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)) are not yet implemented and remain relevant future enhancements.

---

### 3. Testing & Quality Engineering

Quality, security, OpenAPI contract fidelity, and multi-tenant isolation are verified via standard `unittest` discovery (`make test` / `python3 -m unittest discover -s tests -v`), OpenAPI drift checks (`make check-openapi`), and recursive static policy gates before code or Terraform changes ship:

- **3.1 Pillar 1 — Discoverable Unit, Contract, Integration & Live Smoke Suites**
  - **Authentication, Revocation & RBAC Unit Tests:** Verifies `HTTPBearer` token validation, `check_revoked=True`, `UserDisabledError` (`403`) vs. upstream `FirebaseError`/`CertificateFetchError` (`503`), `email_verified`, `AUTH_ALLOWED_EMAIL_DOMAINS`, `require_roles` RBAC, `delete_identity_user`, path-safe UID validation, and Cloud Run bypass blocking.  
    — *Implemented in [`tests/test_auth.py`](tests/test_auth.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Storage Synchronization, Locking & Hybrid Search Unit Tests:** Verifies per-user Cloud Storage snapshot downloads, `version.json` invalidation, incremental MD5 file uploads, distributed Cloud Storage write locks with expired-lock recovery, local memory cache eviction, and hybrid semantic + keyword search ranking.  
    — *Implemented in [`tests/test_storage.py`](tests/test_storage.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **AI Security & Pre-Embedding Redaction Unit Tests:** Verifies `input_guard` prompt screening, page-level pre-embedding Model Armor SDP PII redaction (`sanitize_ingestion_texts`), deferred `ARCHIVE_UPLOADS_TO_GCS`, `sanitize_user_prompt` retrieved-chunk quarantine (`pi_and_jailbreak`, `malicious_uri`, `csam`), XML quotation spotlighting, approved model catalogs, upload ceilings, and content safety refusals.  
    — *Implemented in [`tests/test_ai_security.py`](tests/test_ai_security.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Compliance, Async Audit, DSAR & Governance Unit Tests:** Verifies single-region pinning, `.env.example` config compliance, bounded async audit queue batching/overflow/lifespan flush, GDPR Art. 15 inventory and Art. 17 storage-first/identity-last erasure, EU AI Act provenance (`quarantined` vs. `blocked`), fail-closed `503` screening, rate/collection quotas, and modular Terraform policies (zero secrets in state, CMEK, `migrations.tf`, custom IAM role).  
    — *Implemented in [`tests/test_compliance.py`](tests/test_compliance.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Observability, Batched Cloud Trace & Async Telemetry Unit Tests:** Verifies structured JSON log formatting, query scrubbing, request/trace correlation, singleton `TraceServiceClient` reuse, `batch_write_spans` flush, bounded async telemetry dispatcher/fallback/shutdown, notification channels, and env-scoped modular Terraform metrics.  
    — *Implemented in [`tests/test_observability.py`](tests/test_observability.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Availability, Hybrid Uptime & Probe Unit Tests (Pure Stdlib):** Runs cleanly even on minimal Python environments without third-party ML/GCP dependencies (using lightweight [`tests/__init__.py`](tests/__init__.py) and stdlib [`tests/policy_helpers.py`](tests/policy_helpers.py)), verifying hybrid prod uptime checks, dynamic alert alignment, notification channels, Cloud Run `startup_probe`/`liveness_probe`, and negative policy regressions.  
    — *Implemented in [`tests/test_availability.py`](tests/test_availability.py) & [`tests/policy_helpers.py`](tests/policy_helpers.py)*
  - **Scalability & Resource Efficiency Unit Tests:** Verifies 4-package/2-service route isolation (`async def ingest` without `run_in_threadpool`, exact `/ingest` + `/health` route set), Cloud Run concurrency and `4Gi` ingestion memory, `/24` subnet capacity, `/tmp` LRU eviction, parallel privacy screening pools, and scaling alerts.  
    — *Implemented in [`tests/test_scalability_elasticity.py`](tests/test_scalability_elasticity.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **OpenAPI Contract & Security Schema Verification Tests:** Verifies `export_openapi.py --check` zero drift against committed specs, `FirebaseBearerAuth` security scheme presence, per-route security enforcement (while `/health` stays public), hidden `X-Dev-User-Id`, typed response schemas, `/ingest` multipart/JSON request bodies, and `/agent/stream` SSE schemas.  
    — *Implemented in [`tests/test_openapi.py`](tests/test_openapi.py) & [`infra/scripts/export_openapi.py`](infra/scripts/export_openapi.py)*
  - **Multi-Tenant API Integration Test Suite:** Exercises the full ingestion and agent microservices end-to-end across multi-user PDF uploads, Cloud Storage archiving, similarity searches, collection management, GDPR data erasure, and live SSE streaming—confirming Alice and Bob remain isolated even with identical collection and thread names.  
    — *Implemented in [`tests/test_multi_tenant_api.py`](tests/test_multi_tenant_api.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Live End-to-End Smoke Scripts (Non-`test_` Prefix):** Kept without the `test_` prefix so `unittest discover -s tests` skips them cleanly while developers can run live local HTTP verification against running `ingest-api` and `agent-api` servers with Vertex AI credentials.  
    — *Implemented in [`tests/ingestion.py`](tests/ingestion.py) & [`tests/agent.py`](tests/agent.py)*

- **3.2 Pillar 2 — Test, OpenAPI & Policy Gate Automation**
  - **Recursive Static Security & Modular Terraform Policy Gate:** Recursively scans `src/core/config.py`, `infra/terraform/**/*.tf`, and optional `terraform.tfvars` to enforce single-region pinning, secret-free Terraform state, Cloud KMS CMEK, Cloud Armor WAF on all 3 backends, default-deny egress/ingress VPC firewalls, Cloud Run HTTP probes, `AUTH_CHECK_REVOKED="true"`, env-scoped metrics/logs, and `notification_channels` on all alert policies.  
    — *Implemented in [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py) & [`Makefile`](Makefile)*
  - **Automated OpenAPI Drift & Terraform Schema Gates:** `make check-openapi` blocks schema drift against [`docs/openapi/ingest-api.openapi.json`](docs/openapi/ingest-api.openapi.json) and [`docs/openapi/agent-api.openapi.json`](docs/openapi/agent-api.openapi.json), while `make policy-check` and [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml) run static checks, live Org Policy checks, and `terraform validate` automatically.  
    — *Implemented in [`Makefile`](Makefile), [`infra/scripts/export_openapi.py`](infra/scripts/export_openapi.py) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*
  - **Synthetic Policy Violation Mutation Testing:** Temporary isolated repo copies inject deliberate misconfigurations (global regions, missing CMEK/WAF/probes/notification channels, secret-in-state data blocks, or undersized subnets) to prove `check_static_policies.py` catches regressions reliably.  
    — *Implemented in [`tests/policy_helpers.py`](tests/policy_helpers.py), [`tests/test_compliance.py`](tests/test_compliance.py), [`tests/test_availability.py`](tests/test_availability.py) & [`tests/test_scalability_elasticity.py`](tests/test_scalability_elasticity.py)*

- **3.3 Pillar 3 — Test Coverage Across Architectural Layers**
  - **1-to-1 Architectural Layer & Pillar Verification:** Every backend package (`src/core`, `src/ingest`, `src/manage`, `src/query`, `src/agent`), OpenAPI contract (`docs/openapi/`), and Terraform child module (`infra/terraform/modules/*`) is covered by dedicated automated `tests/test_*.py` suites executed locally via `make test` and in Cloud Build CI (`infra/cloudbuild/build-images.yaml`).  
    — *Implemented in [`tests/test_auth.py`](tests/test_auth.py), [`tests/test_storage.py`](tests/test_storage.py), [`tests/test_multi_tenant_api.py`](tests/test_multi_tenant_api.py), [`tests/test_ai_security.py`](tests/test_ai_security.py), [`tests/test_compliance.py`](tests/test_compliance.py), [`tests/test_observability.py`](tests/test_observability.py), [`tests/test_availability.py`](tests/test_availability.py), [`tests/test_scalability_elasticity.py`](tests/test_scalability_elasticity.py) & [`tests/test_openapi.py`](tests/test_openapi.py)*

> **Note on Unimplemented Pillars:**
> - **Automated Load & Performance Benchmarking, Browser UI E2E Tests & Code-Coverage Threshold Gates (*Not Implemented — Relevant*):** While our test suite verifies concurrency ceilings, parallel privacy screening worker pools, and memory eviction logic, a dedicated load-testing tool (such as Locust or k6 stress-testing concurrent PDF uploads and chat streams against live Cloud Run instances), automated browser UI tests (such as Playwright or Cypress for the React dashboard), and automated code-coverage percentage gates in CI are not yet implemented and remain relevant future enhancements.

---

## III. [DESIGNING FOR CHANGE]

### 1. Configuration Management

All runtime, security, scaling, and frontend settings are externalized from application code and automatically adapt across local development and cloud environments:

- **1.1 Pillar 1 — Externalized Configuration**
  - **Centralized Backend Configuration Module & `.env.example`:** All backend settings—including Google Cloud project and region, authentication/RBAC rules, approved chat and embedding model lists, upload size and chunk limits, AI safety templates, async dispatcher queue bounds, per-user rate limits, collection quotas, and local memory cache caps—are documented in [`.env.example`](.env.example) and parsed through a single validated configuration module rather than hardcoded across files.  
    — *Implemented in [`.env.example`](.env.example) & [`src/core/config.py`](src/core/config.py)*
  - **Parameterized Terraform Infrastructure Configuration:** Over 85 validated Terraform input variables (with a documented example template) control per-service CPU/memory limits, concurrency ceilings, autoscaling counts, subnet ranges, KMS rotation, Cloud Armor WAF sensitivity/rate limits, VPC-SC toggles, auth flags, alert notification channels, and hybrid uptime check settings without editing HCL code.  
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/terraform.tfvars.example`](infra/terraform/terraform.tfvars.example) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Startup Runtime Configuration for the Web Frontend:** When the frontend container starts on Cloud Run, [`entrypoint-frontend.sh`](infra/docker/entrypoint-frontend.sh) writes `/env-config.js` from container environment variables injected by Terraform—supplying relative API paths, Firebase keys, approved model catalogs, and `ENABLE_EMAIL_AUTH` / `ALLOW_SELF_SIGNUP` UI flags before React boots (falling back to [`frontend/.env.example`](frontend/.env.example) Vite vars locally).  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`infra/docker/entrypoint-frontend.sh`](infra/docker/entrypoint-frontend.sh) & [`frontend/vite.config.js`](frontend/vite.config.js)*  
    — *Called in [`frontend/index.html`](frontend/index.html) & [`frontend/src/firebase.js`](frontend/src/firebase.js)*

- **1.2 Pillar 2 — Environment Separation**
  - **Automatic Cloud Production Runtime Mode:** When running on Google Cloud Run (`K_SERVICE` environment detection), the backend automatically switches to cloud production defaults—disabling local authentication bypasses, rejecting requests that reference local server file paths, requiring explicit CORS origin allowlists, enabling structured JSON logs and batched Cloud Trace export, and activating CMEK-backed Cloud Storage synchronization.  
    — *Implemented in [`src/core/config.py`](src/core/config.py), [`src/core/auth.py`](src/core/auth.py), [`src/ingest/routes.py`](src/ingest/routes.py) & [`src/core/storage/paths.py`](src/core/storage/paths.py)*
  - **Developer-Friendly Local Execution Mode:** When running on a developer's laptop, the backend loads local `.env` settings, supports an optional local test-user identity (`DEV_USER_ID`), automatically disables live Cloud Logging / Cloud Trace RPCs during `unittest`/`pytest` runs, permits localhost browser origins, and stores vector collections on local disk when no Cloud Storage bucket is configured.  
    — *Implemented in [`src/core/config.py`](src/core/config.py), [`src/core/auth.py`](src/core/auth.py) & [`src/core/storage/paths.py`](src/core/storage/paths.py)*

- **1.3 Pillar 3 — Feature Flags**
  - **Runtime Operational & Security Feature Toggles:** Boolean environment flags control opt-in raw PDF archiving (`ARCHIVE_UPLOADS_TO_GCS=false` default), strict token revocation (`AUTH_CHECK_REVOKED=true`), verified-email and explicit RBAC enforcement (`AUTH_REQUIRE_EMAIL_VERIFIED`, `AUTH_REQUIRE_EXPLICIT_ROLE`), retrieval-chunk RAI quarantine (`CHUNK_BLOCK_ON_RAI=false`), fail-closed Model Armor (`MODEL_ARMOR_FAIL_CLOSED`), async Cloud Logging/Trace export (`AUDIT_CLOUD_LOGGING_ENABLED`, `TELEMETRY_CLOUD_LOGGING_ENABLED`, `STRUCTURED_LOGGING`, `CLOUD_TRACE_ENABLED`), and local dev debugging (`AUTH_DISABLED`, `AGENT_CONSOLE_TRACE`, `UVICORN_RELOAD`).  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/config.py`](src/core/config.py)*
  - **Conditional Infrastructure Capability Toggles:** Terraform variables toggle email/password login (`enable_email_password_auth=false`), self-signup gating (`disable_user_signup=false`), optional Identity Platform blocking functions, restricted VIP (`use_restricted_googleapis_vip=true`), VPC Flow Logs (`enable_vpc_flow_logs`), Cloud Armor Adaptive Protection & preview mode, declarative VPC-SC (`enable_vpc_sc`, `vpc_sc_dry_run_only`), compliance WORM bucket locking (`audit_log_bucket_locked`), hybrid uptime checks (`enable_uptime_checks`), and shared-project singletons (`manage_project_singletons`).  
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf), [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf), [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf), [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf) & [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*

> **Note on Unimplemented Pillars:**
> - **Dynamic Remote Feature-Flag Evaluation Service (*Not Implemented — Relevant*):** Feature flags are currently evaluated from environment variables injected into Cloud Run revisions (requiring a revision update to toggle in production). Integrating a dynamic remote feature-flag service (such as Firebase Remote Config or OpenFeature for live per-tenant or percentage-based rollouts without redeploying containers) is not yet implemented and is a relevant future enhancement.

---

### 2. Modularity & Abstraction

The backend is architected around clean package boundaries, versioned OpenAPI 3.1 contracts, swappable AI models, and dependency injection so domain logic, security guardrails, and infrastructure adapters evolve independently:

- **2.1 Pillar 1 — Loose Coupling**
  - **Shared Platform Core Package (`src/core`):** Centralizes cross-cutting platform capabilities—authentication/RBAC, configuration, Cloud Storage synchronization, AI security guardrails, regulatory compliance, and observability—so domain packages never duplicate infrastructure logic.  
    — *Implemented in [`src/core/`](src/core/)*
  - **Dedicated Document Ingestion Package (`src/ingest`):** Encapsulates multipart PDF upload staging, pre-embedding page PII redaction, overlapping text chunking, and batched ChromaDB indexing without importing search or chat routes.  
    — *Implemented in [`src/ingest/`](src/ingest/)*
  - **Dedicated Collection & Privacy Management Package (`src/manage`):** Encapsulates vector collection listing, collection deletion, and self-service GDPR data inventory and erasure endpoints.  
    — *Implemented in [`src/manage/`](src/manage/)*
  - **Dedicated Direct Search Package (`src/query`):** Encapsulates hybrid semantic and keyword similarity search with threat quarantine and sensitive-data redaction.  
    — *Implemented in [`src/query/`](src/query/)*
  - **Dedicated Conversational Agent Package (`src/agent`):** Encapsulates the stateful LangGraph workflow, dynamic search tool construction, multi-turn conversation memory, and real-time Server-Sent Events streaming.  
    — *Implemented in [`src/agent/`](src/agent/)*
  - **Composable Microservice Application Factory:** A shared FastAPI application factory configures OpenAPI metadata, CORS headers, `RequestCorrelationMiddleware`, `_RequestSpanFlushMiddleware`, `_app_lifespan` dispatcher shutdown hooks, and `async def health_check()` in one place, assembling `ingest-api` and `agent-api` from explicit router lists.  
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/ingest/app.py`](src/ingest/app.py) & [`src/agent/app.py`](src/agent/app.py)*
  - **Decoupled Context-Variable State Propagation:** Per-request state travels across modules and worker threads (`contextvars.copy_context()`) rather than passing logging, compliance, or telemetry objects through every domain function signature.  
    — *Implemented in [`src/core/context.py`](src/core/context.py), [`src/core/compliance/state.py`](src/core/compliance/state.py) & [`src/core/observability/state.py`](src/core/observability/state.py)*

- **2.2 Pillar 2 — Interface Contracts & OpenAPI Specifications**
  - **Strict Request/Response Schemas & Checked-In OpenAPI 3.1 Specs:** Every endpoint across `ingest-api` and `agent-api` declares typed Pydantic request/response models (`ErrorResponse`, `HealthResponse`, `IngestRequest`, `IngestResponse`, `QueryRequest`, `QueryResponse`, `CollectionListResponse`, `CollectionDeleteResponse`, `UserDataInventoryResponse`, `UserDataEraseResponse`, `AgentRequest`, `AgentResponse`), SSE response schemas, and `HTTPBearer` (`FirebaseBearerAuth`) security definitions—exported deterministically to [`docs/openapi/ingest-api.openapi.json`](docs/openapi/ingest-api.openapi.json) and [`docs/openapi/agent-api.openapi.json`](docs/openapi/agent-api.openapi.json) and drift-checked by `make check-openapi` and `tests/test_openapi.py`.  
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/ingest/schemas.py`](src/ingest/schemas.py), [`src/query/schemas.py`](src/query/schemas.py), [`src/manage/schemas.py`](src/manage/schemas.py), [`src/agent/schemas.py`](src/agent/schemas.py) & [`infra/scripts/export_openapi.py`](infra/scripts/export_openapi.py)*  
    — *Verified in [`tests/test_openapi.py`](tests/test_openapi.py)*
  - **Standardized AI, Embedding & Retriever Interfaces:** Storage, search, and agent modules program against standard LangChain document, embedding, message, and tool interfaces so the retrieval engine works seamlessly with both full ChromaDB hybrid search and lightweight test doubles.  
    — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py), [`src/agent/tools.py`](src/agent/tools.py) & [`src/agent/graph.py`](src/agent/graph.py)*

- **2.3 Pillar 3 — Model Swappability**
  - **Dynamic Per-Request Chat Model Switching:** Users and API callers can switch between any approved Vertex AI generative model (`gemini-2.5-flash`, `gemini-2.5-pro`, or `gemini-2.5-flash-lite`) on individual chat requests or expand the model catalog via environment variables without changing application code.  
    — *Implemented in [`src/core/config.py`](src/core/config.py) & [`src/agent/graph.py`](src/agent/graph.py)*  
    — *Called in [`src/agent/schemas.py`](src/agent/schemas.py), [`src/agent/routes.py`](src/agent/routes.py) & [`frontend/src/App.jsx`](frontend/src/App.jsx)*
  - **Per-Collection Embedding Model Swappability:** Users can choose between multiple Vertex AI embedding architectures (`gemini-embedding-001`, `text-embedding-004`, or `text-embedding-005`) when creating a new collection without modifying storage or retrieval code.  
    — *Implemented in [`src/core/config.py`](src/core/config.py) & [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*  
    — *Called in [`src/ingest/service.py`](src/ingest/service.py), [`src/query/service.py`](src/query/service.py), [`src/agent/tools.py`](src/agent/tools.py) & [`src/manage/collections.py`](src/manage/collections.py)*

- **2.4 Pillar 4 — Dependency Injection**
  - **Declarative Authentication & RBAC Injection:** Token verification, tenant extraction, and role checks (`Depends(get_current_user)` and `Depends(require_roles(...))` backed by `HTTPBearer`) are declared directly in FastAPI route signatures rather than duplicated inside endpoint bodies.  
    — *Implemented in [`src/core/auth.py`](src/core/auth.py)*  
    — *Called in [`src/ingest/routes.py`](src/ingest/routes.py), [`src/query/routes.py`](src/query/routes.py), [`src/agent/routes.py`](src/agent/routes.py), [`src/manage/collections.py`](src/manage/collections.py) & [`src/manage/compliance.py`](src/manage/compliance.py)*
  - **Pluggable Service Factories for Offline Testing:** Core builders—including the FastAPI app factory, LangGraph builder, rate limiter, and storage/AI client factories—accept injected dependencies so the test suite substitutes deterministic in-memory fakes offline.  
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/agent/graph.py`](src/agent/graph.py), [`src/core/compliance/policy.py`](src/core/compliance/policy.py), [`src/core/storage/chroma.py`](src/core/storage/chroma.py), [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py) & [`tests/helpers.py`](tests/helpers.py)*

> **Note on Unimplemented / Non-Relevant Pillars:**
> - **Multi-Cloud LLM / External Vector Database Adapter Plugins (*Not Implemented — Not Relevant*):** Swapping to non-GCP language model providers or external vector database servers is not relevant to this project's architecture, which is specifically designed around single-region Google Cloud data residency (**Vertex AI** accessed over Private Google Access) and serverless per-tenant **ChromaDB** snapshots synchronized with **Google Cloud Storage**.

---

## IV. [PERFORMANCE & COST OPTIMIZATION]

> *Splitting Performance & Cost Optimization into two dedicated layers—**1. Scalability & Elasticity** (how the platform isolates workloads, scales horizontally, reserves subnet IP headroom, and parallelizes/async-offloads I/O) and **2. Resource Efficiency** (how the platform right-sizes compute, scales to zero, reuses warm caches, bounds RAM usage, and minimizes storage/network overhead)—separates capacity scaling concerns from cost and resource optimization.*

### 1. Scalability & Elasticity

InteractiveRAG isolates heavy document indexing from low-latency user queries and scales horizontally on demand across dedicated serverless instances and private `/24` subnets:

- **1.1 Pillar 1 — Workload-Isolated Microservice Packaging (4 Packages Across 2 Backend Services)**
  - **Dedicated Heavy-Write Ingestion Service (`ingest-api`):** Runs only `src/ingest` (`POST /ingest` and `GET /health`), offloading blocking PDF parsing, Model Armor SDP redaction, and vector indexing into worker threads via `asyncio.to_thread()` so `/health` probes never block during large multi-PDF uploads.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/ingest/routes.py`](src/ingest/routes.py) & [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py)*  
    — *Called in [`src/ingest/app.py`](src/ingest/app.py)*
  - **Unified Interactive Read, Management & Agent Service (`agent-api`):** Co-locates collection management (`src/manage`), direct similarity search (`src/query`), and multi-turn agent chat (`src/agent`) on a single interactive service so searches and follow-up chat turns share the same warm local vector cache, unified query rate limiter, and atomic GDPR data erasure workflow.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/agent/routes.py`](src/agent/routes.py), [`src/query/routes.py`](src/query/routes.py) & [`src/manage/routes.py`](src/manage/routes.py)*  
    — *Called in [`src/agent/app.py`](src/agent/app.py)*

- **1.2 Pillar 2 — Horizontal Autoscaling, Concurrency Tuning & VPC Subnet Headroom**
  - **Workload-Tuned Per-Container Concurrency Limits:** Each Cloud Run service enforces a per-container request concurrency ceiling matched to its workload—`4` concurrent uploads per container on `ingest-api`, `32` concurrent interactive requests per container on `agent-api`, and `80` concurrent requests on `frontend`.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*
  - **Service-Specific Horizontal Autoscaling Ceilings:** Cloud Run automatically scales up to service-specific caps—`ingest-api` up to `5` instances (20 concurrent PDF uploads), `agent-api` up to `10` instances (320 concurrent interactive requests), and `frontend` up to `5` instances (400 concurrent requests).  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*
  - **Expanded `/24` Private VPC Subnets for Scale-Out Headroom:** Both private backend subnets (`ingest-subnet` `10.10.1.0/24` and `agent-subnet` `10.10.2.0/24`) provide 251 usable IP addresses each for serverless Direct VPC Egress during traffic spikes and rolling revisions, paired with a `/28` `psc-subnet` (`10.10.3.0/28`).  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*  
    — *Called in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **1.3 Pillar 3 — Parallel Screening & Non-Blocking Telemetry/Audit Dispatch**
  - **Multi-Threaded Retrieval & Ingestion Privacy Screening:** Both page-level ingestion PII redaction (`sanitize_ingestion_texts`) and retrieval-time chunk screening (`sanitize_retrieved_documents`) run concurrently across bounded pools of up to 8 worker threads with `contextvars` propagation.  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*  
    — *Called in [`src/ingest/splitter.py`](src/ingest/splitter.py), [`src/query/service.py`](src/query/service.py) & [`src/agent/tools.py`](src/agent/tools.py)*
  - **Async Cloud Logging Queues & Per-Request Batched Trace Export:** Audit (`audit.py`) and telemetry (`telemetry.py`) publishers offload Cloud Logging RPCs to bounded background queues (`maxsize=1000`, 0 ms linger batch drain, lifespan flush), while Cloud Trace flushes all spans once per request via a cached `TraceServiceClient` (`batch_write_spans`) instead of blocking mid-request.  
    — *Implemented in [`src/core/compliance/audit.py`](src/core/compliance/audit.py), [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py), [`src/core/observability/tracing.py`](src/core/observability/tracing.py) & [`src/core/app_factory.py`](src/core/app_factory.py)*

---

### 2. Resource Efficiency

Compute, memory, storage, and network bandwidth are optimized so idle infrastructure minimizes cost while active workloads avoid redundant transfers and memory exhaustion:

- **2.1 Pillar 1 — Compute Right-Sizing & Scale-to-Zero Billing**
  - **Right-Sized CPU & Memory per Service:** Compute resources match each tier—`2 vCPU / 4 GiB` on `ingest-api`, `2 vCPU / 2 GiB` on `agent-api`, and `1 vCPU / 512 MiB` on `frontend`.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*
  - **Scale-to-Zero Idle Instance Elimination & Hybrid Uptime Probing:** All three Cloud Run services configure `min_instances = 0`. In `dev`/`staging`, `enable_uptime_checks` defaults to `false` so every service scales cleanly to zero; in `prod`, hybrid uptime checks probe only `frontend` and `agent_api` (`uptime_check_services = ["frontend", "agent_api"]`, `300s`, 3 US regions) so the heavy `4 GiB` `ingest-api` tier still scales completely to zero when idle.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf), [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*
  - **Request-Scoped CPU Billing & Startup CPU Boost:** `cpu_idle = true` throttles idle CPU between requests, while `startup_cpu_boost = true` accelerates cold starts without paying for larger steady-state CPUs.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **2.2 Pillar 2 — Session Affinity & Warm In-Memory Cache Reuse**
  - **Session Affinity for Multi-Turn Conversations:** `session_affinity = true` on `agent-api` keeps sequential user requests on the same warm container instance to maximize `/tmp/chroma_db/{uid}` and `InMemorySaver` reuse.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Version-Checked Snapshot Downloads (`version.json`):** Before downloading vector database files from Cloud Storage, the backend checks `version.json` and skips downloads whenever the container's local copy is already up to date.  
    — *Implemented in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py)*  
    — *Called in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*

- **2.3 Pillar 3 — Bounded In-Memory Vector Cache Quotas & Eviction**
  - **Maximum Local Vector Cache Size Cap (512 MiB) & Active-User-Protected LRU Eviction:** Both backend services enforce `CHROMA_TMP_MAX_BYTES` (`512 MiB`) and evict oldest inactive user caches in LRU order while keeping active readers and writers pinned.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*  
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py) & [`src/core/storage/paths.py`](src/core/storage/paths.py)*
  - **Minimum Free Container Memory Safety Floor (256 MiB):** Enforces `CHROMA_TMP_MIN_FREE_BYTES` (`256 MiB`) before syncing into `/tmp`, evicting inactive caches and closing SQLite handles first to prevent OOM crashes.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*  
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py) & [`src/core/storage/paths.py`](src/core/storage/paths.py)*

- **2.4 Pillar 4 — Storage & Network Cost Efficiency**
  - **Incremental MD5 Checksum File Uploads & Default-Off PDF Archiving:** Uploads compare local MD5 digests against GCS metadata and push only changed blobs, while `ARCHIVE_UPLOADS_TO_GCS=false` avoids storing redundant raw PDF binaries by default.  
    — *Implemented in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py) & [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py)*
  - **Automated 7-Day Archived Object Version Cleanup:** Cloud Storage lifecycle rules automatically delete older archived object versions after 7 days or once 3 newer versions exist.  
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*
  - **Frontend Gzip Compression & Long-Lived Static Asset Caching:** Nginx compresses text/JS/JSON assets with Gzip and sets 1-year immutable browser caching headers on fingerprinted bundles while keeping `/env-config.js` uncached.  
    — *Implemented in [`infra/docker/nginx.conf.template`](infra/docker/nginx.conf.template)*

> **Note on Unimplemented / Non-Relevant Pillars:**
> - **GPU Right-Sizing & Spot / Preemptible Compute Usage (*Not Implemented — Not Relevant*):** Provisioning or right-sizing GPUs and Spot/Preemptible virtual machines is not relevant to InteractiveRAG's serverless architecture because all deep-learning inference (Gemini reasoning, dense vector embedding generation, and Model Armor safety screening) is offloaded to fully managed, pay-per-use **Google Cloud Vertex AI** and **Model Armor** regional APIs, while the application tier runs on serverless **Google Cloud Run** containers.

---

## V. [SECURITY, PRIVACY, AND COMPLIANCE]

### 1. Authentication & Authorization

Identity and access controls enforce zero trust across both cloud IAM (custom least-privilege roles and secret-free Terraform state) and application requests (Google OIDC primary default, revocation checking, verified-email/domain allowlists, and RBAC):

- **1.1 Dedicated Service Accounts**
  - **Backend Runtime Service Account (`backend_sa`):** Dedicated service account attached exclusively to `ingest-api` and `agent-api` instead of the default compute account.  
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Frontend Runtime Service Account (`frontend_sa`):** Separate zero-privilege service account attached exclusively to `frontend`.  
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Deployment & Build Service Account (`TF_DEPLOYER_SA`):** Dedicated deployer service account used by Cloud Build and Terraform automation so operators do not deploy with personal credentials.  
    — *Provisioned in [`Makefile`](Makefile)*
  - **Model Armor Managed Service Agent:** Google-managed service identity provisioned for Model Armor to invoke regional Cloud DLP redaction templates.  
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*

- **1.2 Identity & Access Management (IAM)**
  - **Declarative Role Bindings & Custom Identity Operator Role:** All cloud permissions are defined declaratively, including a least-privilege custom IAM role (`google_project_iam_custom_role.backend_identity_operator`, `<app>_identity_op_<env>`) granting `backend_sa` strictly `firebaseauth.users.get` (needed by `check_revoked=True`) and `firebaseauth.users.delete` (needed by GDPR Art. 17 erasure) rather than broad `roles/firebaseauth.admin`.  
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*
  - **Uniform Bucket-Level Access & Public Access Prevention:** The Cloud Storage persistence bucket disables legacy ACLs and enforces public-access prevention.  
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*

- **1.3 Principle of Least Privilege**
  - **Zero-Privilege Frontend Service Account:** `frontend_sa` receives zero GCP IAM roles.  
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf)*
  - **Bucket-Scoped Backend Storage & Minimal Project Roles:** `backend_sa` holds `roles/storage.objectUser` scoped strictly to the tenant data bucket (never the Terraform state bucket), plus scoped project roles for Vertex AI, Model Armor, Cloud DLP, Cloud Logging, Cloud Monitoring, Cloud Trace, and `backend_identity_operator`.  
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf)*
  - **Deployer Separation of Duties:** `TF_DEPLOYER_SA` receives `roles/cloudkms.admin`, `roles/iam.roleAdmin`, and read-only `roles/orgpolicy.policyViewer` (to run `check_region_policy.py` in Cloud Build), while explicitly denying `roles/orgpolicy.policyAdmin` so deployments can verify—never weaken—Org Policies.  
    — *Provisioned in [`Makefile`](Makefile)*  
    — *Called in [`infra/scripts/check_region_policy.py`](infra/scripts/check_region_policy.py)*
  - **Non-Root Container Execution:** Backend Docker containers drop root privileges and run as an unprivileged OS user.  
    — *Implemented in [`infra/docker/Dockerfile.backend`](infra/docker/Dockerfile.backend)*

- **1.4 User Authentication, Revocation & RBAC Authorization**
  - **Google OIDC Primary Default & Hardened Identity Platform Config:** Identity Platform (`modules/auth`) defaults to Google Sign-In (`enable_email_password_auth = false`), explicitly disables anonymous (`anonymous.enabled = false`) and phone authentication (`phone_number.enabled = false`), supports `disable_user_signup` for invite-only deployments and optional `blocking_functions` (`beforeCreate` / `beforeSignIn`), and injects `ENABLE_EMAIL_AUTH` / `ALLOW_SELF_SIGNUP` into [`AuthGate.jsx`](frontend/src/AuthGate.jsx) so disabled auth tabs never render.  
    — *Provisioned in [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`frontend/src/firebase.js`](frontend/src/firebase.js) & [`frontend/src/AuthGate.jsx`](frontend/src/AuthGate.jsx)*
  - **Out-of-Band OAuth Secret Binding (Zero Secrets in `.tfstate`):** [`configure_google_idp.py`](infra/scripts/configure_google_idp.py) (`make configure-oauth`) reads OAuth Web Client ID and Client Secret from Secret Manager strictly in memory and configures Identity Platform Admin v2 directly, eliminating `data "google_secret_manager_secret_version"` from Terraform (enforced by `check_static_policies.py`).  
    — *Implemented in [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py), [`infra/terraform/migrations.tf`](infra/terraform/migrations.tf) & [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py)*
  - **Cryptographic JWT Verification, Session Revocation & Outage Classification (`HTTPBearer`):** Protected endpoints declare `Security(bearer_scheme)` (`FirebaseBearerAuth`, hiding local `X-Dev-User-Id` via `include_in_schema=False`), verify RS256 signatures and session revocation with `AUTH_CHECK_REVOKED=true` (`check_revoked=True`), classify revoked/invalid/expired tokens as `HTTP 401`, `UserDisabledError` as `HTTP 403` (avoiding client 401 token-refresh loops), and upstream `CertificateFetchError` / `FirebaseError` outages as `HTTP 503`.  
    — *Implemented in [`src/core/auth.py`](src/core/auth.py) & [`src/core/config.py`](src/core/config.py)*
  - **Verified Email, Domain Allowlists & Route-Level RBAC (`viewer` / `user` / `admin`):** Enforces `email_verified=true` (`AUTH_REQUIRE_EMAIL_VERIFIED=true`), optional `AUTH_ALLOWED_EMAIL_DOMAINS` CSV allowlisting, and custom claim roles (`require_roles(*allowed_roles)` with optional `AUTH_REQUIRE_EXPLICIT_ROLE`), permitting `viewer`/`user`/`admin` on read routes (`/query`, `/collections` GET, `/compliance/my-data` GET, `/agent*`) and restricting mutating/erasure routes (`/ingest`, `DELETE /collections/*`, `DELETE /compliance/my-data`) to `user`/`admin`, surfaced in the UI with a dedicated `HTTP 403` Access Denied banner.  
    — *Implemented in [`src/core/auth.py`](src/core/auth.py) & [`frontend/src/App.jsx`](frontend/src/App.jsx)*

- **1.5 API Key Scoping & Keyless Backend Credentials**
  - **Keyless Backend Service-to-Service Authentication:** Backend containers authenticate automatically using short-lived Workload Identity / service account tokens rather than static JSON keys.  
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Authorized-Domain & CORS Restrictions:** Browser Firebase auth keys are bound to `authorized_domains` (`lb_domain`, `frontend_deterministic_domain`, and `extra_allowed_origins`), paired with strict backend CORS filtering.  
    — *Provisioned in [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

> **Note on Unimplemented / Intentional Scope Boundaries:**
> - **Cross-User Shared Workspaces (*Not Implemented — Intentional Scope Boundary*):** While route-level RBAC (`viewer`, `user`, `admin`), verified-email enforcement, and domain allowlists are active, collections and chat threads remain strictly isolated per user (`users/{uid}/`) rather than supporting cross-user shared team workspaces.

---

### 2. Infrastructure & Network Security

External traffic passes through Cloud Armor WAF at the Load Balancer edge and is blocked from hitting Cloud Run directly, while backend containers execute inside a zero-internet VPC governed by explicit default-deny/allow firewalls, `restricted.googleapis.com` routing, Regional PSC, and optional VPC Service Controls:

<p align="center">
  <img src="docs/diagrams/network-waf-vpcsc-topology.svg" alt="Network Perimeter, Cloud Armor WAF, Zero-Internet VPC, Firewalls &amp; VPC-SC Topology" />
  <br />
  <em>Editable Draw.io source: <a href="docs/diagrams/network-waf-vpcsc-topology.drawio"><code>docs/diagrams/network-waf-vpcsc-topology.drawio</code></a></em>
</p>

- **2.1 Cloud Armor Edge WAF & Edge Cache Isolation**
  - **Cloud Armor WAF Policies on All Three Backend Services:** `modules/security` provisions two `CLOUD_ARMOR` policies (`waf` for `frontend_backend` and `agent_backend`; `ingest_waf` for `ingest_backend` with a binary multipart body carve-out on `/api/ingest`) enforcing 9 OWASP CRS v3.3 rules at `sensitivity = 1`, per-IP rate limiting (`deny(429)`), `json_parsing = "STANDARD"`, `log_level = "VERBOSE"`, and optional Layer-7 Adaptive Protection.  
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf) & [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*
  - **Disabled Edge Caching & Full Access Logging:** `enable_cdn = false` and `log_config` (`sample_rate = 1.0`) are enabled across all three backend services (`frontend_backend`, `ingest_backend`, `agent_backend`).  
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*

- **2.2 Locked-Down Container Ingress**
  - **Blocking Direct Internet Access to Cloud Run URLs:** All three Cloud Run services set `ingress = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"`, rejecting direct internet requests to `*.run.app` at Google's network edge.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **2.3 Segmented Zero-Internet VPC & Explicit Firewalls**
  - **Custom Zero-Internet VPC & Segmented Subnets:** The custom VPC deletes the default `0.0.0.0/0` internet route (`delete_default_routes_on_create = true`), isolates `ingest-api` in `ingest-subnet` (`10.10.1.0/24`) and `agent-api` in `agent-subnet` (`10.10.2.0/24`) alongside `psc-subnet` (`10.10.3.0/28`), forces `ALL_TRAFFIC` through Direct VPC Egress with network tags, and supports optional `enable_vpc_flow_logs`.  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Explicit Default-Deny & Logged Allow VPC Firewalls:** Priority `65534` `deny_all_egress` and `deny_all_ingress` rules (with `INCLUDE_ALL_METADATA` logging) override GCP's implicit allow-all egress (`65535`) and block east-west container lateral movement, while tagged workloads permit TCP `443` solely to `199.36.153.4/30` (priority `1000`), `199.36.153.8/30` (priority `1010`), and `var.psc_subnet_cidr` (priority `1020`).  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*

- **2.4 Private Google Endpoints & Declarative VPC Service Controls (VPC-SC)**
  - **Restricted VIP (`restricted.googleapis.com`) with Narrow `www.googleapis.com` Override:** `*.googleapis.com.` resolves by default to `restricted.googleapis.com.` (`199.36.153.4/30`) for VPC-SC-compatible APIs, while `private_googleapis_override_hosts = ["www.googleapis.com"]` routes Firebase public x509 signing certificate fetches over `199.36.153.8/30`.  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*
  - **Regional Private Service Connect & Toggleable VPC-SC Perimeter:** A Regional PSC endpoint and private DNS zone route `modelarmor.<region>.rep.googleapis.com` over private IPs, while `modules/security` supports an optional `google_access_context_manager_service_perimeter` (`enable_vpc_sc = false`, `vpc_sc_dry_run_only = true` dry-run default) wrapping `projects/<project_number>` and data-bearing GCP APIs.  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*

---

### 3. Data Protection & Privacy

Data and credentials are protected across their lifecycle through encryption in transit and Cloud KMS CMEK encryption at rest, four-tier data classification, zero-raw-archive defaults, and secret-free infrastructure state:

- **3.1 Encryption at Rest & in Transit**
  - **HTTPS/TLS Encryption & Automatic HTTP-to-HTTPS Redirect at the Edge:** External traffic uses a Google-managed SSL/TLS certificate on port `443` with a port `80` `301 Moved Permanently` redirect.  
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*
  - **Encrypted Private Backbone Traffic to Google Cloud APIs:** Internal backend traffic travels over TLS inside Google's private backbone (`restricted.googleapis.com` and Regional PSC).  
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Regional Cloud KMS CMEK Encryption at Rest (`90`-Day Rotation):** The multi-tenant Cloud Storage persistence bucket (`chroma_persistence`) is encrypted with a dedicated regional symmetric Cloud KMS key (`google_kms_key_ring.storage` + `google_kms_crypto_key.chroma_bucket`, `90`-day automatic rotation, `30`-day scheduled destruction window, GCS service agent IAM binding), while log buckets and Artifact Registry use regional Google-managed AES-256 encryption.  
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*
  - **Ephemeral In-Memory Working Directories & Zero Raw Upload Retention by Default:** On Cloud Run Gen2, `/tmp/chroma_db/{uid}` and `/tmp/uploads/{uid}/{request_id}` reside strictly in volatile RAM-backed `tmpfs` memory, and `ARCHIVE_UPLOADS_TO_GCS` defaults to `"false"` so unredacted binary PDFs are never persisted to GCS unless explicitly enabled.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py), [`src/core/storage/locks.py`](src/core/storage/locks.py) & [`src/core/compliance/dsar.py`](src/core/compliance/dsar.py)*

- **3.2 Data Classification & Storage Segregation**
  - **Tier 1 — Restricted Tenant Content:** Redacted vector indexes, conversation threads, and optional opt-in PDF archives are segregated into per-user GCS prefixes (`users/{uid}/`) inside the CMEK-encrypted bucket.  
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*  
    — *Implemented in [`src/core/storage/paths.py`](src/core/storage/paths.py) & [`src/agent/memory.py`](src/agent/memory.py)*
  - **Tier 2 — Confidential Credentials & Identity Material:** OAuth 2.0 client credentials stay exclusively in Secret Manager and Identity Platform (never written into `.tfstate` or container images).  
    — *Implemented in [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py) & [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf)*
  - **Tier 3 — Regulated Compliance Audit Records (365-Day Retention):** Compliance audit trails, GCP Data Access Audit Logs (including Cloud KMS), and LB/WAF access logs reside in a dedicated regional Cloud Logging bucket (`365`-day default retention, optional WORM lock).  
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf)*
  - **Tier 4 — Operational & AI Telemetry Diagnostics (30-Day Retention):** Operational logs and AI performance metrics reside in a separate regional Cloud Logging bucket (`30`-day default retention).  
    — *Provisioned in [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)*

- **3.3 Secrets Management**
  - **In-Memory OAuth Sync & Secret-Free Terraform State:** Sensitive OAuth 2.0 credentials reside solely in Google Cloud Secret Manager and are bound into Identity Platform strictly in memory by [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py) (`make configure-oauth`); `check_static_policies.py` forbids `data "google_secret_manager_secret_version"` anywhere in Terraform HCL so plaintext secrets never enter `.tfstate`.  
    — *Implemented in [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py) & [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py)*
  - **Git, Docker & Cloud Build Exclusions:** Local `.env*`, `terraform.tfvars*`, `*.tfstate*`, and credential files are excluded across [`.gitignore`](.gitignore), [`.dockerignore`](.dockerignore), [`.gcloudignore`](.gcloudignore), and [`infra/terraform/.gcloudignore`](infra/terraform/.gcloudignore), while [`.env.example`](.env.example) provides safe non-secret templates.  
    — *Implemented in [`.gitignore`](.gitignore), [`.dockerignore`](.dockerignore), [`.gcloudignore`](.gcloudignore) & [`.env.example`](.env.example)*

> **Note on Unimplemented Pillars:**
> - **Application-Layer Per-Tenant Envelope Encryption & Automated Per-Document Sensitivity Tagging (*Not Implemented — Optional Future Enhancements*):** Regional Cloud KMS CMEK (`90`-day rotation) now protects all tenant data at rest in Cloud Storage; adding per-tenant application-layer DEK wrapping inside `gcs_sync.py` or automated document sensitivity classification labels at upload time remain optional future enhancements.

---

### 4. AI-Specific Security

Every user question, ingested PDF page, retrieved document chunk, and AI reply flows through a multi-stage AI security and sensitive-data redaction pipeline organized around five pillars:

- **4.1 Prompt Injection Mitigation & Retrieved-Chunk Quarantine**
  - **Front-Door Prompt Screening:** Before calling Gemini, `input_guard` screens user prompts with Google Cloud Model Armor (`screen_user_prompt`) for prompt injections, jailbreaks, and malicious URLs.  
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*  
    — *Called in [`src/agent/graph.py`](src/agent/graph.py)*
  - **Retrieved-Chunk Screening & Quarantine (`sanitize_user_prompt`):** Retrieved ChromaDB chunks are screened via Model Armor's **`sanitize_user_prompt`** RPC (`screen_chunk_text` / `sanitize_retrieved_documents`) so indirect prompt injections (`pi_and_jailbreak`), phishing links (`malicious_uri`), and `csam` inside PDF chunks are actively quarantined (`security.chunk_blocked`, `action="quarantined"`, `stage="retrieval"`) while clean chunks from the same search remain usable (and `CHUNK_BLOCK_ON_RAI` defaults to `false`).  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*  
    — *Called in [`src/query/service.py`](src/query/service.py) & [`src/agent/tools.py`](src/agent/tools.py)*
  - **XML Boundary Tagging & Safe Collection Naming:** Clean retrieved chunks are escaped and wrapped in `<retrieved_chunk source="..." page="...">` tags under a strict system instruction hierarchy, while collection/tool identifiers enforce `^[a-zA-Z0-9_-]{1,64}$`.  
    — *Implemented in [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py)*  
    — *Called in [`src/agent/tools.py`](src/agent/tools.py) & [`src/agent/graph.py`](src/agent/graph.py)*

- **4.2 Model Access Controls**
  - **Curated Chat & Embedding Model Allowlists:** Validates all requests against server-enforced `ALLOWED_LLM_MODELS` and `ALLOWED_EMBEDDING_MODELS` catalogs (`HTTP 422` on unapproved models) and locks existing collections to their bound embedding model.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/config.py`](src/core/config.py) & [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py)*

- **4.3 Input & Ingestion Guardrails**
  - **Query Length, PDF Magic Header & Upload Ceilings:** Caps queries at `4,000` characters, top-$k$ between `1` and `50`, verifies `%PDF-` magic headers, sanitizes filenames, blocks server `pdf_paths` in Cloud Run (`HTTP 403`), and caps uploads at `20 MB` (`HTTP 413`), `10` files, and `1,000` chunks (`HTTP 400`).  
    — *Implemented in [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py)*  
    — *Called in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py), [`src/query/schemas.py`](src/query/schemas.py) & [`src/agent/schemas.py`](src/agent/schemas.py)*

- **4.4 Three-Stage Sensitive Data Protection (Cloud DLP) & Output Sanitization**
  - **Pre-Embedding Page PII Redaction + Retrieval & Output Redaction:** Regional Cloud DLP templates mask emails, phone numbers, credit cards, SSNs, IBANs, GCP API keys, and auth tokens with `[INFO_TYPE]` across **three** stages: (1) extracted PDF page text before chunking/embedding (`sanitize_ingestion_texts`), (2) retrieved document chunks (`sanitize_retrieved_documents`), and (3) final JSON and SSE assistant responses (`sanitize_model_output`), paired with generic sanitized `HTTP 500` error messages.  
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py) & [`src/core/ai_security/safety.py`](src/core/ai_security/safety.py)*

- **4.5 Content Safety**
  - **Model Armor Responsible AI Filters & Refusal Fallbacks:** Screens incoming user prompts and outgoing AI responses across Hate Speech, Harassment, Sexually Explicit, and Dangerous Content categories via Google Cloud Model Armor, replacing blocked outputs with standardized user-safe refusal messages (`safety.py`).<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*<br />
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py) & [`src/core/ai_security/safety.py`](src/core/ai_security/safety.py)*<br />
    — *Called in [`src/agent/graph.py`](src/agent/graph.py)*

---

### 5. Compliance & Governance

Enterprise governance controls ensure single-region residency, non-blocking SHA-256-hashed audit logs, complete GDPR rights (including Identity account deletion), EU AI Act provenance badges, and fail-closed enforcement:

- **5.1 Data Residency & Single-Region Pinning**
  - **Live Organization Policy Verification & Single-Region Validation:** `check_region_policy.py` verifies `constraints/gcp.resourceLocations` live before deploy (both in `make policy-check` and inside Cloud Build `run-terraform.yaml`), while Terraform and `src/core/compliance/residency.py` reject `"global"` and multi-regions (`"us"`, `"eu"`, `"asia"`, `"nam4"`, `"eur4"`) across KMS, storage, DLP, Model Armor, PSC, Cloud Run, and Vertex AI clients.  
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf), [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf), [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`infra/scripts/check_region_policy.py`](infra/scripts/check_region_policy.py) & [`src/core/compliance/residency.py`](src/core/compliance/residency.py)*

- **5.2 Privacy-Safe Async Audit Logging & GCP Data Access Logs**
  - **Non-Blocking Async Audit Stream (`interactiverag-audit-<env>`):** `emit_audit_event()` hashes queries (`query_sha256` + `query_chars`) and enqueues structured JSON records onto a bounded background queue (`AUDIT_QUEUE_MAXSIZE=1000`, `AUDIT_BATCH_MAX_SIZE=50`, 0 ms linger drain, `queue.Full`/error stdout fallback, FastAPI lifespan flush) writing to env-scoped `interactiverag-audit-<env>` alongside `ADMIN_READ`/`DATA_READ`/`DATA_WRITE` Cloud Audit Logs (including Cloud KMS) and verbose Cloud Armor/LB HTTP logs archived in the 365-day regional compliance bucket.  
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf), [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/compliance/audit.py`](src/core/compliance/audit.py) & [`src/core/observability/logging.py`](src/core/observability/logging.py)*

- **5.3 Regulatory Compliance (GDPR Self-Service Rights & EU AI Act Art. 50 Provenance)**
  - **GDPR Art. 15 & Art. 17 Full Erasure (Identity Account Deletion + Cross-Instance Memory Invalidation):** `GET /compliance/my-data` exports complete storage, local upload archive, and thread inventories, while `DELETE /compliance/my-data` erases all live and noncurrent GCS versions, local `/tmp` caches, and `{uid}:*` conversation threads **first** before permanently deleting the user's Identity Platform account (`delete_identity_user(uid)`) **last** (leaving identity intact for retries if a storage lock fails and emitting `status="partial_failure"` on identity deletion error). Destroying `version.json`'s `workspace_id` invalidates stale threads on any other warm `agent-api` instance on next sync, and idle threads expire after `MEMORY_TTL_SECONDS` (`1800`s default).<br />
    — *Implemented in [`src/core/compliance/dsar.py`](src/core/compliance/dsar.py), [`src/agent/memory.py`](src/agent/memory.py) & [`src/core/auth.py`](src/core/auth.py)*<br />
    — *Called in [`src/manage/compliance.py`](src/manage/compliance.py) & [`frontend/src/App.jsx`](frontend/src/App.jsx)*
  - **EU AI Act Art. 50 Provenance Metadata:** Attaches `ComplianceMetadata` to `/agent` JSON and `/agent/stream` SSE completion events (surfaced in the React UI badge for model, region, citations, DLP redaction, and guardrail actions) and distinguishes retrieval-stage chunk quarantines (`action="quarantined"`, `stage="retrieval"`) from terminal blocks (`stage in {"input", "model", "output"}`) so valid grounded answers from clean chunks stay accurately marked `ai_generated=True` and `grounded=True`.<br />
    — *Implemented in [`src/core/compliance/provenance.py`](src/core/compliance/provenance.py) & [`src/core/compliance/state.py`](src/core/compliance/state.py)*<br />
    — *Called in [`src/agent/schemas.py`](src/agent/schemas.py), [`src/agent/routes.py`](src/agent/routes.py), [`src/agent/service.py`](src/agent/service.py) & [`frontend/src/App.jsx`](frontend/src/App.jsx)*

- **5.4 Policy Enforcement (Fail-Closed Screening, Rate Limits & Quotas)**
  - **Fail-Closed Screening, Per-User Sliding Windows & Collection Caps:** `MODEL_ARMOR_FAIL_CLOSED=true` fails closed (`HTTP 503`) across ingestion, query, and agent stages; sliding-window rate limiters cap uploads (`10/min`) and queries (`30/min`, `HTTP 429` + `Retry-After`); collection quotas cap users at `20` collections (`HTTP 403`); and `prod` Cloud Run services enforce `deletion_protection = true`.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py) & [`src/core/compliance/policy.py`](src/core/compliance/policy.py)*

---

## VI. [RELIABILITY & RESILIENCE]

### 1. Observability

While compliance audit logging records *who* performed *what* action and *when* for regulatory accountability, the observability layer tracks *how fast*, *at what token cost*, and *with what retrieval and grounding quality* every request executed:

- **1.1 Structured Logging & Request Correlation**
  - **Dual-Mode Application Logging & Correlation Middleware:** Emits single-line GCP JSON logs enriched with `X-Request-Id`, `X-Cloud-Trace-Context` `trace_id`, active `span_id`, `service`, and `uid`, scrubbing accidental raw query fields across loggers.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/context.py`](src/core/context.py), [`src/core/observability/logging.py`](src/core/observability/logging.py) & [`src/core/logger.py`](src/core/logger.py)*

- **1.2 Cloud Monitoring Metrics, Dashboard & Notification-Wired Alerting**
  - **Env-Scoped Log-Based Metrics & 12-Widget Service-Filtered Dashboard:** `modules/observability` extracts 10 env-scoped metrics (`${var.app_name}-${var.environment}/<metric>`) from `interactiverag-telemetry-<env>` into a 12-widget dashboard charting AI turn latency, TTFT, LLM vs. retrieval latency, token consumption, similarity scores, ungrounded/blocked rates, ingestion throughput, and Cloud Run scaling/CPU/memory/concurrency (strictly filtered by `resource.label.service_name` so `dev` traffic never contaminates `prod`).  
    — *Provisioned in [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)*
  - **Alert Notification Channels & Non-Blocking Prod Check:** Wires `google_monitoring_notification_channel` (`email` via `alert_notification_emails`, optional `pubsub` via `alert_notification_pubsub_topic`, plus external `alert_notification_channel_ids` keeping Slack/webhook tokens out of `.tfstate`) onto all 5 alert policies (`agent_high_latency_alert`, `cloud_run_memory_saturation_alert`, `cloud_run_5xx_error_rate_alert`, `uptime_check_failure_alert`, and `slo_fast_burn_alert`) with markdown `documentation` blocks and a non-blocking Terraform `check "prod_alert_notification_channels"` warning if no channels are configured in `prod`.  
    — *Provisioned in [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf) & [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*

- **1.3 Distributed Tracing & Batched Per-Request Cloud Trace Export**
  - **Hierarchical Spans & Cached Batched Export (`batch_write_spans`):** `start_span()` records nested stage timings (`gcs_sync`, `chunking`, `embedding`, `input_guard`, `llm`, `retrieval`, `output_guard`) using a thread-safe cached `TraceServiceClient` singleton (`_get_trace_client()`, `reset_trace_client()`) with scrubbed attributes (`<= 32` keys) and error `status` metadata, flushed once per request in `_RequestSpanFlushMiddleware` via `client.batch_write_spans` (`cpu_idle = true` safe).  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf)*  
    — *Implemented in [`src/core/observability/tracing.py`](src/core/observability/tracing.py) & [`src/core/app_factory.py`](src/core/app_factory.py)*

- **1.4 AI-Specific Monitoring (Async Telemetry Dispatcher, Tokens & Quality)**
  - **Non-Blocking Async AI Telemetry (`interactiverag-telemetry-<env>`):** Records per-turn `total_latency_ms`, `ttft_ms`, `stage_latency_ms`, multi-step Gemini tokens, retrieval similarity scores, `quarantined_chunks`, `citation_count`, and `grounded`, dispatching asynchronously via a bounded background queue (`TELEMETRY_QUEUE_MAXSIZE=1000`, 0 ms linger drain, `TELEMETRY_EVENT <json>` stdout fallback, lifespan shutdown flush).  
    — *Implemented in [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py) & [`src/core/observability/state.py`](src/core/observability/state.py)*

---

### 2. Graceful Degradation

The platform handles partial failures, lock contention, and runaway loops cleanly across fallback, retry, and timeout layers:

- **2.1 Fallback Strategies**
  - **FTS5 / BM25-to-Dense Search, Recursion Limit & SSE Error Recovery:** Falls back from persisted SQLite FTS5 (`fts.py`) / BM25 hybrid RRF to dense vector search if lexical matching yields no hits or errors, infers legacy collection embedding models from vector dimensions when metadata is absent, catches `GraphRecursionError` (`6` steps default) with a polite clarification prompt, and emits sanitized SSE error events on mid-stream failures.<br />
    — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py), [`src/core/storage/fts.py`](src/core/storage/fts.py), [`src/agent/service.py`](src/agent/service.py) & [`src/core/ai_security/safety.py`](src/core/ai_security/safety.py)*
  - **Queue Overflow & Cloud Logging Stdout Fallbacks:** When audit or telemetry queues saturate (`queue.Full`) or Cloud Logging RPCs fail, records fall back immediately to structured `AUDIT_EVENT` / `TELEMETRY_EVENT` JSON on stdout; Cloud Trace outages are logged once and isolated without interrupting user traffic.  
    — *Implemented in [`src/core/compliance/audit.py`](src/core/compliance/audit.py), [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py) & [`src/core/observability/tracing.py`](src/core/observability/tracing.py)*
  - **Auth Error Isolation & DSAR Partial-Failure Recovery:** Separates `UserDisabledError` (`403`) and upstream `FirebaseError`/`CertificateFetchError` (`503`) from `401` token errors to avoid client retry amplification, and deletes storage/memory before Identity Platform accounts in DSAR erasure so lock/storage errors remain safely retryable.  
    — *Implemented in [`src/core/auth.py`](src/core/auth.py) & [`src/core/compliance/dsar.py`](src/core/compliance/dsar.py)*

- **2.2 Retry Policies**
  - **Exponential Backoff with Random Jitter on Distributed Storage Locks:** Concurrent writers retry GCS lock acquisition using exponential backoff (`0.25s` to `2.0s`) plus random jitter.  
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py)*

- **2.3 Timeout Handling & Stale-Lock Crash Recovery**
  - **Bounded Lock Wait (`60s`), Stale Lock TTL (`300s`) & Service Request Timeouts:** Lock acquisition times out cleanly (`HTTP 409`), expired locks from crashed containers recover automatically after `300s`, and Cloud Run sets `300s` request timeouts on backends and `60s` on `frontend`.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*  
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py)*

> **Note on Unimplemented Pillars:**
> - **Stateful Upstream Circuit Breakers & Automatic Cross-Model Failover (*Not Implemented — Relevant*):** While the platform enforces pre-flight fail-closed security short-circuiting, exponential backoff with jitter on distributed storage locks, bounded lock and request timeouts with automatic expired-lock crash recovery, and dense-only search fallback, a stateful circuit-breaker state machine and automatic cross-model failover remain relevant future enhancements.

---

### 3. Availability Design

High availability across serverless microservices combines explicit HTTP health probes, deterministic model binding, decoupled storage state, hybrid uptime probing, and error-budget SLOs:

- **3.1 Health Checks & Explicit Cloud Run Probes**
  - **Explicit Terraform `startup_probe` & `liveness_probe` Blocks + Responsive Endpoints:** `modules/cloud_run` declares HTTP `startup_probe` and `liveness_probe` blocks targeting `async def health_check()` (`GET /health` on `ingest-api` and `agent-api`, returning `HealthResponse`) and Nginx `GET /healthz` (`access_log off` on `frontend`), while `src/ingest/routes.py` offloads blocking PDF/DLP/indexing work via `asyncio.to_thread()` so `ingest-api` probes never stall during heavy uploads.  
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/ingest/routes.py`](src/ingest/routes.py) & [`infra/docker/nginx.conf.template`](infra/docker/nginx.conf.template)*  
    — *Verified in [`tests/test_availability.py`](tests/test_availability.py), [`tests/test_multi_tenant_api.py`](tests/test_multi_tenant_api.py) & [`tests/test_scalability_elasticity.py`](tests/test_scalability_elasticity.py)*

- **3.2 Model Consistency**
  - **Per-Collection Embedding Binding & Synchronized Catalogs:** Collections persist their bound embedding model in Chroma metadata (falling back to vector dimensions for legacy collections), while `ALLOWED_LLM_MODELS` and `ALLOWED_EMBEDDING_MODELS` flow from Terraform variables into backends, `/env-config.js`, and `GET /collections`, with Gemini pinned to `temperature=0` and `GOOGLE_CLOUD_LOCATION`.  
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py), [`src/agent/graph.py`](src/agent/graph.py) & [`src/manage/collections.py`](src/manage/collections.py)*

- **3.3 Inter-Service Communication**
  - **Single-Origin Load Balancer Routing & Decoupled GCS State:** Browser requests traverse one HTTPS Load Balancer origin (`/api/ingest/*`, `/api/agent/*`, `/*`), while `ingest-api` and `agent-api` exchange state asynchronously via atomic `version.json` (`chroma/` + `fts/`) snapshots and `users/{uid}/locks/write.lock` GCS locks over private Google backbone routing (`restricted.googleapis.com` and Regional PSC), correlated end-to-end by `X-Request-Id` and `X-Cloud-Trace-Context` (with `session_affinity = true` on `agent-api`).<br />
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf), [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **3.4 Hybrid Cloud Monitoring Uptime Checks**
  - **Prod-Only Hybrid HTTPS Probing (`frontend` + `agent_api`, 3 Checker Regions, `300s`):** Because GCP Cloud Monitoring uptime checks (`<= 900s` interval across `>= 3` regions) keep probed Cloud Run instances warm inside Cloud Run's ~15-minute idle window, `modules/availability` adopts a **Hybrid Prod** policy: `enable_uptime_checks` defaults to `true` only when `environment == "prod"` (disabled in `dev`/`staging` for 100% scale-to-zero), probes `frontend` (`/healthz`) and `agent_api` (`/api/agent/health`) every `300s` across 3 checker regions (`USA_IOWA`, `USA_VIRGINIA`, `EUROPE`), and **omits `ingest_api` by default** so the `4 GiB` ingestion tier scales to zero when idle (while remaining opt-in via `uptime_check_services`).<br />
    — *Provisioned in [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf), [`infra/terraform/variables.tf`](infra/terraform/variables.tf) & [`infra/terraform/outputs.tf`](infra/terraform/outputs.tf)*<br />
    — *Verified in [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py) & [`tests/test_availability.py`](tests/test_availability.py)*
  - **Quorum-Based Multi-Region Uptime Alerting:** `uptime_check_failure_alert` monitors `monitoring.googleapis.com/uptime_check/check_passed` (`REDUCE_COUNT_FALSE > 1`) across consecutive probe intervals with `alignment_period` and `duration` scaled dynamically from `var.uptime_check_period_seconds` and wired to `notification_channel_ids`.<br />
    — *Provisioned in [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*

- **3.5 Declarative Cloud Monitoring SLOs**
  - **3 Custom Services, 4 Rolling 28-Day SLOs & Fast Burn-Rate Alerting:** Declares `google_monitoring_custom_service` resources for `agent-api`, `ingest-api`, and `frontend`, anchored by 4 declarative 28-day SLOs (`agent-api` availability `99.5%`, `agent-api` latency `95.0% <= 15,000 ms`, `ingest-api` availability `99.5%`, `frontend` availability `99.9%`) and `slo_fast_burn_alert` (`select_slo_burn_rate(..., "60m") > 14.4`) wired to `notification_channel_ids`.  
    — *Provisioned in [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*  
    — *Verified in [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py) & [`tests/test_availability.py`](tests/test_availability.py)*

- **3.6 SLI / SLO / Reference SLA Hierarchy**
  - **Defense-in-Depth Reliability Target Hierarchy:** Separates internal SLOs from external Reference SLAs based on serial single-region GCP dependency composition (~99.64% theoretical ceiling):

| Service | SLI (Measured Indicator) | Internal SLO Target (28-Day Rolling) | 28-Day Error Budget | Burn-Rate / Probe Alerting | Reference External SLA |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`frontend`** (React SPA + Nginx) | Non-`5xx` HTTP requests / total requests (`run.googleapis.com/request_count`) + `/healthz` HTTPS probe (`prod`) | **99.9%** (`0.999`) | 0.1% (~40.3 min / 28d) | `select_slo_burn_rate(60m) > 14.4x` + 3-region `/healthz` probe | **99.5%** (~201.6 min / 28d) |
| **`agent-api`** (Availability) | Non-`5xx` HTTP requests / total requests (`run.googleapis.com/request_count`) + `/api/agent/health` HTTPS probe (`prod`) | **99.5%** (`0.995`) | 0.5% (~201.6 min / 28d) | `select_slo_burn_rate(60m) > 14.4x` + 3-region `/api/agent/health` probe | **99.0%** (~403.2 min / 28d) |
| **`agent-api`** (Turn Latency) | Fraction of `agent.query` turns with `total_latency_ms <= 15,000 ms` (`agent_turn_latency_ms` distribution cut) | **95.0%** (`0.95`) | 5.0% of turns | p95 turn latency > 15,000 ms for 5 min (`agent_high_latency_alert`) | **Best-Effort** (non-contractual UX target) |
| **`ingest-api`** (Availability) | Non-`5xx` HTTP requests / total requests (`run.googleapis.com/request_count`); scale-to-zero by default (optional `/api/ingest/health` probe) | **99.5%** (`0.995`) | 0.5% (~201.6 min / 28d) | `select_slo_burn_rate(60m) > 14.4x` + Cloud Run probes | **99.0%** (~403.2 min / 28d) |

> **Note on Unimplemented / Intentional Scope Boundaries:**
> - **Deep Dependency Readiness Checks (*Intentionally Excluded*):** Explicit Terraform `startup_probe` and `liveness_probe` blocks targeting `/health` and `/healthz` are active on all three Cloud Run services; shallow container checks are intentionally used instead of deep GCS/Vertex `/ready` checks so transient upstream network blips never trigger `SIGKILL` crash-loops.
> - **Multi-Region Active-Active Failover (*Not Implemented — Intentional Trade-Off*):** The platform is intentionally pinned to a single concrete GCP region to enforce strict data residency (`constraints/gcp.resourceLocations`), relying on Google Cloud's intra-region multi-zone redundancy across Cloud Run and regional Cloud Storage rather than cross-region replication.

---

## 📁 Repository Structure

```text
InteractiveRAG/
├── docs/                               # Architecture plans, OpenAPI contracts & Draw.io/SVG diagrams
│   ├── AI_SECURITY_PLAN.md             # Layer 3: Prompt/chunk quarantine, pre-embedding DLP & content safety
│   ├── COMPLIANCE_GOVERNANCE_PLAN.md   # Layer 4: Residency, async audit, GDPR + Identity erasure & Art. 50
│   ├── GCP_DEPLOYMENT_PLAN.md          # Layer 1: Cloud Run, 10-module Terraform, Identity Platform & GCS sync
│   ├── NETWORK_SECURITY_PLAN.md        # Layer 2: Cloud Armor WAF, zero-internet VPC, firewalls & VPC-SC
│   ├── OBSERVABILITY_PLAN.md           # Layer 5: Structured logs, env-scoped metrics, alerts & batched Trace
│   ├── SCALABILITY_ELASTICITY_PLAN.md  # Layer 6: 4-package/2-service split, /24 subnets, MD5 delta & concurrency
│   ├── diagrams/                       # Editable Draw.io XML sources + rendered SVG architecture visuals
│   │   ├── architecture-overview.{drawio,svg}
│   │   ├── auth-request-sequence.{drawio,svg}
│   │   ├── ingestion-pii-encryption-flow.{drawio,svg}
│   │   └── network-waf-vpcsc-topology.{drawio,svg}
│   └── openapi/                        # Checked-in OpenAPI 3.1 contracts (verified via `make check-openapi`)
│       ├── ingest-api.openapi.json     # Contract for `ingest-api` (`POST /ingest`, `GET /health`)
│       └── agent-api.openapi.json      # Contract for `agent-api` (`/query`, `/collections`, `/compliance/*`, `/agent*`)
├── src/                                # Unified Python backend packages (4 domain packages + core)
│   ├── core/                           # Shared auth/RBAC, storage, AI security, compliance & observability
│   │   ├── ai_security/                # armor.py (page/chunk/output), guardrails.py, safety.py
│   │   ├── compliance/                 # audit.py (async queue), dsar.py, policy.py, provenance.py, residency.py, state.py
│   │   ├── observability/              # logging.py, state.py, telemetry.py (async queue), tracing.py (cached batch)
│   │   ├── storage/                    # chroma.py, fts.py, gcs_sync.py, locks.py, paths.py
│   │   ├── app_factory.py              # FastAPI factory, OpenAPI metadata, span flush, lifespan & async /health
│   │   ├── auth.py                     # HTTPBearer JWT + check_revoked, RBAC, email/domain & delete_identity_user
│   │   ├── config.py                   # Single source of truth for env vars, flags, catalogs & test guards
│   │   ├── context.py                  # Shared RequestContext & RequestCorrelationMiddleware
│   │   └── logger.py                   # Application logging setup
│   ├── ingest/                         # Package 1: Dedicated Document Ingestion Service (`ingest-api`, Port 8000)
│   ├── manage/                         # Package 2: Collection Management & GDPR DSAR (`schemas.py`, `collections.py`, `compliance.py`)
│   ├── query/                          # Package 3: Direct Vector Similarity Search (`agent-api`)
│   ├── agent/                          # Package 4: Unified Interactive Agent, Query & Manage API (`agent-api`, Port 8001)
│   └── README.md                       # Detailed backend module & OpenAPI reference
├── frontend/                           # React + Vite web dashboard (Port 3000)
│   ├── .env.example                    # Safe template for local Vite config & auth UI flags
│   ├── index.html                      # Loads runtime /env-config.js before the React bundle
│   └── src/                            # App.jsx, AuthGate.jsx (OIDC default), api.js, firebase.js
├── infra/                              # Consolidated Cloud Infrastructure, Containers, Pipelines & Policy Gates
│   ├── cloudbuild/                     # Google Cloud Build CI/CD pipelines
│   │   ├── build-images.yaml           # static-policy-check -> parallel builds -> unit-tests -> push images
│   │   └── run-terraform.yaml          # static-policy-check + region-policy-check -> Terraform 1.11.4
│   ├── docker/                         # Production container definitions & Nginx startup scripts
│   │   ├── Dockerfile.backend          # Shared non-root Python 3.12 image for ingest-api & agent-api
│   │   ├── Dockerfile.frontend         # Multi-stage Node 22 + Nginx 1.27 SPA image
│   │   ├── entrypoint-frontend.sh      # Generates runtime /env-config.js (incl. ENABLE_EMAIL_AUTH/ALLOW_SELF_SIGNUP)
│   │   └── nginx.conf.template         # Nginx SPA routing, asset caching & /healthz probe config
│   ├── scripts/                        # Pre-deployment policy, OpenAPI & OAuth automation scripts
│   │   ├── check_region_policy.py      # Verifies target region against live GCP Org Policy
│   │   ├── check_static_policies.py    # Recursive HCL & Python verifier (CMEK, WAF, firewalls, probes, no secrets)
│   │   ├── configure_google_idp.py     # Out-of-band Secret Manager -> Identity Platform Google OAuth sync
│   │   └── export_openapi.py           # Offline OpenAPI JSON exporter & `--check` drift verifier
│   └── terraform/                      # Modular Terraform Infrastructure as Code (10-module 6-level DAG)
│       ├── versions.tf                 # Terraform >= 1.9.0, Google ~> 6.0 & GCS state backend
│       ├── apis.tf                     # Level 0 APIs (incl. cloudkms) & Artifact Registry repository
│       ├── main.tf                     # Root wiring across all 10 child modules
│       ├── migrations.tf               # Zero-downtime `moved {}` & `removed {}` state migration blocks
│       ├── variables.tf                # 85+ validated infrastructure, security, WAF, KMS & SLO variables
│       ├── outputs.tf                  # Load balancer URLs, WAF IDs, KMS key, role, channels & SLOs
│       ├── terraform.tfvars.example    # Template for environment-specific variable values
│       ├── .gcloudignore               # Terraform-only Cloud Build context exclusions
│       └── modules/                    # 10 cohesive child modules ({main,variables,outputs,versions}.tf)
│           ├── auth/                   # Hardened Identity Platform (OIDC default, zero secrets in state)
│           ├── availability/           # Hybrid prod uptime checks, 3 custom services, 4 SLOs & burn alerts
│           ├── cloud_run/              # ingest-api, agent-api & frontend w/ HTTP probes & Direct VPC tags
│           ├── compliance/             # Project IAM audit logs (incl. KMS), regional audit bucket & sink
│           ├── iam/                    # backend_sa, frontend_sa, custom backend_identity_operator & bindings
│           ├── load_balancer/          # Managed TLS, NEGs, backend services w/ Cloud Armor WAF & logs
│           ├── network/                # Zero-internet VPC, /24 subnets, 5 firewalls, restricted VIP, PSC & lb_ip
│           ├── observability/          # Regional log bucket, 10 env-scoped metrics, 12-widget dashboard, channels & alerts
│           ├── security/               # Cloud DLP, Model Armor, Cloud Armor WAF policies & toggleable VPC-SC
│           └── storage/                # Regional Cloud KMS keyring/key (90d rotation) & CMEK GCS bucket
├── tests/                              # Automated discoverable `test_*.py` suites & live smoke scripts
│   ├── __init__.py                     # Lightweight package marker preserving pure-stdlib test execution
│   ├── helpers.py                      # Shared offline test doubles, fake GCS/LLM/embeddings & lifecycle utilities
│   ├── policy_helpers.py               # Stdlib-only synthetic repo copy helpers for policy mutation tests
│   ├── test_auth.py                    # Token verification, check_revoked, 403/503, domain/RBAC & DSAR deletion tests
│   ├── test_storage.py                 # Per-user GCS sync, distributed lock, LRU cache & hybrid RRF search tests
│   ├── test_multi_tenant_api.py        # Cross-tenant isolation tests across REST & SSE APIs
│   ├── test_ai_security.py             # Pre-embedding DLP, chunk quarantine, XML spotlighting & safety tests
│   ├── test_compliance.py              # Residency, async audit queue, DSAR+Identity erasure, provenance & IaC tests
│   ├── test_observability.py           # Structured logs, cached batched Cloud Trace, async telemetry & metrics tests
│   ├── test_availability.py            # Pure-stdlib tests for probes, hybrid uptime, SLOs, channels & policy gates
│   ├── test_scalability_elasticity.py  # 4-package split, concurrency, /tmp caps, MD5 delta sync & alert tests
│   ├── test_openapi.py                 # OpenAPI spec zero-drift, FirebaseBearerAuth & typed response schema tests
│   ├── ingestion.py                    # Live local PDF ingestion & similarity search smoke script
│   └── agent.py                        # Live local JSON & SSE agent streaming smoke script
├── .env.example                        # Safe backend environment template (checked by test_compliance.py)
├── .gcloudignore                       # Root Cloud Build upload exclusions (keeps src/, tests/, infra/, docs/)
├── .gitignore                          # Git exclusions (.env, *.tfvars, *.tfstate*, data/, node_modules/)
├── .dockerignore                       # Lean Docker image build context exclusions
├── Makefile                            # Automated test, openapi, bootstrap, policy-check, build, deploy & oauth targets
└── requirements.txt                    # Python dependencies (incl. google-cloud-trace & httpx)
```

---

## 🚀 Local Setup & Prerequisites

### 1. Authenticate with Google Cloud & Configure `.env`
Authenticate your local Application Default Credentials (ADC) so the backend services can call Vertex AI:
```bash
gcloud auth application-default login
```

Copy [`.env.example`](.env.example) to `.env` in the repository root (and optionally [`frontend/.env.example`](frontend/.env.example) to `frontend/.env` if testing live Firebase Auth locally):
```bash
cp .env.example .env
# Edit `.env` to set GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_QUOTA_PROJECT, FIREBASE_PROJECT_ID,
# and a concrete single GCP region for GOOGLE_CLOUD_LOCATION (e.g., "us-central1").
```

Key defaults in [`.env.example`](.env.example):
- `AUTH_CHECK_REVOKED="true"`, `AUTH_REQUIRE_EMAIL_VERIFIED="true"`, `AUTH_REQUIRE_EXPLICIT_ROLE="false"` (`AUTH_ALLOWED_EMAIL_DOMAINS=""`)
- `ARCHIVE_UPLOADS_TO_GCS="false"` (prevents retaining unredacted raw PDF binaries in GCS unless opted in)
- `CHUNK_BLOCK_ON_RAI="false"` (quarantines `pi_and_jailbreak`, `malicious_uri`, and `csam` chunks without blocking benign domain PDFs)
- `MEMORY_TTL_SECONDS="1800"` (30-minute idle eviction for in-memory `TenantMemorySaver` threads, paired with `workspace_id` invalidation)
- `AUDIT_QUEUE_MAXSIZE="1000"`, `AUDIT_BATCH_MAX_SIZE="50"`, `TELEMETRY_QUEUE_MAXSIZE="1000"`, `TELEMETRY_BATCH_MAX_SIZE="50"`
- `AUTH_DISABLED="true"` and `DEV_USER_ID="local-dev"` for localhost convenience (hard-ignored on Cloud Run when `K_SERVICE` is set)

### 2. Install Python Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Install Frontend Dependencies
```bash
cd frontend
npm install
cd ..
```

---

## 🏃 Running Locally

Start each service in its own terminal from the repository root:

1. **Dedicated Document Ingestion API (`ingest-api`, Port 8000)**
   ```bash
   python -m src.ingest
   ```
2. **Unified Interactive Agent, Query & Management API (`agent-api`, Port 8001)**
   ```bash
   python -m src.agent
   ```
3. **React Web Dashboard (Port 3000)**
   ```bash
   cd frontend && npm run dev
   ```

Open **http://localhost:3000** in your browser.

---

## ☁ Deploying to Google Cloud (Terraform + Cloud Build)

The root [`Makefile`](Makefile) automates the complete deployment lifecycle. It automatically uses your local `terraform` binary if installed (`TF_MODE=local`) or falls back to running Terraform `1.11.4` inside Google Cloud Build (`TF_MODE=cloudbuild`, via [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)) using the dedicated least-privilege deployer service account (`TF_DEPLOYER_SA`).

1. **Run Offline Tests & OpenAPI Checks Locally First**
   ```bash
   make test
   make check-openapi
   ```

2. **Configure Terraform Variables**
   ```bash
   cp infra/terraform/terraform.tfvars.example infra/terraform/terraform.tfvars
   # Edit infra/terraform/terraform.tfvars to set your project_id, region, environment,
   # alert_notification_emails (recommended for prod), and optional auth/VPC-SC settings.
   ```

3. **Bootstrap Foundational APIs, State Bucket, Deployer SA & Artifact Registry**
   ```bash
   make bootstrap
   ```

4. **Build, Policy-Check, Unit-Test & Push Container Images (`linux/amd64`)**
   ```bash
   make build-push
   ```
   *(Cloud Build runs `check_static_policies.py`, builds both images in parallel, and executes `python3 -m unittest discover -s tests -v` inside the built backend container before pushing images.)*

5. **Run Pre-Deployment Policy Gates, Preview & Apply Modular Terraform Stack**
   ```bash
   make policy-check
   make plan
   make deploy
   ```
   *(Note: If upgrading an existing `prod` deployment from the legacy flat layout, [`infra/terraform/migrations.tf`](infra/terraform/migrations.tf) moves live resources into `module.*` in place without downtime. In `prod`, Terraform emits a non-blocking `check` warning if no `alert_notification_emails`, `alert_notification_pubsub_topic`, or `alert_notification_channel_ids` are configured.)*

6. **Configure Google OAuth IdP Credentials Out-of-Band (Zero Secrets in `.tfstate`)**
   ```bash
   # Ensure `google_oauth_client_id` and `google_oauth_client_secret` exist in Secret Manager, then sync in memory:
   make configure-oauth
   ```

7. **Inspect Provisioned URLs & Outputs**
   ```bash
   make outputs
   ```
   > **Note:** On initial deployment, allow ~10–15 minutes for the Google-managed SSL certificate on `https://<LB-IP-with-dashes>.sslip.io` to reach `ACTIVE` status. Add the `sslip.io` URL to your OAuth 2.0 Web Client's **Authorized JavaScript origins** in the Google Cloud Console for Google Sign-In.

---

## 🧪 Testing & Verification

### 1. Automated Offline Test Suite, OpenAPI Contract Checks & Policy Gates
Run the full discoverable offline `unittest` suite, OpenAPI contract drift check, and recursive static policy verifier completely offline (no live cloud resources required):
```bash
make check-static-policy
make check-openapi
make test
# Equivalent explicit discovery command:
.venv/bin/python -m unittest discover -s tests -v

# Pure-stdlib availability & IaC policy suite (runs even with system python3 / zero third-party deps):
python3 -m unittest tests.test_availability -v
```
*(If FastAPI route schemas change during development, run `make openapi` to regenerate [`docs/openapi/ingest-api.openapi.json`](docs/openapi/ingest-api.openapi.json) and [`docs/openapi/agent-api.openapi.json`](docs/openapi/agent-api.openapi.json).)*

### 2. Live Local Smoke Scripts
[`tests/ingestion.py`](tests/ingestion.py) and [`tests/agent.py`](tests/agent.py) are live HTTP smoke scripts (intentionally lacking a `test_` prefix so `unittest discover -s tests` skips them). With `src.ingest` (port `8000`), `src.agent` (port `8001`), and local sample PDFs ready:
```bash
# Ingest sample PDFs into ChromaDB and verify similarity search
python -m tests.ingestion

# Test the Agentic RAG pipeline in both standard JSON and live SSE streaming modes
python -m tests.agent
```

### 3. Manual API Testing via `curl`
For local requests with `AUTH_DISABLED=true`, call `http://localhost:8000` (`ingest-api`) for `/ingest` and `http://localhost:8001` (`agent-api`) for `/query`, `/collections`, `/compliance/my-data`, and `/agent*`. When calling the deployed Load Balancer (`https://<LB-HOST>`), prefix paths with `/api/ingest` or `/api/agent` and include `-H "Authorization: Bearer <ID_TOKEN>"`:

```bash
# 1. Upload & index a PDF into a collection (ingest-api on port 8000)
curl -X POST "http://localhost:8000/ingest" \
  -F "files=@./data/Stock_Market_Performance_2024.pdf" \
  -F "collection_name=stock_market_vs" \
  -F "embedding_model=gemini-embedding-001"

# 2. Run direct top-k semantic similarity search (agent-api on port 8001)
curl -X POST "http://localhost:8001/query" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "What is ARM Holdings?",
    "collection_name": "stock_market_vs",
    "k": 3
  }'

# 3. Ask the Agentic RAG assistant over a live SSE stream (agent-api on port 8001)
curl -N -X POST "http://localhost:8001/agent/stream" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "What was ARM Holdings financial performance in 2024?",
    "collection_name": "stock_market_vs",
    "model_name": "gemini-2.5-flash"
  }'

# 4. Inspect your personal data inventory (GDPR Art. 15 Right of Access on agent-api port 8001)
curl -s "http://localhost:8001/compliance/my-data" | python3 -m json.tool
```

### 4. Interactive Web Dashboard Workflow
1. Open **http://localhost:3000** (or your deployed `https://<LB-IP-with-dashes>.sslip.io` URL) and sign in via **Google Sign-In** (default OIDC login on **Identity Platform**; email/password tabs appear only when `ENABLE_EMAIL_AUTH=true`). If a signed-in user fails email verification, domain allowlist, or RBAC role checks (`HTTP 403`), the UI displays a clear Access Denied banner with a **Sign Out** button.
2. **Ingest PDFs**: Upload one or more PDF files into a named collection and choose an approved embedding model (`gemini-embedding-001`, `text-embedding-004`, or `text-embedding-005`) when creating a new collection. Extracted pages are PII-redacted before embedding, and raw PDFs are not archived to GCS unless `ARCHIVE_UPLOADS_TO_GCS=true`.
3. **Manage Collections, Search Chunks & Privacy**: View your isolated collections, chunk counts, and bound embedding models, run direct top-$k$ hybrid similarity searches, delete collections you no longer need, or open **"My Data & Privacy"** to inspect your full data footprint (GDPR Art. 15) or trigger permanent account erasure (GDPR Art. 17—wiping GCS object versions, caches, conversation history, and your Identity Platform account before signing you out automatically).
4. **Chat & Verify Provenance Badges**: Select an approved Gemini LLM model (`gemini-2.5-flash`, `gemini-2.5-pro`, or `gemini-2.5-flash-lite`) and ask questions to watch real-time retriever tool calls, threat-quarantined & DLP-masked evidence, grounded `[filename.pdf, p.X]` citations, and EU AI Act Art. 50 transparency badges.
