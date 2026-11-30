# ==============================================================================
# Cloud Run Module — Gen2 Microservices (`ingest-api`, `agent-api`, `frontend`)
# ==============================================================================

locals {
  ingest_service_name   = "${var.app_name}-ingest-${var.environment}"
  agent_service_name    = "${var.app_name}-agent-${var.environment}"
  frontend_service_name = "${var.app_name}-frontend-${var.environment}"

  frontend_deterministic_url = "https://${var.frontend_deterministic_domain}"

  allowed_origins_csv = join(
    ",",
    distinct(concat([var.lb_url, local.frontend_deterministic_url], var.extra_allowed_origins))
  )

  backend_image  = "${var.artifact_registry_url}/backend:${var.image_tag}"
  frontend_image = "${var.artifact_registry_url}/frontend:${var.image_tag}"

  audit_log_name     = "interactiverag-audit-${var.environment}"
  telemetry_log_name = "interactiverag-telemetry-${var.environment}"
}

# ==============================================================================
# 1. Dedicated Write-Path Document Ingestion Service (`src/ingest/app.py`)
# ==============================================================================

resource "google_cloud_run_v2_service" "ingest_api" {
  name                 = local.ingest_service_name
  location             = var.region
  project              = var.project_id
  ingress              = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  invoker_iam_disabled = true
  deletion_protection  = var.environment == "prod"

  template {
    service_account                  = var.backend_sa_email
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2"
    timeout                          = "300s"
    max_instance_request_concurrency = var.ingest_concurrency

    vpc_access {
      egress = "ALL_TRAFFIC"
      network_interfaces {
        network    = var.vpc_name
        subnetwork = var.ingest_subnet_name
        tags       = [var.ingest_network_tag]
      }
    }

    scaling {
      min_instance_count = var.ingest_min_instances
      max_instance_count = var.ingest_max_instances
    }

    containers {
      image = local.backend_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = var.ingest_cpu
          memory = var.ingest_memory
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      startup_probe {
        initial_delay_seconds = 2
        period_seconds        = 5
        timeout_seconds       = 3
        failure_threshold     = 12

        http_get {
          path = "/health"
          port = 8080
        }
      }

      liveness_probe {
        initial_delay_seconds = 0
        period_seconds        = 30
        timeout_seconds       = 5
        failure_threshold     = 3

        http_get {
          path = "/health"
          port = 8080
        }
      }

      env {
        name  = "APP_MODULE"
        value = "src.ingest.app:app"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "FIREBASE_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "AUTH_CHECK_REVOKED"
        value = "true"
      }
      env {
        name  = "AUTH_REQUIRE_EMAIL_VERIFIED"
        value = tostring(var.auth_require_email_verified)
      }
      env {
        name  = "AUTH_ALLOWED_EMAIL_DOMAINS"
        value = var.auth_allowed_email_domains
      }
      env {
        name  = "AUTH_REQUIRE_EXPLICIT_ROLE"
        value = tostring(var.auth_require_explicit_role)
      }
      env {
        name  = "GCS_BUCKET_NAME"
        value = var.chroma_bucket_name
      }
      env {
        name  = "LOCAL_CHROMA_ROOT"
        value = "/tmp/chroma_db"
      }
      env {
        name  = "UPLOAD_TMP_ROOT"
        value = "/tmp/uploads"
      }
      env {
        name  = "ARCHIVE_UPLOADS_TO_GCS"
        value = tostring(var.archive_uploads_to_gcs)
      }
      env {
        name  = "CHROMA_LOCK_TTL_SECONDS"
        value = tostring(var.chroma_lock_ttl_seconds)
      }
      env {
        name  = "CHROMA_LOCK_TIMEOUT_SECONDS"
        value = tostring(var.chroma_lock_timeout_seconds)
      }
      env {
        name  = "CHROMA_TMP_MAX_BYTES"
        value = tostring(var.chroma_tmp_max_bytes)
      }
      env {
        name  = "CHROMA_TMP_MIN_FREE_BYTES"
        value = tostring(var.chroma_tmp_min_free_bytes)
      }
      env {
        name  = "ALLOWED_ORIGINS"
        value = local.allowed_origins_csv
      }
      env {
        name  = "ANONYMIZED_TELEMETRY"
        value = "FALSE"
      }
      env {
        name  = "MODEL_ARMOR_TEMPLATE_ID"
        value = var.model_armor_template_id
      }
      env {
        name  = "MODEL_ARMOR_LOCATION"
        value = var.region
      }
      env {
        name  = "MODEL_ARMOR_FAIL_CLOSED"
        value = tostring(var.model_armor_fail_closed)
      }
      env {
        name  = "ALLOWED_EMBEDDING_MODELS"
        value = var.allowed_embedding_models
      }
      env {
        name  = "MAX_UPLOAD_MB"
        value = tostring(var.max_upload_mb)
      }
      env {
        name  = "MAX_FILES_PER_REQUEST"
        value = tostring(var.max_files_per_request)
      }
      env {
        name  = "MAX_CHUNKS_PER_INGEST"
        value = tostring(var.max_chunks_per_ingest)
      }
      env {
        name  = "RATE_LIMIT_INGEST_PER_MINUTE"
        value = tostring(var.rate_limit_ingest_per_minute)
      }
      env {
        name  = "MAX_COLLECTIONS_PER_USER"
        value = tostring(var.max_collections_per_user)
      }
      env {
        name  = "AUDIT_LOG_NAME"
        value = local.audit_log_name
      }
      env {
        name  = "AUDIT_CLOUD_LOGGING_ENABLED"
        value = "true"
      }
      env {
        name  = "TELEMETRY_LOG_NAME"
        value = local.telemetry_log_name
      }
      env {
        name  = "TELEMETRY_CLOUD_LOGGING_ENABLED"
        value = "true"
      }
      env {
        name  = "STRUCTURED_LOGGING"
        value = "true"
      }
      env {
        name  = "CLOUD_TRACE_ENABLED"
        value = "true"
      }
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# ==============================================================================
# 2. Interactive Read & Control-Plane Service (`src/agent/app.py`)
# ==============================================================================

resource "google_cloud_run_v2_service" "agent_api" {
  name                 = local.agent_service_name
  location             = var.region
  project              = var.project_id
  ingress              = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  invoker_iam_disabled = true
  deletion_protection  = var.environment == "prod"

  template {
    service_account                  = var.backend_sa_email
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2"
    timeout                          = "300s"
    session_affinity                 = true
    max_instance_request_concurrency = var.agent_concurrency

    vpc_access {
      egress = "ALL_TRAFFIC"
      network_interfaces {
        network    = var.vpc_name
        subnetwork = var.agent_subnet_name
        tags       = [var.agent_network_tag]
      }
    }

    scaling {
      min_instance_count = var.agent_min_instances
      max_instance_count = var.agent_max_instances
    }

    containers {
      image = local.backend_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = var.agent_cpu
          memory = var.agent_memory
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      startup_probe {
        initial_delay_seconds = 2
        period_seconds        = 5
        timeout_seconds       = 3
        failure_threshold     = 12

        http_get {
          path = "/health"
          port = 8080
        }
      }

      liveness_probe {
        initial_delay_seconds = 0
        period_seconds        = 30
        timeout_seconds       = 5
        failure_threshold     = 3

        http_get {
          path = "/health"
          port = 8080
        }
      }

      env {
        name  = "APP_MODULE"
        value = "src.agent.app:app"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "FIREBASE_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "AUTH_CHECK_REVOKED"
        value = "true"
      }
      env {
        name  = "AUTH_REQUIRE_EMAIL_VERIFIED"
        value = tostring(var.auth_require_email_verified)
      }
      env {
        name  = "AUTH_ALLOWED_EMAIL_DOMAINS"
        value = var.auth_allowed_email_domains
      }
      env {
        name  = "AUTH_REQUIRE_EXPLICIT_ROLE"
        value = tostring(var.auth_require_explicit_role)
      }
      env {
        name  = "GCS_BUCKET_NAME"
        value = var.chroma_bucket_name
      }
      env {
        name  = "LOCAL_CHROMA_ROOT"
        value = "/tmp/chroma_db"
      }
      env {
        name  = "UPLOAD_TMP_ROOT"
        value = "/tmp/uploads"
      }
      env {
        name  = "CHROMA_LOCK_TTL_SECONDS"
        value = tostring(var.chroma_lock_ttl_seconds)
      }
      env {
        name  = "CHROMA_LOCK_TIMEOUT_SECONDS"
        value = tostring(var.chroma_lock_timeout_seconds)
      }
      env {
        name  = "CHROMA_TMP_MAX_BYTES"
        value = tostring(var.chroma_tmp_max_bytes)
      }
      env {
        name  = "CHROMA_TMP_MIN_FREE_BYTES"
        value = tostring(var.chroma_tmp_min_free_bytes)
      }
      env {
        name  = "ALLOWED_ORIGINS"
        value = local.allowed_origins_csv
      }
      env {
        name  = "ANONYMIZED_TELEMETRY"
        value = "FALSE"
      }
      env {
        name  = "MODEL_ARMOR_TEMPLATE_ID"
        value = var.model_armor_template_id
      }
      env {
        name  = "MODEL_ARMOR_LOCATION"
        value = var.region
      }
      env {
        name  = "MODEL_ARMOR_FAIL_CLOSED"
        value = tostring(var.model_armor_fail_closed)
      }
      env {
        name  = "CHUNK_BLOCK_ON_RAI"
        value = tostring(var.chunk_block_on_rai)
      }
      env {
        name  = "GEMINI_SAFETY_THRESHOLD"
        value = var.gemini_safety_threshold
      }
      env {
        name  = "ALLOWED_LLM_MODELS"
        value = var.allowed_llm_models
      }
      env {
        name  = "ALLOWED_EMBEDDING_MODELS"
        value = var.allowed_embedding_models
      }
      env {
        name  = "MAX_QUERY_CHARS"
        value = tostring(var.max_query_chars)
      }
      env {
        name  = "AGENT_RECURSION_LIMIT"
        value = tostring(var.agent_recursion_limit)
      }
      env {
        name  = "RATE_LIMIT_QUERY_PER_MINUTE"
        value = tostring(var.rate_limit_query_per_minute)
      }
      env {
        name  = "MAX_COLLECTIONS_PER_USER"
        value = tostring(var.max_collections_per_user)
      }
      env {
        name  = "AUDIT_LOG_NAME"
        value = local.audit_log_name
      }
      env {
        name  = "AUDIT_CLOUD_LOGGING_ENABLED"
        value = "true"
      }
      env {
        name  = "TELEMETRY_LOG_NAME"
        value = local.telemetry_log_name
      }
      env {
        name  = "TELEMETRY_CLOUD_LOGGING_ENABLED"
        value = "true"
      }
      env {
        name  = "STRUCTURED_LOGGING"
        value = "true"
      }
      env {
        name  = "CLOUD_TRACE_ENABLED"
        value = "true"
      }
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# ==============================================================================
# 3. React SPA + Nginx Frontend Service (`infra/docker/Dockerfile.frontend`)
# ==============================================================================

resource "google_cloud_run_v2_service" "frontend" {
  name                 = local.frontend_service_name
  location             = var.region
  project              = var.project_id
  ingress              = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  invoker_iam_disabled = true
  deletion_protection  = var.environment == "prod"

  template {
    service_account                  = var.frontend_sa_email
    execution_environment            = "EXECUTION_ENVIRONMENT_GEN2"
    timeout                          = "60s"
    max_instance_request_concurrency = var.frontend_concurrency

    scaling {
      min_instance_count = var.frontend_min_instances
      max_instance_count = var.frontend_max_instances
    }

    containers {
      image = local.frontend_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = var.frontend_cpu
          memory = var.frontend_memory
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      startup_probe {
        initial_delay_seconds = 0
        period_seconds        = 3
        timeout_seconds       = 2
        failure_threshold     = 10

        http_get {
          path = "/healthz"
          port = 8080
        }
      }

      liveness_probe {
        initial_delay_seconds = 0
        period_seconds        = 30
        timeout_seconds       = 3
        failure_threshold     = 3

        http_get {
          path = "/healthz"
          port = 8080
        }
      }

      env {
        name  = "INGESTION_API_URL"
        value = "/api/ingest"
      }
      env {
        name  = "AGENT_API_URL"
        value = "/api/agent"
      }
      env {
        name  = "FIREBASE_API_KEY"
        value = var.firebase_web_api_key
      }
      env {
        name  = "FIREBASE_AUTH_DOMAIN"
        value = "${var.project_id}.firebaseapp.com"
      }
      env {
        name  = "FIREBASE_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "ALLOWED_LLM_MODELS"
        value = var.allowed_llm_models
      }
      env {
        name  = "ALLOWED_EMBEDDING_MODELS"
        value = var.allowed_embedding_models
      }
      env {
        name  = "ENABLE_EMAIL_AUTH"
        value = tostring(var.enable_email_password_auth)
      }
      env {
        name  = "ALLOW_SELF_SIGNUP"
        value = tostring(!var.disable_user_signup)
      }
    }
  }

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}
