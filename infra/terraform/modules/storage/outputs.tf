# ==============================================================================
# Storage Module — Outputs
# ==============================================================================

output "bucket_name" {
  description = "Private CMEK-encrypted GCS bucket name."
  value       = google_storage_bucket.chroma_persistence.name
}

output "bucket_id" {
  description = "Private CMEK-encrypted GCS bucket ID."
  value       = google_storage_bucket.chroma_persistence.id
}

output "bucket_url" {
  description = "gs:// URL of the ChromaDB persistence bucket."
  value       = google_storage_bucket.chroma_persistence.url
}

output "kms_key_ring_id" {
  description = "Resource ID of the regional Cloud KMS key ring."
  value       = google_kms_key_ring.storage.id
}

output "kms_crypto_key_id" {
  description = "Resource ID of the Cloud KMS CMEK key protecting the ChromaDB GCS bucket."
  value       = google_kms_crypto_key.chroma_bucket.id
}
