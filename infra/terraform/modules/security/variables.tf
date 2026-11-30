# ==============================================================================
# Security Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "project_number" {
  description = "Numeric GCP Project Number used for VPC-SC perimeter resource lists."
  type        = string
}

variable "region" {
  description = "Concrete single GCP region for Cloud DLP templates and Model Armor."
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

variable "model_armor_pi_confidence" {
  description = "Model Armor confidence threshold for prompt injection and jailbreak detection."
  type        = string
}

variable "model_armor_rai_confidence" {
  description = "Model Armor confidence threshold for Responsible AI harm categories."
  type        = string
}

variable "manage_project_singletons" {
  description = "Manage project-wide Model Armor service identity and DLP IAM bindings in this state."
  type        = bool
  default     = true
}

variable "cloud_armor_waf_sensitivity" {
  description = "OWASP CRS v3.3 sensitivity level (1 = lowest false positives for RAG/code snippets, 4 = strictest)."
  type        = number
  default     = 1
}

variable "cloud_armor_preview_mode" {
  description = "Run Cloud Armor WAF rules in preview-only mode (false = active enforcement)."
  type        = bool
  default     = false
}

variable "cloud_armor_rate_limit_requests_per_min" {
  description = "Per-IP HTTP request rate limit per 60s window for frontend and agent-api WAF policy."
  type        = number
  default     = 300
}

variable "cloud_armor_ingest_rate_limit_requests_per_min" {
  description = "Per-IP HTTP request rate limit per 60s window for ingest-api WAF policy."
  type        = number
  default     = 120
}

variable "enable_cloud_armor_adaptive_protection" {
  description = "Enable Cloud Armor Layer-7 Adaptive Protection (requires Standard alerting or Cloud Armor Enterprise)."
  type        = bool
  default     = false
}

variable "enable_vpc_sc" {
  description = "Enable a declarative VPC Service Controls service perimeter around this project."
  type        = bool
  default     = false
}

variable "vpc_sc_dry_run_only" {
  description = "Keep VPC-SC perimeter in dry-run spec mode without enforcing live blocks (recommended during initial rollout)."
  type        = bool
  default     = true
}

variable "vpc_sc_access_policy_id" {
  description = "Numeric Access Context Manager Access Policy ID for the organization when enable_vpc_sc = true."
  type        = string
  default     = ""
}

variable "vpc_sc_restricted_services" {
  description = "GCP APIs protected inside the VPC-SC service perimeter when enable_vpc_sc = true."
  type        = list(string)
  default = [
    "storage.googleapis.com",
    "aiplatform.googleapis.com",
    "dlp.googleapis.com",
    "modelarmor.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "cloudtrace.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudkms.googleapis.com",
    "run.googleapis.com",
  ]
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring compute, dlp, modelarmor, and accesscontextmanager APIs are enabled first."
  type        = list(string)
  default     = []
}
