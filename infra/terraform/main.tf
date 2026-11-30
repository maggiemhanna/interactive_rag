# ==============================================================================
# Root Module Wiring — Strict 6-Level Acyclic Module DAG
#
#   Level 0 (Root `apis.tf`): APIs, Project Data, Artifact Registry
#   Level 1: `network`, `storage`, `security`, `compliance`
#   Level 2: `iam`, `auth`
#   Level 3: `cloud_run`
#   Level 4: `load_balancer`, `observability`
#   Level 5: `availability`
# ==============================================================================

locals {
  frontend_deterministic_domain = "${var.app_name}-frontend-${var.environment}-${data.google_project.current.number}.${var.region}.run.app"

  resolved_firebase_web_api_key = (
    trimspace(var.firebase_web_api_key_override) != ""
    ? trimspace(var.firebase_web_api_key_override)
    : module.auth.firebase_web_api_key
  )

  resolved_enable_uptime_checks = (
    var.enable_uptime_checks != null
    ? var.enable_uptime_checks
    : (var.environment == "prod")
  )
}

# ==============================================================================
# Level 1 — Network, CMEK Storage, Security (DLP/Model Armor/WAF/VPC-SC), Compliance
# ==============================================================================

module "network" {
  source = "./modules/network"

  project_id                        = var.project_id
  region                            = var.region
  app_name                          = var.app_name
  environment                       = var.environment
  ingest_subnet_cidr                = var.ingest_subnet_cidr
  agent_subnet_cidr                 = var.agent_subnet_cidr
  psc_subnet_cidr                   = var.psc_subnet_cidr
  use_restricted_googleapis_vip     = var.use_restricted_googleapis_vip
  private_googleapis_override_hosts = var.private_googleapis_override_hosts
  enable_vpc_flow_logs              = var.enable_vpc_flow_logs
  apis_enabled                      = local.enabled_apis_anchor
}

module "storage" {
  source = "./modules/storage"

  project_id                          = var.project_id
  project_number                      = data.google_project.current.number
  region                              = var.region
  app_name                            = var.app_name
  environment                         = var.environment
  bucket_force_destroy                = var.bucket_force_destroy
  kms_key_rotation_days               = var.kms_key_rotation_days
  kms_destroy_scheduled_duration_days = var.kms_destroy_scheduled_duration_days
  apis_enabled                        = local.enabled_apis_anchor
}

module "security" {
  source = "./modules/security"

  project_id                                   = var.project_id
  project_number                               = data.google_project.current.number
  region                                       = var.region
  app_name                                     = var.app_name
  environment                                  = var.environment
  model_armor_pi_confidence                    = var.model_armor_pi_confidence
  model_armor_rai_confidence                   = var.model_armor_rai_confidence
  manage_project_singletons                    = var.manage_project_singletons
  cloud_armor_waf_sensitivity                  = var.cloud_armor_waf_sensitivity
  cloud_armor_preview_mode                     = var.cloud_armor_preview_mode
  cloud_armor_rate_limit_requests_per_min      = var.cloud_armor_rate_limit_requests_per_min
  cloud_armor_ingest_rate_limit_requests_per_min = var.cloud_armor_ingest_rate_limit_requests_per_min
  enable_cloud_armor_adaptive_protection       = var.enable_cloud_armor_adaptive_protection
  enable_vpc_sc                                = var.enable_vpc_sc
  vpc_sc_dry_run_only                          = var.vpc_sc_dry_run_only
  vpc_sc_access_policy_id                      = var.vpc_sc_access_policy_id
  vpc_sc_restricted_services                   = var.vpc_sc_restricted_services
  apis_enabled                                 = local.enabled_apis_anchor
}

module "compliance" {
  source = "./modules/compliance"

  project_id                = var.project_id
  region                    = var.region
  app_name                  = var.app_name
  environment               = var.environment
  audit_log_retention_days  = var.audit_log_retention_days
  audit_log_bucket_locked   = var.audit_log_bucket_locked
  manage_project_singletons = var.manage_project_singletons
  apis_enabled              = local.enabled_apis_anchor
}

# ==============================================================================
# Level 2 — Least-Privilege IAM & Hardened Identity Platform Auth
# ==============================================================================

module "iam" {
  source = "./modules/iam"

  project_id         = var.project_id
  app_name           = var.app_name
  environment        = var.environment
  chroma_bucket_name = module.storage.bucket_name
  apis_enabled       = local.enabled_apis_anchor
}

module "auth" {
  source = "./modules/auth"

  project_id                                = var.project_id
  lb_domain                                 = module.network.lb_domain
  frontend_deterministic_domain             = local.frontend_deterministic_domain
  extra_allowed_origins                     = var.extra_allowed_origins
  enable_email_password_auth                = var.enable_email_password_auth
  disable_user_signup                       = var.disable_user_signup
  auth_blocking_function_before_create_uri  = var.auth_blocking_function_before_create_uri
  auth_blocking_function_before_sign_in_uri = var.auth_blocking_function_before_sign_in_uri
  manage_project_singletons                 = var.manage_project_singletons
  apis_enabled                              = local.enabled_apis_anchor
}

# ==============================================================================
# Level 3 — Cloud Run Gen2 Microservices (`ingest-api`, `agent-api`, `frontend`)
# ==============================================================================

module "cloud_run" {
  source = "./modules/cloud_run"

  project_id                    = var.project_id
  region                        = var.region
  app_name                      = var.app_name
  environment                   = var.environment
  artifact_registry_url         = local.artifact_registry_url
  image_tag                     = var.image_tag
  backend_sa_email              = module.iam.backend_sa_email
  frontend_sa_email             = module.iam.frontend_sa_email
  vpc_name                      = module.network.vpc_name
  ingest_subnet_name            = module.network.ingest_subnet_name
  agent_subnet_name             = module.network.agent_subnet_name
  ingest_network_tag            = module.network.ingest_network_tag
  agent_network_tag             = module.network.agent_network_tag
  chroma_bucket_name            = module.storage.bucket_name
  model_armor_template_id       = module.security.model_armor_template_id
  lb_url                        = module.network.lb_url
  frontend_deterministic_domain = local.frontend_deterministic_domain
  extra_allowed_origins         = var.extra_allowed_origins
  firebase_web_api_key          = local.resolved_firebase_web_api_key
  enable_email_password_auth    = var.enable_email_password_auth
  disable_user_signup           = var.disable_user_signup
  auth_require_email_verified   = var.auth_require_email_verified
  auth_allowed_email_domains    = var.auth_allowed_email_domains
  auth_require_explicit_role    = var.auth_require_explicit_role
  ingest_cpu                    = var.ingest_cpu
  ingest_memory                 = var.ingest_memory
  ingest_concurrency            = var.ingest_concurrency
  ingest_min_instances          = var.ingest_min_instances
  ingest_max_instances          = var.ingest_max_instances
  agent_cpu                     = var.agent_cpu
  agent_memory                  = var.agent_memory
  agent_concurrency             = var.agent_concurrency
  agent_min_instances           = var.agent_min_instances
  agent_max_instances           = var.agent_max_instances
  frontend_cpu                  = var.frontend_cpu
  frontend_memory               = var.frontend_memory
  frontend_concurrency          = var.frontend_concurrency
  frontend_min_instances        = var.frontend_min_instances
  frontend_max_instances        = var.frontend_max_instances
  chroma_tmp_max_bytes          = var.chroma_tmp_max_bytes
  chroma_tmp_min_free_bytes     = var.chroma_tmp_min_free_bytes
  chroma_lock_ttl_seconds       = var.chroma_lock_ttl_seconds
  chroma_lock_timeout_seconds   = var.chroma_lock_timeout_seconds
  archive_uploads_to_gcs        = var.archive_uploads_to_gcs
  allowed_llm_models            = var.allowed_llm_models
  allowed_embedding_models      = var.allowed_embedding_models
  gemini_safety_threshold       = var.gemini_safety_threshold
  model_armor_fail_closed       = var.model_armor_fail_closed
  chunk_block_on_rai            = var.chunk_block_on_rai
  max_upload_mb                 = var.max_upload_mb
  max_files_per_request         = var.max_files_per_request
  max_chunks_per_ingest         = var.max_chunks_per_ingest
  max_query_chars               = var.max_query_chars
  agent_recursion_limit         = var.agent_recursion_limit
  rate_limit_ingest_per_minute  = var.rate_limit_ingest_per_minute
  rate_limit_query_per_minute   = var.rate_limit_query_per_minute
  max_collections_per_user      = var.max_collections_per_user
  apis_enabled                  = local.enabled_apis_anchor
}

# ==============================================================================
# Level 4 — External HTTPS Load Balancer (+ WAF) & Observability
# ==============================================================================

module "load_balancer" {
  source = "./modules/load_balancer"

  project_id            = var.project_id
  region                = var.region
  app_name              = var.app_name
  environment           = var.environment
  lb_ip_id              = module.network.lb_ip_id
  lb_domain             = module.network.lb_domain
  frontend_service_name = module.cloud_run.frontend_service_name
  ingest_service_name   = module.cloud_run.ingest_service_name
  agent_service_name    = module.cloud_run.agent_service_name
  waf_policy_id         = module.security.waf_policy_id
  ingest_waf_policy_id  = module.security.ingest_waf_policy_id
  lb_log_sample_rate    = var.lb_log_sample_rate
}

module "observability" {
  source = "./modules/observability"

  project_id                         = var.project_id
  region                             = var.region
  app_name                           = var.app_name
  environment                        = var.environment
  ingest_service_name                = module.cloud_run.ingest_service_name
  agent_service_name                 = module.cloud_run.agent_service_name
  frontend_service_name              = module.cloud_run.frontend_service_name
  observability_log_retention_days   = var.observability_log_retention_days
  alert_agent_latency_p95_ms         = var.alert_agent_latency_p95_ms
  alert_memory_utilization_threshold = var.alert_memory_utilization_threshold
  alert_notification_emails          = var.alert_notification_emails
  alert_notification_pubsub_topic    = var.alert_notification_pubsub_topic
  alert_notification_channel_ids     = var.alert_notification_channel_ids
  apis_enabled                       = local.enabled_apis_anchor
}

# ==============================================================================
# Level 5 — Availability Design (Hybrid Uptime Checks, SLOs & Burn-Rate Alerts)
# ==============================================================================

module "availability" {
  source = "./modules/availability"

  project_id                     = var.project_id
  app_name                       = var.app_name
  environment                    = var.environment
  lb_domain                      = module.network.lb_domain
  https_forwarding_rule_id       = module.load_balancer.https_forwarding_rule_id
  agent_service_name             = module.cloud_run.agent_service_name
  ingest_service_name            = module.cloud_run.ingest_service_name
  frontend_service_name          = module.cloud_run.frontend_service_name
  agent_turn_latency_metric_type = module.observability.agent_turn_latency_metric_type
  notification_channel_ids       = module.observability.notification_channel_ids
  enable_uptime_checks           = local.resolved_enable_uptime_checks
  uptime_check_services          = var.uptime_check_services
  uptime_check_selected_regions  = var.uptime_check_selected_regions
  uptime_check_period_seconds    = var.uptime_check_period_seconds
  uptime_check_timeout_seconds   = var.uptime_check_timeout_seconds
  slo_rolling_period_days        = var.slo_rolling_period_days
  slo_agent_availability_goal    = var.slo_agent_availability_goal
  slo_agent_latency_goal         = var.slo_agent_latency_goal
  slo_agent_latency_threshold_ms = var.slo_agent_latency_threshold_ms
  slo_ingest_availability_goal   = var.slo_ingest_availability_goal
  slo_frontend_availability_goal = var.slo_frontend_availability_goal
  slo_fast_burn_rate_threshold   = var.slo_fast_burn_rate_threshold
  apis_enabled                   = local.enabled_apis_anchor
}
