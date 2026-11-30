# ==============================================================================
# IAM Module — Input Variables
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

variable "chroma_bucket_name" {
  description = "Name of the private ChromaDB GCS bucket for bucket-scoped IAM binding."
  type        = string
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring iam API is enabled first."
  type        = list(string)
  default     = []
}
