# ==============================================================================
# 1. Required Google Cloud APIs & Project Metadata (Foundation Level 0)
# ==============================================================================

locals {
  required_services = toset(concat([
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "compute.googleapis.com",
    "dns.googleapis.com",
    "networkconnectivity.googleapis.com",
    "aiplatform.googleapis.com",
    "modelarmor.googleapis.com",
    "dlp.googleapis.com",
    "storage.googleapis.com",
    "cloudkms.googleapis.com",
    "iam.googleapis.com",
    "identitytoolkit.googleapis.com",
    "apikeys.googleapis.com",
    "secretmanager.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "cloudtrace.googleapis.com",
  ], var.enable_vpc_sc ? ["accesscontextmanager.googleapis.com"] : []))

  docker_repo_id        = "${var.app_name}-repo"
  artifact_registry_url = "${var.region}-docker.pkg.dev/${var.project_id}/${local.docker_repo_id}"

  # Implicit dependency list passed into Level 1 modules so resources wait for API enablement
  # without requiring noisy module-level `depends_on` blocks.
  enabled_apis_anchor = [for s in google_project_service.required_apis : s.service]
}

# Enables each required API on the target project when `var.manage_project_singletons = true`.
# `disable_on_destroy = false` prevents `terraform destroy` from breaking shared infrastructure.
resource "google_project_service" "required_apis" {
  for_each           = var.manage_project_singletons ? local.required_services : toset([])
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# Looks up the numeric `project.number` used for bucket naming, deterministic Cloud Run
# domains, and VPC-SC numeric project resource selectors.
data "google_project" "current" {
  project_id = var.project_id
}

# ==============================================================================
# 2. Regional Artifact Registry Docker Repository (Project Singleton)
# ==============================================================================

resource "google_artifact_registry_repository" "docker_repo" {
  count         = var.manage_project_singletons ? 1 : 0
  project       = var.project_id
  location      = var.region
  repository_id = local.docker_repo_id
  description   = "Container images for InteractiveRAG (${var.environment})"
  format        = "DOCKER"

  cleanup_policies {
    id     = "keep-recent-images"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }

  depends_on = [
    google_project_service.required_apis,
  ]
}
