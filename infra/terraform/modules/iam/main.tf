# ==============================================================================
# IAM Module — Runtime Service Accounts & Least-Privilege IAM Bindings
# ==============================================================================

# ==============================================================================
# 1. Runtime Service Accounts
# ==============================================================================

resource "google_service_account" "backend_sa" {
  project      = var.project_id
  account_id   = trimsuffix(substr("${var.app_name}-be-${var.environment}", 0, 28), "-")
  display_name = "InteractiveRAG Backend Service Account (${var.environment})"
  description  = "Least-privilege identity for ingest-api and agent-api Cloud Run services."

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

resource "google_service_account" "frontend_sa" {
  project      = var.project_id
  account_id   = trimsuffix(substr("${var.app_name}-fe-${var.environment}", 0, 28), "-")
  display_name = "InteractiveRAG Frontend Service Account (${var.environment})"
  description  = "Zero-privilege identity for static Nginx frontend Cloud Run service."

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# ==============================================================================
# 2. Least-Privilege Custom IAM Role for Identity Platform Revocation & DSAR
# ==============================================================================

# Grants ONLY `firebaseauth.users.get` (needed by `verify_id_token(..., check_revoked=True)`)
# and `firebaseauth.users.delete` (needed by GDPR Art. 17 DSAR erasure), avoiding broad
# `roles/firebaseauth.admin` user-creation/modification privileges.
resource "google_project_iam_custom_role" "backend_identity_operator" {
  project     = var.project_id
  role_id     = "${replace(var.app_name, "-", "_")}_identity_op_${var.environment}"
  title       = "InteractiveRAG Backend Identity Operator (${var.environment})"
  description = "Least-privilege role for Identity Platform token revocation checks and GDPR Art. 17 user account erasure."
  permissions = [
    "firebaseauth.users.get",
    "firebaseauth.users.delete",
  ]
}

resource "google_project_iam_member" "backend_identity_operator" {
  project = var.project_id
  role    = google_project_iam_custom_role.backend_identity_operator.name
  member  = "serviceAccount:${google_service_account.backend_sa.email}"
}

# ==============================================================================
# 3. Scoped IAM Role Grants for `backend_sa`
# ==============================================================================

resource "google_project_iam_member" "backend_vertex_ai_user" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.backend_sa.email}"
}

resource "google_storage_bucket_iam_member" "backend_chroma_bucket_object_user" {
  bucket = var.chroma_bucket_name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.backend_sa.email}"
}

resource "google_project_iam_member" "backend_model_armor_user" {
  project = var.project_id
  role    = "roles/modelarmor.user"
  member  = "serviceAccount:${google_service_account.backend_sa.email}"
}

resource "google_project_iam_member" "backend_dlp_user" {
  project = var.project_id
  role    = "roles/dlp.user"
  member  = "serviceAccount:${google_service_account.backend_sa.email}"
}

resource "google_project_iam_member" "backend_log_writer" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${google_service_account.backend_sa.email}"
}

resource "google_project_iam_member" "backend_metric_writer" {
  project = var.project_id
  role    = "roles/monitoring.metricWriter"
  member  = "serviceAccount:${google_service_account.backend_sa.email}"
}

resource "google_project_iam_member" "backend_trace_agent" {
  project = var.project_id
  role    = "roles/cloudtrace.agent"
  member  = "serviceAccount:${google_service_account.backend_sa.email}"
}
