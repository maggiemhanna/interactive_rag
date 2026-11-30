# ==============================================================================
# Availability Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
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

variable "lb_domain" {
  description = "External HTTPS Load Balancer domain probed by synthetic uptime checks."
  type        = string
}

variable "https_forwarding_rule_id" {
  description = "Resource ID of the Port 443 Global HTTPS Forwarding Rule (ensures LB is live before checks)."
  type        = string
}

variable "agent_service_name" {
  description = "Cloud Run service name for agent-api."
  type        = string
}

variable "ingest_service_name" {
  description = "Cloud Run service name for ingest-api."
  type        = string
}

variable "frontend_service_name" {
  description = "Cloud Run service name for frontend."
  type        = string
}

variable "agent_turn_latency_metric_type" {
  description = "Full Cloud Monitoring metric.type for the env-scoped agent_turn_latency_ms metric."
  type        = string
}

variable "notification_channel_ids" {
  description = "Cloud Monitoring notification channel resource names wired to availability alerts."
  type        = list(string)
  default     = []
}

variable "enable_uptime_checks" {
  description = "Enable synthetic HTTPS uptime checks (disable in dev/staging for true scale-to-zero)."
  type        = bool
  default     = true
}

variable "uptime_check_services" {
  description = "Subset of services probed by synthetic HTTPS uptime checks (default omits ingest_api so 4Gi ingest tier scales to zero)."
  type        = list(string)
  default     = ["frontend", "agent_api"]
}

variable "uptime_check_selected_regions" {
  description = "Cloud Monitoring checker locations (empty = all 6 global locations, otherwise >= 3 regions)."
  type        = list(string)
  default     = ["USA_OREGON", "USA_IOWA", "USA_VIRGINIA"]
}

variable "uptime_check_period_seconds" {
  description = "Synthetic HTTPS uptime check probe interval in seconds (60, 300, 600, or 900)."
  type        = number
  default     = 300
}

variable "uptime_check_timeout_seconds" {
  description = "Maximum response timeout in seconds for each synthetic HTTPS uptime check probe."
  type        = number
  default     = 10
}

variable "slo_rolling_period_days" {
  description = "Rolling compliance window in days for Cloud Monitoring SLOs."
  type        = number
  default     = 28
}

variable "slo_agent_availability_goal" {
  description = "Target availability ratio for agent-api non-5xx HTTP requests."
  type        = number
  default     = 0.995
}

variable "slo_agent_latency_goal" {
  description = "Target fraction of Agentic RAG turns completing within slo_agent_latency_threshold_ms."
  type        = number
  default     = 0.95
}

variable "slo_agent_latency_threshold_ms" {
  description = "Upper latency threshold in milliseconds for the agent-api turn latency SLO."
  type        = number
  default     = 15000
}

variable "slo_ingest_availability_goal" {
  description = "Target availability ratio for ingest-api non-5xx HTTP requests."
  type        = number
  default     = 0.995
}

variable "slo_frontend_availability_goal" {
  description = "Target availability ratio for frontend SPA non-5xx HTTP requests."
  type        = number
  default     = 0.999
}

variable "slo_fast_burn_rate_threshold" {
  description = "60-minute error-budget burn-rate multiplier for fast-burn SLO alerting."
  type        = number
  default     = 14.4
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring monitoring API is enabled first."
  type        = list(string)
  default     = []
}
