# ==============================================================================
# Network Module — Outputs
# ==============================================================================

output "vpc_id" {
  description = "Resource ID of the zero-internet custom VPC."
  value       = google_compute_network.main.id
}

output "vpc_name" {
  description = "Name of the zero-internet custom VPC."
  value       = google_compute_network.main.name

  depends_on = [
    google_compute_firewall.deny_all_egress,
    google_compute_firewall.deny_all_ingress,
    google_compute_firewall.allow_egress_restricted_googleapis,
    google_compute_firewall.allow_egress_private_googleapis,
    google_compute_firewall.allow_egress_modelarmor_psc,
    google_compute_route.restricted_googleapis,
    google_compute_route.private_googleapis,
    google_dns_record_set.restricted_googleapis_a,
    google_dns_record_set.private_googleapis_a,
    google_dns_record_set.googleapis_wildcard_cname,
    google_dns_record_set.private_googleapis_overrides,
    google_network_connectivity_regional_endpoint.modelarmor_psc,
    google_dns_record_set.modelarmor_rep_a,
  ]
}

output "ingest_subnet_id" {
  description = "Resource ID of the ingest-api Direct VPC Egress subnet."
  value       = google_compute_subnetwork.ingest.id
}

output "ingest_subnet_name" {
  description = "Name of the ingest-api Direct VPC Egress subnet."
  value       = google_compute_subnetwork.ingest.name
}

output "ingest_network_tag" {
  description = "VPC network tag applied to ingest-api Direct VPC Egress interfaces."
  value       = local.ingest_network_tag
}

output "agent_subnet_id" {
  description = "Resource ID of the agent-api Direct VPC Egress subnet."
  value       = google_compute_subnetwork.agent.id
}

output "agent_subnet_name" {
  description = "Name of the agent-api Direct VPC Egress subnet."
  value       = google_compute_subnetwork.agent.name
}

output "agent_network_tag" {
  description = "VPC network tag applied to agent-api Direct VPC Egress interfaces."
  value       = local.agent_network_tag
}

output "psc_subnet_id" {
  description = "Resource ID of the regional PSC subnet."
  value       = google_compute_subnetwork.psc_endpoints.id
}

output "modelarmor_psc_endpoint_ip" {
  description = "Internal VPC IPv4 address of the regional Private Service Connect endpoint for Model Armor."
  value       = google_network_connectivity_regional_endpoint.modelarmor_psc.address
}

output "lb_ip_id" {
  description = "Resource ID of the global static IPv4 address for the External HTTPS Load Balancer."
  value       = google_compute_global_address.lb_ip.id
}

output "lb_ip_address" {
  description = "Static global IPv4 address of the External HTTPS Load Balancer."
  value       = google_compute_global_address.lb_ip.address
}

output "lb_domain" {
  description = "Automatic sslip.io domain resolving to the External HTTPS Load Balancer IP."
  value       = local.lb_domain
}

output "lb_url" {
  description = "Primary HTTPS origin URL for the External HTTPS Load Balancer."
  value       = local.lb_url
}
