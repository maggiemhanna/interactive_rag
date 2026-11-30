# ==============================================================================
# Load Balancer Module — Global External HTTPS LB, TLS, NEGs & Cloud Armor WAF
# ==============================================================================

# ==============================================================================
# 1. Google-Managed TLS/HTTPS Certificate
# ==============================================================================

resource "google_compute_managed_ssl_certificate" "lb_cert" {
  name        = "${var.app_name}-lb-cert-${var.environment}"
  project     = var.project_id
  description = "Google-managed HTTPS certificate for ${var.lb_domain}."

  managed {
    domains = [var.lb_domain]
  }

  lifecycle {
    create_before_destroy = true
  }
}

# ==============================================================================
# 2. Serverless Network Endpoint Groups (NEGs) — Bridge Into Cloud Run
# ==============================================================================

resource "google_compute_region_network_endpoint_group" "frontend_neg" {
  name                  = "${var.app_name}-fe-neg-${var.environment}"
  project               = var.project_id
  region                = var.region
  network_endpoint_type = "SERVERLESS"

  cloud_run {
    service = var.frontend_service_name
  }
}

resource "google_compute_region_network_endpoint_group" "ingest_neg" {
  name                  = "${var.app_name}-ingest-neg-${var.environment}"
  project               = var.project_id
  region                = var.region
  network_endpoint_type = "SERVERLESS"

  cloud_run {
    service = var.ingest_service_name
  }
}

resource "google_compute_region_network_endpoint_group" "agent_neg" {
  name                  = "${var.app_name}-agent-neg-${var.environment}"
  project               = var.project_id
  region                = var.region
  network_endpoint_type = "SERVERLESS"

  cloud_run {
    service = var.agent_service_name
  }
}

# ==============================================================================
# 3. Backend Services (`EXTERNAL_MANAGED`) with Cloud Armor WAF & Access Logs
# ==============================================================================

resource "google_compute_backend_service" "frontend_backend" {
  name                  = "${var.app_name}-fe-backend-${var.environment}"
  project               = var.project_id
  load_balancing_scheme = "EXTERNAL_MANAGED"
  enable_cdn            = false
  security_policy       = var.waf_policy_id
  description           = "Backend service routing default /* traffic to frontend Cloud Run with Cloud Armor WAF."

  backend {
    group = google_compute_region_network_endpoint_group.frontend_neg.id
  }

  log_config {
    enable      = true
    sample_rate = var.lb_log_sample_rate
  }
}

resource "google_compute_backend_service" "ingest_backend" {
  name                  = "${var.app_name}-ingest-backend-${var.environment}"
  project               = var.project_id
  load_balancing_scheme = "EXTERNAL_MANAGED"
  enable_cdn            = false
  security_policy       = var.ingest_waf_policy_id
  description           = "Backend service routing /api/ingest/* traffic to ingest-api Cloud Run with Cloud Armor WAF."

  backend {
    group = google_compute_region_network_endpoint_group.ingest_neg.id
  }

  log_config {
    enable      = true
    sample_rate = var.lb_log_sample_rate
  }
}

resource "google_compute_backend_service" "agent_backend" {
  name                  = "${var.app_name}-agent-backend-${var.environment}"
  project               = var.project_id
  load_balancing_scheme = "EXTERNAL_MANAGED"
  enable_cdn            = false
  security_policy       = var.waf_policy_id
  description           = "Backend service routing /api/agent/* traffic to agent-api Cloud Run with Cloud Armor WAF."

  backend {
    group = google_compute_region_network_endpoint_group.agent_neg.id
  }

  log_config {
    enable      = true
    sample_rate = var.lb_log_sample_rate
  }
}

# ==============================================================================
# 4. HTTPS URL Map — Single-Origin Path Routing & Prefix Rewriting
# ==============================================================================

resource "google_compute_url_map" "https_router" {
  name            = "${var.app_name}-https-urlmap-${var.environment}"
  project         = var.project_id
  default_service = google_compute_backend_service.frontend_backend.id
  description     = "Routes /api/ingest/* and /api/agent/* to internal backends and /* to frontend."

  host_rule {
    hosts        = ["*"]
    path_matcher = "all-paths"
  }

  path_matcher {
    name            = "all-paths"
    default_service = google_compute_backend_service.frontend_backend.id

    path_rule {
      paths   = ["/api/ingest/*"]
      service = google_compute_backend_service.ingest_backend.id

      route_action {
        url_rewrite {
          path_prefix_rewrite = "/"
        }
      }
    }

    path_rule {
      paths   = ["/api/agent/*"]
      service = google_compute_backend_service.agent_backend.id

      route_action {
        url_rewrite {
          path_prefix_rewrite = "/"
        }
      }
    }
  }
}

# ==============================================================================
# 5. HTTPS Target Proxy & Port 443 Global Forwarding Rule
# ==============================================================================

resource "google_compute_target_https_proxy" "https_proxy" {
  name             = "${var.app_name}-https-proxy-${var.environment}"
  project          = var.project_id
  url_map          = google_compute_url_map.https_router.id
  ssl_certificates = [google_compute_managed_ssl_certificate.lb_cert.id]
}

resource "google_compute_global_forwarding_rule" "https" {
  name                  = "${var.app_name}-https-fwd-${var.environment}"
  project               = var.project_id
  load_balancing_scheme = "EXTERNAL_MANAGED"
  ip_protocol           = "TCP"
  port_range            = "443"
  ip_address            = var.lb_ip_id
  target                = google_compute_target_https_proxy.https_proxy.id
}

# ==============================================================================
# 6. Port 80 HTTP-to-HTTPS `301` Redirect
# ==============================================================================

resource "google_compute_url_map" "http_redirect" {
  name        = "${var.app_name}-http-redirect-${var.environment}"
  project     = var.project_id
  description = "Redirects all plain HTTP traffic on port 80 to HTTPS on port 443."

  default_url_redirect {
    https_redirect         = true
    redirect_response_code = "MOVED_PERMANENTLY_DEFAULT"
    strip_query            = false
  }
}

resource "google_compute_target_http_proxy" "http_proxy" {
  name    = "${var.app_name}-http-proxy-${var.environment}"
  project = var.project_id
  url_map = google_compute_url_map.http_redirect.id
}

resource "google_compute_global_forwarding_rule" "http_redirect" {
  name                  = "${var.app_name}-http-fwd-${var.environment}"
  project               = var.project_id
  load_balancing_scheme = "EXTERNAL_MANAGED"
  ip_protocol           = "TCP"
  port_range            = "80"
  ip_address            = var.lb_ip_id
  target                = google_compute_target_http_proxy.http_proxy.id
}
