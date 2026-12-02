# ==============================================================================
# Compliance Module — Cloud Audit Logs, Regional Audit Log Bucket, Sink &
# `_Default` Sink Exclusion
#
# Audit architecture:
#   1. Application audit events (`projects/<project>/logs/interactiverag-audit-<env>`)
#   2. GCP Data Access Audit Logs (`cloudaudit.googleapis.com/data_access`)
#   3. HTTPS Load Balancer HTTP access logs (`resource.type="http_load_balancer"`)
#      -> Routed into the regional `compliance_audit` log bucket in `var.region`
#         and excluded from the global `_Default` sink to prevent cross-region
#         residency leaks and duplicate ingestion billing.
# ==============================================================================

locals {
  audited_gcp_services = toset([
    "storage.googleapis.com",
    "aiplatform.googleapis.com",
    "dlp.googleapis.com",
    "modelarmor.googleapis.com",
    "cloudkms.googleapis.com",
  ])

  compliance_audit_bucket_id = "${var.app_name}-audit-${var.environment}"
  application_audit_log_id   = "interactiverag-audit-${var.environment}"
  application_audit_log_name = "projects/${var.project_id}/logs/${local.application_audit_log_id}"
}

# ==============================================================================
# 1. Google Cloud Data-Access Audit Log Configuration (Project-Wide Singleton)
# ==============================================================================

resource "google_project_iam_audit_config" "compliance_data_access" {
  for_each = var.manage_project_singletons ? local.audited_gcp_services : toset([])
  project  = var.project_id
  service  = each.value

  audit_log_config {
    log_type = "ADMIN_READ"
  }

  audit_log_config {
    log_type = "DATA_READ"
  }

  audit_log_config {
    log_type = "DATA_WRITE"
  }
}

# ==============================================================================
# 2. Dedicated Regional Cloud Logging Audit Bucket
# ==============================================================================

resource "google_logging_project_bucket_config" "compliance_audit" {
  project          = var.project_id
  location         = var.region
  bucket_id        = local.compliance_audit_bucket_id
  retention_days   = var.audit_log_retention_days
  locked           = var.audit_log_bucket_locked
  enable_analytics = true
  description      = "Regional compliance audit log bucket for InteractiveRAG (${var.environment})."

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "Compliance audit log bucket must reside in a concrete single GCP region (never 'global' or a multi-region)."
    }

    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# ==============================================================================
# 3. Environment-Scoped Compliance Log Sink & `_Default` Sink Exclusion
# ==============================================================================

# Routes:
#   - Application compliance events (`interactiverag-audit-<env>`)
#   - GCP Cloud Audit Logs (`cloudaudit.googleapis.com`)
#   - External HTTPS Load Balancer access logs (`resource.type="http_load_balancer"`)
# into the regional `compliance_audit` bucket.
resource "google_logging_project_sink" "compliance_audit_sink" {
  project     = var.project_id
  name        = "${var.app_name}-audit-sink-${var.environment}"
  description = "Routes InteractiveRAG (${var.environment}) audit events, GCP Cloud Audit Logs, and HTTPS LB/WAF logs into the regional compliance bucket."
  destination = "logging.googleapis.com/projects/${var.project_id}/locations/${var.region}/buckets/${google_logging_project_bucket_config.compliance_audit.bucket_id}"
  filter      = "logName=\"${local.application_audit_log_name}\" OR logName:\"cloudaudit.googleapis.com\" OR resource.type=\"http_load_balancer\""

  depends_on = [
    google_logging_project_bucket_config.compliance_audit,
  ]
}

# Excludes the same compliance, Data Access, and Load Balancer streams from the built-in
# global `_Default` sink so they are stored strictly in `var.region` without 2x ingestion
# billing (system-managed `_Required` Admin Activity logs remain unaffected).
resource "google_logging_project_exclusion" "exclude_compliance_from_default" {
  project     = var.project_id
  name        = "${var.app_name}-exclude-compliance-default-${var.environment}"
  description = "Prevents duplicating InteractiveRAG compliance audit, Data Access, and LB logs into the global _Default bucket."
  filter      = google_logging_project_sink.compliance_audit_sink.filter
}
