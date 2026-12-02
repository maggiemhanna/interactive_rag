# ==============================================================================
# Availability Module — Hybrid Uptime Checks, Custom Services, SLOs & Burn Alerts
# ==============================================================================

locals {
  selected_regions_or_null = length(var.uptime_check_selected_regions) > 0 ? var.uptime_check_selected_regions : null

  active_uptime_checks = merge(
    length(google_monitoring_uptime_check_config.frontend_health) > 0 ? {
      frontend = {
        display_name = "Frontend /healthz failing across >= 2 probe regions"
        check_id     = google_monitoring_uptime_check_config.frontend_health[0].uptime_check_id
      }
    } : {},
    length(google_monitoring_uptime_check_config.ingest_api_health) > 0 ? {
      ingest_api = {
        display_name = "Ingest API /api/ingest/health failing across >= 2 probe regions"
        check_id     = google_monitoring_uptime_check_config.ingest_api_health[0].uptime_check_id
      }
    } : {},
    length(google_monitoring_uptime_check_config.agent_api_health) > 0 ? {
      agent_api = {
        display_name = "Agent API /api/agent/health failing across >= 2 probe regions"
        check_id     = google_monitoring_uptime_check_config.agent_api_health[0].uptime_check_id
      }
    } : {},
  )

  # Scale alignment_period & duration dynamically with uptime_check_period_seconds
  # so ALIGN_NEXT_OLDER evaluates accurately across 60s, 300s, 600s, and 900s cadences.
  uptime_alert_alignment_period_seconds = max(60, var.uptime_check_period_seconds)
  uptime_alert_duration_seconds         = max(120, var.uptime_check_period_seconds)
}

# ==============================================================================
# 1. Hybrid Cloud Monitoring Uptime Checks (HTTPS Probes via External LB)
# ==============================================================================

resource "google_monitoring_uptime_check_config" "frontend_health" {
  count            = var.enable_uptime_checks && contains(var.uptime_check_services, "frontend") ? 1 : 0
  project          = var.project_id
  display_name     = "InteractiveRAG — Frontend /healthz Uptime Check (${var.environment})"
  timeout          = "${var.uptime_check_timeout_seconds}s"
  period           = "${var.uptime_check_period_seconds}s"
  selected_regions = local.selected_regions_or_null

  http_check {
    path           = "/healthz"
    port           = 443
    use_ssl        = true
    validate_ssl   = true
    request_method = "GET"

    accepted_response_status_codes {
      status_class = "STATUS_CLASS_2XX"
    }
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = var.lb_domain
    }
  }

  content_matchers {
    content = "ok"
    matcher = "CONTAINS_STRING"
  }

  lifecycle {
    precondition {
      condition     = length(var.https_forwarding_rule_id) >= 0 && length(var.apis_enabled) >= 0
      error_message = "Load Balancer and API readiness anchor check."
    }
  }
}

resource "google_monitoring_uptime_check_config" "ingest_api_health" {
  count            = var.enable_uptime_checks && contains(var.uptime_check_services, "ingest_api") ? 1 : 0
  project          = var.project_id
  display_name     = "InteractiveRAG — Ingest API /health Uptime Check (${var.environment})"
  timeout          = "${var.uptime_check_timeout_seconds}s"
  period           = "${var.uptime_check_period_seconds}s"
  selected_regions = local.selected_regions_or_null

  http_check {
    path           = "/api/ingest/health"
    port           = 443
    use_ssl        = true
    validate_ssl   = true
    request_method = "GET"

    accepted_response_status_codes {
      status_class = "STATUS_CLASS_2XX"
    }
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = var.lb_domain
    }
  }

  content_matchers {
    content = "ingest-api"
    matcher = "CONTAINS_STRING"
  }

  lifecycle {
    precondition {
      condition     = length(var.https_forwarding_rule_id) >= 0 && length(var.apis_enabled) >= 0
      error_message = "Load Balancer and API readiness anchor check."
    }
  }
}

resource "google_monitoring_uptime_check_config" "agent_api_health" {
  count            = var.enable_uptime_checks && contains(var.uptime_check_services, "agent_api") ? 1 : 0
  project          = var.project_id
  display_name     = "InteractiveRAG — Agent API /health Uptime Check (${var.environment})"
  timeout          = "${var.uptime_check_timeout_seconds}s"
  period           = "${var.uptime_check_period_seconds}s"
  selected_regions = local.selected_regions_or_null

  http_check {
    path           = "/api/agent/health"
    port           = 443
    use_ssl        = true
    validate_ssl   = true
    request_method = "GET"

    accepted_response_status_codes {
      status_class = "STATUS_CLASS_2XX"
    }
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.project_id
      host       = var.lb_domain
    }
  }

  content_matchers {
    content = "agent-api"
    matcher = "CONTAINS_STRING"
  }

  lifecycle {
    precondition {
      condition     = length(var.https_forwarding_rule_id) >= 0 && length(var.apis_enabled) >= 0
      error_message = "Load Balancer and API readiness anchor check."
    }
  }
}

# ==============================================================================
# 2. Cloud Monitoring Custom Services (SLO Anchors)
# ==============================================================================

resource "google_monitoring_custom_service" "agent_api" {
  project      = var.project_id
  service_id   = "${var.app_name}-agent-api-${var.environment}"
  display_name = "InteractiveRAG — Agent API (${var.environment})"

  user_labels = {
    environment = var.environment
    service     = "agent-api"
    managed_by  = "terraform"
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

resource "google_monitoring_custom_service" "ingest_api" {
  project      = var.project_id
  service_id   = "${var.app_name}-ingest-api-${var.environment}"
  display_name = "InteractiveRAG — Ingest API (${var.environment})"

  user_labels = {
    environment = var.environment
    service     = "ingest-api"
    managed_by  = "terraform"
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

resource "google_monitoring_custom_service" "frontend" {
  project      = var.project_id
  service_id   = "${var.app_name}-frontend-${var.environment}"
  display_name = "InteractiveRAG — Frontend SPA (${var.environment})"

  user_labels = {
    environment = var.environment
    service     = "frontend"
    managed_by  = "terraform"
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# ==============================================================================
# 3. Declarative Cloud Monitoring Service Level Objectives (SLOs)
# ==============================================================================

resource "google_monitoring_slo" "agent_api_availability_slo" {
  project             = var.project_id
  service             = google_monitoring_custom_service.agent_api.service_id
  slo_id              = "agent-api-availability-${var.environment}"
  display_name        = "Agent API Availability (${var.slo_agent_availability_goal * 100}% non-5xx over ${var.slo_rolling_period_days}d)"
  goal                = var.slo_agent_availability_goal
  rolling_period_days = var.slo_rolling_period_days

  request_based_sli {
    good_total_ratio {
      bad_service_filter   = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND resource.label.service_name=\"${var.agent_service_name}\" AND metric.label.response_code_class=\"5xx\""
      total_service_filter = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND resource.label.service_name=\"${var.agent_service_name}\""
    }
  }
}

resource "google_monitoring_slo" "agent_api_latency_slo" {
  project             = var.project_id
  service             = google_monitoring_custom_service.agent_api.service_id
  slo_id              = "agent-api-latency-${var.environment}"
  display_name        = "Agent API Turn Latency (${var.slo_agent_latency_goal * 100}% <= ${var.slo_agent_latency_threshold_ms}ms over ${var.slo_rolling_period_days}d)"
  goal                = var.slo_agent_latency_goal
  rolling_period_days = var.slo_rolling_period_days

  request_based_sli {
    distribution_cut {
      distribution_filter = "metric.type=\"${var.agent_turn_latency_metric_type}\" AND resource.type=\"cloud_run_revision\""
      range {
        max = var.slo_agent_latency_threshold_ms
      }
    }
  }
}

resource "google_monitoring_slo" "ingest_api_availability_slo" {
  project             = var.project_id
  service             = google_monitoring_custom_service.ingest_api.service_id
  slo_id              = "ingest-api-availability-${var.environment}"
  display_name        = "Ingest API Availability (${var.slo_ingest_availability_goal * 100}% non-5xx over ${var.slo_rolling_period_days}d)"
  goal                = var.slo_ingest_availability_goal
  rolling_period_days = var.slo_rolling_period_days

  request_based_sli {
    good_total_ratio {
      bad_service_filter   = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND resource.label.service_name=\"${var.ingest_service_name}\" AND metric.label.response_code_class=\"5xx\""
      total_service_filter = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND resource.label.service_name=\"${var.ingest_service_name}\""
    }
  }
}

resource "google_monitoring_slo" "frontend_availability_slo" {
  project             = var.project_id
  service             = google_monitoring_custom_service.frontend.service_id
  slo_id              = "frontend-availability-${var.environment}"
  display_name        = "Frontend SPA Availability (${var.slo_frontend_availability_goal * 100}% non-5xx over ${var.slo_rolling_period_days}d)"
  goal                = var.slo_frontend_availability_goal
  rolling_period_days = var.slo_rolling_period_days

  request_based_sli {
    good_total_ratio {
      bad_service_filter   = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND resource.label.service_name=\"${var.frontend_service_name}\" AND metric.label.response_code_class=\"5xx\""
      total_service_filter = "metric.type=\"run.googleapis.com/request_count\" AND resource.type=\"cloud_run_revision\" AND resource.label.service_name=\"${var.frontend_service_name}\""
    }
  }
}

# ==============================================================================
# 4. Availability Alert Policies (Multi-Region Uptime & Fast SLO Burn Rate)
# ==============================================================================

resource "google_monitoring_alert_policy" "uptime_check_failure_alert" {
  count                 = var.enable_uptime_checks && length(var.uptime_check_services) > 0 ? 1 : 0
  project               = var.project_id
  display_name          = "InteractiveRAG — Synthetic Uptime Check Failure (${var.environment})"
  combiner              = "OR"
  notification_channels = var.notification_channel_ids

  dynamic "conditions" {
    for_each = local.active_uptime_checks
    content {
      display_name = conditions.value.display_name
      condition_threshold {
        filter          = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND resource.type=\"uptime_url\" AND metric.label.check_id=\"${conditions.value.check_id}\""
        duration        = "${local.uptime_alert_duration_seconds}s"
        comparison      = "COMPARISON_GT"
        threshold_value = 1

        aggregations {
          alignment_period     = "${local.uptime_alert_alignment_period_seconds}s"
          per_series_aligner   = "ALIGN_NEXT_OLDER"
          cross_series_reducer = "REDUCE_COUNT_FALSE"
          group_by_fields      = ["resource.label.host"]
        }
      }
    }
  }

  alert_strategy {
    auto_close = "1800s"
  }

  documentation {
    content   = "One or more InteractiveRAG HTTPS Load Balancer health endpoints (`/healthz`, `/api/ingest/health`, `/api/agent/health`) failed synthetic probes from multiple checker regions across two consecutive probe intervals in environment `${var.environment}`."
    mime_type = "text/markdown"
  }
}

resource "google_monitoring_alert_policy" "slo_fast_burn_alert" {
  project               = var.project_id
  display_name          = "InteractiveRAG — Availability SLO Fast Error-Budget Burn (${var.environment})"
  combiner              = "OR"
  notification_channels = var.notification_channel_ids

  conditions {
    display_name = "Agent API availability error-budget burn rate > ${var.slo_fast_burn_rate_threshold}x (60m)"
    condition_threshold {
      filter          = "select_slo_burn_rate(\"${google_monitoring_slo.agent_api_availability_slo.id}\", \"60m\")"
      duration        = "0s"
      comparison      = "COMPARISON_GT"
      threshold_value = var.slo_fast_burn_rate_threshold
    }
  }

  conditions {
    display_name = "Ingest API availability error-budget burn rate > ${var.slo_fast_burn_rate_threshold}x (60m)"
    condition_threshold {
      filter          = "select_slo_burn_rate(\"${google_monitoring_slo.ingest_api_availability_slo.id}\", \"60m\")"
      duration        = "0s"
      comparison      = "COMPARISON_GT"
      threshold_value = var.slo_fast_burn_rate_threshold
    }
  }

  conditions {
    display_name = "Frontend SPA availability error-budget burn rate > ${var.slo_fast_burn_rate_threshold}x (60m)"
    condition_threshold {
      filter          = "select_slo_burn_rate(\"${google_monitoring_slo.frontend_availability_slo.id}\", \"60m\")"
      duration        = "0s"
      comparison      = "COMPARISON_GT"
      threshold_value = var.slo_fast_burn_rate_threshold
    }
  }

  alert_strategy {
    auto_close = "1800s"
  }

  documentation {
    content   = "An InteractiveRAG availability SLO in environment `${var.environment}` is burning its 28-day error budget faster than ${var.slo_fast_burn_rate_threshold}x over the past 60 minutes (at 14.4x, 2% of the monthly error budget is consumed in 1 hour)."
    mime_type = "text/markdown"
  }
}
