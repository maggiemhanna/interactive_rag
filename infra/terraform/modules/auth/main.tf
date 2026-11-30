# ==============================================================================
# Auth Module — Hardened Google Identity Platform Configuration
#
# Security guarantees:
#   - Zero Secret Manager plaintext reads and zero OAuth client_secret resources
#     in Terraform state (Google IdP credentials are synced out-of-band in memory
#     by `infra/scripts/configure_google_idp.py`).
#   - Anonymous and phone authentication explicitly disabled.
#   - Email/password authentication disabled by default (`enable_email_password_auth = false`).
#   - Client signup gating (`disabled_user_signup`) and optional blocking functions.
# ==============================================================================

locals {
  blocking_triggers = merge(
    trimspace(var.auth_blocking_function_before_create_uri) != "" ? {
      beforeCreate = trimspace(var.auth_blocking_function_before_create_uri)
    } : {},
    trimspace(var.auth_blocking_function_before_sign_in_uri) != "" ? {
      beforeSignIn = trimspace(var.auth_blocking_function_before_sign_in_uri)
    } : {},
  )
}

resource "google_identity_platform_config" "auth" {
  count    = var.manage_project_singletons ? 1 : 0
  provider = google-beta
  project  = var.project_id

  autodelete_anonymous_users = true

  sign_in {
    allow_duplicate_emails = false

    email {
      enabled           = var.enable_email_password_auth
      password_required = true
    }

    anonymous {
      enabled = false
    }

    phone_number {
      enabled = false
    }
  }

  client {
    permissions {
      disabled_user_signup   = var.disable_user_signup
      disabled_user_deletion = false
    }
  }

  dynamic "blocking_functions" {
    for_each = length(local.blocking_triggers) > 0 ? [1] : []
    content {
      dynamic "triggers" {
        for_each = local.blocking_triggers
        content {
          event_type   = triggers.key
          function_uri = triggers.value
        }
      }
    }
  }

  authorized_domains = distinct(concat(
    [
      "localhost",
      "127.0.0.1",
      "${var.project_id}.firebaseapp.com",
      "${var.project_id}.web.app",
      var.frontend_deterministic_domain,
      var.lb_domain,
    ],
    [
      for origin in var.extra_allowed_origins :
      split(":", replace(replace(origin, "https://", ""), "http://", ""))[0]
      if origin != "*" && trimspace(origin) != ""
    ]
  ))

  lifecycle {
    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}
