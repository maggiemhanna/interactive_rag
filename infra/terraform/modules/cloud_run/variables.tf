# ==============================================================================
# Cloud Run Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "region" {
  description = "Concrete single GCP region for all Cloud Run Gen2 services."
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

variable "artifact_registry_url" {
  description = "Artifact Registry repository base URL."
  type        = string
}

variable "image_tag" {
  description = "Docker image tag to deploy."
  type        = string
}

variable "backend_sa_email" {
  description = "Service account email attached to ingest-api and agent-api."
  type        = string
}

variable "frontend_sa_email" {
  description = "Service account email attached to frontend."
  type        = string
}

variable "vpc_name" {
  description = "Custom VPC name for Direct VPC Egress."
  type        = string
}

variable "ingest_subnet_name" {
  description = "Direct VPC Egress subnetwork name for ingest-api."
  type        = string
}

variable "agent_subnet_name" {
  description = "Direct VPC Egress subnetwork name for agent-api."
  type        = string
}

variable "ingest_network_tag" {
  description = "VPC network tag for ingest-api firewall rules."
  type        = string
}

variable "agent_network_tag" {
  description = "VPC network tag for agent-api firewall rules."
  type        = string
}

variable "chroma_bucket_name" {
  description = "Private CMEK-encrypted GCS bucket name for ChromaDB persistence."
  type        = string
}

variable "model_armor_template_id" {
  description = "Full resource ID of the regional Model Armor template."
  type        = string
}

variable "lb_url" {
  description = "Primary HTTPS Load Balancer origin URL."
  type        = string
}

variable "frontend_deterministic_domain" {
  description = "Deterministic Cloud Run domain for frontend."
  type        = string
}

variable "extra_allowed_origins" {
  description = "Additional CORS origins."
  type        = list(string)
  default     = ["http://localhost:3000"]
}

variable "firebase_web_api_key" {
  description = "Public browser Firebase / Identity Platform Web API key."
  type        = string
  sensitive   = true
  default     = ""
}

variable "enable_email_password_auth" {
  description = "Whether email/password authentication UI should be shown on frontend."
  type        = bool
  default     = false
}

variable "disable_user_signup" {
  description = "Whether self-service account creation is disabled."
  type        = bool
  default     = false
}

variable "auth_require_email_verified" {
  description = "Require verified email claim in Firebase ID tokens."
  type        = bool
  default     = true
}

variable "auth_allowed_email_domains" {
  description = "Comma-separated email domain allowlist (empty = any verified account)."
  type        = string
  default     = ""
}

variable "auth_require_explicit_role" {
  description = "Require explicit custom RBAC role claim on Firebase tokens instead of defaulting to 'user'."
  type        = bool
  default     = false
}

variable "ingest_cpu" {
  description = "CPU limit for ingest-api."
  type        = string
}

variable "ingest_memory" {
  description = "Memory limit for ingest-api."
  type        = string
}

variable "ingest_concurrency" {
  description = "Max concurrent requests per ingest-api instance."
  type        = number
}

variable "ingest_min_instances" {
  description = "Minimum warm instances for ingest-api."
  type        = number
}

variable "ingest_max_instances" {
  description = "Maximum instances for ingest-api."
  type        = number
}

variable "agent_cpu" {
  description = "CPU limit for agent-api."
  type        = string
}

variable "agent_memory" {
  description = "Memory limit for agent-api."
  type        = string
}

variable "agent_concurrency" {
  description = "Max concurrent requests per agent-api instance."
  type        = number
}

variable "agent_min_instances" {
  description = "Minimum warm instances for agent-api."
  type        = number
}

variable "agent_max_instances" {
  description = "Maximum instances for agent-api."
  type        = number
}

variable "frontend_cpu" {
  description = "CPU limit for frontend."
  type        = string
}

variable "frontend_memory" {
  description = "Memory limit for frontend."
  type        = string
}

variable "frontend_concurrency" {
  description = "Max concurrent requests per frontend instance."
  type        = number
}

variable "frontend_min_instances" {
  description = "Minimum warm instances for frontend."
  type        = number
}

variable "frontend_max_instances" {
  description = "Maximum instances for frontend."
  type        = number
}

variable "chroma_tmp_max_bytes" {
  description = "Max bytes in /tmp/chroma_db before LRU eviction."
  type        = number
}

variable "chroma_tmp_min_free_bytes" {
  description = "Min free bytes on /tmp before LRU eviction."
  type        = number
}

variable "chroma_lock_ttl_seconds" {
  description = "GCS ChromaDB write-lock TTL in seconds."
  type        = number
}

variable "chroma_lock_timeout_seconds" {
  description = "GCS ChromaDB write-lock acquisition timeout in seconds."
  type        = number
}

variable "archive_uploads_to_gcs" {
  description = "Archive raw uploaded PDFs to GCS (false by default for zero unredacted PII at rest)."
  type        = bool
  default     = false
}

variable "allowed_llm_models" {
  description = "Comma-separated allowlist of Vertex AI Gemini models."
  type        = string
}

variable "allowed_embedding_models" {
  description = "Comma-separated allowlist of Vertex AI embedding models."
  type        = string
}

variable "gemini_safety_threshold" {
  description = "Vertex AI Gemini HarmBlockThreshold."
  type        = string
}

variable "model_armor_fail_closed" {
  description = "Fail closed with HTTP 503 when Model Armor is unavailable."
  type        = bool
}

variable "chunk_block_on_rai" {
  description = "Quarantine retrieved RAG chunks that trigger Model Armor RAI flags."
  type        = bool
  default     = false
}

variable "max_upload_mb" {
  description = "Max upload size per PDF in MiB."
  type        = number
}

variable "max_files_per_request" {
  description = "Max PDF files per ingest request."
  type        = number
}

variable "max_chunks_per_ingest" {
  description = "Max text chunks per ingest request."
  type        = number
}

variable "max_query_chars" {
  description = "Max characters per user query."
  type        = number
}

variable "agent_recursion_limit" {
  description = "LangGraph recursion limit."
  type        = number
}

variable "rate_limit_ingest_per_minute" {
  description = "Max ingest requests per user per minute."
  type        = number
}

variable "rate_limit_query_per_minute" {
  description = "Max query/agent requests per user per minute."
  type        = number
}

variable "max_collections_per_user" {
  description = "Max ChromaDB collections per user."
  type        = number
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring run API is enabled first."
  type        = list(string)
  default     = []
}
