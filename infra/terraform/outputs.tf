# ==============================================================================
# 1. Public Entry Point (Global External HTTPS Load Balancer)
# ==============================================================================

output "load_balancer_url" {
  description = "Primary public HTTPS URL for InteractiveRAG via the Global External Load Balancer."
  value       = module.network.lb_url
}

output "load_balancer_ip" {
  description = "Static global IPv4 address of the External HTTPS Load Balancer."
  value       = module.network.lb_ip_address
}

output "frontend_url" {
  description = "Primary HTTPS URL for the InteractiveRAG React web dashboard (alias for load_balancer_url)."
  value       = module.network.lb_url
}

# ==============================================================================
# 2. Internal Cloud Run Service URIs (Direct Internet Access Blocked)
# ==============================================================================

output "frontend_service_uri" {
  description = "Internal Cloud Run URI for frontend (direct internet access blocked via INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER)."
  value       = module.cloud_run.frontend_service_uri
}

output "ingest_api_url" {
  description = "Internal Cloud Run URI for ingest-api (direct internet access blocked via INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER)."
  value       = module.cloud_run.ingest_service_uri
}

output "agent_api_url" {
  description = "Internal Cloud Run URI for agent-api (direct internet access blocked via INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER)."
  value       = module.cloud_run.agent_service_uri
}

# ==============================================================================
# 3. Storage (CMEK), Artifact Registry, IAM & Identity Platform Outputs
# ==============================================================================

output "chroma_gcs_bucket" {
  description = "Private CMEK-encrypted GCS bucket storing isolated per-user ChromaDB vector stores."
  value       = module.storage.bucket_name
}

output "kms_crypto_key_id" {
  description = "Resource ID of the regional Cloud KMS CMEK key protecting the ChromaDB GCS bucket."
  value       = module.storage.kms_crypto_key_id
}

output "artifact_registry_url" {
  description = "Artifact Registry base path for pushing backend and frontend container images."
  value       = local.artifact_registry_url
}

output "backend_service_account_email" {
  description = "Least-privilege service account attached to backend Cloud Run services."
  value       = module.iam.backend_sa_email
}

output "backend_identity_operator_role_name" {
  description = "Full resource name of the least-privilege custom IAM role for Identity Platform revocation & DSAR deletion."
  value       = module.iam.backend_identity_operator_role_name
}

output "firebase_web_api_key" {
  description = "Identity Platform / Firebase Web API Key."
  value       = local.resolved_firebase_web_api_key
  sensitive   = true
}

# ==============================================================================
# 4. AI Security, Cloud Armor WAF, VPC-SC & Private Service Connect Outputs
# ==============================================================================

output "model_armor_template_id" {
  description = "Full resource ID of the provisioned Google Cloud Model Armor template."
  value       = module.security.model_armor_template_id
}

output "dlp_inspect_template_id" {
  description = "Full resource ID of the Sensitive Data Protection (Cloud DLP) inspect template."
  value       = module.security.dlp_inspect_template_id
}

output "dlp_deidentify_template_id" {
  description = "Full resource ID of the Sensitive Data Protection (Cloud DLP) de-identify template."
  value       = module.security.dlp_deidentify_template_id
}

output "waf_policy_ids" {
  description = "Cloud Armor WAF security policy IDs protecting frontend, agent-api, and ingest-api."
  value = {
    default = module.security.waf_policy_id
    ingest  = module.security.ingest_waf_policy_id
  }
}

output "vpc_sc_perimeter_name" {
  description = "VPC Service Controls perimeter resource name when enable_vpc_sc = true, else empty string."
  value       = module.security.vpc_sc_perimeter_name
}

output "model_armor_psc_endpoint_ip" {
  description = "Internal VPC IPv4 address of the regional Private Service Connect endpoint for Model Armor."
  value       = module.network.modelarmor_psc_endpoint_ip
}

# ==============================================================================
# 5. Compliance, Data Residency & Audit Logging Outputs
# ==============================================================================

output "google_cloud_location" {
  description = "Pinned single GCP region enforced across Cloud Run, KMS, GCS, Model Armor, and Vertex AI."
  value       = var.region
}

output "compliance_audit_log_bucket_id" {
  description = "Regional Cloud Logging bucket storing retained compliance & audit logs."
  value       = module.compliance.compliance_audit_log_bucket_id
}

output "compliance_audit_sink_name" {
  description = "Project-level Cloud Logging sink routing compliance & audit logs into the regional audit bucket."
  value       = module.compliance.compliance_audit_sink_name
}

output "application_audit_log_name" {
  description = "Full GCP Cloud Logging logName for environment-scoped structured InteractiveRAG compliance events."
  value       = module.compliance.application_audit_log_name
}

# ==============================================================================
# 6. Observability, Alerting & Notification Channel Outputs
# ==============================================================================

output "observability_log_bucket_id" {
  description = "Regional Cloud Logging bucket storing operational container logs and telemetry events."
  value       = module.observability.observability_log_bucket_id
}

output "observability_log_sink_name" {
  description = "Project-level Cloud Logging sink routing telemetry and container logs into the regional observability bucket."
  value       = module.observability.observability_log_sink_name
}

output "application_telemetry_log_name" {
  description = "Full GCP Cloud Logging logName for environment-scoped structured InteractiveRAG AI & performance telemetry events."
  value       = module.observability.application_telemetry_log_name
}

output "observability_dashboard_id" {
  description = "Google Cloud Monitoring dashboard resource ID for InteractiveRAG Observability & AI Monitoring."
  value       = module.observability.observability_dashboard_id
}

output "alert_policy_ids" {
  description = "Cloud Monitoring alert policy IDs for latency SLO, Cloud Run memory saturation, and 5xx error spikes."
  value       = module.observability.alert_policy_ids
}

output "notification_channel_ids" {
  description = "Cloud Monitoring notification channel IDs attached to all observability and availability alert policies."
  value       = module.observability.notification_channel_ids
}

# ==============================================================================
# 7. Availability Design Outputs (Uptime Checks, Services, SLOs & Burn Alerts)
# ==============================================================================

output "uptime_check_ids" {
  description = "Cloud Monitoring HTTPS uptime check IDs probing enabled InteractiveRAG services via the Load Balancer (null when disabled)."
  value       = module.availability.uptime_check_ids
}

output "monitoring_service_ids" {
  description = "Cloud Monitoring custom service IDs anchoring InteractiveRAG SLOs."
  value       = module.availability.monitoring_service_ids
}

output "slo_ids" {
  description = "Cloud Monitoring declarative SLO resource IDs for availability and agent turn latency."
  value       = module.availability.slo_ids
}

output "availability_alert_policy_ids" {
  description = "Cloud Monitoring alert policy IDs for multi-region uptime failures (null when disabled) and SLO error-budget fast burn."
  value       = module.availability.availability_alert_policy_ids
}
