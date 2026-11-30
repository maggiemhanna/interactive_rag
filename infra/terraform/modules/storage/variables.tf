# ==============================================================================
# Storage Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "project_number" {
  description = "Numeric GCP Project Number used for globally unique bucket naming."
  type        = string
}

variable "region" {
  description = "Concrete single GCP region for KMS keys and Cloud Storage bucket."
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

variable "bucket_force_destroy" {
  description = "Allow Terraform to delete the ChromaDB GCS bucket even if non-empty."
  type        = bool
  default     = false
}

variable "kms_key_rotation_days" {
  description = "Automatic Cloud KMS symmetric key rotation interval in days."
  type        = number
  default     = 90
}

variable "kms_destroy_scheduled_duration_days" {
  description = "Soft-delete recovery window in days before scheduled Cloud KMS key version destruction."
  type        = number
  default     = 30
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring storage and cloudkms APIs are enabled first."
  type        = list(string)
  default     = []
}
