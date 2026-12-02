# ==============================================================================
# Security Module — Cloud DLP, Model Armor, Cloud Armor WAF & Optional VPC-SC
# ==============================================================================

locals {
  # Dependency anchor referencing root API enablement without static key indexing.
  _apis_anchor = length(var.apis_enabled)

  # Multipart PDF binary upload exclusion for /api/ingest/* on body-inspecting OWASP rules.
  ingest_multipart_guard = "!(request.path.startsWith('/api/ingest') && has(request.headers['content-type']) && request.headers['content-type'].matches('(?i)^multipart/form-data'))"

  owasp_waf_rules = {
    sqli = {
      priority     = 2000
      ruleset      = "sqli-v33-stable"
      skip_on_pdf  = true
      description  = "OWASP CRS v3.3 SQL Injection protection"
    }
    xss = {
      priority     = 2100
      ruleset      = "xss-v33-stable"
      skip_on_pdf  = true
      description  = "OWASP CRS v3.3 Cross-Site Scripting (XSS) protection"
    }
    lfi = {
      priority     = 2200
      ruleset      = "lfi-v33-stable"
      skip_on_pdf  = true
      description  = "OWASP CRS v3.3 Local File Inclusion (LFI) protection"
    }
    rfi = {
      priority     = 2300
      ruleset      = "rfi-v33-stable"
      skip_on_pdf  = false
      description  = "OWASP CRS v3.3 Remote File Inclusion (RFI) protection"
    }
    rce = {
      priority     = 2400
      ruleset      = "rce-v33-stable"
      skip_on_pdf  = true
      description  = "OWASP CRS v3.3 Remote Code Execution (RCE) protection"
    }
    methodenforcement = {
      priority     = 2500
      ruleset      = "methodenforcement-v33-stable"
      skip_on_pdf  = false
      description  = "OWASP CRS v3.3 HTTP Method Enforcement"
    }
    scannerdetection = {
      priority     = 2600
      ruleset      = "scannerdetection-v33-stable"
      skip_on_pdf  = false
      description  = "OWASP CRS v3.3 Scanner Detection"
    }
    protocolattack = {
      priority     = 2700
      ruleset      = "protocolattack-v33-stable"
      skip_on_pdf  = true
      description  = "OWASP CRS v3.3 HTTP Protocol Attack protection"
    }
    sessionfixation = {
      priority     = 2800
      ruleset      = "sessionfixation-v33-stable"
      skip_on_pdf  = false
      description  = "OWASP CRS v3.3 Session Fixation protection"
    }
  }

  vpc_sc_perimeter_id = "${replace(var.app_name, "-", "_")}_${var.environment}_perimeter"
}

# ==============================================================================
# 1. Model Armor Service Agent & Cloud DLP Delegation Permissions (Singletons)
# ==============================================================================

resource "google_project_service_identity" "modelarmor_sa" {
  count    = var.manage_project_singletons ? 1 : 0
  provider = google-beta
  project  = var.project_id
  service  = "modelarmor.googleapis.com"

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

resource "google_project_iam_member" "modelarmor_sa_dlp_user" {
  count   = var.manage_project_singletons ? 1 : 0
  project = var.project_id
  role    = "roles/dlp.user"
  member  = "serviceAccount:${google_project_service_identity.modelarmor_sa[0].email}"
}

resource "google_project_iam_member" "modelarmor_sa_dlp_reader" {
  count   = var.manage_project_singletons ? 1 : 0
  project = var.project_id
  role    = "roles/dlp.reader"
  member  = "serviceAccount:${google_project_service_identity.modelarmor_sa[0].email}"
}

# ==============================================================================
# 2. Regional Cloud DLP Inspect & De-Identify Templates
# ==============================================================================

resource "google_data_loss_prevention_inspect_template" "ai_output_inspect" {
  parent       = "projects/${var.project_id}/locations/${var.region}"
  template_id  = "${var.app_name}-inspect-${var.environment}"
  display_name = "InteractiveRAG AI Output PII & Credential Inspector (${var.environment})"
  description  = "Inspects ingestion pages, retrieved chunks, and LLM outputs for PII, financial identifiers, and credentials."

  inspect_config {
    min_likelihood = "POSSIBLE"

    info_types {
      name = "EMAIL_ADDRESS"
    }
    info_types {
      name = "PHONE_NUMBER"
    }
    info_types {
      name = "CREDIT_CARD_NUMBER"
    }
    info_types {
      name = "US_SOCIAL_SECURITY_NUMBER"
    }
    info_types {
      name = "IBAN_CODE"
    }
    info_types {
      name = "GCP_API_KEY"
    }
    info_types {
      name = "AUTH_TOKEN"
    }
  }

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "Cloud DLP inspect template must reside in a concrete single GCP region."
    }

    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

resource "google_data_loss_prevention_deidentify_template" "ai_output_deidentify" {
  parent       = "projects/${var.project_id}/locations/${var.region}"
  template_id  = "${var.app_name}-deidentify-${var.environment}"
  display_name = "InteractiveRAG AI Output Redactor (${var.environment})"
  description  = "Replaces detected PII and credentials with their [INFO_TYPE] label."

  deidentify_config {
    info_type_transformations {
      transformations {
        primitive_transformation {
          replace_with_info_type_config = true
        }
      }
    }
  }

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "Cloud DLP de-identify template must reside in a concrete single GCP region."
    }

    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

# ==============================================================================
# 3. Regional Google Cloud Model Armor Template (`rag_guard`)
# ==============================================================================

resource "google_model_armor_template" "rag_guard" {
  project     = var.project_id
  location    = var.region
  template_id = "${var.app_name}-guard-${var.environment}"

  filter_config {
    pi_and_jailbreak_filter_settings {
      filter_enforcement = "ENABLED"
      confidence_level   = var.model_armor_pi_confidence
    }

    sdp_settings {
      advanced_config {
        inspect_template    = google_data_loss_prevention_inspect_template.ai_output_inspect.id
        deidentify_template = google_data_loss_prevention_deidentify_template.ai_output_deidentify.id
      }
    }

    malicious_uri_filter_settings {
      filter_enforcement = "ENABLED"
    }

    rai_settings {
      rai_filters {
        filter_type      = "HATE_SPEECH"
        confidence_level = var.model_armor_rai_confidence
      }
      rai_filters {
        filter_type      = "HARASSMENT"
        confidence_level = var.model_armor_rai_confidence
      }
      rai_filters {
        filter_type      = "SEXUALLY_EXPLICIT"
        confidence_level = var.model_armor_rai_confidence
      }
      rai_filters {
        filter_type      = "DANGEROUS"
        confidence_level = var.model_armor_rai_confidence
      }
    }
  }

  template_metadata {
    multi_language_detection {
      enable_multi_language_detection = true
    }
  }

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "Model Armor template must reside in a concrete single GCP region."
    }
  }

  depends_on = [
    google_project_iam_member.modelarmor_sa_dlp_user,
    google_project_iam_member.modelarmor_sa_dlp_reader,
  ]
}

# ==============================================================================
# 4. Cloud Armor Edge WAF Security Policies
# ==============================================================================

# Edge WAF protecting the React SPA (`frontend_backend`) and Agent/Query API (`agent_backend`).
resource "google_compute_security_policy" "waf" {
  name        = "${var.app_name}-waf-${var.environment}"
  project     = var.project_id
  type        = "CLOUD_ARMOR"
  description = "Cloud Armor WAF policy (OWASP CRS v3.3 + IP rate limiting) for frontend and agent-api (api_barrier=${local._apis_anchor})."

  advanced_options_config {
    json_parsing = "STANDARD"
    log_level    = "VERBOSE"
  }

  dynamic "adaptive_protection_config" {
    for_each = var.enable_cloud_armor_adaptive_protection ? [1] : []
    content {
      layer_7_ddos_defense_config {
        enable          = true
        rule_visibility = "STANDARD"
      }
    }
  }

  rule {
    action      = "throttle"
    priority    = 1000
    preview     = var.cloud_armor_preview_mode
    description = "Per-IP rate limiting returning HTTP 429 when threshold is exceeded."

    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }

    rate_limit_options {
      conform_action = "allow"
      exceed_action  = "deny(429)"
      enforce_on_key = "IP"

      rate_limit_threshold {
        count        = var.cloud_armor_rate_limit_requests_per_min
        interval_sec = 60
      }
    }
  }

  dynamic "rule" {
    for_each = local.owasp_waf_rules
    content {
      action      = "deny(403)"
      priority    = rule.value.priority
      preview     = var.cloud_armor_preview_mode
      description = rule.value.description

      match {
        expr {
          expression = "evaluatePreconfiguredWaf('${rule.value.ruleset}', {'sensitivity': ${var.cloud_armor_waf_sensitivity}})"
        }
      }
    }
  }

  rule {
    action      = "allow"
    priority    = 2147483647
    description = "Default allow rule after WAF inspection and rate limiting."

    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
  }
}

# Dedicated Cloud Armor WAF policy for `ingest_backend`, enforcing strict IP rate limiting
# and header/URI/method/scanner CRS rules while excluding binary multipart PDF upload bodies
# on `/api/ingest` from body-signature false positives.
resource "google_compute_security_policy" "ingest_waf" {
  name        = "${var.app_name}-ingest-waf-${var.environment}"
  project     = var.project_id
  type        = "CLOUD_ARMOR"
  description = "Cloud Armor WAF policy for ingest-api with binary multipart upload exclusion on /api/ingest (api_barrier=${local._apis_anchor})."

  advanced_options_config {
    json_parsing = "STANDARD"
    log_level    = "VERBOSE"
  }

  dynamic "adaptive_protection_config" {
    for_each = var.enable_cloud_armor_adaptive_protection ? [1] : []
    content {
      layer_7_ddos_defense_config {
        enable          = true
        rule_visibility = "STANDARD"
      }
    }
  }

  rule {
    action      = "throttle"
    priority    = 1000
    preview     = var.cloud_armor_preview_mode
    description = "Per-IP rate limiting for PDF ingestion endpoints returning HTTP 429."

    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }

    rate_limit_options {
      conform_action = "allow"
      exceed_action  = "deny(429)"
      enforce_on_key = "IP"

      rate_limit_threshold {
        count        = var.cloud_armor_ingest_rate_limit_requests_per_min
        interval_sec = 60
      }
    }
  }

  dynamic "rule" {
    for_each = local.owasp_waf_rules
    content {
      action      = "deny(403)"
      priority    = rule.value.priority
      preview     = var.cloud_armor_preview_mode
      description = rule.value.description

      match {
        expr {
          expression = rule.value.skip_on_pdf ? "${local.ingest_multipart_guard} && evaluatePreconfiguredWaf('${rule.value.ruleset}', {'sensitivity': ${var.cloud_armor_waf_sensitivity}})" : "evaluatePreconfiguredWaf('${rule.value.ruleset}', {'sensitivity': ${var.cloud_armor_waf_sensitivity}})"
        }
      }
    }
  }

  rule {
    action      = "allow"
    priority    = 2147483647
    description = "Default allow rule after ingest WAF inspection and rate limiting."

    match {
      versioned_expr = "SRC_IPS_V1"
      config {
        src_ip_ranges = ["*"]
      }
    }
  }
}

# ==============================================================================
# 5. Declarative, Toggleable VPC Service Controls (VPC-SC) Service Perimeter
# ==============================================================================

# Wraps data-bearing GCP APIs around the numeric project resource when `enable_vpc_sc = true`.
# Defaults to dry-run (`vpc_sc_dry_run_only = true`) so operators validate Access Context Manager
# audit logs before enforcing `status {}`.
resource "google_access_context_manager_service_perimeter" "perimeter" {
  count                     = var.enable_vpc_sc ? 1 : 0
  parent                    = "accessPolicies/${var.vpc_sc_access_policy_id}"
  name                      = "accessPolicies/${var.vpc_sc_access_policy_id}/servicePerimeters/${local.vpc_sc_perimeter_id}"
  title                     = local.vpc_sc_perimeter_id
  perimeter_type            = "PERIMETER_TYPE_REGULAR"
  use_explicit_dry_run_spec = true
  description               = "VPC Service Controls perimeter for InteractiveRAG (${var.environment})."

  spec {
    resources           = ["projects/${var.project_number}"]
    restricted_services = var.vpc_sc_restricted_services
  }

  dynamic "status" {
    for_each = var.vpc_sc_dry_run_only ? [] : [1]
    content {
      resources           = ["projects/${var.project_number}"]
      restricted_services = var.vpc_sc_restricted_services
    }
  }

  lifecycle {
    precondition {
      condition     = trimspace(var.vpc_sc_access_policy_id) != ""
      error_message = "vpc_sc_access_policy_id must be provided when enable_vpc_sc = true."
    }

    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}
