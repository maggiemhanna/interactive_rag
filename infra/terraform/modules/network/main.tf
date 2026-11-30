# ==============================================================================
# Network Module — Zero-Internet Custom VPC, Firewalls, Restricted VIP, PSC & LB IP
# ==============================================================================

locals {
  ingest_network_tag      = "${var.app_name}-ingest-${var.environment}"
  agent_network_tag       = "${var.app_name}-agent-${var.environment}"
  need_private_googleapis = !var.use_restricted_googleapis_vip || length(var.private_googleapis_override_hosts) > 0

  # Dependency barrier referencing root-enabled APIs without hardcoding map keys.
  _apis_anchor = length(var.apis_enabled)

  # Automatic sslip.io domain derived from the permanent global Load Balancer IP.
  lb_domain = "${replace(google_compute_global_address.lb_ip.address, ".", "-")}.sslip.io"
  lb_url    = "https://${local.lb_domain}"
}

# ==============================================================================
# 1. Zero-Internet Custom VPC & Segmented Subnets
# ==============================================================================

# Custom VPC with `delete_default_routes_on_create = true` to remove the 0.0.0.0/0
# default internet route. Any packet addressed outside local VPC subnets (10.10.x.x)
# is dropped unless explicitly routed to Google backbone VIPs below.
resource "google_compute_network" "main" {
  name                            = "${var.app_name}-vpc-${var.environment}"
  project                         = var.project_id
  auto_create_subnetworks         = false
  routing_mode                    = "REGIONAL"
  delete_default_routes_on_create = true
  description                     = "Private custom VPC for InteractiveRAG (${var.environment}) with no public internet egress route (api_barrier=${local._apis_anchor})."
}

# Isolated Direct VPC Egress subnet for `ingest-api` (processes untrusted user PDFs).
resource "google_compute_subnetwork" "ingest" {
  name                     = "${var.app_name}-ingest-subnet-${var.environment}"
  project                  = var.project_id
  region                   = var.region
  network                  = google_compute_network.main.id
  ip_cidr_range            = var.ingest_subnet_cidr
  private_ip_google_access = true
  description              = "Isolated Direct VPC Egress subnet for ingest-api Cloud Run service."

  dynamic "log_config" {
    for_each = var.enable_vpc_flow_logs ? [1] : []
    content {
      aggregation_interval = "INTERVAL_5_SEC"
      flow_sampling        = 0.5
      metadata             = "INCLUDE_ALL_METADATA"
    }
  }
}

# Isolated Direct VPC Egress subnet for `agent-api` (runs LangGraph & Vertex AI calls).
resource "google_compute_subnetwork" "agent" {
  name                     = "${var.app_name}-agent-subnet-${var.environment}"
  project                  = var.project_id
  region                   = var.region
  network                  = google_compute_network.main.id
  ip_cidr_range            = var.agent_subnet_cidr
  private_ip_google_access = true
  description              = "Isolated Direct VPC Egress subnet for agent-api Cloud Run service."

  dynamic "log_config" {
    for_each = var.enable_vpc_flow_logs ? [1] : []
    content {
      aggregation_interval = "INTERVAL_5_SEC"
      flow_sampling        = 0.5
      metadata             = "INCLUDE_ALL_METADATA"
    }
  }
}

# Dedicated internal VPC subnet (`10.10.3.0/28`) hosting regional PSC endpoint IPs.
resource "google_compute_subnetwork" "psc_endpoints" {
  name                     = "${var.app_name}-psc-subnet-${var.environment}"
  project                  = var.project_id
  region                   = var.region
  network                  = google_compute_network.main.id
  ip_cidr_range            = var.psc_subnet_cidr
  private_ip_google_access = true
  description              = "Dedicated internal subnet for regional Private Service Connect Google API endpoints."

  dynamic "log_config" {
    for_each = var.enable_vpc_flow_logs ? [1] : []
    content {
      aggregation_interval = "INTERVAL_5_SEC"
      flow_sampling        = 0.5
      metadata             = "INCLUDE_ALL_METADATA"
    }
  }
}

# ==============================================================================
# 2. Explicit East-West & Egress VPC Firewall Rules (Zero-Trust Default Deny)
# ==============================================================================

# Overrides GCP's implicit allow-all-egress (priority 65535) with an explicit logged deny.
resource "google_compute_firewall" "deny_all_egress" {
  name               = "${var.app_name}-fw-deny-all-egress-${var.environment}"
  project            = var.project_id
  network            = google_compute_network.main.id
  direction          = "EGRESS"
  priority           = 65534
  destination_ranges = ["0.0.0.0/0"]
  description        = "Default-deny all VPC egress traffic with firewall metadata logging."

  deny {
    protocol = "all"
  }

  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

# Explicitly blocks and logs all east-west VPC ingress (Serverless NEG traffic enters
# via the Cloud Run control plane, so external HTTPS LB traffic is unaffected).
resource "google_compute_firewall" "deny_all_ingress" {
  name          = "${var.app_name}-fw-deny-all-ingress-${var.environment}"
  project       = var.project_id
  network       = google_compute_network.main.id
  direction     = "INGRESS"
  priority      = 65534
  source_ranges = ["0.0.0.0/0"]
  description   = "Default-deny all east-west VPC ingress traffic to prevent lateral movement."

  deny {
    protocol = "all"
  }

  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

# Permits tagged Direct VPC Egress workloads to reach restricted.googleapis.com over HTTPS.
resource "google_compute_firewall" "allow_egress_restricted_googleapis" {
  count              = var.use_restricted_googleapis_vip ? 1 : 0
  name               = "${var.app_name}-fw-allow-egress-restricted-googleapis-${var.environment}"
  project            = var.project_id
  network            = google_compute_network.main.id
  direction          = "EGRESS"
  priority           = 1000
  target_tags        = [local.ingest_network_tag, local.agent_network_tag]
  destination_ranges = ["199.36.153.4/30"]
  description        = "Allow HTTPS egress from tagged Cloud Run services to restricted.googleapis.com VIPs."

  allow {
    protocol = "tcp"
    ports    = ["443"]
  }

  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

# Permits tagged Cloud Run services to reach private.googleapis.com over HTTPS when enabled
# (either as fallback or for narrow host overrides like www.googleapis.com Firebase x509 certs).
resource "google_compute_firewall" "allow_egress_private_googleapis" {
  count              = local.need_private_googleapis ? 1 : 0
  name               = "${var.app_name}-fw-allow-egress-private-googleapis-${var.environment}"
  project            = var.project_id
  network            = google_compute_network.main.id
  direction          = "EGRESS"
  priority           = 1010
  target_tags        = [local.ingest_network_tag, local.agent_network_tag]
  destination_ranges = ["199.36.153.8/30"]
  description        = "Allow HTTPS egress from tagged Cloud Run services to private.googleapis.com VIPs for narrow host overrides."

  allow {
    protocol = "tcp"
    ports    = ["443"]
  }

  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

# Permits tagged Cloud Run services to reach the regional Model Armor PSC subnet over HTTPS.
resource "google_compute_firewall" "allow_egress_modelarmor_psc" {
  name               = "${var.app_name}-fw-allow-egress-modelarmor-psc-${var.environment}"
  project            = var.project_id
  network            = google_compute_network.main.id
  direction          = "EGRESS"
  priority           = 1020
  target_tags        = [local.ingest_network_tag, local.agent_network_tag]
  destination_ranges = [var.psc_subnet_cidr]
  description        = "Allow HTTPS egress from tagged Cloud Run services to regional Model Armor PSC subnet only."

  allow {
    protocol = "tcp"
    ports    = ["443"]
  }

  log_config {
    metadata = "INCLUDE_ALL_METADATA"
  }
}

# ==============================================================================
# 3. Private Google Access Routes & Private Cloud DNS (restricted.googleapis.com)
# ==============================================================================

# Layer-3 route to Google's VPC-SC-compatible Restricted VIP range (`199.36.153.4/30`).
resource "google_compute_route" "restricted_googleapis" {
  count            = var.use_restricted_googleapis_vip ? 1 : 0
  name             = "${var.app_name}-restricted-googleapis-${var.environment}"
  project          = var.project_id
  network          = google_compute_network.main.id
  dest_range       = "199.36.153.4/30"
  next_hop_gateway = "default-internet-gateway"
  priority         = 1000
  description      = "Routes restricted.googleapis.com (199.36.153.4/30) traffic privately inside Google's backbone."
}

# Layer-3 route to Google's Private Google Access VIP range (`199.36.153.8/30`) for fallback
# or narrow host overrides (e.g., www.googleapis.com for Firebase x509 cert fetches).
resource "google_compute_route" "private_googleapis" {
  count            = local.need_private_googleapis ? 1 : 0
  name             = "${var.app_name}-private-googleapis-${var.environment}"
  project          = var.project_id
  network          = google_compute_network.main.id
  dest_range       = "199.36.153.8/30"
  next_hop_gateway = "default-internet-gateway"
  priority         = 1000
  description      = "Routes private.googleapis.com (199.36.153.8/30) traffic privately inside Google's backbone."
}

# Authoritative Private DNS Zone for `googleapis.com.` scoped strictly to this VPC.
resource "google_dns_managed_zone" "googleapis" {
  name          = "${var.app_name}-googleapis-${var.environment}"
  project       = var.project_id
  dns_name      = "googleapis.com."
  description   = "Private DNS zone routing *.googleapis.com over Restricted/Private Google Access VIPs."
  visibility    = "private"
  force_destroy = true

  private_visibility_config {
    networks {
      network_url = google_compute_network.main.id
    }
  }
}

resource "google_dns_record_set" "restricted_googleapis_a" {
  count        = var.use_restricted_googleapis_vip ? 1 : 0
  name         = "restricted.googleapis.com."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.googleapis.name
  type         = "A"
  ttl          = 300
  rrdatas = [
    "199.36.153.4",
    "199.36.153.5",
    "199.36.153.6",
    "199.36.153.7",
  ]
}

resource "google_dns_record_set" "private_googleapis_a" {
  count        = local.need_private_googleapis ? 1 : 0
  name         = "private.googleapis.com."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.googleapis.name
  type         = "A"
  ttl          = 300
  rrdatas = [
    "199.36.153.8",
    "199.36.153.9",
    "199.36.153.10",
    "199.36.153.11",
  ]
}

resource "google_dns_record_set" "googleapis_wildcard_cname" {
  name         = "*.googleapis.com."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.googleapis.name
  type         = "CNAME"
  ttl          = 300
  rrdatas      = [var.use_restricted_googleapis_vip ? "restricted.googleapis.com." : "private.googleapis.com."]
}

# Exact-host DNS overrides take precedence over `*.googleapis.com.` in Cloud DNS,
# allowing narrow non-VPC-SC public metadata fetches (e.g., www.googleapis.com x509 certs)
# while keeping all data-bearing APIs pinned to restricted.googleapis.com.
resource "google_dns_record_set" "private_googleapis_overrides" {
  for_each     = var.use_restricted_googleapis_vip ? toset(var.private_googleapis_override_hosts) : toset([])
  name         = endswith(each.value, ".") ? each.value : "${each.value}."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.googleapis.name
  type         = "CNAME"
  ttl          = 300
  rrdatas      = ["private.googleapis.com."]
}

# ==============================================================================
# 4. Regional Private Service Connect (PSC) for Model Armor
# ==============================================================================

resource "google_network_connectivity_regional_endpoint" "modelarmor_psc" {
  name              = "${var.app_name}-modelarmor-psc-${var.environment}"
  project           = var.project_id
  location          = var.region
  target_google_api = "modelarmor.${var.region}.rep.googleapis.com"
  access_type       = "REGIONAL"
  network           = google_compute_network.main.id
  subnetwork        = google_compute_subnetwork.psc_endpoints.id
  description       = "Private Service Connect regional endpoint for Model Armor (modelarmor.${var.region}.rep.googleapis.com)."

  lifecycle {
    precondition {
      condition     = can(regex("^[a-z]+-[a-z]+[0-9]+$", var.region))
      error_message = "Model Armor regional PSC endpoint must reside in a concrete single GCP region."
    }
  }
}

resource "google_dns_managed_zone" "modelarmor_rep" {
  name          = "${var.app_name}-modelarmor-rep-${var.environment}"
  project       = var.project_id
  dns_name      = "modelarmor.${var.region}.rep.googleapis.com."
  description   = "Private DNS zone routing regional Model Armor endpoint to internal PSC endpoint IP."
  visibility    = "private"
  force_destroy = true

  private_visibility_config {
    networks {
      network_url = google_compute_network.main.id
    }
  }
}

resource "google_dns_record_set" "modelarmor_rep_a" {
  name         = "modelarmor.${var.region}.rep.googleapis.com."
  project      = var.project_id
  managed_zone = google_dns_managed_zone.modelarmor_rep.name
  type         = "A"
  ttl          = 300
  rrdatas      = [google_network_connectivity_regional_endpoint.modelarmor_psc.address]
}

# ==============================================================================
# 5. Global Static Load Balancer IPv4 Address (Decoupled to Prevent Module Cycles)
# ==============================================================================

# Provisioned in `modules/network` so both `modules/auth` (authorized_domains) and
# `modules/cloud_run` (ALLOWED_ORIGINS) can consume `lb_domain` / `lb_url` without
# creating a circular dependency with `modules/load_balancer`.
resource "google_compute_global_address" "lb_ip" {
  name         = "${var.app_name}-lb-ip-${var.environment}"
  project      = var.project_id
  address_type = "EXTERNAL"
  ip_version   = "IPV4"
  description  = "Static global IPv4 address for the InteractiveRAG External HTTPS Load Balancer (api_barrier=${local._apis_anchor})."
}
