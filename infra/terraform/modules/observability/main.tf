# ==============================================================================
# Observability Module — Regional Bucket, Env-Scoped Sink, `_Default` Exclusion,
# Metrics, Dashboard, Notification Channels & Alert Policies
# ==============================================================================

locals {
  observability_bucket_id  = "${var.app_name}-observability-${var.environment}"
  telemetry_log_id         = "interactiverag-telemetry-${var.environment}"
  telemetry_log_full_name  = "projects/${var.project_id}/logs/${local.telemetry_log_id}"
  metric_prefix            = "${var.app_name}-${var.environment}"
  cloud_run_service_filter = "(resource.label.service_name=\"${var.ingest_service_name}\" OR resource.label.service_name=\"${var.agent_service_name}\" OR resource.label.service_name=\"${var.frontend_service_name}\")"

  # Cloud Logging uses plural `resource.labels.*` (unlike Cloud Monitoring's singular `resource.label.*`).
  cloud_run_log_service_filter = "(resource.labels.service_name=\"${var.ingest_service_name}\" OR resource.labels.service_name=\"${var.agent_service_name}\" OR resource.labels.service_name=\"${var.frontend_service_name}\")"

  alert_notification_channel_ids = distinct(concat(
    [for c in google_monitoring_notification_channel.email : c.name],
    [for c in google_monitoring_notification_channel.pubsub : c.name],
    var.alert_notification_channel_ids,
  ))
}

# ==============================================================================
# 1. Dedicated Regional Cloud Logging Observability & Telemetry Bucket
# ==============================================================================

resource "google_logging_project_bucket_config" "observability_telemetry" {
  project          = var.project_id
  location         = var.region
  bucket_id        = local.observability_bucket_id
  retention_days   = var.observability_log_retention_days
  enable_analytics = true
  description      = "Regional observability and AI telemetry log bucket for InteractiveRAG (${var.environment})."

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "Observability log bucket must reside in a concrete single GCP region (never 'global' or a multi-region)."
    }

    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# ==============================================================================
# 2. Environment-Scoped Observability & Telemetry Log Sink & `_Default` Exclusion
# ==============================================================================

resource "google_logging_project_sink" "observability_sink" {
  project     = var.project_id
  name        = "${var.app_name}-observability-sink-${var.environment}"
  description = "Routes InteractiveRAG (${var.environment}) AI telemetry and service Cloud Run logs into the regional observability bucket."
  destination = "logging.googleapis.com/projects/${var.project_id}/locations/${var.region}/buckets/${google_logging_project_bucket_config.observability_telemetry.bucket_id}"
  filter      = "logName=\"${local.telemetry_log_full_name}\" OR (resource.type=\"cloud_run_revision\" AND ${local.cloud_run_log_service_filter} AND (logName=\"projects/${var.project_id}/logs/run.googleapis.com%2Fstdout\" OR logName=\"projects/${var.project_id}/logs/run.googleapis.com%2Fstderr\"))"

  depends_on = [
    google_logging_project_bucket_config.observability_telemetry,
  ]
}

# Excludes the same telemetry and Cloud Run container streams from the built-in global
# `_Default` sink so they are stored strictly in `var.region` without 2x ingestion billing.
# Project-scoped user-defined `google_logging_metric` resources evaluate before sink
# exclusions and remain unaffected.
resource "google_logging_project_exclusion" "exclude_observability_from_default" {
  project     = var.project_id
  name        = "${var.app_name}-exclude-observability-default-${var.environment}"
  description = "Prevents duplicating InteractiveRAG telemetry and Cloud Run stdout/stderr logs into the global _Default bucket."
  filter      = google_logging_project_sink.observability_sink.filter
}

# ==============================================================================
# 3. Environment-Scoped Cloud Monitoring Log-Based Metrics
# ==============================================================================

# 1. Agent Turn Latency Distribution
resource "google_logging_metric" "agent_turn_latency_ms" {
  project         = var.project_id
  name            = "${local.metric_prefix}/agent_turn_latency_ms"
  description     = "End-to-end latency in milliseconds for Agentic RAG turns (${local.telemetry_log_id})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND jsonPayload.event_type=\"agent.query\" AND jsonPayload.total_latency_ms > 0"
  value_extractor = "EXTRACT(jsonPayload.total_latency_ms)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "ms"
    display_name = "InteractiveRAG Agent Turn Latency (ms) [${var.environment}]"

    labels {
      key         = "model_name"
      value_type  = "STRING"
      description = "Vertex AI Gemini model name"
    }
    labels {
      key         = "status"
      value_type  = "STRING"
      description = "Request completion status"
    }
  }

  label_extractors = {
    "model_name" = "EXTRACT(jsonPayload.model_name)"
    "status"     = "EXTRACT(jsonPayload.status)"
  }

  bucket_options {
    exponential_buckets {
      num_finite_buckets = 64
      growth_factor      = 1.4
      scale              = 10.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 2. Streaming Time-to-First-Token Distribution
resource "google_logging_metric" "agent_ttft_ms" {
  project         = var.project_id
  name            = "${local.metric_prefix}/agent_ttft_ms"
  description     = "Streaming TTFT in milliseconds for SSE Agentic RAG turns (${local.telemetry_log_id})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND jsonPayload.event_type=\"agent.query\" AND jsonPayload.ttft_ms > 0"
  value_extractor = "EXTRACT(jsonPayload.ttft_ms)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "ms"
    display_name = "InteractiveRAG Streaming TTFT (ms) [${var.environment}]"

    labels {
      key         = "model_name"
      value_type  = "STRING"
      description = "Vertex AI Gemini model name"
    }
  }

  label_extractors = {
    "model_name" = "EXTRACT(jsonPayload.model_name)"
  }

  bucket_options {
    exponential_buckets {
      num_finite_buckets = 64
      growth_factor      = 1.4
      scale              = 10.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 3. Gemini LLM Stage Latency Distribution
resource "google_logging_metric" "agent_llm_stage_latency_ms" {
  project         = var.project_id
  name            = "${local.metric_prefix}/agent_llm_stage_latency_ms"
  description     = "Cumulative millisecond latency spent in Vertex AI Gemini model_call stages per turn (${var.environment})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND jsonPayload.event_type=\"agent.query\" AND jsonPayload.stage_latency_ms.llm_ms > 0"
  value_extractor = "EXTRACT(jsonPayload.stage_latency_ms.llm_ms)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "ms"
    display_name = "InteractiveRAG Gemini LLM Stage Latency (ms) [${var.environment}]"

    labels {
      key         = "model_name"
      value_type  = "STRING"
      description = "Vertex AI Gemini model name"
    }
  }

  label_extractors = {
    "model_name" = "EXTRACT(jsonPayload.model_name)"
  }

  bucket_options {
    exponential_buckets {
      num_finite_buckets = 64
      growth_factor      = 1.4
      scale              = 10.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 4. Vector Retrieval Stage Latency Distribution
resource "google_logging_metric" "agent_retrieval_stage_latency_ms" {
  project         = var.project_id
  name            = "${local.metric_prefix}/agent_retrieval_stage_latency_ms"
  description     = "Cumulative millisecond latency spent in ChromaDB vector retrieval stages per request (${var.environment})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND (jsonPayload.event_type=\"agent.query\" OR jsonPayload.event_type=\"vectorstore.query\") AND jsonPayload.stage_latency_ms.retrieval_ms > 0"
  value_extractor = "EXTRACT(jsonPayload.stage_latency_ms.retrieval_ms)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "ms"
    display_name = "InteractiveRAG Vector Retrieval Stage Latency (ms) [${var.environment}]"

    labels {
      key         = "event_type"
      value_type  = "STRING"
      description = "Telemetry event type (agent.query or vectorstore.query)"
    }
  }

  label_extractors = {
    "event_type" = "EXTRACT(jsonPayload.event_type)"
  }

  bucket_options {
    exponential_buckets {
      num_finite_buckets = 64
      growth_factor      = 1.4
      scale              = 5.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 5. Gemini Input Token Distribution
resource "google_logging_metric" "agent_input_tokens" {
  project         = var.project_id
  name            = "${local.metric_prefix}/agent_input_tokens"
  description     = "Prompt / input Gemini tokens consumed per Agentic RAG turn (${var.environment})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND jsonPayload.event_type=\"agent.query\" AND jsonPayload.input_tokens > 0"
  value_extractor = "EXTRACT(jsonPayload.input_tokens)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "1"
    display_name = "InteractiveRAG Agent Input Tokens [${var.environment}]"

    labels {
      key         = "model_name"
      value_type  = "STRING"
      description = "Vertex AI Gemini model name"
    }
  }

  label_extractors = {
    "model_name" = "EXTRACT(jsonPayload.model_name)"
  }

  bucket_options {
    exponential_buckets {
      num_finite_buckets = 64
      growth_factor      = 1.4
      scale              = 10.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 6. Gemini Output Token Distribution
resource "google_logging_metric" "agent_output_tokens" {
  project         = var.project_id
  name            = "${local.metric_prefix}/agent_output_tokens"
  description     = "Completion / output Gemini tokens generated per Agentic RAG turn (${var.environment})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND jsonPayload.event_type=\"agent.query\" AND jsonPayload.output_tokens > 0"
  value_extractor = "EXTRACT(jsonPayload.output_tokens)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "1"
    display_name = "InteractiveRAG Agent Output Tokens [${var.environment}]"

    labels {
      key         = "model_name"
      value_type  = "STRING"
      description = "Vertex AI Gemini model name"
    }
  }

  label_extractors = {
    "model_name" = "EXTRACT(jsonPayload.model_name)"
  }

  bucket_options {
    exponential_buckets {
      num_finite_buckets = 64
      growth_factor      = 1.4
      scale              = 10.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 7. Gemini Total Token Consumption Distribution
resource "google_logging_metric" "agent_total_tokens" {
  project         = var.project_id
  name            = "${local.metric_prefix}/agent_total_tokens"
  description     = "Total Gemini tokens consumed per Agentic RAG turn (${var.environment})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND jsonPayload.event_type=\"agent.query\" AND jsonPayload.total_tokens > 0"
  value_extractor = "EXTRACT(jsonPayload.total_tokens)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "1"
    display_name = "InteractiveRAG Agent Total Tokens [${var.environment}]"

    labels {
      key         = "model_name"
      value_type  = "STRING"
      description = "Vertex AI Gemini model name"
    }
  }

  label_extractors = {
    "model_name" = "EXTRACT(jsonPayload.model_name)"
  }

  bucket_options {
    exponential_buckets {
      num_finite_buckets = 64
      growth_factor      = 1.4
      scale              = 10.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 8. Retrieval Similarity Score Distribution
resource "google_logging_metric" "retrieval_mean_similarity_score" {
  project         = var.project_id
  name            = "${local.metric_prefix}/retrieval_mean_similarity_score"
  description     = "Normalized mean ChromaDB vector similarity score (0.0 to 1.0) of retrieved chunks (${var.environment})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND (jsonPayload.event_type=\"agent.query\" OR jsonPayload.event_type=\"vectorstore.query\") AND jsonPayload.mean_similarity_score > 0"
  value_extractor = "EXTRACT(jsonPayload.mean_similarity_score)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "1"
    display_name = "InteractiveRAG Retrieval Mean Similarity Score [${var.environment}]"

    labels {
      key         = "event_type"
      value_type  = "STRING"
      description = "Telemetry event type (agent.query or vectorstore.query)"
    }
  }

  label_extractors = {
    "event_type" = "EXTRACT(jsonPayload.event_type)"
  }

  bucket_options {
    linear_buckets {
      num_finite_buckets = 20
      width              = 0.05
      offset             = 0.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 9. Ungrounded Agent Answer Counter
resource "google_logging_metric" "agent_ungrounded_answers" {
  project     = var.project_id
  name        = "${local.metric_prefix}/agent_ungrounded_answers"
  description = "Count of Agentic RAG turns where the final answer was ungrounded (${var.environment})."
  filter      = "logName=\"${local.telemetry_log_full_name}\" AND jsonPayload.event_type=\"agent.query\" AND jsonPayload.grounded=false"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "INT64"
    unit         = "1"
    display_name = "InteractiveRAG Ungrounded Agent Answers [${var.environment}]"

    labels {
      key         = "model_name"
      value_type  = "STRING"
      description = "Vertex AI Gemini model name"
    }
    labels {
      key         = "status"
      value_type  = "STRING"
      description = "Request completion status"
    }
  }

  label_extractors = {
    "model_name" = "EXTRACT(jsonPayload.model_name)"
    "status"     = "EXTRACT(jsonPayload.status)"
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# 10. Document Ingestion Chunks Indexed
resource "google_logging_metric" "ingest_chunks_added" {
  project         = var.project_id
  name            = "${local.metric_prefix}/ingest_chunks_added"
  description     = "Number of PDF text chunks embedded and indexed per document.ingest request (${var.environment})."
  filter          = "logName=\"${local.telemetry_log_full_name}\" AND jsonPayload.event_type=\"document.ingest\" AND jsonPayload.chunks_added > 0"
  value_extractor = "EXTRACT(jsonPayload.chunks_added)"

  metric_descriptor {
    metric_kind  = "DELTA"
    value_type   = "DISTRIBUTION"
    unit         = "1"
    display_name = "InteractiveRAG Ingested Chunks per Upload [${var.environment}]"

    labels {
      key         = "embedding_model"
      value_type  = "STRING"
      description = "Vertex AI embedding model name"
    }
  }

  label_extractors = {
    "embedding_model" = "EXTRACT(jsonPayload.embedding_model)"
  }

  bucket_options {
    exponential_buckets {
      num_finite_buckets = 32
      growth_factor      = 1.4
      scale              = 1.0
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# ==============================================================================
# 4. Unified Cloud Monitoring Observability & AI Monitoring Dashboard
# ==============================================================================

resource "google_monitoring_dashboard" "observability_dashboard" {
  project = var.project_id

  dashboard_json = jsonencode({
    displayName = "InteractiveRAG — Observability & AI Monitoring (${var.environment})"
    gridLayout = {
      columns = "2"
      widgets = [
        {
          title = "1. Agent Turn Latency (p50 / p95 ms)"
          xyChart = {
            dataSets = [
              {
                plotType       = "LINE"
                legendTemplate = "p95 ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_turn_latency_ms\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.model_name"]
                    }
                  }
                }
              },
              {
                plotType       = "LINE"
                legendTemplate = "p50 ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_turn_latency_ms\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_50"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.model_name"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "2. Streaming Time-to-First-Token — TTFT (p50 / p95 ms)"
          xyChart = {
            dataSets = [
              {
                plotType       = "LINE"
                legendTemplate = "TTFT p95 ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_ttft_ms\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.model_name"]
                    }
                  }
                }
              },
              {
                plotType       = "LINE"
                legendTemplate = "TTFT p50 ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_ttft_ms\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_50"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.model_name"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "3. Pipeline Stage Latency Breakdown: Gemini LLM vs. Vector Retrieval (p95 ms)"
          xyChart = {
            dataSets = [
              {
                plotType       = "LINE"
                legendTemplate = "LLM Stage p95 ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_llm_stage_latency_ms\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.model_name"]
                    }
                  }
                }
              },
              {
                plotType       = "LINE"
                legendTemplate = "Retrieval Stage p95 ({{metric.label.event_type}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_retrieval_stage_latency_ms\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.event_type"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "4. Gemini Token Usage: Input vs. Output vs. Total Tokens by Model"
          xyChart = {
            dataSets = [
              {
                plotType       = "STACKED_BAR"
                legendTemplate = "Input Tokens ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_input_tokens\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_DELTA"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.model_name"]
                    }
                  }
                }
              },
              {
                plotType       = "STACKED_BAR"
                legendTemplate = "Output Tokens ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_output_tokens\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_DELTA"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.model_name"]
                    }
                  }
                }
              },
              {
                plotType       = "LINE"
                legendTemplate = "Total Tokens ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_total_tokens\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_DELTA"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.model_name"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "5. Retrieval Quality: Mean Vector Similarity Score (p50 / Mean)"
          xyChart = {
            dataSets = [
              {
                plotType       = "LINE"
                legendTemplate = "Similarity p50 ({{metric.label.event_type}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/retrieval_mean_similarity_score\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_50"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.event_type"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "6. Grounding & Safety: Ungrounded / Guardrail-Stopped Answers"
          xyChart = {
            dataSets = [
              {
                plotType       = "STACKED_BAR"
                legendTemplate = "{{metric.label.status}} ({{metric.label.model_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_ungrounded_answers\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_DELTA"
                      crossSeriesReducer = "REDUCE_SUM"
                      groupByFields      = ["metric.label.model_name", "metric.label.status"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "7. Document Ingestion Throughput (Chunks Indexed by Embedding Model)"
          xyChart = {
            dataSets = [
              {
                plotType       = "STACKED_BAR"
                legendTemplate = "{{metric.label.embedding_model}}"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/ingest_chunks_added\""
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_DELTA"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["metric.label.embedding_model"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "8. Cloud Run Request Volume by Response Code Class"
          xyChart = {
            dataSets = [
              {
                plotType       = "STACKED_AREA"
                legendTemplate = "{{resource.label.service_name}} ({{metric.label.response_code_class}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter}"
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_RATE"
                      crossSeriesReducer = "REDUCE_SUM"
                      groupByFields      = ["resource.label.service_name", "metric.label.response_code_class"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "9. Cloud Run Active Container Instances by Service (Horizontal Scaling)"
          xyChart = {
            dataSets = [
              {
                plotType       = "LINE"
                legendTemplate = "{{resource.label.service_name}} ({{metric.label.state}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/container/instance_count\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter}"
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_MEAN"
                      crossSeriesReducer = "REDUCE_SUM"
                      groupByFields      = ["resource.label.service_name", "metric.label.state"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "10. Cloud Run CPU & Memory (+ /tmp tmpfs) Utilization (p95)"
          xyChart = {
            dataSets = [
              {
                plotType       = "LINE"
                legendTemplate = "CPU p95 ({{resource.label.service_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/container/cpu/utilizations\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter}"
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["resource.label.service_name"]
                    }
                  }
                }
              },
              {
                plotType       = "LINE"
                legendTemplate = "Memory + /tmp p95 ({{resource.label.service_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/container/memory/utilizations\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter}"
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["resource.label.service_name"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "11. Cloud Run Max Concurrent Requests per Instance (p95)"
          xyChart = {
            dataSets = [
              {
                plotType       = "LINE"
                legendTemplate = "Max Concurrency p95 ({{resource.label.service_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/container/max_request_concurrencies\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter}"
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["resource.label.service_name"]
                    }
                  }
                }
              }
            ]
          }
        },
        {
          title = "12. Cloud Run End-to-End Request Latencies by Service (p50 / p95)"
          xyChart = {
            dataSets = [
              {
                plotType       = "LINE"
                legendTemplate = "p95 ({{resource.label.service_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/request_latencies\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter}"
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_95"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["resource.label.service_name"]
                    }
                  }
                }
              },
              {
                plotType       = "LINE"
                legendTemplate = "p50 ({{resource.label.service_name}})"
                timeSeriesQuery = {
                  timeSeriesFilter = {
                    filter = "metric.type=\"run.googleapis.com/request_latencies\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter}"
                    aggregation = {
                      alignmentPeriod    = "60s"
                      perSeriesAligner   = "ALIGN_PERCENTILE_50"
                      crossSeriesReducer = "REDUCE_MEAN"
                      groupByFields      = ["resource.label.service_name"]
                    }
                  }
                }
              }
            ]
          }
        }
      ]
    }
  })

  depends_on = [
    google_logging_metric.agent_turn_latency_ms,
    google_logging_metric.agent_ttft_ms,
    google_logging_metric.agent_llm_stage_latency_ms,
    google_logging_metric.agent_retrieval_stage_latency_ms,
    google_logging_metric.agent_input_tokens,
    google_logging_metric.agent_output_tokens,
    google_logging_metric.agent_total_tokens,
    google_logging_metric.retrieval_mean_similarity_score,
    google_logging_metric.agent_ungrounded_answers,
    google_logging_metric.ingest_chunks_added,
  ]
}

# ==============================================================================
# 5. Cloud Monitoring Alert Notification Channels & Non-Blocking Prod Check
# ==============================================================================

resource "google_monitoring_notification_channel" "email" {
  for_each     = toset(var.alert_notification_emails)
  project      = var.project_id
  display_name = "InteractiveRAG Alert Email (${each.value}) [${var.environment}]"
  type         = "email"

  labels = {
    email_address = each.value
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

resource "google_monitoring_notification_channel" "pubsub" {
  count        = trimspace(var.alert_notification_pubsub_topic) != "" ? 1 : 0
  project      = var.project_id
  display_name = "InteractiveRAG Alert Pub/Sub [${var.environment}]"
  type         = "pubsub"

  labels = {
    topic = trimspace(var.alert_notification_pubsub_topic)
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

check "prod_alert_notification_channels" {
  assert {
    condition     = var.environment != "prod" || length(local.alert_notification_channel_ids) > 0
    error_message = "Production environment should configure alert_notification_emails, alert_notification_pubsub_topic, or alert_notification_channel_ids so alerts are delivered externally."
  }
}

# ==============================================================================
# 6. Cloud Monitoring Alert Policies (Service-Scoped & Notification-Wired)
# ==============================================================================

resource "google_monitoring_alert_policy" "agent_high_latency_alert" {
  project               = var.project_id
  display_name          = "InteractiveRAG — High Agent Turn p95 Latency (${var.environment})"
  combiner              = "OR"
  notification_channels = local.alert_notification_channel_ids

  conditions {
    display_name = "Agent turn p95 latency > ${var.alert_agent_latency_p95_ms} ms"
    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${local.metric_prefix}/agent_turn_latency_ms\" AND resource.type=\"cloud_run_revision\""
      duration        = "300s"
      comparison      = "COMPARISON_GT"
      threshold_value = var.alert_agent_latency_p95_ms

      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_PERCENTILE_95"
        cross_series_reducer = "REDUCE_MEAN"
      }
    }
  }

  alert_strategy {
    auto_close = "1800s"
  }

  documentation {
    content   = "Agentic RAG p95 end-to-end turn latency exceeded ${var.alert_agent_latency_p95_ms}ms in environment `${var.environment}`. Inspect Cloud Trace spans (`agent.llm`, `agent.retrieval`, `security.model_armor`) and Vertex AI / Model Armor latency in Logs Explorer."
    mime_type = "text/markdown"
  }

  depends_on = [
    google_logging_metric.agent_turn_latency_ms,
  ]
}

resource "google_monitoring_alert_policy" "cloud_run_memory_saturation_alert" {
  project               = var.project_id
  display_name          = "InteractiveRAG — Cloud Run Memory & /tmp Saturation (${var.environment})"
  combiner              = "OR"
  notification_channels = local.alert_notification_channel_ids

  conditions {
    display_name = "Cloud Run p95 memory utilization > ${var.alert_memory_utilization_threshold * 100}%"
    condition_threshold {
      filter          = "metric.type=\"run.googleapis.com/container/memory/utilizations\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter}"
      duration        = "180s"
      comparison      = "COMPARISON_GT"
      threshold_value = var.alert_memory_utilization_threshold

      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_PERCENTILE_95"
        cross_series_reducer = "REDUCE_MAX"
        group_by_fields      = ["resource.label.service_name"]
      }
    }
  }

  alert_strategy {
    auto_close = "1800s"
  }

  documentation {
    content   = "Cloud Run container memory + `/tmp` tmpfs utilization exceeded ${var.alert_memory_utilization_threshold * 100}% in environment `${var.environment}`. Review `CHROMA_TMP_MAX_BYTES` eviction thresholds or increase container memory limits."
    mime_type = "text/markdown"
  }
}

resource "google_monitoring_alert_policy" "cloud_run_5xx_error_rate_alert" {
  project               = var.project_id
  display_name          = "InteractiveRAG — Cloud Run 5xx Server Error Spike (${var.environment})"
  combiner              = "OR"
  notification_channels = local.alert_notification_channel_ids

  conditions {
    display_name = "Cloud Run 5xx response rate > 0.05 req/s"
    condition_threshold {
      filter          = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND ${local.cloud_run_service_filter} AND metric.label.response_code_class=\"5xx\""
      duration        = "120s"
      comparison      = "COMPARISON_GT"
      threshold_value = 0.05

      aggregations {
        alignment_period     = "60s"
        per_series_aligner   = "ALIGN_RATE"
        cross_series_reducer = "REDUCE_SUM"
        group_by_fields      = ["resource.label.service_name"]
      }
    }
  }

  alert_strategy {
    auto_close = "1800s"
  }

  documentation {
    content   = "Cloud Run services in environment `${var.environment}` emitted >0.05 HTTP 5xx responses/sec over 2 minutes. Check Cloud Run logs for Model Armor fail-closed `503`s, Identity Platform connectivity, or unhandled exceptions."
    mime_type = "text/markdown"
  }
}
