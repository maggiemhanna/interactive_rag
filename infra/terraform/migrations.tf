# ==============================================================================
# Zero-Downtime State Migrations (`moved` & `removed` Blocks)
#
# Preserves live `prod` infrastructure when upgrading from the flat root layout
# to the 10-module DAG without recreating Cloud Run services, GCS buckets, or IPs.
# Safe no-op on fresh deployments with an empty state.
# ==============================================================================

# ------------------------------------------------------------------------------
# Root Singletons (`apis.tf`)
# ------------------------------------------------------------------------------

moved {
  from = google_artifact_registry_repository.docker_repo
  to   = google_artifact_registry_repository.docker_repo[0]
}

# ------------------------------------------------------------------------------
# Network Module (`modules/network`)
# ------------------------------------------------------------------------------

moved {
  from = google_compute_network.main
  to   = module.network.google_compute_network.main
}

moved {
  from = google_compute_subnetwork.ingest
  to   = module.network.google_compute_subnetwork.ingest
}

moved {
  from = google_compute_subnetwork.agent
  to   = module.network.google_compute_subnetwork.agent
}

moved {
  from = google_compute_subnetwork.psc_endpoints
  to   = module.network.google_compute_subnetwork.psc_endpoints
}

moved {
  from = google_compute_route.private_googleapis
  to   = module.network.google_compute_route.private_googleapis[0]
}

moved {
  from = google_dns_managed_zone.googleapis
  to   = module.network.google_dns_managed_zone.googleapis
}

moved {
  from = google_dns_record_set.private_googleapis_a
  to   = module.network.google_dns_record_set.private_googleapis_a[0]
}

moved {
  from = google_dns_record_set.googleapis_wildcard_cname
  to   = module.network.google_dns_record_set.googleapis_wildcard_cname
}

moved {
  from = google_network_connectivity_regional_endpoint.modelarmor_psc
  to   = module.network.google_network_connectivity_regional_endpoint.modelarmor_psc
}

moved {
  from = google_dns_managed_zone.modelarmor_rep
  to   = module.network.google_dns_managed_zone.modelarmor_rep
}

moved {
  from = google_dns_record_set.modelarmor_rep_a
  to   = module.network.google_dns_record_set.modelarmor_rep_a
}

moved {
  from = google_compute_global_address.lb_ip
  to   = module.network.google_compute_global_address.lb_ip
}

# ------------------------------------------------------------------------------
# Storage Module (`modules/storage`)
# ------------------------------------------------------------------------------

moved {
  from = google_storage_bucket.chroma_persistence
  to   = module.storage.google_storage_bucket.chroma_persistence
}

# ------------------------------------------------------------------------------
# Security Module (`modules/security`)
# ------------------------------------------------------------------------------

moved {
  from = google_project_service_identity.modelarmor_sa
  to   = module.security.google_project_service_identity.modelarmor_sa[0]
}

moved {
  from = google_project_iam_member.modelarmor_sa_dlp_user
  to   = module.security.google_project_iam_member.modelarmor_sa_dlp_user[0]
}

moved {
  from = google_project_iam_member.modelarmor_sa_dlp_reader
  to   = module.security.google_project_iam_member.modelarmor_sa_dlp_reader[0]
}

moved {
  from = google_data_loss_prevention_inspect_template.ai_output_inspect
  to   = module.security.google_data_loss_prevention_inspect_template.ai_output_inspect
}

moved {
  from = google_data_loss_prevention_deidentify_template.ai_output_deidentify
  to   = module.security.google_data_loss_prevention_deidentify_template.ai_output_deidentify
}

moved {
  from = google_model_armor_template.rag_guard
  to   = module.security.google_model_armor_template.rag_guard
}

# ------------------------------------------------------------------------------
# Compliance Module (`modules/compliance`)
# ------------------------------------------------------------------------------

moved {
  from = google_project_iam_audit_config.compliance_data_access
  to   = module.compliance.google_project_iam_audit_config.compliance_data_access
}

moved {
  from = google_logging_project_bucket_config.compliance_audit
  to   = module.compliance.google_logging_project_bucket_config.compliance_audit
}

moved {
  from = google_logging_project_sink.compliance_audit_sink
  to   = module.compliance.google_logging_project_sink.compliance_audit_sink
}

# ------------------------------------------------------------------------------
# IAM Module (`modules/iam`)
# ------------------------------------------------------------------------------

moved {
  from = google_service_account.backend_sa
  to   = module.iam.google_service_account.backend_sa
}

moved {
  from = google_service_account.frontend_sa
  to   = module.iam.google_service_account.frontend_sa
}

moved {
  from = google_project_iam_member.backend_vertex_ai_user
  to   = module.iam.google_project_iam_member.backend_vertex_ai_user
}

moved {
  from = google_storage_bucket_iam_member.backend_chroma_bucket_object_user
  to   = module.iam.google_storage_bucket_iam_member.backend_chroma_bucket_object_user
}

moved {
  from = google_project_iam_member.backend_model_armor_user
  to   = module.iam.google_project_iam_member.backend_model_armor_user
}

moved {
  from = google_project_iam_member.backend_dlp_user
  to   = module.iam.google_project_iam_member.backend_dlp_user
}

moved {
  from = google_project_iam_member.backend_log_writer
  to   = module.iam.google_project_iam_member.backend_log_writer
}

moved {
  from = google_project_iam_member.backend_metric_writer
  to   = module.iam.google_project_iam_member.backend_metric_writer
}

moved {
  from = google_project_iam_member.backend_trace_agent
  to   = module.iam.google_project_iam_member.backend_trace_agent
}

# ------------------------------------------------------------------------------
# Auth Module (`modules/auth`) & Secret-Free OAuth Detachment
# ------------------------------------------------------------------------------

moved {
  from = google_identity_platform_config.auth
  to   = module.auth.google_identity_platform_config.auth[0]
}

# Detaches legacy Google OAuth IdP config (which previously stored plaintext client_secret
# in `.tfstate`) without disabling live Google Sign-In. Note: Terraform `removed.from`
# addresses the entire resource block without `[0]` (covers `[0]` cleanly).
removed {
  from = google_identity_platform_default_supported_idp_config.google_sign_in

  lifecycle {
    destroy = false
  }
}

# ------------------------------------------------------------------------------
# Cloud Run Module (`modules/cloud_run`)
# ------------------------------------------------------------------------------

moved {
  from = google_cloud_run_v2_service.ingest_api
  to   = module.cloud_run.google_cloud_run_v2_service.ingest_api
}

moved {
  from = google_cloud_run_v2_service.agent_api
  to   = module.cloud_run.google_cloud_run_v2_service.agent_api
}

moved {
  from = google_cloud_run_v2_service.frontend
  to   = module.cloud_run.google_cloud_run_v2_service.frontend
}

# ------------------------------------------------------------------------------
# Load Balancer Module (`modules/load_balancer`)
# ------------------------------------------------------------------------------

moved {
  from = google_compute_managed_ssl_certificate.lb_cert
  to   = module.load_balancer.google_compute_managed_ssl_certificate.lb_cert
}

moved {
  from = google_compute_region_network_endpoint_group.frontend_neg
  to   = module.load_balancer.google_compute_region_network_endpoint_group.frontend_neg
}

moved {
  from = google_compute_region_network_endpoint_group.ingest_neg
  to   = module.load_balancer.google_compute_region_network_endpoint_group.ingest_neg
}

moved {
  from = google_compute_region_network_endpoint_group.agent_neg
  to   = module.load_balancer.google_compute_region_network_endpoint_group.agent_neg
}

moved {
  from = google_compute_backend_service.frontend_backend
  to   = module.load_balancer.google_compute_backend_service.frontend_backend
}

moved {
  from = google_compute_backend_service.ingest_backend
  to   = module.load_balancer.google_compute_backend_service.ingest_backend
}

moved {
  from = google_compute_backend_service.agent_backend
  to   = module.load_balancer.google_compute_backend_service.agent_backend
}

moved {
  from = google_compute_url_map.https_router
  to   = module.load_balancer.google_compute_url_map.https_router
}

moved {
  from = google_compute_target_https_proxy.https_proxy
  to   = module.load_balancer.google_compute_target_https_proxy.https_proxy
}

moved {
  from = google_compute_global_forwarding_rule.https
  to   = module.load_balancer.google_compute_global_forwarding_rule.https
}

moved {
  from = google_compute_url_map.http_redirect
  to   = module.load_balancer.google_compute_url_map.http_redirect
}

moved {
  from = google_compute_target_http_proxy.http_proxy
  to   = module.load_balancer.google_compute_target_http_proxy.http_proxy
}

moved {
  from = google_compute_global_forwarding_rule.http_redirect
  to   = module.load_balancer.google_compute_global_forwarding_rule.http_redirect
}

# ------------------------------------------------------------------------------
# Observability Module (`modules/observability`)
# ------------------------------------------------------------------------------

moved {
  from = google_logging_project_bucket_config.observability_telemetry
  to   = module.observability.google_logging_project_bucket_config.observability_telemetry
}

moved {
  from = google_logging_project_sink.observability_sink
  to   = module.observability.google_logging_project_sink.observability_sink
}

moved {
  from = google_logging_metric.agent_turn_latency_ms
  to   = module.observability.google_logging_metric.agent_turn_latency_ms
}

moved {
  from = google_logging_metric.agent_ttft_ms
  to   = module.observability.google_logging_metric.agent_ttft_ms
}

moved {
  from = google_logging_metric.agent_llm_stage_latency_ms
  to   = module.observability.google_logging_metric.agent_llm_stage_latency_ms
}

moved {
  from = google_logging_metric.agent_retrieval_stage_latency_ms
  to   = module.observability.google_logging_metric.agent_retrieval_stage_latency_ms
}

moved {
  from = google_logging_metric.agent_input_tokens
  to   = module.observability.google_logging_metric.agent_input_tokens
}

moved {
  from = google_logging_metric.agent_output_tokens
  to   = module.observability.google_logging_metric.agent_output_tokens
}

moved {
  from = google_logging_metric.agent_total_tokens
  to   = module.observability.google_logging_metric.agent_total_tokens
}

moved {
  from = google_logging_metric.retrieval_mean_similarity_score
  to   = module.observability.google_logging_metric.retrieval_mean_similarity_score
}

moved {
  from = google_logging_metric.agent_ungrounded_answers
  to   = module.observability.google_logging_metric.agent_ungrounded_answers
}

moved {
  from = google_logging_metric.ingest_chunks_added
  to   = module.observability.google_logging_metric.ingest_chunks_added
}

moved {
  from = google_monitoring_dashboard.observability_dashboard
  to   = module.observability.google_monitoring_dashboard.observability_dashboard
}

moved {
  from = google_monitoring_alert_policy.agent_high_latency_alert
  to   = module.observability.google_monitoring_alert_policy.agent_high_latency_alert
}

moved {
  from = google_monitoring_alert_policy.cloud_run_memory_saturation_alert
  to   = module.observability.google_monitoring_alert_policy.cloud_run_memory_saturation_alert
}

moved {
  from = google_monitoring_alert_policy.cloud_run_5xx_error_rate_alert
  to   = module.observability.google_monitoring_alert_policy.cloud_run_5xx_error_rate_alert
}

# ------------------------------------------------------------------------------
# Availability Module (`modules/availability`)
# ------------------------------------------------------------------------------

moved {
  from = google_monitoring_uptime_check_config.frontend_health
  to   = module.availability.google_monitoring_uptime_check_config.frontend_health[0]
}

moved {
  from = google_monitoring_uptime_check_config.ingest_api_health
  to   = module.availability.google_monitoring_uptime_check_config.ingest_api_health[0]
}

moved {
  from = google_monitoring_uptime_check_config.agent_api_health
  to   = module.availability.google_monitoring_uptime_check_config.agent_api_health[0]
}

moved {
  from = google_monitoring_custom_service.agent_api
  to   = module.availability.google_monitoring_custom_service.agent_api
}

moved {
  from = google_monitoring_custom_service.ingest_api
  to   = module.availability.google_monitoring_custom_service.ingest_api
}

moved {
  from = google_monitoring_custom_service.frontend
  to   = module.availability.google_monitoring_custom_service.frontend
}

moved {
  from = google_monitoring_slo.agent_api_availability_slo
  to   = module.availability.google_monitoring_slo.agent_api_availability_slo
}

moved {
  from = google_monitoring_slo.agent_api_latency_slo
  to   = module.availability.google_monitoring_slo.agent_api_latency_slo
}

moved {
  from = google_monitoring_slo.ingest_api_availability_slo
  to   = module.availability.google_monitoring_slo.ingest_api_availability_slo
}

moved {
  from = google_monitoring_slo.frontend_availability_slo
  to   = module.availability.google_monitoring_slo.frontend_availability_slo
}

moved {
  from = google_monitoring_alert_policy.uptime_check_failure_alert
  to   = module.availability.google_monitoring_alert_policy.uptime_check_failure_alert[0]
}

moved {
  from = google_monitoring_alert_policy.slo_fast_burn_alert
  to   = module.availability.google_monitoring_alert_policy.slo_fast_burn_alert
}
