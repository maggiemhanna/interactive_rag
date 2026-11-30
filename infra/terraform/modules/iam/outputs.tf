# ==============================================================================
# IAM Module — Outputs
# ==============================================================================

output "backend_sa_email" {
  description = "Least-privilege service account email attached to backend Cloud Run services."
  value       = google_service_account.backend_sa.email

  # Ensure all IAM bindings are active before Cloud Run deploys revisions using this SA.
  depends_on = [
    google_project_iam_member.backend_identity_operator,
    google_project_iam_member.backend_vertex_ai_user,
    google_storage_bucket_iam_member.backend_chroma_bucket_object_user,
    google_project_iam_member.backend_model_armor_user,
    google_project_iam_member.backend_dlp_user,
    google_project_iam_member.backend_log_writer,
    google_project_iam_member.backend_metric_writer,
    google_project_iam_member.backend_trace_agent,
  ]
}

output "frontend_sa_email" {
  description = "Zero-privilege service account email attached to the frontend Nginx Cloud Run service."
  value       = google_service_account.frontend_sa.email
}

output "backend_identity_operator_role_name" {
  description = "Full resource name of the least-privilege Identity Platform custom IAM role."
  value       = google_project_iam_custom_role.backend_identity_operator.name
}
