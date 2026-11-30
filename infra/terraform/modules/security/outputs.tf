# ==============================================================================
# Security Module — Outputs
# ==============================================================================

output "waf_policy_id" {
  description = "Cloud Armor security policy ID attached to frontend and agent-api backend services."
  value       = google_compute_security_policy.waf.id
}

output "waf_policy_self_link" {
  description = "Self link of the primary Cloud Armor WAF security policy."
  value       = google_compute_security_policy.waf.self_link
}

output "ingest_waf_policy_id" {
  description = "Cloud Armor security policy ID attached to the ingest-api backend service."
  value       = google_compute_security_policy.ingest_waf.id
}

output "ingest_waf_policy_self_link" {
  description = "Self link of the ingest-api Cloud Armor WAF security policy."
  value       = google_compute_security_policy.ingest_waf.self_link
}

output "model_armor_template_id" {
  description = "Full resource ID of the provisioned Google Cloud Model Armor template."
  value       = google_model_armor_template.rag_guard.id
}

output "dlp_inspect_template_id" {
  description = "Full resource ID of the Cloud DLP inspect template."
  value       = google_data_loss_prevention_inspect_template.ai_output_inspect.id
}

output "dlp_deidentify_template_id" {
  description = "Full resource ID of the Cloud DLP de-identify template."
  value       = google_data_loss_prevention_deidentify_template.ai_output_deidentify.id
}

output "vpc_sc_perimeter_name" {
  description = "Resource name of the VPC-SC service perimeter if enable_vpc_sc = true, else empty string."
  value       = try(google_access_context_manager_service_perimeter.perimeter[0].name, "")
}
