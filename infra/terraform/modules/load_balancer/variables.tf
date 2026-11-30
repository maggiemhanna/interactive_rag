# ==============================================================================
# Load Balancer Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "region" {
  description = "Concrete single GCP region hosting the Serverless NEGs."
  type        = string
}

variable "app_name" {
  description = "Application resource naming prefix."
  type        = string
}

variable "environment" {
  description = "Deployment environment label (e.g., dev, staging, prod)."
  type        = string
}

variable "lb_ip_id" {
  description = "Resource ID of the static global IPv4 address from modules/network."
  type        = string
}

variable "lb_domain" {
  description = "Managed TLS domain (sslip.io) matching lb_ip."
  type        = string
}

variable "frontend_service_name" {
  description = "Cloud Run service name for frontend."
  type        = string
}

variable "ingest_service_name" {
  description = "Cloud Run service name for ingest-api."
  type        = string
}

variable "agent_service_name" {
  description = "Cloud Run service name for agent-api."
  type        = string
}

variable "waf_policy_id" {
  description = "Cloud Armor security policy ID for frontend and agent-api."
  type        = string
}

variable "ingest_waf_policy_id" {
  description = "Cloud Armor security policy ID for ingest-api."
  type        = string
}

variable "lb_log_sample_rate" {
  description = "Sampling rate (0.0 to 1.0) for HTTPS Load Balancer access logs."
  type        = number
  default     = 1.0
}
