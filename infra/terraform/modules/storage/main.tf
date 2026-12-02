# ==============================================================================
# Storage Module — Regional Cloud KMS CMEK & Multi-Tenant ChromaDB GCS Bucket
#
# Bucket layout per authenticated user (`uid`):
#   gs://<bucket>/users/<uid>/version.json              -> Snapshot version (`chroma/` + `fts/`)
#   gs://<bucket>/users/<uid>/chroma/                   -> ChromaDB `chroma.sqlite3` + HNSW segments
#   gs://<bucket>/users/<uid>/fts/<collection>.sqlite3  -> Per-collection SQLite FTS5 inverted index
#   gs://<bucket>/users/<uid>/uploads/                  -> Optional archived PDF uploads
#   gs://<bucket>/users/<uid>/locks/                    -> Distributed write lock (`write.lock`)
# ==============================================================================

# ==============================================================================
# 1. Regional Cloud KMS Key Ring & Auto-Rotating Symmetric Key (CMEK)
# ==============================================================================

resource "google_kms_key_ring" "storage" {
  name     = "${var.app_name}-keyring-${var.environment}"
  project  = var.project_id
  location = var.region

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "Cloud KMS key ring must reside in a concrete single GCP region (never 'global' or a multi-region)."
    }

    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }
}

resource "google_kms_crypto_key" "chroma_bucket" {
  name                       = "${var.app_name}-chroma-key-${var.environment}"
  key_ring                   = google_kms_key_ring.storage.id
  purpose                    = "ENCRYPT_DECRYPT"
  rotation_period            = "${var.kms_key_rotation_days * 86400}s"
  destroy_scheduled_duration = "${var.kms_destroy_scheduled_duration_days * 86400}s"

  version_template {
    algorithm        = "GOOGLE_SYMMETRIC_ENCRYPTION"
    protection_level = "SOFTWARE"
  }

  labels = {
    app         = var.app_name
    environment = var.environment
    purpose     = "gcs-cmek-encryption"
  }

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "Cloud KMS crypto key must reside in a concrete single GCP region."
    }
  }
}

# Looks up the project's Cloud Storage service agent to authorize CMEK wrapping/unwrapping.
data "google_storage_project_service_account" "gcs_account" {
  project = var.project_id
}

resource "google_kms_crypto_key_iam_member" "gcs_chroma_cmek" {
  crypto_key_id = google_kms_crypto_key.chroma_bucket.id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:${data.google_storage_project_service_account.gcs_account.email_address}"
}

# ==============================================================================
# 2. Regional CMEK-Encrypted Multi-Tenant Persistence Bucket
# ==============================================================================

resource "google_storage_bucket" "chroma_persistence" {
  name                        = "${var.app_name}-chroma-${var.environment}-${var.project_number}"
  project                     = var.project_id
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.bucket_force_destroy

  encryption {
    default_kms_key_name = google_kms_crypto_key.chroma_bucket.id
  }

  versioning {
    enabled = true
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      days_since_noncurrent_time = 7
      with_state                 = "ARCHIVED"
    }
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      num_newer_versions = 3
      with_state         = "ARCHIVED"
    }
  }

  labels = {
    app         = var.app_name
    environment = var.environment
    purpose     = "per-user-chromadb-persistence"
  }

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "ChromaDB persistence bucket must be provisioned in a concrete single GCP region (never 'global' or a multi-region)."
    }

    precondition {
      condition     = length(var.apis_enabled) >= 0
      error_message = "Root API enablement anchor check."
    }
  }

  depends_on = [
    google_kms_crypto_key_iam_member.gcs_chroma_cmek,
  ]
}
