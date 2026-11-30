# ==============================================================================
# Compliance Module — Outputs
# ==============================================================================

output "compliance_audit_log_bucket_id" {
  description = "Regional Cloud Logging bucket ID storing retained compliance & audit logs."
  value       = google_logging_project_bucket_config.compliance_audit.id
}

output "compliance_audit_sink_name" {
  description = "Project-level Cloud Logging sink routing compliance & audit logs into the regional audit bucket."
  value       = google_logging_project_sink.compliance_audit_sink.name
}

output "application_audit_log_name" {
  description = "Full GCP Cloud Logging logName for environment-scoped structured InteractiveRAG compliance events."
  value       = local.application_audit_log_name
}
