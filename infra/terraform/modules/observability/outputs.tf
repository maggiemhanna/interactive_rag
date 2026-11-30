# ==============================================================================
# Observability Module — Outputs
# ==============================================================================

output "observability_log_bucket_id" {
  description = "Regional Cloud Logging bucket storing operational container logs and telemetry events."
  value       = google_logging_project_bucket_config.observability_telemetry.id
}

output "observability_log_sink_name" {
  description = "Project-level Cloud Logging sink routing telemetry and container logs into the regional observability bucket."
  value       = google_logging_project_sink.observability_sink.name
}

output "application_telemetry_log_name" {
  description = "Full GCP Cloud Logging logName for environment-scoped structured AI & performance telemetry events."
  value       = local.telemetry_log_full_name
}

output "observability_dashboard_id" {
  description = "Google Cloud Monitoring dashboard resource ID."
  value       = google_monitoring_dashboard.observability_dashboard.id
}

output "alert_policy_ids" {
  description = "Cloud Monitoring alert policy IDs for latency, memory saturation, and 5xx error spikes."
  value = {
    agent_high_latency          = google_monitoring_alert_policy.agent_high_latency_alert.id
    cloud_run_memory_saturation = google_monitoring_alert_policy.cloud_run_memory_saturation_alert.id
    cloud_run_5xx_error_rate    = google_monitoring_alert_policy.cloud_run_5xx_error_rate_alert.id
  }
}

output "agent_turn_latency_metric_type" {
  description = "Full Cloud Monitoring metric.type string for the env-scoped agent_turn_latency_ms logging metric."
  value       = "logging.googleapis.com/user/${google_logging_metric.agent_turn_latency_ms.name}"
}

output "notification_channel_ids" {
  description = "Combined list of Cloud Monitoring notification channel resource names wired to alert policies."
  value       = local.alert_notification_channel_ids
}
