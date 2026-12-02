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

InteractiveRAG is engineered for reproducible deployment on **Google Cloud Platform (GCP)** across **6 architectural domains (`I`–`VI`) and 17 defense-in-depth engineering layers**, verified by the automated tests, OpenAPI contract checks, and security policy gates in [`tests/`](tests/) and [`infra/scripts/`](infra/scripts/):

| Domain | Layer | Pillars & Focus Areas |
| :--- | :--- | :--- |
| [**I. Cloud Architecture & Multi-Tenant Foundation**](#i-cloud-architecture--multi-tenant-foundation) | [**1. Cloud Deployment**](#1-cloud-deployment-cloud-architecture--google-cloud-services-used) | End-to-end Google Cloud request routing across a 10-module Terraform stack and full inventory of managed compute, AI, encryption, storage, identity, network, build, and monitoring services |
| [**I. Cloud Architecture & Multi-Tenant Foundation**](#i-cloud-architecture--multi-tenant-foundation) | [**2. Multi-Tenant Persistence**](#2-multi-tenant-persistence) | Per-user vector and keyword search databases, opt-in raw PDF archiving, cross-instance conversation memory invalidation with 30-minute idle cleanup, atomic Cloud Storage snapshots, and distributed write locks |
| [**II. Operational Excellence**](#ii-operational-excellence) | [**1. Infrastructure as Code (IaC)**](#1-infrastructure-as-code-iac) | Cycle-free 10-module Terraform layout, zero-downtime state migrations, remote versioned Cloud Storage state, automated local or Cloud Build execution, and development-to-production parity |
| [**II. Operational Excellence**](#ii-operational-excellence) | [**2. CI/CD & Deployment**](#2-cicd--deployment) | One-command project bootstrap, policy and unit-test gates before container push, live regional Organization Policy checks, probe-gated Cloud Run rollouts, and Git-commit rollbacks |
| [**II. Operational Excellence**](#ii-operational-excellence) | [**3. Testing & Quality Engineering**](#3-testing--quality-engineering) | Discoverable automated unit and integration suites, OpenAPI schema drift checks, manual live smoke scripts, recursive security policy scans, and fault-injection mutation tests |
| [**III. Designing for Change**](#iii-designing-for-change) | [**1. Configuration Management**](#1-configuration-management) | Externalized backend settings and validated Terraform variables, startup web configuration generation (including sign-in UI toggles), cloud vs. local mode detection, and operational feature flags |
| [**III. Designing for Change**](#iii-designing-for-change) | [**2. Modularity & Abstraction**](#2-modularity--abstraction) | Clean separation across four backend packages and shared platform services, strict OpenAPI 3.1 contracts, swappable AI chat and embedding models, and testable dependency injection |
| [**IV. Performance & Cost Optimization**](#iv-performance--cost-optimization) | [**1. Scalability & Elasticity**](#1-scalability--elasticity) | Isolated ingestion and interactive microservices, tuned autoscaling and `/24` private subnets, parallel privacy-screening thread pools, and non-blocking log/trace queues |
| [**IV. Performance & Cost Optimization**](#iv-performance--cost-optimization) | [**2. Resource Efficiency**](#2-resource-efficiency) | Workload right-sizing, scale-to-zero idle billing (keeping heavy ingestion unprobed), sticky sessions with version-checked cache reuse, bounded RAM eviction, default log-bucket exclusions, and checksum delta uploads |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**1. Authentication & Authorization**](#1-authentication--authorization) | Dedicated least-privilege service accounts, Google Sign-In default, out-of-band OAuth setup with zero secrets in state, live token revocation checks, domain allowlists, and role-based access control |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**2. Infrastructure & Network Security**](#2-infrastructure--network-security) | Cloud Armor web firewall (OWASP rules, rate limits, and upload exception), internal-only Cloud Run access, zero-internet private VPC, explicit deny-all firewalls, private Google APIs, and optional VPC Service Controls |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**3. Data Protection & Privacy**](#3-data-protection--privacy) | HTTPS edge and private-backbone encryption, 90-day rotating customer-managed KMS storage encryption, default-off raw PDF storage, RAM-backed scratch folders, four-tier data classification, and secret-free state |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**4. AI-Specific Security**](#4-ai-specific-security) | Three-stage Model Armor and Cloud DLP pipeline (pre-embedding page PII redaction, retrieved-chunk threat quarantine with XML boundaries, output redaction), model allowlists, upload caps, and safe refusals |
| [**V. Security, Privacy, and Compliance**](#v-security-privacy-and-compliance) | [**5. Compliance & Governance**](#5-compliance--governance) | Single-region data residency enforcement, non-blocking hashed audit logs (excluded from global default buckets), GDPR export and full account/data erasure, EU AI Act transparency metadata, and user quotas |
| [**VI. Reliability & Resilience**](#vi-reliability--resilience) | [**1. Observability**](#1-observability) | Correlated JSON logging, 10 environment-scoped metrics, 12-widget service-filtered dashboard, alert notification channels, batched Cloud Trace export, and async AI quality telemetry |
| [**VI. Reliability & Resilience**](#vi-reliability--resilience) | [**2. Graceful Degradation**](#2-graceful-degradation) | Lexical-to-vector search fallback, bounded agent step limits, stream error recovery, stdout log fallbacks, auth error separation, jittered lock retries, and stale-lock crash recovery |
| [**VI. Reliability & Resilience**](#vi-reliability--resilience) | [**3. Availability Design**](#3-availability-design) | Explicit HTTP startup and liveness health probes, non-blocking ingestion probes, per-collection model locking, multi-region production uptime checks, and 28-day error-budget SLOs |

---

## I. Cloud Architecture & Multi-Tenant Foundation

### 1. Cloud Deployment (Cloud Architecture & Google Cloud Services Used)

InteractiveRAG is deployed as a serverless, single-region, private-networked architecture on **Google Cloud Platform (GCP)**. Browser and API requests enter through a single global front door protected by a **Cloud Armor** Web Application Firewall (WAF) and route by URL path to serverless Cloud Run microservices that talk to Google Cloud AI, encryption, storage, identity, and monitoring services strictly over Google's private internal network.

<p align="center">
  <img src="docs/diagrams/architecture-overview.svg" alt="InteractiveRAG — Hardened Multi-Tenant GCP Architecture" />
  <br />
  <em>Editable Draw.io source: <a href="docs/diagrams/architecture-overview.drawio"><code>docs/diagrams/architecture-overview.drawio</code></a></em>
</p>

- **1.1 End-to-End Cloud Architecture & Path-Based Request Routing**
  - **Path-Based Routing to Serverless Microservices:** A single Global External Application Load Balancer (protected by Cloud Armor security policies) routes incoming requests by URL path across three serverless backend groups without exposing individual container URLs:
    - `/*` routes to the **Web Frontend Service (`frontend`)** serving the React web application.
    - `/api/ingest/*` routes to the **Document Ingestion Service (`ingest-api`)** for PDF uploads, pre-indexing personal-data redaction, and vector/keyword indexing.
    - `/api/agent/*` routes to the **Interactive Agent, Search & Management Service (`agent-api`)** for collection management, direct search, privacy self-service endpoints, and live AI chat.<br />
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **1.2 Managed Google Cloud Services Used**
  - **Google Cloud Run (Gen2 Serverless Compute):** Hosts the three containerized microservices (`frontend`, `ingest-api`, and `agent-api`) with explicit HTTP startup and liveness health checks and direct outbound routing into the private VPC network.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Global External Application Load Balancer:** Provides the static public IPv4 front door and serverless routing to Cloud Run with full HTTP access logging across all three services.<br />
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf) & [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*
  - **Google Cloud Armor (Edge WAF):** Protects all three services at the network edge against nine common web attack categories (such as SQL injection and cross-site scripting), enforces per-IP rate limits (`HTTP 429`), exempts binary PDF upload bodies on `/api/ingest` while still validating headers/rate limits, and records detailed security logs.<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf) & [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*
  - **Google-Managed SSL Certificates:** Automatically provisions and renews the public HTTPS certificate for the Load Balancer domain.<br />
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*
  - **Google Cloud Vertex AI (Gemini Generative Models):** Provides regionally pinned Gemini language models (`gemini-2.5-flash`, `gemini-2.5-pro`, and `gemini-2.5-flash-lite`) for agent reasoning, search tool calls, and grounded answers.<br />
    — *Provisioned in [`infra/terraform/apis.tf`](infra/terraform/apis.tf), [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/agent/graph.py`](src/agent/graph.py)*
  - **Google Cloud Vertex AI (Text Embedding Models):** Provides regionally pinned embedding models (`gemini-embedding-001`, `text-embedding-004`, and `text-embedding-005`) to turn text chunks and questions into searchable semantic vectors.<br />
    — *Provisioned in [`infra/terraform/apis.tf`](infra/terraform/apis.tf), [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*
  - **Google Cloud Model Armor:** Screens incoming questions, retrieved document chunks, and outgoing AI responses against a regional safety template, and orchestrates page-level sensitive data redaction before documents are indexed.<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*
  - **Google Cloud Sensitive Data Protection (Cloud DLP):** Provides regional inspection and masking templates that redact personal details, financial numbers, and credentials during PDF ingestion, document retrieval, and final response delivery.<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*
  - **Google Cloud KMS (Customer-Managed Encryption Keys / CMEK):** Creates a regional encryption key ring and key that rotates automatically every 90 days (with a 30-day recovery window against accidental deletion) to encrypt the multi-tenant storage bucket.<br />
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*
  - **Google Cloud Storage (CMEK-Encrypted Tenant Persistence Bucket):** Stores each user's authoritative ChromaDB vector snapshots, persisted SQLite FTS5 keyword search indexes, optional opt-in PDF archives, and per-user write locks—all encrypted at rest with customer-managed KMS keys.<br />
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*  
    — *Implemented in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py) & [`src/core/storage/locks.py`](src/core/storage/locks.py)*
  - **Google Cloud Storage (Terraform State & Build Logs Bucket):** Stores remote versioned infrastructure state files and archived container build logs.<br />
    — *Provisioned in [`infra/terraform/versions.tf`](infra/terraform/versions.tf)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/build-images.yaml`](infra/cloudbuild/build-images.yaml)*
  - **Google Cloud Identity Platform (Firebase Authentication):** Handles user authentication defaulting to Google Sign-In, with optional email/password login, anonymous and phone sign-in disabled, and live server-side checks for revoked or disabled accounts.<br />
    — *Provisioned in [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf) & [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py)*  
    — *Implemented in [`src/core/auth.py`](src/core/auth.py) & [`frontend/src/firebase.js`](frontend/src/firebase.js)*
  - **Google Cloud IAM:** Enforces least-privilege permissions across dedicated service accounts for the backend, frontend, deployment runner, and Model Armor, including a narrow custom role that grants only user-lookup and deletion permissions.<br />
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*
  - **Google Cloud Secret Manager:** Holds OAuth client credentials outside source code and Terraform state; credentials are read strictly in memory during OAuth configuration.<br />
    — *Called in [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py) & [`Makefile`](Makefile)*
  - **Google Cloud Virtual Private Cloud (VPC) & VPC Service Controls:** Provides a zero-internet private network with dedicated subnets per backend service, default-deny firewalls with explicit allowances, and an optional service perimeter.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*
  - **Cloud Run Direct VPC Egress:** Routes all outbound traffic from backend Cloud Run containers directly through the private VPC subnets under explicit firewall rules.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Private Google Access & Cloud DNS:** Keeps backend calls to Google Cloud APIs on Google's private internal endpoints rather than the public internet, with a narrow private DNS route for fetching Firebase public signing keys.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*
  - **Regional Private Service Connect (PSC):** Reserves an internal endpoint IP address and private DNS zone inside the VPC so regional Model Armor screening stays completely private.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*
  - **Google Artifact Registry:** Hosts the private regional Docker image repository for backend and frontend containers.<br />
    — *Provisioned in [`infra/terraform/apis.tf`](infra/terraform/apis.tf)*
  - **Google Cloud Build:** Runs security policy gates, container builds, the automated offline unit-test suite, live region-policy verification, and remote Terraform deployments.<br />
    — *Provisioned in [`infra/terraform/apis.tf`](infra/terraform/apis.tf)*  
    — *Implemented in [`infra/cloudbuild/build-images.yaml`](infra/cloudbuild/build-images.yaml) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*
  - **Google Cloud Logging:** Routes environment-scoped compliance audit logs and operational AI telemetry into separate regional log buckets, excluding both streams from Google Cloud's global default bucket so logs stay in one region and are not billed twice.<br />
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf) & [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)*  
    — *Implemented in [`src/core/compliance/audit.py`](src/core/compliance/audit.py) & [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py)*
  - **Google Cloud Audit Logs:** Records administrative reads as well as data reads and writes across Cloud Storage, Vertex AI, Cloud DLP, Model Armor, and Cloud KMS.<br />
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf)*
  - **Google Cloud Monitoring:** Extracts 10 environment-scoped metrics, powers a 12-widget dashboard, evaluates 28-day Service Level Objectives (SLOs) and production uptime checks, and delivers alerts to configured notification channels.<br />
    — *Provisioned in [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf) & [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*
  - **Google Cloud Trace:** Captures timing breakdowns for each processing stage and exports all spans for a request in a single batch using a shared client.<br />
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/observability/tracing.py`](src/core/observability/tracing.py)*
  - **Google Cloud Organization Policy Service:** Verifies project-wide geographic resource location restrictions before infrastructure deployments run.<br />
    — *Implemented in [`infra/scripts/check_region_policy.py`](infra/scripts/check_region_policy.py)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*

---

### 2. Multi-Tenant Persistence

Multiple users can sign in and use the cloud platform simultaneously—each person gets their own strictly isolated document collections, vector and keyword databases, and chat history, backed by durable customer-managed encryption in Cloud Storage.

- **2.1 Multi-Tenant Data & Conversation Isolation**
  - **Per-User Vector & Keyword Database Isolation:** Each user's vector database (`chroma/`) and persisted SQLite FTS5 keyword index (`fts/`) live under their own dedicated Cloud Storage folder (`users/{uid}/`) and an isolated local container workspace. Two users can create, query, or delete collections with the exact same name without ever seeing or overwriting each other's documents.<br />
    — *Implemented in [`src/core/storage/paths.py`](src/core/storage/paths.py) & [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*<br />
    — *Called in [`src/ingest/service.py`](src/ingest/service.py), [`src/query/service.py`](src/query/service.py) & [`src/manage/collections.py`](src/manage/collections.py)*
  - **Per-Request PDF Upload Staging & Zero-Raw-Archive Privacy Default:** Uploaded PDFs are staged in an isolated temporary folder specific to that user and request, parsed and redacted page-by-page before chunking, and immediately deleted when processing finishes. Raw PDF archiving to Cloud Storage is disabled by default; when explicitly enabled, archiving happens only after upload limits and personal-data checks pass.<br />
    — *Implemented in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py) & [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py)*  
    — *Called in [`src/ingest/routes.py`](src/ingest/routes.py)*
  - **Tenant-Namespaced Conversation Memory:** Every chat thread is tagged internally with the owner's unique user ID so no user can ever read, resume, or clear another user's conversation history. When a user erases or replaces their workspace, a workspace identifier check invalidates stale cached threads across other warm server containers on next access, and idle conversation threads expire automatically after 30 minutes.<br />
    — *Implemented in [`src/agent/memory.py`](src/agent/memory.py) & [`src/core/compliance/dsar.py`](src/core/compliance/dsar.py)*  
    — *Called in [`src/agent/routes.py`](src/agent/routes.py), [`src/agent/service.py`](src/agent/service.py) & [`src/manage/compliance.py`](src/manage/compliance.py)*

- **2.2 Durable Cloud Storage & Container Memory Synchronization**
  - **Why Snapshots Are Synchronized Instead of Directly Mounted:** ChromaDB and SQLite rely on local byte-range file locking, which Cloud Storage object buckets do not provide. Synchronizing snapshots between Cloud Storage and fast container memory prevents database corruption across concurrent containers while ensuring data survives when serverless instances scale down to zero.
  - **Authoritative CMEK-Encrypted Cloud Storage Persistence:** Each user's vector database snapshots, keyword search indexes, and optional opt-in PDF archives are stored in a regional Cloud Storage bucket encrypted with a 90-day rotating customer-managed Cloud KMS key.<br />
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*  
    — *Called in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Atomic Local Staging & Snapshot Swap on Read:** When downloading a user's database snapshot into container memory, files are staged in a temporary folder first and swapped into place atomically so active readers never encounter half-written SQLite files.<br />
    — *Implemented in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py)*  
    — *Called in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*
  - **Distributed Per-User Write Locks:** Before modifying a user's database, the backend atomically creates an exclusive lock object (`users/{uid}/locks/write.lock`) in Cloud Storage—succeeding only if no lock already exists—alongside an in-process thread lock and active-reader protection so simultaneous uploads or deletions for the same user cannot overwrite each other.<br />
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py)*  
    — *Called in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py), [`src/ingest/service.py`](src/ingest/service.py) & [`src/manage/collections.py`](src/manage/collections.py)*

---

## II. [OPERATIONAL EXCELLENCE]

### 1. Infrastructure as Code (IaC)

All cloud infrastructure, security policies, networking, and monitoring resources are managed declaratively as version-controlled modules rather than through manual Google Cloud Console changes:

- **1.1 Pillar 1 — 10-Module Acyclic Terraform Stack, Zero-Downtime Migrations & Remote State**
  - **6-Level Cycle-Free Module Architecture:** The root configuration enables baseline Google Cloud APIs and creates the shared Artifact Registry repository first, then wires **10 focused child modules** across 6 dependency levels with zero circular dependencies (allocating the Load Balancer IP in the network module breaks the cycle between Cloud Run, Identity Platform authorized domains, and the Load Balancer):
    - Level 1: [`modules/network`](infra/terraform/modules/network/main.tf), [`modules/storage`](infra/terraform/modules/storage/main.tf), [`modules/security`](infra/terraform/modules/security/main.tf), [`modules/compliance`](infra/terraform/modules/compliance/main.tf)
    - Level 2: [`modules/iam`](infra/terraform/modules/iam/main.tf), [`modules/auth`](infra/terraform/modules/auth/main.tf)
    - Level 3: [`modules/cloud_run`](infra/terraform/modules/cloud_run/main.tf)
    - Level 4: [`modules/load_balancer`](infra/terraform/modules/load_balancer/main.tf), [`modules/observability`](infra/terraform/modules/observability/main.tf)
    - Level 5: [`modules/availability`](infra/terraform/modules/availability/main.tf)<br />
    — *Orchestrated in [`infra/terraform/main.tf`](infra/terraform/main.tf), [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/outputs.tf`](infra/terraform/outputs.tf) & [`infra/terraform/versions.tf`](infra/terraform/versions.tf)*
  - **Zero-Downtime State Migrations:** Explicit state migration rules move existing production resources into the new module paths without recreating live Cloud Run services, static IP addresses, or storage buckets, while safely detaching legacy OAuth secret references without destroying live secrets.<br />
    — *Provisioned in [`infra/terraform/migrations.tf`](infra/terraform/migrations.tf)*
  - **Remote Versioned Cloud Storage State Backend:** Infrastructure state lives in a dedicated, versioned Google Cloud Storage bucket. Bucket and environment path settings are supplied at initialization time so the same Terraform files work across different projects and environments without hardcoded names.<br />
    — *Provisioned in [`infra/terraform/versions.tf`](infra/terraform/versions.tf)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*

- **1.2 Pillar 2 — Cloud-Native Terraform Execution (`Cloud Build`)**
  - **Hybrid Local and Cloud Build Terraform Runner:** Deployment automation detects whether Terraform is available locally and, when it is not, runs static policy gates, live Organization Policy verification (with automatic Python lookup), and Terraform (`1.11.4`) inside Google Cloud Build using a least-privilege deployer service account—automatically importing pre-existing Artifact Registry repositories and Identity Platform settings when needed.<br />
    — *Implemented in [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml) & [`.gcloudignore`](.gcloudignore)*  
    — *Called in [`Makefile`](Makefile)*

- **1.3 Pillar 3 — Reproducible Environments**
  - **Upfront Hostname Calculation for Single-Pass Deployment:** Allocating the static Load Balancer IP and deriving its HTTPS domain upfront eliminates circular dependencies between Cloud Run origins, Identity Platform authorized domains, and CORS policies so a fresh environment deploys in a single pass.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf), [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Pinned Container & Terraform Versions:** Container definitions pin base runtime images (`Python 3.12`, `Node 22`, and `Nginx 1.27`), Terraform requires `>= 1.9.0` locally, and the Cloud Build runner pins `1.11.4` so builds remain reproducible over time.<br />
    — *Implemented in [`infra/docker/Dockerfile.backend`](infra/docker/Dockerfile.backend), [`infra/docker/Dockerfile.frontend`](infra/docker/Dockerfile.frontend) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*
  - **Pre-Plan Input & Cross-Variable Validation Rules:** Built-in validation rules reject out-of-range scaling limits, concurrency caps, subnet address ranges, KMS key rotation periods, alert channel inputs, and log retention settings—and cap combined application and environment name length at 24 characters so service account IDs never truncate—before touching cloud resources.<br />
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*

- **1.4 Pillar 4 — Environment Parity**
  - **Single Parameterized Terraform Codebase Across Environments:** Development, staging, and production share the exact same Terraform modules. Passing the application name and environment separates resource names, log streams, metrics, and remote state folders automatically, enables production-only deletion protection and uptime checks, and allows shared project-wide settings to be toggled off in secondary environments.<br />
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/apis.tf`](infra/terraform/apis.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*
  - **Shared Backend Container Image:** A single compiled backend image runs both `ingest-api` and `agent-api`, selecting which service to boot at startup so both microservices run identical Python libraries and security patches.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`infra/docker/Dockerfile.backend`](infra/docker/Dockerfile.backend)*
  - **Build-Once, Run-Anywhere Frontend Image:** The compiled web frontend image contains no hardcoded environment URLs and can be promoted unchanged across development, staging, and production.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`infra/docker/Dockerfile.frontend`](infra/docker/Dockerfile.frontend)*

> **Note on Unimplemented / Non-Relevant Pillars:**
> - **Pulumi (*Not Implemented — Not Relevant*):** Pulumi is not used because 100% of our Google Cloud infrastructure is already declaratively defined and managed with **Terraform** ([`infra/terraform/`](infra/terraform/)), which integrates directly with our remote Cloud Storage state backend and Cloud Build runner.

---

### 2. CI/CD & Deployment

Container builds, automated tests, compliance verification, infrastructure rollouts, and secret-free OAuth setup are orchestrated through an automated, policy-gated deployment pipeline:

- **2.1 Pillar 1 — Pipeline Design**
  - **Stage 1 — Project & State Bootstrap (`make bootstrap`):** Enables initial Google Cloud APIs, creates the versioned Terraform state bucket, sets up the least-privilege deployer service account (with KMS and IAM role management plus read-only Organization Policy inspection), and initializes the Artifact Registry repository so a brand-new GCP project is ready in one command.<br />
    — *Implemented in [`Makefile`](Makefile) & [`infra/terraform/apis.tf`](infra/terraform/apis.tf)*
  - **Stage 2 — Gated Container Build, Static Policy Check & Unit Tests (`make build-push`):** Submits clean repository source code (excluding local secrets, state files, and build caches) to Cloud Build, runs the static policy scanner in parallel with backend and frontend container builds, runs the full automated unit-test suite inside the newly built backend container, and aborts before pushing images to Artifact Registry if any test or policy check fails.<br />
    — *Implemented in [`Makefile`](Makefile), [`.gcloudignore`](.gcloudignore), [`infra/cloudbuild/build-images.yaml`](infra/cloudbuild/build-images.yaml), [`infra/docker/Dockerfile.backend`](infra/docker/Dockerfile.backend) & [`infra/docker/Dockerfile.frontend`](infra/docker/Dockerfile.frontend)*
  - **Stage 3 — Mandatory Pre-Deployment Policy Gate (`make policy-check` & Cloud Build Gates):** Verifies active cloud credentials, live regional Organization Policy compliance, offline static security rules across all Terraform modules, OpenAPI contract synchronization, and Terraform configuration validity—running both locally before deployment and again inside Cloud Build before Terraform executes.<br />
    — *Implemented in [`Makefile`](Makefile), [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml), [`infra/scripts/check_region_policy.py`](infra/scripts/check_region_policy.py) & [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py)*
  - **Stage 4 — Infrastructure Plan, Rollout & Out-of-Band OAuth Binding (`make plan`, `make deploy`, `make configure-oauth`):** Previews and applies the 10-module Terraform stack (automatically importing existing Artifact Registry or Identity Platform settings when absent from state without touching OAuth secrets), then binds Google Sign-In credentials from Secret Manager directly into Identity Platform strictly in memory so plaintext secrets never enter Terraform state.<br />
    — *Implemented in [`Makefile`](Makefile), [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml) & [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py)*

- **2.2 Pillar 2 — Deployment Strategies**
  - **Immutable Cloud Run Revision Rollouts:** Deploying a new image tag creates an immutable Cloud Run revision for `ingest-api`, `agent-api`, and `frontend` rather than mutating running containers in place.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **HTTP Probe-Gated Zero-Downtime Traffic Shifting:** Cloud Run verifies HTTP startup and liveness health endpoints (`/health` on backend services and `/healthz` on the frontend) before shifting user traffic. Heavy PDF parsing and indexing run on background worker threads so health checks respond instantly even under upload load.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/ingest/routes.py`](src/ingest/routes.py) & [`infra/docker/nginx.conf.template`](infra/docker/nginx.conf.template)*
  - **Zero-Downtime SSL Certificate Replacement:** Google-managed SSL certificates use create-before-destroy ordering so replacement certificates are provisioned and attached before retiring old ones, keeping HTTPS traffic uninterrupted.<br />
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*

- **2.3 Pillar 3 — Rollback Support**
  - **Git-Commit Image Tag Rollbacks:** Every container build tags images in Artifact Registry with the exact Git commit hash alongside `latest`, letting operators roll any service back to a previously verified build in one command (`make deploy IMAGE_TAG=<previous-git-sha>`).<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Called in [`Makefile`](Makefile) & [`infra/cloudbuild/build-images.yaml`](infra/cloudbuild/build-images.yaml)*
  - **Versioned Infrastructure State & Tenant Data Recovery:** Object versioning is active on both the Terraform state bucket and the encrypted tenant persistence bucket, preserving historical versions for recovery after accidental overwrites or configuration mistakes.<br />
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf) & [`infra/terraform/versions.tf`](infra/terraform/versions.tf)*  
    — *Called in [`Makefile`](Makefile)*

> **Note on Unimplemented Pillars:**
> - **Automated Git-Webhook PR Triggers, Progressive Traffic Splitting (Blue/Green & Canary) & Automated Rollback Triggers (*Not Implemented — Relevant*):** While Cloud Build enforces static policies, regional compliance, and full unit tests before pushing or deploying images and Cloud Run shifts traffic cleanly after HTTP health probes pass, automatic pull-request webhooks, percentage-based canary traffic splits, and automated rollbacks triggered by Cloud Monitoring alerts ([`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)) remain future enhancements.

---

### 3. Testing & Quality Engineering

Quality, security, OpenAPI contract fidelity, and multi-tenant isolation are verified via standard `unittest` discovery (`make test`), API contract drift checks (`make check-openapi`), and recursive static security scans before code or infrastructure changes ship:

- **3.1 Pillar 1 — Discoverable Unit, Contract, Integration & Live Smoke Suites**
  - **Authentication, Revocation & RBAC Unit Tests:** Verifies bearer-token validation, live session revocation checks, separating disabled accounts (`HTTP 403`) from upstream auth outages (`HTTP 503`), verified-email and domain allowlist rules, role-based access control, account deletion, safe user-ID validation, and blocking local dev bypasses in cloud mode.<br />
    — *Implemented in [`tests/test_auth.py`](tests/test_auth.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Storage Synchronization, Locking & Hybrid Search Unit Tests:** Verifies per-user Cloud Storage snapshot downloads, version-based cache invalidation, incremental checksum uploads, distributed write locks with stale-lock crash recovery, local memory cache eviction, and hybrid semantic + keyword ranking.<br />
    — *Implemented in [`tests/test_storage.py`](tests/test_storage.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **AI Security & Pre-Embedding Redaction Unit Tests:** Verifies user prompt screening, page-level personal-data redaction before embedding, deferred opt-in PDF archiving, retrieved-chunk quarantine for prompt injections, phishing links, and harmful content, XML boundary quoting, model allowlists, upload ceilings, and safe refusal responses.<br />
    — *Implemented in [`tests/test_ai_security.py`](tests/test_ai_security.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Compliance, Async Audit, DSAR & Governance Unit Tests:** Verifies single-region pinning, configuration template compliance, non-blocking audit log queuing and clean shutdown flush, full user data export and storage-first privacy erasure (deleting Identity accounts last), EU AI Act provenance badges, fail-closed screening, user rate/collection quotas, and modular Terraform policies.<br />
    — *Implemented in [`tests/test_compliance.py`](tests/test_compliance.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Observability, Batched Cloud Trace & Async Telemetry Unit Tests:** Verifies structured JSON logging, automatic query scrubbing, request and trace correlation, shared Trace client reuse and per-request batch export, non-blocking AI telemetry queues with fallback logging, alert notification channels, and environment-scoped monitoring metrics.<br />
    — *Implemented in [`tests/test_observability.py`](tests/test_observability.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Availability, Hybrid Uptime & Probe Unit Tests (Pure Stdlib):** Runs cleanly even in minimal Python environments without external AI or cloud libraries, verifying production uptime probe configuration, alert threshold scaling, notification channel wiring, Cloud Run startup/liveness probes, and policy regressions.<br />
    — *Implemented in [`tests/test_availability.py`](tests/test_availability.py) & [`tests/policy_helpers.py`](tests/policy_helpers.py)*
  - **Scalability & Resource Efficiency Unit Tests:** Verifies clean package and microservice separation (non-blocking ingestion handlers and exact endpoint surface), Cloud Run concurrency and memory limits, private `/24` subnet IP headroom, bounded RAM cache eviction, parallel privacy-screening threads, and scaling alerts.<br />
    — *Implemented in [`tests/test_scalability_elasticity.py`](tests/test_scalability_elasticity.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **OpenAPI Contract & Security Schema Verification Tests:** Verifies zero schema drift against checked-in OpenAPI 3.1 files, bearer authentication schemes on protected routes (keeping health probes public), hidden local-only debug headers, strict response schemas, multipart upload contracts, and streaming response schemas.<br />
    — *Implemented in [`tests/test_openapi.py`](tests/test_openapi.py) & [`infra/scripts/export_openapi.py`](infra/scripts/export_openapi.py)*
  - **Multi-Tenant API Integration Test Suite:** Exercises ingestion and agent services end-to-end across concurrent PDF uploads, optional archiving, direct search, collection management, privacy data erasure, and live Server-Sent Events chat streams—proving separate users stay isolated even with identical collection and thread names.<br />
    — *Implemented in [`tests/test_multi_tenant_api.py`](tests/test_multi_tenant_api.py) & [`tests/helpers.py`](tests/helpers.py)*
  - **Live End-to-End Smoke Scripts (Non-`test_` Prefix):** Kept outside automatic `unittest` discovery so developers can explicitly run live HTTP smoke tests against running local services backed by Vertex AI.<br />
    — *Implemented in [`tests/ingestion.py`](tests/ingestion.py) & [`tests/agent.py`](tests/agent.py)*

- **3.2 Pillar 2 — Test, OpenAPI & Policy Gate Automation**
  - **Recursive Static Security & Modular Terraform Policy Gate:** Scans Python configuration and all Terraform modules recursively to enforce single-region pinning, secret-free Terraform state, KMS encryption on storage, Cloud Armor WAF on all services, default-deny VPC firewalls, HTTP health probes, live token revocation, environment-scoped logs and metrics, global default log-bucket exclusions, and alert notification channels.<br />
    — *Implemented in [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py) & [`Makefile`](Makefile)*
  - **Automated OpenAPI Drift & Terraform Schema Gates:** Blocks mismatched API contract changes against the checked-in [`ingest-api`](docs/openapi/ingest-api.openapi.json) and [`agent-api`](docs/openapi/agent-api.openapi.json) OpenAPI specs (`make check-openapi`), while `make policy-check` and the Cloud Build Terraform runner run static checks, live region policy checks, and `terraform validate` automatically.<br />
    — *Implemented in [`Makefile`](Makefile), [`infra/scripts/export_openapi.py`](infra/scripts/export_openapi.py) & [`infra/cloudbuild/run-terraform.yaml`](infra/cloudbuild/run-terraform.yaml)*
  - **Synthetic Policy Violation Mutation Testing:** Creates isolated temporary copies of the repository with deliberate misconfigurations (multi-region locations, missing encryption, missing WAF, missing probes or notification channels, secrets in state, or undersized subnets) to prove the static scanner reliably catches regressions.<br />
    — *Implemented in [`tests/policy_helpers.py`](tests/policy_helpers.py), [`tests/test_compliance.py`](tests/test_compliance.py), [`tests/test_availability.py`](tests/test_availability.py) & [`tests/test_scalability_elasticity.py`](tests/test_scalability_elasticity.py)*

- **3.3 Pillar 3 — Test Coverage Across Architectural Layers**
  - **1-to-1 Architectural Layer & Pillar Verification:** Every backend package, OpenAPI contract (`docs/openapi/`), and Terraform child module (`infra/terraform/modules/*`) is backed by dedicated automated test suites run locally via `make test` and inside Cloud Build CI.<br />
    — *Implemented in [`tests/test_auth.py`](tests/test_auth.py), [`tests/test_storage.py`](tests/test_storage.py), [`tests/test_multi_tenant_api.py`](tests/test_multi_tenant_api.py), [`tests/test_ai_security.py`](tests/test_ai_security.py), [`tests/test_compliance.py`](tests/test_compliance.py), [`tests/test_observability.py`](tests/test_observability.py), [`tests/test_availability.py`](tests/test_availability.py), [`tests/test_scalability_elasticity.py`](tests/test_scalability_elasticity.py) & [`tests/test_openapi.py`](tests/test_openapi.py)*

> **Note on Unimplemented Pillars:**
> - **Automated Load & Performance Benchmarking, Browser UI E2E Tests & Code-Coverage Threshold Gates (*Not Implemented — Relevant*):** While automated tests verify concurrency caps, parallel screening pools, and cache eviction logic, dedicated live load testing (such as Locust or k6), automated browser UI tests (such as Playwright or Cypress), and CI code-coverage percentage gates are not yet implemented and remain relevant future enhancements.

---

## III. [DESIGNING FOR CHANGE]

### 1. Configuration Management

All runtime, security, scaling, and frontend settings are kept separate from application code and automatically adapt between local development and cloud deployments:

- **1.1 Pillar 1 — Externalized Configuration**
  - **Centralized Backend Configuration Module & `.env.example`:** All backend settings—including Google Cloud project and region, sign-in and role rules, approved AI model lists, upload size and chunk limits, AI safety templates, background logging queue sizes, user rate limits, collection caps, and local memory cache limits—are documented in [`.env.example`](.env.example) and loaded through one validated configuration module.<br />
    — *Implemented in [`.env.example`](.env.example) & [`src/core/config.py`](src/core/config.py)*
  - **Parameterized Terraform Infrastructure Configuration:** A total of 88 validated Terraform input variables (paired with an example variable template) control per-service CPU and memory sizing, concurrency caps, autoscaling ceilings, private subnet ranges, encryption key rotation, firewall sensitivity, rate limits, VPC perimeter toggles, sign-in flags, alert channels, and uptime checks without editing infrastructure code.<br />
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/terraform.tfvars.example`](infra/terraform/terraform.tfvars.example) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Startup Runtime Configuration for the Web Frontend:** When the frontend container boots on Cloud Run, its startup script writes a browser configuration file (`/env-config.js`) from environment variables passed by Terraform—supplying relative API paths, Firebase keys, approved model catalogs, and login UI toggles so disabled sign-in methods never appear in the interface (falling back to local Vite settings during laptop development).<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`infra/docker/entrypoint-frontend.sh`](infra/docker/entrypoint-frontend.sh) & [`frontend/vite.config.js`](frontend/vite.config.js)*  
    — *Called in [`frontend/index.html`](frontend/index.html) & [`frontend/src/firebase.js`](frontend/src/firebase.js)*

- **1.2 Pillar 2 — Environment Separation**
  - **Automatic Cloud Production Runtime Mode:** When running inside Cloud Run, the backend automatically switches into hardened cloud mode—disabling local test-user bypasses, rejecting local server file-path inputs, enforcing explicit browser origin allowlists (CORS), turning on structured JSON logs and batched Cloud Trace export, and enabling encrypted Cloud Storage snapshot sync.<br />
    — *Implemented in [`src/core/config.py`](src/core/config.py), [`src/core/auth.py`](src/core/auth.py), [`src/ingest/routes.py`](src/ingest/routes.py) & [`src/core/storage/paths.py`](src/core/storage/paths.py)*
  - **Developer-Friendly Local Execution Mode:** When running locally on a developer machine, the backend loads `.env` files, supports an optional local test-user identity, automatically disables live Cloud Logging and Cloud Trace calls during automated test runs, allows localhost browser origins, and stores collections on local disk when no Cloud Storage bucket is configured.<br />
    — *Implemented in [`src/core/config.py`](src/core/config.py), [`src/core/auth.py`](src/core/auth.py) & [`src/core/storage/paths.py`](src/core/storage/paths.py)*

- **1.3 Pillar 3 — Feature Flags**
  - **Runtime Operational & Security Feature Toggles:** Environment feature flags govern opt-in raw PDF archiving (off by default), live token revocation checks, verified-email and explicit-role enforcement, retrieval-time content-safety blocking strictness, fail-closed Model Armor behavior, background cloud logging and tracing exports, and local development debugging options.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/config.py`](src/core/config.py)*
  - **Conditional Infrastructure Capability Toggles:** Terraform switches conditionally enable or lock down email/password login, self-service signups, optional sign-in validation hooks, private Google API routing, VPC Flow Logs, Cloud Armor adaptive DDoS protection, declarative VPC Service Controls (with safe dry-run mode), immutable compliance log bucket locking, production uptime checks, and shared project-wide settings.<br />
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf), [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf), [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf), [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf) & [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*

> **Note on Unimplemented Pillars:**
> - **Dynamic Remote Feature-Flag Evaluation Service (*Not Implemented — Relevant*):** Feature flags are currently supplied via container environment variables on Cloud Run revisions (requiring a revision rollout to update in production). Adding a dynamic remote flag service (such as Firebase Remote Config or OpenFeature for live per-user or percentage rollouts without redeploying containers) remains a relevant future enhancement.

---

### 2. Modularity & Abstraction

The backend is structured around clear package boundaries, versioned OpenAPI 3.1 contracts, swappable AI models, and dependency injection so application features, security guardrails, and infrastructure integrations can evolve independently:

- **2.1 Pillar 1 — Loose Coupling**
  - **Shared Platform Core Package (`src/core`):** Centralizes shared platform services—authentication and role checks, configuration, Cloud Storage synchronization, AI security guardrails, compliance controls, and observability—so individual feature packages never duplicate infrastructure logic.<br />
    — *Implemented in [`src/core/`](src/core/)*
  - **Dedicated Document Ingestion Package (`src/ingest`):** Handles PDF upload staging, pre-embedding page PII redaction, overlapping text chunking, and batched indexing cleanly without depending on search or chat routes.<br />
    — *Implemented in [`src/ingest/`](src/ingest/)*
  - **Dedicated Collection & Privacy Management Package (`src/manage`):** Handles collection listing, collection deletion, and self-service GDPR data export and account erasure endpoints.<br />
    — *Implemented in [`src/manage/`](src/manage/)*
  - **Dedicated Direct Search Package (`src/query`):** Handles hybrid semantic and keyword similarity search paired with threat quarantine and sensitive-data masking.<br />
    — *Implemented in [`src/query/`](src/query/)*
  - **Dedicated Conversational Agent Package (`src/agent`):** Handles the stateful LangGraph workflow, dynamic collection search tools, tenant-scoped conversation memory, and real-time Server-Sent Events streaming.<br />
    — *Implemented in [`src/agent/`](src/agent/)*
  - **Composable Microservice Application Factory:** One shared FastAPI application builder configures OpenAPI documentation, CORS headers, request tracking, end-of-request Cloud Trace batch uploads, clean background-queue shutdowns, and lightweight health checks, assembling `ingest-api` and `agent-api` cleanly from their respective route lists.<br />
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/ingest/app.py`](src/ingest/app.py) & [`src/agent/app.py`](src/agent/app.py)*
  - **Decoupled Context-Variable State Propagation:** Per-request identifiers and telemetry state travel automatically across modules and background worker threads without adding logging or compliance arguments to domain functions.<br />
    — *Implemented in [`src/core/context.py`](src/core/context.py), [`src/core/compliance/state.py`](src/core/compliance/state.py) & [`src/core/observability/state.py`](src/core/observability/state.py)*

- **2.2 Pillar 2 — Interface Contracts & OpenAPI Specifications**
  - **Strict Request/Response Schemas & Checked-In OpenAPI 3.1 Specs:** Every endpoint across `ingest-api` and `agent-api` enforces strongly typed Pydantic request and response models, streaming event schemas, and bearer-token security definitions exported into checked-in OpenAPI specifications ([`ingest-api`](docs/openapi/ingest-api.openapi.json) and [`agent-api`](docs/openapi/agent-api.openapi.json)) and verified automatically against accidental drift via `make check-openapi`.<br />
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/ingest/schemas.py`](src/ingest/schemas.py), [`src/query/schemas.py`](src/query/schemas.py), [`src/manage/schemas.py`](src/manage/schemas.py), [`src/agent/schemas.py`](src/agent/schemas.py) & [`infra/scripts/export_openapi.py`](infra/scripts/export_openapi.py)*  
    — *Verified in [`tests/test_openapi.py`](tests/test_openapi.py)*
  - **Standardized AI, Embedding & Retriever Interfaces:** Storage, search, and agent modules rely on standard LangChain document, embedding, message, and tool interfaces so retrieval logic works consistently across live ChromaDB indexes and lightweight test doubles.<br />
    — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py), [`src/agent/tools.py`](src/agent/tools.py) & [`src/agent/graph.py`](src/agent/graph.py)*

- **2.3 Pillar 3 — Model Swappability**
  - **Dynamic Per-Request Chat Model Switching:** Users and API clients can switch among approved Vertex AI chat models (`gemini-2.5-flash`, `gemini-2.5-pro`, or `gemini-2.5-flash-lite`) on any chat turn, and operators can expand the allowed list via configuration without changing code.<br />
    — *Implemented in [`src/core/config.py`](src/core/config.py) & [`src/agent/graph.py`](src/agent/graph.py)*  
    — *Called in [`src/agent/schemas.py`](src/agent/schemas.py), [`src/agent/routes.py`](src/agent/routes.py) & [`frontend/src/App.jsx`](frontend/src/App.jsx)*
  - **Per-Collection Embedding Model Swappability:** Users can pick from approved Vertex AI embedding models (`gemini-embedding-001`, `text-embedding-004`, or `text-embedding-005`) whenever creating a collection without modifying storage or retrieval logic.<br />
    — *Implemented in [`src/core/config.py`](src/core/config.py) & [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*  
    — *Called in [`src/ingest/service.py`](src/ingest/service.py), [`src/query/service.py`](src/query/service.py), [`src/agent/tools.py`](src/agent/tools.py) & [`src/manage/collections.py`](src/manage/collections.py)*

- **2.4 Pillar 4 — Dependency Injection**
  - **Declarative Authentication & RBAC Injection:** Login verification, user-ID extraction, and role checks are attached declaratively in FastAPI route signatures rather than duplicated inside individual handlers.<br />
    — *Implemented in [`src/core/auth.py`](src/core/auth.py)*  
    — *Called in [`src/ingest/routes.py`](src/ingest/routes.py), [`src/query/routes.py`](src/query/routes.py), [`src/agent/routes.py`](src/agent/routes.py), [`src/manage/collections.py`](src/manage/collections.py) & [`src/manage/compliance.py`](src/manage/compliance.py)*
  - **Pluggable Service Factories for Offline Testing:** Core application builders—including the FastAPI app builder, agent graph builder, rate limiters, and storage or AI clients—accept injected dependencies so the entire automated test suite runs offline using deterministic fakes.<br />
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/agent/graph.py`](src/agent/graph.py), [`src/core/compliance/policy.py`](src/core/compliance/policy.py), [`src/core/storage/chroma.py`](src/core/storage/chroma.py), [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py) & [`tests/helpers.py`](tests/helpers.py)*

> **Note on Unimplemented / Non-Relevant Pillars:**
> - **Multi-Cloud LLM / External Vector Database Adapter Plugins (*Not Implemented — Not Relevant*):** Integrating non-GCP model providers or external managed vector servers is intentionally excluded because InteractiveRAG guarantees single-region Google Cloud data residency using **Vertex AI** over Google's private network and per-user **ChromaDB** snapshots stored in **Google Cloud Storage**.

---

## IV. [PERFORMANCE & COST OPTIMIZATION]

> *Splitting Performance & Cost Optimization into two dedicated layers—**1. Scalability & Elasticity** (how the platform separates workloads, scales automatically, reserves private subnet capacity, and parallelizes work) and **2. Resource Efficiency** (how it right-sizes compute, scales idle containers to zero, reuses warm caches, bounds memory usage, and cuts storage and logging waste)—keeps capacity scaling separate from cost control.*

### 1. Scalability & Elasticity

InteractiveRAG separates heavy PDF indexing from fast interactive chat and scales horizontally on demand across isolated microservices and private subnets:

- **1.1 Pillar 1 — Workload-Isolated Microservice Packaging (4 Packages Across 2 Backend Services)**
  - **Dedicated Heavy-Write Ingestion Service (`ingest-api`):** Handles only PDF uploads and health checks, running PDF text extraction, privacy redaction, and vector/keyword indexing on background worker threads so health checks remain instant during large uploads.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/ingest/routes.py`](src/ingest/routes.py) & [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py)*  
    — *Called in [`src/ingest/app.py`](src/ingest/app.py)*
  - **Unified Interactive Read, Management & Agent Service (`agent-api`):** Groups collection management, direct similarity search, privacy controls, and multi-turn AI chat into a single low-latency service so follow-up turns reuse warm local vector and keyword caches, share one query rate limiter, and coordinate full data erasure cleanly.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/agent/routes.py`](src/agent/routes.py), [`src/query/routes.py`](src/query/routes.py) & [`src/manage/routes.py`](src/manage/routes.py)*  
    — *Called in [`src/agent/app.py`](src/agent/app.py)*

- **1.2 Pillar 2 — Horizontal Autoscaling, Concurrency Tuning & VPC Subnet Headroom**
  - **Workload-Tuned Per-Container Concurrency Limits:** Each Cloud Run service sets a per-container concurrency limit matched to its workload—`4` concurrent uploads per container on `ingest-api`, `32` concurrent interactive requests per container on `agent-api`, and `80` concurrent requests on `frontend`.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*
  - **Service-Specific Horizontal Autoscaling Ceilings:** Cloud Run scales out automatically up to service-specific caps—up to `5` instances for `ingest-api` (`20` concurrent uploads), `10` instances for `agent-api` (`320` concurrent requests), and `5` instances for `frontend` (`400` concurrent requests).<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*
  - **Expanded `/24` Private VPC Subnets for Scale-Out Headroom:** Dedicated private subnets for ingestion (`10.10.1.0/24`) and agent workloads (`10.10.2.0/24`) each reserve `251` usable internal IP addresses for traffic spikes and rolling updates, paired with a dedicated `/28` private endpoint subnet (`10.10.3.0/28`).<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*  
    — *Called in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **1.3 Pillar 3 — Parallel Screening & Non-Blocking Telemetry/Audit Dispatch**
  - **Multi-Threaded Retrieval & Ingestion Privacy Screening:** Both pre-indexing page redaction and retrieval-time chunk safety screening process text concurrently across up to `8` worker threads per request while carrying request and trace context automatically.<br />
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*  
    — *Called in [`src/ingest/splitter.py`](src/ingest/splitter.py), [`src/query/service.py`](src/query/service.py) & [`src/agent/tools.py`](src/agent/tools.py)*
  - **Async Cloud Logging Queues & Per-Request Batched Trace Export:** Compliance audit and AI telemetry writers queue log entries into bounded `1,000`-item background queues flushed cleanly at shutdown rather than blocking user requests, while Cloud Trace exports all spans for a request in one batch at request completion.<br />
    — *Implemented in [`src/core/compliance/audit.py`](src/core/compliance/audit.py), [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py), [`src/core/observability/tracing.py`](src/core/observability/tracing.py) & [`src/core/app_factory.py`](src/core/app_factory.py)*

---

### 2. Resource Efficiency

Compute, memory, storage, and network bandwidth are tuned so idle services cost near zero while active requests reuse warm caches and avoid redundant data transfers:

- **2.1 Pillar 1 — Compute Right-Sizing & Scale-to-Zero Billing**
  - **Right-Sized CPU & Memory per Service:** Hardware allocations match each service's workload—`2 vCPU / 4 GiB` for memory-intensive PDF ingestion (`ingest-api`), `2 vCPU / 2 GiB` for interactive agent/search (`agent-api`), and `1 vCPU / 512 MiB` for serving static web assets (`frontend`).<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*
  - **Scale-to-Zero Idle Instance Elimination & Hybrid Uptime Probing:** All three services allow scaling down to `0` idle instances. Development and staging disable synthetic uptime probes for complete scale-to-zero savings; production probes only `frontend` and `agent-api` every `300s` from `3` checker regions (Iowa, Virginia, and Europe), leaving the heavier `4 GiB` `ingest-api` unprobed by default so it scales completely to zero between uploads.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf), [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*
  - **Request-Scoped CPU Billing & Startup CPU Boost:** Cloud Run throttles idle CPU between requests while granting extra CPU power during container cold starts, speeding up boot times without paying for oversized steady-state instances.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **2.2 Pillar 2 — Session Affinity & Warm In-Memory Cache Reuse**
  - **Session Affinity for Multi-Turn Conversations:** Sticky session routing on `agent-api` keeps follow-up chat turns on the same warm container to reuse cached vector and keyword indexes as well as active conversation memory—which automatically expires threads after `30` minutes of inactivity and purges stale threads if a user's workspace is erased.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Version-Checked Snapshot Downloads (`version.json`):** Before downloading database files from Cloud Storage, the backend compares a tiny `version.json` marker and skips transferring snapshots whenever the container's local copy is already current.<br />
    — *Implemented in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py)*  
    — *Called in [`src/core/storage/chroma.py`](src/core/storage/chroma.py)*

- **2.3 Pillar 3 — Bounded In-Memory Vector Cache Quotas & Eviction**
  - **Maximum Local Vector Cache Size Cap (512 MiB) & Active-User-Protected LRU Eviction:** Backend containers limit local tenant caches to `512 MiB` total and automatically evict the least-recently-used inactive users while pinning active readers and writers in memory.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*  
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py) & [`src/core/storage/paths.py`](src/core/storage/paths.py)*
  - **Minimum Free Container Memory Safety Floor (256 MiB):** Before syncing a user's files into container memory, the backend ensures at least `256 MiB` of free RAM remains, closing idle SQLite handles and evicting inactive user caches first to prevent out-of-memory crashes.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*  
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py) & [`src/core/storage/paths.py`](src/core/storage/paths.py)*

- **2.4 Pillar 4 — Storage & Network Cost Efficiency**
  - **Incremental MD5 Checksum File Uploads & Default-Off PDF Archiving:** Cloud Storage sync compares local MD5 file checksums against cloud metadata and uploads only modified files, while keeping raw PDF archiving turned off by default so redundant binaries are not stored.<br />
    — *Implemented in [`src/core/storage/gcs_sync.py`](src/core/storage/gcs_sync.py) & [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py)*
  - **Automated 7-Day Archived Object Version Cleanup:** Cloud Storage lifecycle rules automatically purge noncurrent object versions after `7` days or once `3` newer versions exist.<br />
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*
  - **Global Default Log-Bucket Exclusion (No Duplicate Log Billing):** Regional compliance audit, Load Balancer, and operational telemetry logs are explicitly excluded from Google Cloud's built-in global default log bucket so logs are never stored or billed twice.<br />
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf) & [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)*
  - **Frontend Gzip Compression & Long-Lived Static Asset Caching:** Nginx compresses text, JavaScript, and JSON assets with Gzip and sets `1`-year immutable browser caching headers on fingerprinted bundles while keeping runtime `/env-config.js` uncached.<br />
    — *Implemented in [`infra/docker/nginx.conf.template`](infra/docker/nginx.conf.template)*

> **Note on Unimplemented / Non-Relevant Pillars:**
> - **GPU Right-Sizing & Spot / Preemptible Compute Usage (*Not Implemented — Not Relevant*):** Managing GPU virtual machines or preemptible nodes is not relevant here because all AI inference (Gemini reasoning, embedding generation, and Model Armor safety screening) is offloaded to serverless, pay-per-use **Google Cloud Vertex AI** and **Model Armor** APIs while application services run on **Cloud Run**.

---

## V. [SECURITY, PRIVACY, AND COMPLIANCE]

### 1. Authentication & Authorization

Identity and access controls enforce least privilege across both cloud infrastructure permissions (custom minimal IAM roles and secret-free state) and user requests (Google Sign-In default, token revocation checks, verified-email/domain rules, and role-based access control):

- **1.1 Dedicated Service Accounts**
  - **Backend Runtime Service Account:** Dedicated identity attached strictly to the `ingest-api` and `agent-api` Cloud Run services rather than a shared default compute account.<br />
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Frontend Runtime Service Account:** Separate zero-privilege service account attached solely to the `frontend` service.<br />
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Deployment & Build Service Account:** Dedicated deployer identity used by Cloud Build and Terraform automation so operators never deploy with broad personal credentials.<br />
    — *Provisioned in [`Makefile`](Makefile)*
  - **Model Armor Managed Service Agent:** Google-managed service identity allowing Model Armor to invoke regional Cloud DLP redaction templates on the application's behalf.<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*

- **1.2 Identity & Access Management (IAM)**
  - **Declarative Role Bindings & Custom Identity Operator Role:** All cloud permissions are defined in Terraform, including a custom minimal role granting backend containers strictly the ability to check user revocation status and delete accounts during privacy erasure rather than full Identity Platform admin access.<br />
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*
  - **Uniform Bucket-Level Access & Public Access Prevention:** The Cloud Storage persistence bucket disables legacy object permissions (ACLs) and enforces strict public-access blocking.<br />
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*

- **1.3 Principle of Least Privilege**
  - **Zero-Privilege Frontend Service Account:** The frontend container identity carries zero GCP IAM permissions.<br />
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf)*
  - **Bucket-Scoped Backend Storage & Minimal Project Roles:** Backend containers can read and write objects solely inside the tenant persistence bucket (never the Terraform state bucket), paired with minimal project roles for Vertex AI, Model Armor, Cloud DLP, Cloud Logging, Cloud Monitoring, Cloud Trace, and user lookup/deletion.<br />
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf)*
  - **Deployer Separation of Duties:** The deployment service account receives KMS, IAM role management, and read-only Organization Policy viewer rights to run pre-deploy regional checks, while intentionally omitting Organization Policy admin access so deployments can verify—never weaken—company guardrails.<br />
    — *Provisioned in [`Makefile`](Makefile)*  
    — *Called in [`infra/scripts/check_region_policy.py`](infra/scripts/check_region_policy.py)*
  - **Non-Root Container Execution:** Backend Docker containers drop root privileges and run as an unprivileged operating-system user.<br />
    — *Implemented in [`infra/docker/Dockerfile.backend`](infra/docker/Dockerfile.backend)*

- **1.4 User Authentication, Revocation & RBAC Authorization**
  - **Google Sign-In Default & Hardened Identity Platform Setup:** User login defaults to Google Sign-In (`OAuth 2.0 / OIDC`) with email/password login off unless enabled, explicitly disables anonymous and phone sign-in, supports invite-only signup bans and optional custom verification hooks, and passes UI flags so disabled sign-in tabs never appear in the browser.<br />
    — *Provisioned in [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`frontend/src/firebase.js`](frontend/src/firebase.js) & [`frontend/src/AuthGate.jsx`](frontend/src/AuthGate.jsx)*
  - **Out-of-Band OAuth Secret Binding (Zero Secrets in Terraform State):** Running `make configure-oauth` reads Google OAuth client credentials from Secret Manager strictly in memory and configures Identity Platform directly, so Terraform never reads or stores plaintext OAuth secrets in state (enforced by the static policy gate).<br />
    — *Implemented in [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py), [`infra/terraform/migrations.tf`](infra/terraform/migrations.tf) & [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py)*
  - **Cryptographic Token Verification, Session Revocation & Outage Handling:** Protected endpoints require a bearer token in OpenAPI and hide local debug headers in cloud mode, verify token signatures and server-side session revocation on every request, return `HTTP 401` for invalid or revoked tokens, return `HTTP 403` for disabled accounts (avoiding client token-refresh loops), and fail safely with `HTTP 503` if authentication keys cannot be fetched.<br />
    — *Implemented in [`src/core/auth.py`](src/core/auth.py) & [`src/core/config.py`](src/core/config.py)*
  - **Verified Email, Domain Allowlists & Role-Based Access Control (RBAC):** Requires verified email addresses by default, supports optional email-domain allowlists, and enforces route-level roles—allowing `viewer`, `user`, and `admin` roles on read and chat endpoints while restricting uploads, collection deletions, and data erasure to `user` and `admin`, with an `HTTP 403` Access Denied banner in the web app.<br />
    — *Implemented in [`src/core/auth.py`](src/core/auth.py) & [`frontend/src/App.jsx`](frontend/src/App.jsx)*

- **1.5 API Key Scoping & Keyless Backend Credentials**
  - **Keyless Backend Service-to-Service Authentication:** Cloud Run containers authenticate to Google Cloud services automatically using short-lived Workload Identity tokens with zero static JSON key files.<br />
    — *Provisioned in [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Authorized-Domain & CORS Restrictions:** Browser authentication keys are restricted to authorized Load Balancer and frontend hostnames, paired with strict backend cross-origin allowlists.<br />
    — *Provisioned in [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

> **Note on Unimplemented / Intentional Scope Boundaries:**
> - **Cross-User Shared Workspaces (*Not Implemented — Intentional Scope Boundary*):** While role-based permissions (`viewer`, `user`, `admin`), verified-email enforcement, and domain allowlists are active, collections and chat threads remain strictly isolated per individual user (`users/{uid}/`) rather than shared across team workspaces.

---

### 2. Infrastructure & Network Security

External requests are scrubbed by Cloud Armor WAF at the Load Balancer edge and blocked from reaching Cloud Run directly, while backend containers run inside a zero-internet private VPC governed by default-deny firewalls, private Google API endpoints, Regional Private Service Connect, and optional VPC Service Controls:

<p align="center">
  <img src="docs/diagrams/network-waf-vpcsc-topology.svg" alt="Network Perimeter, Cloud Armor WAF, Zero-Internet VPC, Firewalls &amp; VPC-SC Topology" />
  <br />
  <em>Editable Draw.io source: <a href="docs/diagrams/network-waf-vpcsc-topology.drawio"><code>docs/diagrams/network-waf-vpcsc-topology.drawio</code></a></em>
</p>

- **2.1 Cloud Armor Edge WAF & Edge Cache Isolation**
  - **Cloud Armor WAF Policies on All Three Backend Services:** Two Web Application Firewall policies protect all three services against 9 OWASP attack categories (such as SQL injection, cross-site scripting, and remote code execution), enforce per-IP rate limiting (`HTTP 429`), apply standard JSON parsing, record verbose security logs, support optional adaptive DDoS protection, and include a narrow body-inspection exception on `/api/ingest` so binary PDF uploads succeed while headers and rate limits remain enforced.<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf) & [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*
  - **Disabled Edge Caching & Full Access Logging:** CDN edge caching is turned off and 100% of Load Balancer HTTP requests are logged across all three backend services.<br />
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*

- **2.2 Locked-Down Container Ingress**
  - **Blocking Direct Internet Access to Cloud Run URLs:** All three Cloud Run services restrict ingress strictly to the internal Load Balancer path, blocking direct internet traffic to raw `*.run.app` service URLs at Google's network edge.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **2.3 Segmented Zero-Internet VPC & Explicit Firewalls**
  - **Custom Zero-Internet VPC & Segmented Subnets:** The custom VPC removes the default internet route completely, places ingestion and agent containers into separate private `/24` subnets alongside a `/28` private endpoint subnet, forces 100% of container egress into the VPC under network tags, and supports optional VPC Flow Logs.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Explicit Default-Deny & Logged Allow VPC Firewalls:** Logged default-deny ingress and egress firewall rules override GCP's implicit allow-all outbound default and block lateral container-to-container movement, permitting tagged backend workloads to send HTTPS traffic (`TCP 443`) solely to Google's private API ranges and the local Model Armor private endpoint subnet.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*

- **2.4 Private Google Endpoints & Declarative VPC Service Controls (VPC-SC)**
  - **Restricted Private Google Endpoints with Narrow Signing-Key Route:** Backend Google Cloud API calls resolve privately to Google's restricted private endpoint (`restricted.googleapis.com`), paired with one narrow private route so backends can still fetch public Firebase token-signing certificates without internet access.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf)*
  - **Regional Private Service Connect & Toggleable VPC-SC Perimeter:** A Regional Private Service Connect endpoint and private DNS zone keep regional Model Armor calls on private VPC IPs, while an optional VPC Service Controls perimeter (defaulting to safe dry-run mode when enabled) wraps the project and sensitive data APIs against exfiltration.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*

---

### 3. Data Protection & Privacy

Data and credentials are protected throughout their lifecycle using encryption in transit and customer-managed Cloud KMS encryption at rest, four-tier data separation, default-off raw PDF archiving, and secret-free infrastructure state:

- **3.1 Encryption at Rest & in Transit**
  - **HTTPS/TLS Encryption & Automatic HTTP-to-HTTPS Redirect at the Edge:** External traffic uses a Google-managed TLS certificate on port `443` with automatic `301` HTTPS redirects on port `80`.<br />
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf)*
  - **Encrypted Private Backbone Traffic to Google Cloud APIs:** Backend service calls travel encrypted over TLS inside Google's private backbone via Private Google Access and Regional Private Service Connect.<br />
    — *Provisioned in [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*
  - **Regional Cloud KMS CMEK Encryption at Rest (`90`-Day Rotation):** The tenant persistence bucket in Cloud Storage is encrypted with a regional customer-managed Cloud KMS key that rotates automatically every `90` days (with a `30`-day recovery period before key deletion), while log buckets and Artifact Registry use regional Google-managed encryption.<br />
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*
  - **Ephemeral In-Memory Working Directories & Zero Raw Upload Retention by Default:** Temporary container storage uses volatile RAM-backed memory cleared per request, and raw PDF archiving to Cloud Storage defaults to off so unredacted PDF binaries are never retained in cloud storage unless explicitly enabled.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py), [`src/core/storage/locks.py`](src/core/storage/locks.py) & [`src/core/compliance/dsar.py`](src/core/compliance/dsar.py)*

- **3.2 Data Classification & Storage Segregation**
  - **Tier 1 — Restricted Tenant Content:** Redacted vector and keyword indexes, conversation threads, and optional opt-in PDF archives are segregated into per-user Cloud Storage folders (`users/{uid}/`) inside the KMS-encrypted bucket.<br />
    — *Provisioned in [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf)*  
    — *Implemented in [`src/core/storage/paths.py`](src/core/storage/paths.py) & [`src/agent/memory.py`](src/agent/memory.py)*
  - **Tier 2 — Confidential Credentials & Identity Material:** OAuth 2.0 client credentials stay exclusively in Secret Manager and Identity Platform—never inside Terraform state or container images.<br />
    — *Implemented in [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py) & [`infra/terraform/modules/auth/main.tf`](infra/terraform/modules/auth/main.tf)*
  - **Tier 3 — Regulated Compliance Audit Records (365-Day Retention):** Application audit trails, GCP Data Access Audit Logs (including Cloud KMS), and Load Balancer/WAF access logs are stored in a dedicated regional compliance log bucket with `365`-day default retention and an optional immutable write-once-read-many (WORM) lock.<br />
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf)*
  - **Tier 4 — Operational & AI Telemetry Diagnostics (30-Day Retention):** Operational logs and AI performance metrics live in a separate regional Cloud Logging bucket with `30`-day default retention.<br />
    — *Provisioned in [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)*

- **3.3 Secrets Management**
  - **In-Memory OAuth Sync & Secret-Free Terraform State:** Sensitive OAuth credentials reside in Secret Manager and are applied to Identity Platform strictly in memory by [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py) (`make configure-oauth`); static policy checks forbid Terraform from reading Secret Manager secret values so plaintext secrets never enter state files.<br />
    — *Implemented in [`infra/scripts/configure_google_idp.py`](infra/scripts/configure_google_idp.py) & [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py)*
  - **Git, Docker & Cloud Build Exclusions:** Local `.env` files, Terraform variable files, state backups, and credentials are excluded across Git, Docker, and Cloud Build ignore rules, while [`.env.example`](.env.example) provides non-secret templates.<br />
    — *Implemented in [`.gitignore`](.gitignore), [`.dockerignore`](.dockerignore), [`.gcloudignore`](.gcloudignore) & [`.env.example`](.env.example)*

> **Note on Unimplemented Pillars:**
> - **Application-Layer Per-Tenant Envelope Encryption & Automated Per-Document Sensitivity Tagging (*Not Implemented — Optional Future Enhancements*):** Regional Cloud KMS encryption (`90`-day rotation) already protects all tenant data at rest in Cloud Storage; adding per-user application-level encryption key wrapping or automated sensitivity labels at upload time remain optional future enhancements.

---

### 4. AI-Specific Security

Every user question, ingested PDF page, retrieved document passage, and AI answer passes through a multi-stage AI security and sensitive-data redaction pipeline:

- **4.1 Prompt Injection Mitigation & Retrieved-Chunk Quarantine**
  - **Front-Door Prompt Screening:** Before calling Gemini, incoming user questions are screened with Google Cloud Model Armor to block prompt injections, jailbreaks, and malicious links early.<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*  
    — *Called in [`src/agent/graph.py`](src/agent/graph.py)*
  - **Retrieved-Chunk Screening & Quarantine:** Passages retrieved from a user's collection are screened via Model Armor's prompt-sanitization API so indirect prompt injections, phishing links, or harmful passages hidden inside PDFs are actively quarantined and logged while safe chunks from the same search remain usable.<br />
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py)*  
    — *Called in [`src/query/service.py`](src/query/service.py) & [`src/agent/tools.py`](src/agent/tools.py)*
  - **XML Boundary Tagging & Safe Collection Naming:** Clean retrieved passages are escaped and wrapped inside explicit `<retrieved_chunk>` boundary tags under strict system instructions so untrusted PDF text cannot act as instructions, while collection names are restricted to safe alphanumeric characters, hyphens, and underscores (up to `64` characters).<br />
    — *Implemented in [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py)*  
    — *Called in [`src/agent/tools.py`](src/agent/tools.py) & [`src/agent/graph.py`](src/agent/graph.py)*

- **4.2 Model Access Controls**
  - **Curated Chat & Embedding Model Allowlists:** Every request is checked against server-configured allowlists of approved chat and embedding models (rejecting unapproved models with `HTTP 422`), and each collection stays locked to its original embedding model.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/config.py`](src/core/config.py) & [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py)*

- **4.3 Input & Ingestion Guardrails**
  - **Query Length, PDF Header Verification & Upload Ceilings:** Caps search and chat inputs at `4,000` characters, limits retrieved result counts between `1` and `50`, verifies genuine `%PDF-` file signatures, sanitizes filenames, blocks local server file-path inputs in cloud deployments (`HTTP 403`), and caps uploads at `20 MB` (`HTTP 413`), `10` files, and `1,000` chunks (`HTTP 400`).<br />
    — *Implemented in [`src/core/ai_security/guardrails.py`](src/core/ai_security/guardrails.py)*  
    — *Called in [`src/ingest/upload_parser.py`](src/ingest/upload_parser.py), [`src/query/schemas.py`](src/query/schemas.py) & [`src/agent/schemas.py`](src/agent/schemas.py)*

- **4.4 Three-Stage Sensitive Data Protection (Cloud DLP) & Output Sanitization**
  - **Pre-Embedding Page PII Redaction + Retrieval & Output Redaction:** Regional Cloud DLP templates mask emails, phone numbers, credit cards, Social Security numbers, bank IBANs, GCP API keys, and auth tokens across **three** stages—(1) extracted PDF page text before chunking or embedding, (2) retrieved search passages, and (3) final JSON and streaming responses—alongside generic sanitized `HTTP 500` server errors.<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py) & [`src/core/ai_security/safety.py`](src/core/ai_security/safety.py)*

- **4.5 Content Safety**
  - **Model Armor Responsible AI Filters & Refusal Fallbacks:** Screens incoming user prompts and outgoing AI answers across hate speech, harassment, sexually explicit, and dangerous content categories via Model Armor, substituting standardized safe refusal messages whenever content is blocked.<br />
    — *Provisioned in [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf)*<br />
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py) & [`src/core/ai_security/safety.py`](src/core/ai_security/safety.py)*<br />
    — *Called in [`src/agent/graph.py`](src/agent/graph.py)*

---

### 5. Compliance & Governance

Enterprise governance controls enforce single-region data residency, non-blocking hashed audit logs, full GDPR self-service export and deletion rights, EU AI Act transparency badges, and fail-closed safety policies:

- **5.1 Data Residency & Single-Region Pinning**
  - **Live Organization Policy Verification & Single-Region Validation:** Both local pre-deploy gates and Cloud Build verify live project Organization Policies before deploying, while Terraform rules and application startup checks reject global or multi-region locations across Cloud KMS, Cloud Storage, Cloud DLP, Model Armor, Private Service Connect, Cloud Run, and Vertex AI.<br />
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf), [`infra/terraform/modules/storage/main.tf`](infra/terraform/modules/storage/main.tf), [`infra/terraform/modules/security/main.tf`](infra/terraform/modules/security/main.tf), [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`infra/scripts/check_region_policy.py`](infra/scripts/check_region_policy.py) & [`src/core/compliance/residency.py`](src/core/compliance/residency.py)*

- **5.2 Privacy-Safe Async Audit Logging & GCP Data Access Logs**
  - **Non-Blocking Async Audit Stream (`interactiverag-audit-<env>`):** Audit logging hashes user questions with SHA-256 (recording character count without storing raw prompt text) and sends structured records through a `1,000`-item background queue with stdout fallback and clean shutdown flush—stored alongside Google Cloud Data Access Audit Logs (including Cloud KMS) and Load Balancer/WAF access logs in a `365`-day regional compliance bucket and excluded from the global default log bucket so records stay strictly inside the target region.<br />
    — *Provisioned in [`infra/terraform/modules/compliance/main.tf`](infra/terraform/modules/compliance/main.tf), [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/compliance/audit.py`](src/core/compliance/audit.py) & [`src/core/observability/logging.py`](src/core/observability/logging.py)*

- **5.3 Regulatory Compliance (GDPR Self-Service Rights & EU AI Act Art. 50 Provenance)**
  - **GDPR Art. 15 & Art. 17 Full Erasure (Identity Account Deletion + Cross-Instance Memory Invalidation):** Users can export a complete inventory of stored collections, archived files, and chat threads (`GET /compliance/my-data`), or permanently erase everything (`DELETE /compliance/my-data`). Erasure deletes all live and noncurrent Cloud Storage versions, local container caches, and user chat threads **first** before deleting the Identity Platform account **last**—keeping retries safe if a storage lock fails, flagging partial failures cleanly, invalidating stale threads across other warm server containers when a workspace ID changes, and expiring idle threads automatically after `30` minutes.<br />
    — *Implemented in [`src/core/compliance/dsar.py`](src/core/compliance/dsar.py), [`src/agent/memory.py`](src/agent/memory.py) & [`src/core/auth.py`](src/core/auth.py)*<br />
    — *Called in [`src/manage/compliance.py`](src/manage/compliance.py) & [`frontend/src/App.jsx`](frontend/src/App.jsx)*
  - **EU AI Act Art. 50 Provenance Metadata:** Attaches AI transparency metadata to every agent JSON response and live streaming completion event—shown in the web UI badge with the model used, processing region, citation count, DLP redaction status, and guardrail actions—while distinguishing retrieved-chunk quarantines from full response blocks so valid grounded answers from clean passages remain accurately labeled.<br />
    — *Implemented in [`src/core/compliance/provenance.py`](src/core/compliance/provenance.py) & [`src/core/compliance/state.py`](src/core/compliance/state.py)*<br />
    — *Called in [`src/agent/schemas.py`](src/agent/schemas.py), [`src/agent/routes.py`](src/agent/routes.py), [`src/agent/service.py`](src/agent/service.py) & [`frontend/src/App.jsx`](frontend/src/App.jsx)*

- **5.4 Policy Enforcement (Fail-Closed Screening, Rate Limits & Quotas)**
  - **Fail-Closed Screening, Per-User Sliding Windows & Collection Caps:** Cloud deployments fail closed (`HTTP 503`) if Model Armor screening is unreachable across ingestion, search, or chat; per-user sliding-window limits cap uploads (`10/min`) and queries (`30/min`, returning `HTTP 429` with `Retry-After`); users are capped at `20` collections (`HTTP 403`); and production Cloud Run services enforce deletion protection.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/ai_security/armor.py`](src/core/ai_security/armor.py) & [`src/core/compliance/policy.py`](src/core/compliance/policy.py)*

---

## VI. [RELIABILITY & RESILIENCE]

### 1. Observability

While compliance audit logging records *who* did *what* and *when* for regulatory accountability, observability tracks *how fast*, *at what token cost*, and *with what search and grounding quality* each request ran:

- **1.1 Structured Logging & Request Correlation**
  - **Dual-Mode Application Logging & Correlation Middleware:** Emits single-line JSON logs tagged with the request ID, Cloud Trace ID, active span ID, service name, and user ID—and automatically strips any accidental raw user query fields.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/context.py`](src/core/context.py), [`src/core/observability/logging.py`](src/core/observability/logging.py) & [`src/core/logger.py`](src/core/logger.py)*

- **1.2 Cloud Monitoring Metrics, Dashboard & Notification-Wired Alerting**
  - **Env-Scoped Log-Based Metrics & 12-Widget Service-Filtered Dashboard:** Extracts 10 environment-scoped metrics from telemetry logs (excluding those logs from the global default bucket to avoid duplicate storage billing) into a 12-widget Cloud Monitoring dashboard charting agent latency, time-to-first-token, model vs. retrieval latency, token usage, search similarity scores, ungrounded/blocked answers, ingestion throughput, and Cloud Run scaling/CPU/memory/concurrency—strictly filtered by service name so `dev` never pollutes `prod`.<br />
    — *Provisioned in [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf)*
  - **Alert Notification Channels & Non-Blocking Prod Check:** Wires email, Pub/Sub, or externally managed notification channels (keeping webhook tokens out of Terraform state) onto all 5 alert policies (high agent latency, container memory saturation, 5xx errors, uptime check failure, and fast error-budget burn) with runbook notes and a non-blocking Terraform warning if production alerts have zero channels configured.<br />
    — *Provisioned in [`infra/terraform/modules/observability/main.tf`](infra/terraform/modules/observability/main.tf) & [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*

- **1.3 Distributed Tracing & Batched Per-Request Cloud Trace Export**
  - **Hierarchical Spans & Cached Batched Export:** Records nested stage timings (storage sync, chunking, embedding, prompt screening, Gemini call, document retrieval, and response screening) using one reused Trace client with scrubbed attributes (up to 32 keys) and error metadata, uploading all spans in one batch when the request completes so Cloud Run's idle CPU throttling never interrupts trace export.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/modules/iam/main.tf`](infra/terraform/modules/iam/main.tf)*  
    — *Implemented in [`src/core/observability/tracing.py`](src/core/observability/tracing.py) & [`src/core/app_factory.py`](src/core/app_factory.py)*

- **1.4 AI-Specific Monitoring (Async Telemetry Dispatcher, Tokens & Quality)**
  - **Non-Blocking Async AI Telemetry (`interactiverag-telemetry-<env>`):** Tracks total turn latency, time-to-first-token, stage timings, multi-step Gemini token usage, retrieval similarity scores, quarantined chunk counts, citation counts, and grounding status via a bounded `1,000`-item background queue with immediate dispatch, structured stdout fallback, and clean shutdown flush.<br />
    — *Implemented in [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py) & [`src/core/observability/state.py`](src/core/observability/state.py)*

---

### 2. Graceful Degradation

The platform recovers cleanly from partial failures, lock contention, and runaway agent loops across fallback, retry, and timeout layers:

- **2.1 Fallback Strategies**
  - **Lexical-to-Dense Search, Bounded Agent Steps & Stream Error Recovery:** Falls back smoothly from persisted SQLite FTS5 / BM25 hybrid search to dense vector search if keyword matching returns zero hits or errors, infers missing legacy collection embedding models from vector dimensions, catches runaway multi-step agent loops (default `6`-step ceiling) with a polite prompt asking for clarification, and sends safe error events if a live response stream fails mid-turn.<br />
    — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py), [`src/core/storage/fts.py`](src/core/storage/fts.py), [`src/agent/service.py`](src/agent/service.py) & [`src/core/ai_security/safety.py`](src/core/ai_security/safety.py)*
  - **Queue Overflow & Cloud Logging Stdout Fallbacks:** When audit or telemetry queues saturate or Cloud Logging API calls fail, events fall back immediately to structured JSON lines on standard output; Cloud Trace failures log once cleanly without interrupting user requests.<br />
    — *Implemented in [`src/core/compliance/audit.py`](src/core/compliance/audit.py), [`src/core/observability/telemetry.py`](src/core/observability/telemetry.py) & [`src/core/observability/tracing.py`](src/core/observability/tracing.py)*
  - **Auth Error Isolation & DSAR Partial-Failure Recovery:** Separates disabled accounts (`HTTP 403`) and upstream authentication outages (`HTTP 503`) from expired/invalid tokens (`HTTP 401`) to stop browser token-refresh storms, and deletes Cloud Storage files and chat memory before Identity Platform accounts so storage lock failures remain safely retryable.<br />
    — *Implemented in [`src/core/auth.py`](src/core/auth.py) & [`src/core/compliance/dsar.py`](src/core/compliance/dsar.py)*

- **2.2 Retry Policies**
  - **Exponential Backoff with Random Jitter on Distributed Storage Locks:** Concurrent writers retry Cloud Storage write-lock acquisition using exponential backoff (`0.25s` up to `2.0s`) plus random jitter to avoid thundering-herd collisions.<br />
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py)*

- **2.3 Timeout Handling & Stale-Lock Crash Recovery**
  - **Bounded Lock Wait (`60s`), Stale Lock TTL (`300s`) & Service Request Timeouts:** Write-lock waits time out cleanly after `60s` (`HTTP 409`), abandoned locks from crashed containers recover automatically after `300s` (`5` minutes), and Cloud Run enforces `300s` request timeouts on backends and `60s` on `frontend`.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf) & [`infra/terraform/variables.tf`](infra/terraform/variables.tf)*  
    — *Implemented in [`src/core/storage/locks.py`](src/core/storage/locks.py)*

> **Note on Unimplemented Pillars:**
> - **Stateful Upstream Circuit Breakers & Automatic Cross-Model Failover (*Not Implemented — Relevant*):** While the platform uses fail-closed security gates, exponential backoff with jitter on storage locks, bounded request and lock timeouts with stale-lock recovery, and search fallbacks, adding stateful upstream circuit breakers and automatic failover between Gemini models remain relevant future enhancements.

---

### 3. Availability Design

High availability across serverless microservices combines explicit HTTP health checks, locked per-collection AI models, decoupled Cloud Storage state, hybrid production uptime probes, and error-budget Service Level Objectives:

- **3.1 Health Checks & Explicit Cloud Run Probes**
  - **Explicit Startup & Liveness Probes + Non-Blocking Health Endpoints:** Cloud Run configures HTTP startup and liveness health checks targeting lightweight health endpoints (`/health` on `ingest-api` and `agent-api`, `/healthz` on `frontend`), while PDF parsing, redaction, and indexing run on background worker threads so health checks stay responsive during large uploads.<br />
    — *Provisioned in [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/app_factory.py`](src/core/app_factory.py), [`src/ingest/routes.py`](src/ingest/routes.py) & [`infra/docker/nginx.conf.template`](infra/docker/nginx.conf.template)*  
    — *Verified in [`tests/test_availability.py`](tests/test_availability.py), [`tests/test_multi_tenant_api.py`](tests/test_multi_tenant_api.py) & [`tests/test_scalability_elasticity.py`](tests/test_scalability_elasticity.py)*

- **3.2 Model Consistency**
  - **Per-Collection Embedding Binding & Synchronized Catalogs:** Collections persist their bound embedding model in ChromaDB metadata (falling back to vector dimensions for legacy collections), approved chat and embedding model lists flow consistently from Terraform into backends, web config, and collection listings, and Gemini runs deterministically (`temperature = 0`) inside the pinned region.<br />
    — *Provisioned in [`infra/terraform/variables.tf`](infra/terraform/variables.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*  
    — *Implemented in [`src/core/storage/chroma.py`](src/core/storage/chroma.py), [`src/agent/graph.py`](src/agent/graph.py) & [`src/manage/collections.py`](src/manage/collections.py)*

- **3.3 Inter-Service Communication**
  - **Single-Origin Load Balancer Routing & Decoupled GCS State:** Browser requests share one HTTPS Load Balancer origin (`/api/ingest/*`, `/api/agent/*`, `/*`), while `ingest-api` and `agent-api` exchange collection updates asynchronously via atomic Cloud Storage snapshots (vector + FTS5 keyword indexes) and per-user write locks over Google's private internal network—correlated end-to-end by request and trace headers, with sticky sessions enabled on `agent-api`.<br />
    — *Provisioned in [`infra/terraform/modules/load_balancer/main.tf`](infra/terraform/modules/load_balancer/main.tf), [`infra/terraform/modules/network/main.tf`](infra/terraform/modules/network/main.tf) & [`infra/terraform/modules/cloud_run/main.tf`](infra/terraform/modules/cloud_run/main.tf)*

- **3.4 Hybrid Cloud Monitoring Uptime Checks**
  - **Prod-Only Hybrid HTTPS Probing (`frontend` + `agent-api`, 3 Checker Regions, `300s`):** Because periodic uptime checks from multiple regions keep Cloud Run instances warm inside Cloud Run's ~15-minute idle window, InteractiveRAG uses a **Hybrid Prod** probing design: uptime checks run only in production (disabled by default in development and staging for 100% scale-to-zero), probe `frontend` (`/healthz`) and `agent-api` (`/api/agent/health`) every `300s` from `3` regions (`Iowa`, `Virginia`, and `Europe`), and omit the heavy `4 GiB` `ingest-api` by default so ingestion containers scale cleanly to zero when idle.<br />
    — *Provisioned in [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf), [`infra/terraform/variables.tf`](infra/terraform/variables.tf) & [`infra/terraform/outputs.tf`](infra/terraform/outputs.tf)*<br />
    — *Verified in [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py) & [`tests/test_availability.py`](tests/test_availability.py)*
  - **Quorum-Based Multi-Region Uptime Alerting:** Uptime alert policies wait for failures across multiple checker regions over consecutive intervals (automatically scaled from the probe interval) before sending alerts to configured notification channels.<br />
    — *Provisioned in [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*

- **3.5 Declarative Cloud Monitoring SLOs**
  - **3 Custom Services, 4 Rolling 28-Day SLOs & Fast Burn-Rate Alerting:** Defines custom Cloud Monitoring services for `agent-api`, `ingest-api`, and `frontend`, anchored by 4 rolling 28-day Service Level Objectives (`agent-api` `99.5%` availability and `95.0%` of turns within `15,000 ms`, `ingest-api` `99.5%` availability, `frontend` `99.9%` availability) plus a fast error-budget burn alert (`14.4x` over `60` minutes) routed to configured notification channels.<br />
    — *Provisioned in [`infra/terraform/modules/availability/main.tf`](infra/terraform/modules/availability/main.tf)*  
    — *Verified in [`infra/scripts/check_static_policies.py`](infra/scripts/check_static_policies.py) & [`tests/test_availability.py`](tests/test_availability.py)*

- **3.6 SLI / SLO / Reference SLA Hierarchy**
  - **Defense-in-Depth Reliability Target Hierarchy:** Separates tighter internal SLO engineering targets from external Reference SLAs based on serial single-region Google Cloud service dependencies (~99.64% theoretical availability ceiling):

| Service | SLI (Measured Indicator) | Internal SLO Target (28-Day Rolling) | 28-Day Error Budget | Burn-Rate / Probe Alerting | Reference External SLA |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`frontend`** (React SPA + Nginx) | Share of successful (non-`5xx`) HTTP responses + `/healthz` HTTPS probe (`prod`) | **99.9%** (`0.999`) | 0.1% (~40.3 min / 28d) | Fast burn (`60m > 14.4x`) + 3-region `/healthz` probe | **99.5%** (~201.6 min / 28d) |
| **`agent-api`** (Availability) | Share of successful (non-`5xx`) HTTP responses + `/api/agent/health` HTTPS probe (`prod`) | **99.5%** (`0.995`) | 0.5% (~201.6 min / 28d) | Fast burn (`60m > 14.4x`) + 3-region `/api/agent/health` probe | **99.0%** (~403.2 min / 28d) |
| **`agent-api`** (Turn Latency) | Share of chat turns finishing in `<= 15,000 ms` | **95.0%** (`0.95`) | 5.0% of turns | p95 turn latency > `15,000 ms` for `5 min` | **Best-Effort** (non-contractual UX target) |
| **`ingest-api`** (Availability) | Share of successful (non-`5xx`) HTTP responses; scales to zero when idle (optional `/api/ingest/health` probe) | **99.5%** (`0.995`) | 0.5% (~201.6 min / 28d) | Fast burn (`60m > 14.4x`) + Cloud Run health probes | **99.0%** (~403.2 min / 28d) |

> **Note on Unimplemented / Intentional Scope Boundaries:**
> - **Deep Dependency Readiness Checks (*Intentionally Excluded*):** Explicit startup and liveness health probes targeting `/health` and `/healthz` run on all three Cloud Run services; lightweight container health checks are intentionally preferred over deep dependency checks so brief Cloud Storage or Vertex AI hiccups never cause container restart loops.
> - **Multi-Region Active-Active Failover (*Not Implemented — Intentional Trade-Off*):** The platform is pinned to one concrete GCP region to guarantee strict single-region data residency, relying on Google Cloud's built-in multi-zone redundancy across Cloud Run and regional Cloud Storage rather than cross-region replication.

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
