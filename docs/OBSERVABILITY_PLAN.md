# Observability & AI Monitoring Plan (Structured Logging, Env-Scoped Metrics, Batched Cloud Trace & Async Telemetry)

This document outlines the architecture and implementation plan for the fifth defense-in-depth layer of **InteractiveRAG**: **Observability & AI Monitoring**.

While earlier layers secure cloud deployment, private networking, AI prompts/outputs, and regulatory compliance, this layer gives operators clear visibility into how the system and its AI models perform in real time. Whereas compliance audit logging records **who** performed **what** action and **when** for legal accountability, observability answers **how fast**, **at what token cost**, and **with what retrieval, chunk-quarantine, and grounding quality** each request executed—without blocking user requests on synchronous logging or tracing RPCs.

---

## 📑 Outline

- [1. Target Architecture (Before vs. After)](#1-target-architecture-before-vs-after)
- [2. Scope Boundaries (What We Implement vs. Exclude)](#2-scope-boundaries-what-we-implement-vs-exclude)
- [3. Key Design Decisions (In Plain English)](#3-key-design-decisions-in-plain-english)
  - [3.1 Separating Shared Request Context, Async Audit Logs, and Async Observability Telemetry](#31-separating-shared-request-context-async-audit-logs-and-async-observability-telemetry)
  - [3.2 Why We Need Both `request_id` and `trace_id` (Plus `span_id`)](#32-why-we-need-both-request_id-and-trace_id-plus-span_id)
  - [3.3 Dual-Mode Logging & Non-Blocking Telemetry Dispatch](#33-dual-mode-logging--non-blocking-telemetry-dispatch)
  - [3.4 Cached Batched Cloud Trace Export (`batch_write_spans`)](#34-cached-batched-cloud-trace-export-batch_write_spans)
  - [3.5 Env-Scoped Log Metrics, Service-Filtered Dashboard & Notification-Wired Alerts](#35-env-scoped-log-metrics-service-filtered-dashboard--notification-wired-alerts)
  - [3.6 AI-Specific Monitoring: Stage Latency, Token Usage, Quarantine & Grounding Quality](#36-ai-specific-monitoring-stage-latency-token-usage-quarantine--grounding-quality)
- [4. Request Trace & Telemetry Sequence Diagram](#4-request-trace--telemetry-sequence-diagram)
- [5. Step-by-Step Implementation Phases](#5-step-by-step-implementation-phases)
  - [Phase 1: Core Context Refactoring & Package Separation (`src/core/context.py`, `compliance/state.py`, `observability/state.py`)](#phase-1-core-context-refactoring--package-separation-srccorecontextpy-compliancestatepy-observabilitystatepy)
  - [Phase 2: Structured JSON Application Logging & Trace Correlation (`src/core/observability/logging.py` & `src/core/logger.py`)](#phase-2-structured-json-application-logging--trace-correlation-srccoreobservabilityloggingpy--srccoreloggerpy)
  - [Phase 3: Cached Batched Cloud Trace & Per-Stage Span Instrumentation (`src/core/observability/tracing.py`, `app_factory.py`)](#phase-3-cached-batched-cloud-trace--per-stage-span-instrumentation-srccoreobservabilitytracingpy-app_factorypy)
  - [Phase 4: Async AI Telemetry Dispatcher & Quality Signals (`src/core/observability/telemetry.py`, `src/`)](#phase-4-async-ai-telemetry-dispatcher--quality-signals-srccoreobservabilitytelemetrypy-src)
  - [Phase 5: Env-Scoped Observability Module, Notification Channels, Tests & Docs (`modules/observability`, `tests/test_observability.py`)](#phase-5-env-scoped-observability-module-notification-channels-tests--docs-modulesobservability-teststest_observabilitypy)
- [6. Observability & AI Monitoring Verification Playbook](#6-observability--ai-monitoring-verification-playbook)

---

It is organized around four pillars:

1. **Structured Logging** — Formats application logs in cloud deployments as single-line, machine-readable JSON records rather than plain colored text. Every log message is automatically tagged with the active request ID, Google Cloud trace ID, active span ID, service name, and source code location, and stored inside a dedicated single-region log bucket while keeping readable colored logs locally.
2. **Env-Scoped Metrics, Dashboard & Notification-Wired Alerts** — Tracks numerical performance and reliability indicators (`p50`, `p95`, token usage, ungrounded counts, chunk throughput, and Cloud Run scaling) using 10 environment-scoped `google_logging_metric` resources (`<app>-<env>/<metric>`), a 12-widget service-filtered **Google Cloud Monitoring** dashboard, and alert policies wired to **Notification Channels** (`email`, `pubsub`, or external IDs).
3. **Cached Batched Distributed Tracing** — Breaks down every upload, search, and chat request into hierarchical child spans exported once at request completion via a thread-safe cached `TraceServiceClient` (`batch_write_spans` in `_RequestSpanFlushMiddleware`), eliminating per-span gRPC channel churn and Cloud Run `cpu_idle = true` stalling.
4. **Non-Blocking AI-Specific Monitoring** — Captures total turn latency, streaming TTFT, per-stage millisecond breakdowns, multi-step Gemini tokens, retrieval similarity scores, quarantined chunk counts (`quarantined_chunks`), and citation grounding, publishing them via a bounded async `queue.Queue` dispatcher to `interactiverag-telemetry-<env>` with lifespan shutdown flushing and stdout fallback.

---

## 1. Target Architecture (Before vs. After)

### Before
- **Synchronous Per-Span Cloud Trace & Missing Client Dependency:** `_export_span_to_cloud_trace()` instantiated a fresh `TraceServiceClient()` and called synchronous `create_span()` per span (4–10+ gRPC channel creations per request), dropped span attributes and error statuses, and silently failed because `google-cloud-trace` was missing from `requirements.txt`.
- **Synchronous Cloud Logging & Unscoped Metric Collisions:** `emit_telemetry_event()` blocked the request thread calling `log_struct()`, `google_logging_metric` and `interactiverag-telemetry` names omitted `${var.environment}` (colliding across `dev`/`staging`/`prod` in shared projects), dashboard/alert Cloud Run filters lacked `service_name` scoping, and all alert policies had `notification_channels = []`.

### After
- **Cached Batched Cloud Trace Export (`batch_write_spans`):** `google-cloud-trace>=1.14.0` is pinned in `requirements.txt`. A thread-safe cached `TraceServiceClient` (`_get_trace_client()`) exports all spans collected on `RequestContext` in a single `batch_write_spans()` call inside `_RequestSpanFlushMiddleware` while request CPU is active (`cpu_idle = true` safe), carrying scrubbed attributes (`<= 32` keys) and error `status` payloads, with a `unittest`/`pytest` guard disabling live exports offline.
- **Bounded Async Telemetry Queue + Lifespan Flush:** `emit_telemetry_event()` enqueues payloads into a bounded FIFO queue (`TELEMETRY_QUEUE_MAXSIZE=1000`, `TELEMETRY_BATCH_MAX_SIZE=50`), drains with 0 ms linger, publishes via `log_struct()`/`batch()`, flushes on FastAPI `_app_lifespan` shutdown, falls back immediately to `TELEMETRY_EVENT <json>` stdout on overflow or publish error, and tracks `quarantined_chunks`.
- **Env-Scoped Modular Observability & Alert Notification Channels:** `infra/terraform/modules/observability/main.tf` namespaces the sink (`interactiverag-telemetry-${var.environment}`), all 10 `google_logging_metric` names (`${var.app_name}-${var.environment}/<metric>`), and Cloud Run dashboard/alert filters (`cloud_run_service_filter`), provisions `email` and `pubsub` notification channels (plus external `alert_notification_channel_ids`), adds a non-blocking `check "prod_alert_notification_channels"` warning, and wires `notification_channels` + `documentation` onto all alert policies.

---

## 2. Scope Boundaries (What We Implement vs. Exclude)

To keep the observability layer lightweight, privacy-safe, and compatible with our zero-internet VPC architecture, the table below summarizes what is implemented and what is intentionally excluded.

| Observability Pillar | In Scope (Implemented) | Out of Scope (Intentionally Excluded) |
| :--- | :--- | :--- |
| **1. Structured Logging** | • Single-line JSON operational logs on Cloud Run enriched with request ID, trace ID, active span ID, user ID, service name, and source file/line<br>• Neutral shared request context (`src/core/context.py`) + query scrubbing<br>• Dedicated regional Cloud Logging bucket (`var.region`, `30`-day default) storing env-scoped telemetry & service logs | • Exporting logs to external third-party SaaS platforms (Datadog, Splunk, New Relic) requiring public internet egress |
| **2. Metrics & Alerting** | • 10 env-scoped `google_logging_metric` extractors + unified 12-widget service-filtered dashboard<br>• Notification Channels (`email`, `pubsub`, external IDs) wired to all 5 observability/availability alert policies + non-blocking `prod` `check` warning | • Running standalone Prometheus or Grafana servers inside the VPC<br>• Exposing a custom REST metrics endpoint (`GET /observability/metrics`) |
| **3. Distributed Tracing** | • Hierarchical span tracking across GCS sync, chunking, embedding, Model Armor guards, retrieval, and Gemini calls<br>• Thread-safe cached `TraceServiceClient` + single per-request `batch_write_spans()` flush with scrubbed attributes & error status | • Browser-side OpenTelemetry JS instrumentation in React<br>• Surfacing internal trace spans or latency breakdowns as UI badges |
| **4. AI-Specific Monitoring** | • Bounded async `queue.Queue` telemetry dispatcher (`interactiverag-telemetry-<env>`) with lifespan flush & stdout fallback<br>• Latency (`total_latency_ms`, `ttft_ms`, `stage_latency_ms`), multi-step Gemini tokens, retrieval similarity scores, `quarantined_chunks`, citation counts & `grounded` | • Secondary "LLM-as-a-Judge" model calls on live user traffic<br>• Displaying token or latency telemetry badges in the frontend chat UI |

---

## 3. Key Design Decisions (In Plain English)

### 3.1 Separating Shared Request Context, Async Audit Logs, and Async Observability Telemetry
- **One Neutral Request Context for the Whole Backend:** Every HTTP request carries correlation identifiers (`X-Request-Id`, `X-Cloud-Trace-Context`, authenticated `uid`) in `src/core/context.py`, allowing `src/core/compliance/state.py` and `src/core/observability/state.py` to stay cleanly decoupled.
- **Separate Environment-Scoped Log Streams:**
  1. **Compliance Audit Stream (`interactiverag-audit-<env>`):** Records *who* did *what* and *when* into the 365-day regional compliance bucket.
  2. **AI & Performance Telemetry Stream (`interactiverag-telemetry-<env>`):** Emits one structured summary record per completed request containing stage latencies, token counts, retrieval similarity scores, and `quarantined_chunks` into the 30-day regional observability bucket.
  3. **Structured Operational Logs (`stdout` / `stderr`):** Records day-to-day application events, warnings, and errors as single-line JSON scoped per Cloud Run service.

### 3.2 Why We Need Both `request_id` and `trace_id` (Plus `span_id`)
- **`request_id` (`X-Request-Id`):** Application-level correlation header echoed on HTTP responses and EU AI Act `compliance` payloads.
- **`trace_id` (`X-Cloud-Trace-Context`):** 32-character hex ID injected by the Google Cloud Load Balancer and shared natively across Load Balancer logs, Cloud Armor WAF logs, Cloud Run logs, Python JSON logs (`logging.googleapis.com/trace`), and Cloud Trace waterfalls.
- **`span_id`:** 16-character hex identifier linking parent/child spans (`gcs_sync`, `input_guard`, `model_call`, `retriever_tool`, `output_guard`) to show exact millisecond breakdowns inside a single trace.

### 3.3 Dual-Mode Logging & Non-Blocking Telemetry Dispatch
- **Zero-Overhead Structured Logs Locally & in Cloud Run:** Cloud Run emits single-line GCP JSON (`GCPJsonFormatter` + `RequestContextLogFilter`) while local terminal runs keep color-coded `coloredlogs`.
- **Bounded Async Queue Safe Under `cpu_idle = true`:** `emit_telemetry_event()` runs synchronous test listeners on the caller thread, then queues the record onto a bounded FIFO `queue.Queue` (`TELEMETRY_QUEUE_MAXSIZE=1000`, `TELEMETRY_BATCH_MAX_SIZE=50`). A background daemon thread wakes immediately with **0 ms linger** so Cloud Logging writes execute while request CPU is active, flushes cleanly on FastAPI `_app_lifespan` shutdown, and falls back immediately to `TELEMETRY_EVENT <json>` stdout if the queue overflows or Cloud Logging fails.

### 3.4 Cached Batched Cloud Trace Export (`batch_write_spans`)
- **Why Single Per-Request `batch_write_spans` Replaced Per-Span `create_span`:** Creating a new gRPC `TraceServiceClient` per span leaked file descriptors and blocked requests 6–10× per agent turn, while background timer flushers risk stalling when Cloud Run throttles CPU between requests (`cpu_idle = true`). Instead, `start_span()` records completed spans in `RequestContext`, and `_RequestSpanFlushMiddleware` in `src/core/app_factory.py` calls `flush_request_spans()` once at request completion using a single cached `TraceServiceClient` (`client.batch_write_spans`), exporting scrubbed attributes (`<= 32` keys) and error `status` fields without blocking mid-turn.

### 3.5 Env-Scoped Log Metrics, Service-Filtered Dashboard & Notification-Wired Alerts
- **Zero Collisions Across `dev` / `staging` / `prod`:** All 10 `google_logging_metric` names are prefixed with `${var.app_name}-${var.environment}/`, dashboard widgets 8–12 filter strictly by `cloud_run_service_filter`, and alert policies wire `google_monitoring_notification_channel` (`email` + optional `pubsub` + external `alert_notification_channel_ids`) alongside markdown `documentation` and a non-blocking `check "prod_alert_notification_channels"` warning if no channels are set in `prod`.

### 3.6 AI-Specific Monitoring: Stage Latency, Token Usage, Quarantine & Grounding Quality
- **Turn Latency, Streaming TTFT, Tokens & Quarantine Signals:** Every turn records `total_latency_ms`, `ttft_ms`, per-stage timings, cumulative Gemini tokens (`input_tokens`, `output_tokens`, `total_tokens`, `llm_calls`), retrieval similarity scores (`top_similarity_score`, `mean_similarity_score`), `quarantined_chunks` (chunks dropped by Model Armor `sanitize_user_prompt` screening), `citation_count`, and `grounded`.

---

## 4. Request Trace & Telemetry Sequence Diagram

<p align="center">
  <img src="diagrams/auth-request-sequence.svg" alt="Zero-Trust Auth &amp; Hardened Agentic RAG Request Sequence" />
  <br />
  <em>Editable Draw.io source: <a href="diagrams/auth-request-sequence.drawio"><code>docs/diagrams/auth-request-sequence.drawio</code></a></em>
</p>

---

## 5. Step-by-Step Implementation Phases

### Phase 1: Core Context Refactoring & Package Separation (`src/core/context.py`, `compliance/state.py`, `observability/state.py`)
**Goal:** Isolate generic correlation state in `src/core/context.py` and maintain clean compliance and observability state modules.

- [x] **Neutral Correlation & Dedicated State Accumulators:**
  - `src/core/context.py`: `RequestContext` and `RequestCorrelationMiddleware`.
  - `src/core/compliance/state.py`: Guardrail and retrieved-chunk state helpers.
  - `src/core/observability/state.py`: `get_elapsed_latency_ms`, `record_ttft`, `record_token_usage`, `record_retrieval_scores`, `record_tool_call`, `record_quarantined_chunks`, `get_quarantined_chunks_count`, `record_span`, `get_recorded_spans`, `get_stage_latency_ms`.

---

### Phase 2: Structured JSON Application Logging & Trace Correlation (`src/core/observability/logging.py` & `src/core/logger.py`)
**Goal:** Emit single-line GCP-structured JSON operational logs on `stdout` in Cloud Run while preserving `coloredlogs` locally.

- [x] **Correlation Filter & Structured JSON Formatter (`src/core/observability/logging.py`, `src/core/logger.py`, `src/core/config.py`):**
  - Implement `RequestContextLogFilter` (attaching correlation fields and scrubbing queries) and `GCPJsonFormatter` (`severity`, `message`, `timestamp`, `logging.googleapis.com/trace`, `logging.googleapis.com/spanId`, `logging.googleapis.com/sourceLocation`), controlled by `is_structured_logging_enabled()`.

---

### Phase 3: Cached Batched Cloud Trace & Per-Stage Span Instrumentation (`src/core/observability/tracing.py`, `app_factory.py`)
**Goal:** Time hierarchical pipeline spans and export them once per request via a cached `TraceServiceClient`.

- [x] **Cached Client & Batched Span Flush (`src/core/observability/tracing.py`, `src/core/app_factory.py`, `src/core/config.py`, `requirements.txt`):**
  - Pin `google-cloud-trace>=1.14.0` in `requirements.txt` and disable live Cloud Trace exports automatically under `unittest`/`pytest` in `is_cloud_trace_enabled()`.
  - Implement `_get_trace_client()`, `reset_trace_client()`, `_build_span_attributes()`, `_build_error_status()`, and `flush_request_spans()` (`batch_write_spans`), wired into `_RequestSpanFlushMiddleware` in `src/core/app_factory.py`.
- [x] **Pipeline Instrumentation (`src/`):**
  - Instrument `gcs_sync`, `chunking`, `embedding`, `input_guard`, `llm`, `retrieval` (incl. `quarantined_chunks` attribute), and `output_guard`.

---

### Phase 4: Async AI Telemetry Dispatcher & Quality Signals (`src/core/observability/telemetry.py`, `src/`)
**Goal:** Capture latency, tokens, similarity scores, quarantined chunks, and grounding signals and publish asynchronously to `interactiverag-telemetry-<env>`.

- [x] **Bounded Async Telemetry Dispatcher (`src/core/observability/telemetry.py`, `src/core/app_factory.py`):**
  - Implement `_TelemetryDispatcherState` (`queue.Queue`, 0 ms linger drain, `log_struct`/`batch`, `TELEMETRY_EVENT` stdout fallback), `flush_telemetry_events()`, `shutdown_telemetry_dispatcher()` (called in `_app_lifespan` & `atexit`), and `quarantined_chunks` reporting in `src/query/routes.py`, `src/agent/tools.py`, and `src/agent/service.py`.

---

### Phase 5: Env-Scoped Observability Module, Notification Channels, Tests & Docs (`modules/observability`, `tests/test_observability.py`)
**Goal:** Provision regional env-scoped observability infrastructure, notification channels, and comprehensive offline tests.

- [x] **Modular Terraform Observability Infrastructure (`infra/terraform/modules/observability/main.tf`, `apis.tf`, `modules/iam/main.tf`, `modules/cloud_run/main.tf`, `outputs.tf`):**
  - **`apis.tf` & `modules/iam/main.tf`:** Enable `monitoring.googleapis.com` and `cloudtrace.googleapis.com`; grant `roles/monitoring.metricWriter` and `roles/cloudtrace.agent` to `backend_sa`.
  - **`modules/cloud_run/main.tf`:** Inject env-scoped `TELEMETRY_LOG_NAME = "interactiverag-telemetry-${var.environment}"`, `STRUCTURED_LOGGING = "true"`, and `CLOUD_TRACE_ENABLED = "true"`.
  - **`modules/observability/main.tf`:** Provision regional `observability_telemetry` bucket, env-scoped `observability_sink`, all 10 env-scoped `google_logging_metric` resources (`${var.app_name}-${var.environment}/<metric>`: `agent_turn_latency_ms`, `agent_ttft_ms`, `agent_llm_stage_latency_ms`, `agent_retrieval_stage_latency_ms`, `agent_input_tokens`, `agent_output_tokens`, `agent_total_tokens`, `retrieval_mean_similarity_score`, `agent_ungrounded_answers`, `ingest_chunks_added`), unified 12-widget service-filtered dashboard, `email` & `pubsub` notification channels, non-blocking `check "prod_alert_notification_channels"`, and notification-wired alert policies (`agent_high_latency_alert`, `cloud_run_memory_saturation_alert`, `cloud_run_5xx_error_rate_alert`).
- [x] **Automated Offline Test Suite (`tests/test_observability.py` & `tests/helpers.py`):**
  - Verify `src/core/context.py`, JSON log formatting (`os.path.basename(__file__)`), span hierarchies, singleton `TraceServiceClient` reuse, `reset_trace_client()`, `batch_write_spans`, async telemetry queue (`flush_telemetry_events()`, overflow/error fallback, shutdown), notification channels, and env-scoped modular Terraform HCL.

---

## 6. Observability & AI Monitoring Verification Playbook

### 1. Run the Automated Offline Test Suite
Run the observability test suite (or the full discoverable test suite) completely offline without requiring live cloud credentials:

```bash
# Run the dedicated Observability & AI Monitoring test suite
.venv/bin/python -m unittest tests.test_observability -v

# Run all discoverable offline suites together (also executed in Cloud Build CI)
make test
# Or directly:
.venv/bin/python -m unittest discover -s tests -v
```

### 2. Live API Verification Commands

```bash
# Send an Agentic RAG request with both X-Request-Id and X-Cloud-Trace-Context
curl -i -X POST "${AGENT_URL}/agent" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -H "X-Request-Id: req-obs-demo-001" \
  -H "X-Cloud-Trace-Context: 105445aa7843bc8bf206b12000100000/1;o=1" \
  -H "Content-Type: application/json" \
  -d '{"query": "Summarize the key findings.", "collection_name": "financial_reports", "stream": false}'
# Expect:
# - HTTP response echoes `X-Request-Id: req-obs-demo-001`
# - Spans are flushed once via `batch_write_spans()` to Google Cloud Trace
# - A structured `agent.query` record is written asynchronously to `interactiverag-telemetry-${ENV}` with:
#   {
#     "event_type": "agent.query", "model_name": "gemini-2.5-flash", "region": "us-central1",
#     "total_latency_ms": 1840.5,
#     "stage_latency_ms": {"input_guard_ms": 95.2, "llm_ms": 1310.4, "retrieval_ms": 340.1, "output_guard_ms": 94.8},
#     "input_tokens": 1420, "output_tokens": 215, "total_tokens": 1635, "llm_calls": 2,
#     "tool_calls_count": 1, "retrieved_chunks": 5, "quarantined_chunks": 0,
#     "top_similarity_score": 0.87, "mean_similarity_score": 0.79,
#     "citation_count": 3, "grounded": true,
#     "request_id": "req-obs-demo-001", "trace_id": "105445aa7843bc8bf206b12000100000"
#   }
```

### 3. Inspect Logs, Traces & Metrics in Google Cloud Console
Open **Google Cloud Console → Logging → Logs Explorer** or **Cloud Trace** for your project and use these filters (replacing `${ENV}` with your environment such as `prod`):

```text
# 1. View AI & Performance Telemetry Events (stage latencies, token usage, similarity scores, quarantined_chunks, spans)
logName="projects/${PROJECT_ID}/logs/interactiverag-telemetry-${ENV}"

# 2. View Structured Cloud Run Operational Logs (stdout / stderr)
resource.type="cloud_run_revision" AND logName="projects/${PROJECT_ID}/logs/run.googleapis.com%2Fstdout"

# 3. View Regulatory Compliance & Security Audit Events (365-day regional compliance archive)
logName="projects/${PROJECT_ID}/logs/interactiverag-audit-${ENV}"

# 4. View the complete lifecycle of a single request across Load Balancer + Cloud Run + App Logs by Trace ID
trace="projects/${PROJECT_ID}/traces/105445aa7843bc8bf206b12000100000"

# 5. Find slow AI turns (> 3000ms) or high token turns (> 4000 tokens)
logName="projects/${PROJECT_ID}/logs/interactiverag-telemetry-${ENV}" AND (jsonPayload.total_latency_ms > 3000 OR jsonPayload.total_tokens > 4000)

# 6. Monitor ungrounded answers or quarantined retrieval chunks
logName="projects/${PROJECT_ID}/logs/interactiverag-telemetry-${ENV}" AND (jsonPayload.grounded=false OR jsonPayload.quarantined_chunks > 0)
```
