# ==============================================================================
# 1. Core Project, Single-Region Residency & Deployment Identity
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID where InteractiveRAG will be deployed."
  type        = string
  default     = "interactive-rag"
}

variable "region" {
  description = "Concrete single GCP region for Cloud Run, Cloud KMS, Artifact Registry, GCS, and Vertex AI (must satisfy project gcp.resourceLocations Organization Policy)."
  type        = string
  default     = "us-central1"

  validation {
    condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
    error_message = "var.region must be a concrete single GCP region (e.g., 'us-central1', 'us-west1'), never 'global' or a multi-region ('us', 'eu', 'asia')."
  }
}

variable "app_name" {
  description = "Prefix used for naming GCP resources."
  type        = string
  default     = "interactive-rag"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]*$", var.app_name))
    error_message = "app_name must start with a lowercase letter and contain only lowercase letters, digits, and hyphens."
  }
}

variable "environment" {
  description = "Deployment environment label (e.g., dev, staging, prod)."
  type        = string
  default     = "prod"

  validation {
    condition     = can(regex("^[a-z0-9-]+$", var.environment)) && (length(var.app_name) + length(var.environment) <= 24)
    error_message = "environment must be lowercase alphanumeric/hyphens and length(var.app_name) + length(var.environment) must be <= 24 so service account IDs preserve the full environment suffix."
  }
}

variable "image_tag" {
  description = "Docker image tag in Artifact Registry to deploy (e.g., git SHA or 'latest')."
  type        = string
  default     = "latest"
}

variable "manage_project_singletons" {
  description = "Whether this Terraform state manages project-wide singleton resources (APIs, Artifact Registry, Identity Platform config, Model Armor service agent, project IAM audit config). Set false for secondary environments sharing a GCP project."
  type        = bool
  default     = true
}

# ==============================================================================
# 2. Cloud Run Per-Service Sizing, Concurrency, Autoscaling & /tmp Cache Quotas
# ==============================================================================

variable "ingest_cpu" {
  description = "CPU limit for the ingest-api Cloud Run container."
  type        = string
  default     = "2"
}

variable "ingest_memory" {
  description = "Memory limit for the ingest-api Cloud Run container (shared with /tmp tmpfs ChromaDB & upload staging)."
  type        = string
  default     = "4Gi"
}

variable "ingest_concurrency" {
  description = "Maximum concurrent requests per ingest-api Cloud Run container instance."
  type        = number
  default     = 4

  validation {
    condition     = var.ingest_concurrency >= 1 && var.ingest_concurrency <= 80 && floor(var.ingest_concurrency) == var.ingest_concurrency
    error_message = "ingest_concurrency must be an integer between 1 and 80."
  }
}

variable "ingest_min_instances" {
  description = "Minimum warm Cloud Run instances for ingest-api (0 enables scale-to-zero)."
  type        = number
  default     = 0
}

variable "ingest_max_instances" {
  description = "Maximum Cloud Run instances for ingest-api."
  type        = number
  default     = 5
}

variable "agent_cpu" {
  description = "CPU limit for the agent-api Cloud Run container."
  type        = string
  default     = "2"
}

variable "agent_memory" {
  description = "Memory limit for the agent-api Cloud Run container (shared with warm /tmp tmpfs ChromaDB cache)."
  type        = string
  default     = "2Gi"
}

variable "agent_concurrency" {
  description = "Maximum concurrent requests per agent-api Cloud Run container instance."
  type        = number
  default     = 32

  validation {
    condition     = var.agent_concurrency >= 1 && var.agent_concurrency <= 1000 && floor(var.agent_concurrency) == var.agent_concurrency
    error_message = "agent_concurrency must be an integer between 1 and 1000."
  }
}

variable "agent_min_instances" {
  description = "Minimum warm Cloud Run instances for agent-api."
  type        = number
  default     = 0
}

variable "agent_max_instances" {
  description = "Maximum Cloud Run instances for agent-api."
  type        = number
  default     = 10
}

variable "frontend_cpu" {
  description = "CPU limit for frontend Nginx Cloud Run container."
  type        = string
  default     = "1"
}

variable "frontend_memory" {
  description = "Memory limit for frontend Nginx Cloud Run container."
  type        = string
  default     = "512Mi"
}

variable "frontend_concurrency" {
  description = "Maximum concurrent requests per frontend Nginx Cloud Run container instance."
  type        = number
  default     = 80

  validation {
    condition     = var.frontend_concurrency >= 1 && var.frontend_concurrency <= 1000 && floor(var.frontend_concurrency) == var.frontend_concurrency
    error_message = "frontend_concurrency must be an integer between 1 and 1000."
  }
}

variable "frontend_min_instances" {
  description = "Minimum warm Cloud Run instances for frontend (0 enables scale-to-zero)."
  type        = number
  default     = 0
}

variable "frontend_max_instances" {
  description = "Maximum Cloud Run instances for frontend."
  type        = number
  default     = 5
}

variable "chroma_tmp_max_bytes" {
  description = "Maximum total bytes allowed in /tmp/chroma_db before LRU tenant cache eviction runs (default 512 MiB)."
  type        = number
  default     = 536870912

  validation {
    condition     = var.chroma_tmp_max_bytes >= 67108864 && floor(var.chroma_tmp_max_bytes) == var.chroma_tmp_max_bytes
    error_message = "chroma_tmp_max_bytes must be an integer >= 67108864 (64 MiB)."
  }
}

variable "chroma_tmp_min_free_bytes" {
  description = "Minimum free bytes required on the /tmp RAM disk before LRU tenant cache eviction runs (default 256 MiB)."
  type        = number
  default     = 268435456

  validation {
    condition     = var.chroma_tmp_min_free_bytes >= 67108864 && floor(var.chroma_tmp_min_free_bytes) == var.chroma_tmp_min_free_bytes
    error_message = "chroma_tmp_min_free_bytes must be an integer >= 67108864 (64 MiB)."
  }
}

variable "chroma_lock_ttl_seconds" {
  description = "Distributed GCS ChromaDB write-lock lease TTL in seconds."
  type        = number
  default     = 300

  validation {
    condition     = var.chroma_lock_ttl_seconds > 0
    error_message = "chroma_lock_ttl_seconds must be greater than 0."
  }
}

variable "chroma_lock_timeout_seconds" {
  description = "Maximum seconds to wait when acquiring a per-user distributed GCS ChromaDB write lock."
  type        = number
  default     = 60

  validation {
    condition     = var.chroma_lock_timeout_seconds > 0
    error_message = "chroma_lock_timeout_seconds must be greater than 0."
  }
}

variable "archive_uploads_to_gcs" {
  description = "Archive original uploaded PDF files to gs://<bucket>/users/<uid>/uploads/ during ingestion (false by default to avoid retaining unredacted PII)."
  type        = bool
  default     = false
}

variable "bucket_force_destroy" {
  description = "Allow Terraform to delete the ChromaDB GCS bucket even if non-empty (set true only in dev/ephemeral environments)."
  type        = bool
  default     = false
}

# ==============================================================================
# 3. Storage Encryption at Rest (Cloud KMS CMEK)
# ==============================================================================

variable "kms_key_rotation_days" {
  description = "Automatic Cloud KMS symmetric encryption key rotation interval in days (default 90 days)."
  type        = number
  default     = 90

  validation {
    condition     = var.kms_key_rotation_days >= 1 && var.kms_key_rotation_days <= 3650 && floor(var.kms_key_rotation_days) == var.kms_key_rotation_days
    error_message = "kms_key_rotation_days must be an integer between 1 and 3650 days."
  }
}

variable "kms_destroy_scheduled_duration_days" {
  description = "Soft-delete recovery window in days before scheduled Cloud KMS key version destruction (1 to 120 days)."
  type        = number
  default     = 30

  validation {
    condition     = var.kms_destroy_scheduled_duration_days >= 1 && var.kms_destroy_scheduled_duration_days <= 120 && floor(var.kms_destroy_scheduled_duration_days) == var.kms_destroy_scheduled_duration_days
    error_message = "kms_destroy_scheduled_duration_days must be an integer between 1 and 120 days."
  }
}

# ==============================================================================
# 4. Authentication, CORS & Identity Platform Hardening
# ==============================================================================

variable "extra_allowed_origins" {
  description = "Additional CORS origins allowed to call the backend APIs (e.g., http://localhost:3000 or custom domains)."
  type        = list(string)
  default     = ["http://localhost:3000"]
}

variable "enable_email_password_auth" {
  description = "Enable Email & Password sign-in in Identity Platform and frontend UI (false = Google OIDC only by default)."
  type        = bool
  default     = false
}

variable "disable_user_signup" {
  description = "Disable client-side user creation in Identity Platform (true blocks both email signup and first-time Google OAuth auto-provisioning)."
  type        = bool
  default     = false
}

variable "auth_require_email_verified" {
  description = "Require email_verified=true claim in Firebase ID tokens (always enforced when auth_allowed_email_domains is non-empty)."
  type        = bool
  default     = true
}

variable "auth_allowed_email_domains" {
  description = "Optional comma-separated allowlist of verified email domains permitted to access backend APIs (empty = all verified accounts)."
  type        = string
  default     = ""
}

variable "auth_require_explicit_role" {
  description = "Require explicit custom RBAC role claim ('viewer', 'user', or 'admin') on Firebase ID tokens instead of defaulting to 'user'."
  type        = bool
  default     = false
}

variable "auth_blocking_function_before_create_uri" {
  description = "Optional HTTPS trigger URI for an Identity Platform beforeCreate blocking function."
  type        = string
  default     = ""
}

variable "auth_blocking_function_before_sign_in_uri" {
  description = "Optional HTTPS trigger URI for an Identity Platform beforeSignIn blocking function."
  type        = string
  default     = ""
}

variable "firebase_web_api_key_override" {
  description = "Optional Firebase Web API key used when manage_project_singletons = false in secondary environments."
  type        = string
  sensitive   = true
  default     = ""
}

# ==============================================================================
# 5. Private VPC Subnets, Restricted VIP & Flow Logs
# ==============================================================================

variable "ingest_subnet_cidr" {
  description = "Private CIDR range for the ingest-api Cloud Run Direct VPC Egress subnet (default /24 = 256 IPs; minimum /26)."
  type        = string
  default     = "10.10.1.0/24"

  validation {
    condition     = can(cidrhost(var.ingest_subnet_cidr, 0)) && tonumber(split("/", var.ingest_subnet_cidr)[1]) <= 26
    error_message = "ingest_subnet_cidr must be a valid IPv4 CIDR block with prefix length <= 26 (e.g., 10.10.1.0/24)."
  }
}

variable "agent_subnet_cidr" {
  description = "Private CIDR range for the agent-api Cloud Run Direct VPC Egress subnet (default /24 = 256 IPs; minimum /26)."
  type        = string
  default     = "10.10.2.0/24"

  validation {
    condition     = can(cidrhost(var.agent_subnet_cidr, 0)) && tonumber(split("/", var.agent_subnet_cidr)[1]) <= 26
    error_message = "agent_subnet_cidr must be a valid IPv4 CIDR block with prefix length <= 26 (e.g., 10.10.2.0/24)."
  }
}

variable "psc_subnet_cidr" {
  description = "Private CIDR range for internal regional Private Service Connect endpoints (e.g., Model Armor)."
  type        = string
  default     = "10.10.3.0/28"

  validation {
    condition     = can(cidrhost(var.psc_subnet_cidr, 0))
    error_message = "psc_subnet_cidr must be a valid IPv4 CIDR block (e.g., 10.10.3.0/28)."
  }
}

variable "use_restricted_googleapis_vip" {
  description = "Route *.googleapis.com to VPC-SC-compatible restricted.googleapis.com (199.36.153.4/30)."
  type        = bool
  default     = true
}

variable "private_googleapis_override_hosts" {
  description = "Narrow *.googleapis.com hostnames routed via private.googleapis.com (default www.googleapis.com for Firebase x509 cert fetches)."
  type        = list(string)
  default     = ["www.googleapis.com"]

  validation {
    condition = alltrue([
      for host in var.private_googleapis_override_hosts :
      can(regex("^[a-z0-9.-]+\\.googleapis\\.com\\.?$", host)) &&
      !contains(["restricted.googleapis.com", "restricted.googleapis.com.", "private.googleapis.com", "private.googleapis.com."], host)
    ])
    error_message = "private_googleapis_override_hosts entries must be specific *.googleapis.com hostnames (excluding restricted/private.googleapis.com)."
  }
}

variable "enable_vpc_flow_logs" {
  description = "Enable VPC Flow Logs across the ingest, agent, and PSC subnets."
  type        = bool
  default     = false
}

# ==============================================================================
# 6. Cloud Armor WAF & VPC Service Controls (VPC-SC)
# ==============================================================================

variable "cloud_armor_waf_sensitivity" {
  description = "OWASP CRS v3.3 sensitivity level (1 = minimal false positives for RAG/code payloads, 4 = strictest)."
  type        = number
  default     = 1

  validation {
    condition     = contains([1, 2, 3, 4], var.cloud_armor_waf_sensitivity)
    error_message = "cloud_armor_waf_sensitivity must be 1, 2, 3, or 4."
  }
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

  validation {
    condition     = var.cloud_armor_rate_limit_requests_per_min >= 10 && floor(var.cloud_armor_rate_limit_requests_per_min) == var.cloud_armor_rate_limit_requests_per_min
    error_message = "cloud_armor_rate_limit_requests_per_min must be an integer >= 10."
  }
}

variable "cloud_armor_ingest_rate_limit_requests_per_min" {
  description = "Per-IP HTTP request rate limit per 60s window for ingest-api WAF policy."
  type        = number
  default     = 120

  validation {
    condition     = var.cloud_armor_ingest_rate_limit_requests_per_min >= 10 && floor(var.cloud_armor_ingest_rate_limit_requests_per_min) == var.cloud_armor_ingest_rate_limit_requests_per_min
    error_message = "cloud_armor_ingest_rate_limit_requests_per_min must be an integer >= 10."
  }
}

variable "enable_cloud_armor_adaptive_protection" {
  description = "Enable Cloud Armor Layer-7 Adaptive Protection (false by default; requires Enterprise or Standard alerting opt-in)."
  type        = bool
  default     = false
}

variable "enable_vpc_sc" {
  description = "Enable a declarative VPC Service Controls service perimeter around this project (requires org-level Access Policy)."
  type        = bool
  default     = false
}

variable "vpc_sc_dry_run_only" {
  description = "Keep VPC-SC perimeter in dry-run spec mode without blocking live calls until validated in audit logs."
  type        = bool
  default     = true
}

variable "vpc_sc_access_policy_id" {
  description = "Numeric Access Context Manager Access Policy ID for the GCP organization (required when enable_vpc_sc = true)."
  type        = string
  default     = ""
}

variable "vpc_sc_restricted_services" {
  description = "List of Google Cloud APIs restricted inside the VPC-SC service perimeter when enable_vpc_sc = true."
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

# ==============================================================================
# 7. AI-Specific Security (Model Allowlists, Safety Thresholds & Upload Ceilings)
# ==============================================================================

variable "allowed_llm_models" {
  description = "Comma-separated allowlist of approved regional Vertex AI generative LLM models."
  type        = string
  default     = "gemini-2.5-flash,gemini-2.5-pro,gemini-2.5-flash-lite"
}

variable "allowed_embedding_models" {
  description = "Comma-separated allowlist of approved regional Vertex AI embedding models."
  type        = string
  default     = "gemini-embedding-001,text-embedding-004,text-embedding-005"
}

variable "gemini_safety_threshold" {
  description = "Gemini HarmBlockThreshold applied to all content safety categories."
  type        = string
  default     = "BLOCK_LOW_AND_ABOVE"

  validation {
    condition = contains(
      ["BLOCK_LOW_AND_ABOVE", "BLOCK_MEDIUM_AND_ABOVE", "BLOCK_ONLY_HIGH"],
      var.gemini_safety_threshold
    )
    error_message = "gemini_safety_threshold must be BLOCK_LOW_AND_ABOVE, BLOCK_MEDIUM_AND_ABOVE, or BLOCK_ONLY_HIGH."
  }
}

variable "model_armor_pi_confidence" {
  description = "Model Armor detection confidence threshold for Prompt Injection and Jailbreak screening."
  type        = string
  default     = "MEDIUM_AND_ABOVE"

  validation {
    condition     = contains(["LOW_AND_ABOVE", "MEDIUM_AND_ABOVE", "HIGH"], var.model_armor_pi_confidence)
    error_message = "model_armor_pi_confidence must be LOW_AND_ABOVE, MEDIUM_AND_ABOVE, or HIGH."
  }
}

variable "model_armor_rai_confidence" {
  description = "Model Armor detection confidence threshold for Responsible AI harm categories."
  type        = string
  default     = "MEDIUM_AND_ABOVE"

  validation {
    condition     = contains(["LOW_AND_ABOVE", "MEDIUM_AND_ABOVE", "HIGH"], var.model_armor_rai_confidence)
    error_message = "model_armor_rai_confidence must be LOW_AND_ABOVE, MEDIUM_AND_ABOVE, or HIGH."
  }
}

variable "chunk_block_on_rai" {
  description = "Quarantine retrieved RAG chunks if Model Armor flags Responsible AI categories (default false to avoid false positives on domain PDFs)."
  type        = bool
  default     = false
}

variable "max_upload_mb" {
  description = "Maximum allowed file size (in MiB) per uploaded PDF."
  type        = number
  default     = 20
}

variable "max_files_per_request" {
  description = "Maximum number of PDF files accepted in a single ingestion request."
  type        = number
  default     = 10
}

variable "max_chunks_per_ingest" {
  description = "Maximum total text chunks allowed in a single ingestion request."
  type        = number
  default     = 1000
}

variable "max_query_chars" {
  description = "Maximum character length allowed for user search and agent queries."
  type        = number
  default     = 4000
}

variable "agent_recursion_limit" {
  description = "LangGraph recursion_limit ceiling bounding back-and-forth retrieval loops."
  type        = number
  default     = 6
}

# ==============================================================================
# 8. Compliance, Audit Logging & Runtime Policy Enforcement
# ==============================================================================

variable "audit_log_retention_days" {
  description = "Retention period in days for the regional Cloud Logging compliance audit bucket (1 to 3650 days)."
  type        = number
  default     = 365

  validation {
    condition     = var.audit_log_retention_days >= 1 && var.audit_log_retention_days <= 3650
    error_message = "audit_log_retention_days must be between 1 and 3650 days."
  }
}

variable "audit_log_bucket_locked" {
  description = "Irreversibly lock retention on the regional Cloud Logging audit bucket (WORM immutability; enable only in strict regulated production)."
  type        = bool
  default     = false
}

variable "lb_log_sample_rate" {
  description = "Sampling rate (0.0 to 1.0) for External HTTPS Load Balancer HTTP access logs on backend services."
  type        = number
  default     = 1.0

  validation {
    condition     = var.lb_log_sample_rate >= 0.0 && var.lb_log_sample_rate <= 1.0
    error_message = "lb_log_sample_rate must be between 0.0 and 1.0."
  }
}

variable "model_armor_fail_closed" {
  description = "Fail closed with HTTP 503 when Cloud Model Armor or Cloud DLP screening is unconfigured or unavailable."
  type        = bool
  default     = true
}

variable "rate_limit_ingest_per_minute" {
  description = "Maximum PDF ingestion requests permitted per authenticated user per sliding 60-second window."
  type        = number
  default     = 10

  validation {
    condition     = var.rate_limit_ingest_per_minute >= 1 && floor(var.rate_limit_ingest_per_minute) == var.rate_limit_ingest_per_minute
    error_message = "rate_limit_ingest_per_minute must be a positive integer (>= 1)."
  }
}

variable "rate_limit_query_per_minute" {
  description = "Maximum vector search or agent query requests permitted per authenticated user per sliding 60-second window."
  type        = number
  default     = 30

  validation {
    condition     = var.rate_limit_query_per_minute >= 1 && floor(var.rate_limit_query_per_minute) == var.rate_limit_query_per_minute
    error_message = "rate_limit_query_per_minute must be a positive integer (>= 1)."
  }
}

variable "max_collections_per_user" {
  description = "Maximum number of distinct ChromaDB collections an authenticated user may create."
  type        = number
  default     = 20

  validation {
    condition     = var.max_collections_per_user >= 1 && floor(var.max_collections_per_user) == var.max_collections_per_user
    error_message = "max_collections_per_user must be a positive integer (>= 1)."
  }
}

# ==============================================================================
# 9. Observability, Alert Notification Channels & Thresholds
# ==============================================================================

variable "observability_log_retention_days" {
  description = "Retention period in days for the regional Cloud Logging observability & telemetry bucket (1 to 3650 days)."
  type        = number
  default     = 30

  validation {
    condition     = var.observability_log_retention_days >= 1 && var.observability_log_retention_days <= 3650
    error_message = "observability_log_retention_days must be between 1 and 3650 days."
  }
}

variable "alert_agent_latency_p95_ms" {
  description = "Threshold in milliseconds for the p95 Agentic RAG turn latency Cloud Monitoring alert policy."
  type        = number
  default     = 15000

  validation {
    condition     = var.alert_agent_latency_p95_ms >= 1000
    error_message = "alert_agent_latency_p95_ms must be >= 1000 ms."
  }
}

variable "alert_memory_utilization_threshold" {
  description = "Threshold ratio (0.50 to 0.99) for the Cloud Run container memory + /tmp tmpfs utilization alert policy."
  type        = number
  default     = 0.85

  validation {
    condition     = var.alert_memory_utilization_threshold >= 0.50 && var.alert_memory_utilization_threshold <= 0.99
    error_message = "alert_memory_utilization_threshold must be between 0.50 and 0.99."
  }
}

variable "alert_notification_emails" {
  description = "List of email addresses to register as Cloud Monitoring notification channels for alerts."
  type        = list(string)
  default     = []

  validation {
    condition = alltrue([
      for addr in var.alert_notification_emails :
      can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", addr))
    ])
    error_message = "Every entry in alert_notification_emails must be a valid email address."
  }
}

variable "alert_notification_pubsub_topic" {
  description = "Optional Pub/Sub topic resource name (projects/<project>/topics/<topic>) for alert notifications."
  type        = string
  default     = ""

  validation {
    condition     = trimspace(var.alert_notification_pubsub_topic) == "" || can(regex("^projects/[^/]+/topics/[^/]+$", trimspace(var.alert_notification_pubsub_topic)))
    error_message = "alert_notification_pubsub_topic must be empty or match projects/<project>/topics/<topic>."
  }
}

variable "alert_notification_channel_ids" {
  description = "Optional list of pre-created Cloud Monitoring notification channel resource names (projects/<project>/notificationChannels/<id>)."
  type        = list(string)
  default     = []

  validation {
    condition = alltrue([
      for id in var.alert_notification_channel_ids :
      can(regex("^projects/[^/]+/notificationChannels/[^/]+$", trimspace(id)))
    ])
    error_message = "Every entry in alert_notification_channel_ids must match projects/<project>/notificationChannels/<id>."
  }
}

# ==============================================================================
# 10. Availability Design (Hybrid Uptime Checks & Declarative SLOs)
# ==============================================================================

variable "enable_uptime_checks" {
  description = "Override synthetic HTTPS uptime checks (null = enabled in prod, disabled in dev/staging for true scale-to-zero)."
  type        = bool
  default     = null
}

variable "uptime_check_services" {
  description = "Services probed by synthetic HTTPS uptime checks when enabled (default omits ingest_api so 4Gi ingest scales to zero)."
  type        = list(string)
  default     = ["frontend", "agent_api"]

  validation {
    condition = alltrue([
      for svc in var.uptime_check_services :
      contains(["frontend", "ingest_api", "agent_api"], svc)
    ])
    error_message = "uptime_check_services entries must be drawn from [\"frontend\", \"ingest_api\", \"agent_api\"]."
  }
}

variable "uptime_check_selected_regions" {
  description = "Cloud Monitoring uptime checker locations (empty = all 6 global locations; otherwise >= 3 regions)."
  type        = list(string)
  default     = ["USA_OREGON", "USA_IOWA", "USA_VIRGINIA"]

  validation {
    condition     = length(var.uptime_check_selected_regions) == 0 || length(var.uptime_check_selected_regions) >= 3
    error_message = "uptime_check_selected_regions must be empty (all 6 global checkers) or specify at least 3 regions (GCP API minimum)."
  }
}

variable "uptime_check_period_seconds" {
  description = "Synthetic HTTPS uptime check probe interval in seconds (60, 300, 600, or 900; default 300s)."
  type        = number
  default     = 300

  validation {
    condition     = contains([60, 300, 600, 900], var.uptime_check_period_seconds)
    error_message = "uptime_check_period_seconds must be one of 60, 300, 600, or 900."
  }
}

variable "uptime_check_timeout_seconds" {
  description = "Maximum response timeout in seconds for each synthetic HTTPS uptime check probe (1 to 60)."
  type        = number
  default     = 10

  validation {
    condition     = var.uptime_check_timeout_seconds >= 1 && var.uptime_check_timeout_seconds <= 60 && floor(var.uptime_check_timeout_seconds) == var.uptime_check_timeout_seconds
    error_message = "uptime_check_timeout_seconds must be an integer between 1 and 60."
  }
}

variable "slo_rolling_period_days" {
  description = "Rolling compliance window in days for Cloud Monitoring SLOs (1 to 30; default 28 days)."
  type        = number
  default     = 28

  validation {
    condition     = var.slo_rolling_period_days >= 1 && var.slo_rolling_period_days <= 30 && floor(var.slo_rolling_period_days) == var.slo_rolling_period_days
    error_message = "slo_rolling_period_days must be an integer between 1 and 30."
  }
}

variable "slo_agent_availability_goal" {
  description = "Target availability ratio (0.90 to 0.9999) for agent-api non-5xx HTTP requests (default 0.995 = 99.5%)."
  type        = number
  default     = 0.995

  validation {
    condition     = var.slo_agent_availability_goal >= 0.90 && var.slo_agent_availability_goal <= 0.9999
    error_message = "slo_agent_availability_goal must be between 0.90 and 0.9999."
  }
}

variable "slo_agent_latency_goal" {
  description = "Target fraction (0.80 to 0.999) of Agentic RAG turns completing within slo_agent_latency_threshold_ms (default 0.95 = 95%)."
  type        = number
  default     = 0.95

  validation {
    condition     = var.slo_agent_latency_goal >= 0.80 && var.slo_agent_latency_goal <= 0.999
    error_message = "slo_agent_latency_goal must be between 0.80 and 0.999."
  }
}

variable "slo_agent_latency_threshold_ms" {
  description = "Upper latency threshold in milliseconds for the agent-api turn latency SLO distribution cut (default 15000 ms)."
  type        = number
  default     = 15000

  validation {
    condition     = var.slo_agent_latency_threshold_ms >= 1000
    error_message = "slo_agent_latency_threshold_ms must be >= 1000 ms."
  }
}

variable "slo_ingest_availability_goal" {
  description = "Target availability ratio (0.90 to 0.9999) for ingest-api non-5xx HTTP requests (default 0.995 = 99.5%)."
  type        = number
  default     = 0.995

  validation {
    condition     = var.slo_ingest_availability_goal >= 0.90 && var.slo_ingest_availability_goal <= 0.9999
    error_message = "slo_ingest_availability_goal must be between 0.90 and 0.9999."
  }
}

variable "slo_frontend_availability_goal" {
  description = "Target availability ratio (0.95 to 0.9999) for frontend SPA non-5xx HTTP requests (default 0.999 = 99.9%)."
  type        = number
  default     = 0.999

  validation {
    condition     = var.slo_frontend_availability_goal >= 0.95 && var.slo_frontend_availability_goal <= 0.9999
    error_message = "slo_frontend_availability_goal must be between 0.95 and 0.9999."
  }
}

variable "slo_fast_burn_rate_threshold" {
  description = "60-minute error-budget burn-rate multiplier for fast-burn SLO alerting (default 14.4 = 2% of 28d budget in 1h)."
  type        = number
  default     = 14.4

  validation {
    condition     = var.slo_fast_burn_rate_threshold >= 1.0 && var.slo_fast_burn_rate_threshold <= 100.0
    error_message = "slo_fast_burn_rate_threshold must be between 1.0 and 100.0."
  }
}
