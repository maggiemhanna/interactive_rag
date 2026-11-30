# ==============================================================================
# Auth Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "lb_domain" {
  description = "External HTTPS Load Balancer domain added to Identity Platform authorized_domains."
  type        = string
}

variable "frontend_deterministic_domain" {
  description = "Deterministic Cloud Run frontend domain added to authorized_domains."
  type        = string
}

variable "extra_allowed_origins" {
  description = "Additional allowed origins whose hostnames should be registered in authorized_domains."
  type        = list(string)
  default     = ["http://localhost:3000"]
}

variable "enable_email_password_auth" {
  description = "Enable Email & Password sign-in in Identity Platform (false = Google OIDC only by default)."
  type        = bool
  default     = false
}

variable "disable_user_signup" {
  description = "Disable client-side user creation in Identity Platform (blocks both email signup and first-time Google OAuth auto-provisioning)."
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

variable "manage_project_singletons" {
  description = "Manage project-wide Identity Platform configuration singleton in this state."
  type        = bool
  default     = true
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring identitytoolkit API is enabled first."
  type        = list(string)
  default     = []
}
