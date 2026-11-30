# ==============================================================================
# Load Balancer Module — Outputs
# ==============================================================================

output "https_forwarding_rule_id" {
  description = "Resource ID of the Port 443 Global HTTPS Forwarding Rule."
  value       = google_compute_global_forwarding_rule.https.id
}

output "managed_ssl_cert_id" {
  description = "Resource ID of the Google-managed HTTPS SSL certificate."
  value       = google_compute_managed_ssl_certificate.lb_cert.id
}
