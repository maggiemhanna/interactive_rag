# ==============================================================================
# Compliance Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "region" {
  description = "Concrete single GCP region for the compliance audit log bucket."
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

variable "audit_log_retention_days" {
  description = "Retention period in days for the regional compliance audit log bucket."
  type        = number
  default     = 365
}

variable "audit_log_bucket_locked" {
  description = "Irreversibly lock retention on the regional compliance audit log bucket."
  type        = bool
  default     = false
}

variable "manage_project_singletons" {
  description = "Manage project-wide IAM audit config singletons in this state."
  type        = bool
  default     = true
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring logging API is enabled first."
  type        = list(string)
  default     = []
}
