# ==============================================================================
# Cloud Run Module — Outputs
# ==============================================================================

output "ingest_service_name" {
  description = "Cloud Run service name for ingest-api."
  value       = google_cloud_run_v2_service.ingest_api.name
}

output "ingest_service_uri" {
  description = "Internal Cloud Run URI for ingest-api."
  value       = google_cloud_run_v2_service.ingest_api.uri
}

output "agent_service_name" {
  description = "Cloud Run service name for agent-api."
  value       = google_cloud_run_v2_service.agent_api.name
}

output "agent_service_uri" {
  description = "Internal Cloud Run URI for agent-api."
  value       = google_cloud_run_v2_service.agent_api.uri
}

output "frontend_service_name" {
  description = "Cloud Run service name for frontend."
  value       = google_cloud_run_v2_service.frontend.name
}

output "frontend_service_uri" {
  description = "Internal Cloud Run URI for frontend."
  value       = google_cloud_run_v2_service.frontend.uri
}
