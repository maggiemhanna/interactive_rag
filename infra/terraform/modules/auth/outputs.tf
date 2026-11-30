# ==============================================================================
# Auth Module — Outputs
# ==============================================================================

output "firebase_web_api_key" {
  description = "Public browser Firebase / Identity Platform Web API Key."
  value       = try(google_identity_platform_config.auth[0].client[0].api_key, "")
  sensitive   = true
}

output "auth_config_id" {
  description = "Resource ID of the Identity Platform project config."
  value       = try(google_identity_platform_config.auth[0].id, "")
}
