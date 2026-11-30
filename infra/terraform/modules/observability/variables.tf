# ==============================================================================
# Observability Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "region" {
  description = "Concrete single GCP region for the observability Cloud Logging bucket."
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

variable "ingest_service_name" {
  description = "Cloud Run service name for ingest-api (used to scope Monitoring/Logging filters)."
  type        = string
}

variable "agent_service_name" {
  description = "Cloud Run service name for agent-api (used to scope Monitoring/Logging filters)."
  type        = string
}

variable "frontend_service_name" {
  description = "Cloud Run service name for frontend (used to scope Monitoring/Logging filters)."
  type        = string
}

variable "observability_log_retention_days" {
  description = "Retention period in days for the regional observability & telemetry log bucket."
  type        = number
  default     = 30
}

variable "alert_agent_latency_p95_ms" {
  description = "Threshold in milliseconds for the p95 Agentic RAG turn latency alert."
  type        = number
  default     = 15000
}

variable "alert_memory_utilization_threshold" {
  description = "Threshold ratio for the Cloud Run container memory + /tmp utilization alert."
  type        = number
  default     = 0.85
}

variable "alert_notification_emails" {
  description = "List of email addresses to provision as Cloud Monitoring email notification channels."
  type        = list(string)
  default     = []
}

variable "alert_notification_pubsub_topic" {
  description = "Optional Pub/Sub topic resource name (projects/<p>/topics/<t>) for alert notifications."
  type        = string
  default     = ""
}

variable "alert_notification_channel_ids" {
  description = "List of pre-created Cloud Monitoring notification channel resource names (e.g., Slack, PagerDuty)."
  type        = list(string)
  default     = []
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring logging and monitoring APIs are enabled first."
  type        = list(string)
  default     = []
}
