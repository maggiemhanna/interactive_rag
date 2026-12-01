# Network Security & Load Balancer Plan (Cloud Armor WAF, Private VPC, Firewalls, Restricted VIP, PSC & VPC-SC)

This document outlines the architecture and implementation plan for the second defense-in-depth layer of **InteractiveRAG**: **Network Security & Load Balancing**.

While the first layer establishes authentication and multi-tenant storage isolation, this layer locks down both the public edge and the internal network perimeter so malicious traffic is filtered at the edge, backend services cannot be reached directly from the public internet, lateral container-to-container movement is blocked, and backend workloads cannot make outbound connections to external websites.

---

## 📑 Outline

- [1. Target Architecture (Before vs. After)](#1-target-architecture-before-vs-after)
- [2. Scope Boundaries (What We Implement vs. Exclude)](#2-scope-boundaries-what-we-implement-vs-exclude)
- [3. Key Design Decisions (In Plain English)](#3-key-design-decisions-in-plain-english)
  - [3.1 Edge Protection with Cloud Armor WAF & Single HTTPS Front Door](#31-edge-protection-with-cloud-armor-waf--single-https-front-door)
  - [3.2 A Zero-Internet VPC with Segmented `/24` Subnets & Explicit Default-Deny Firewalls](#32-a-zero-internet-vpc-with-segmented-24-subnets--explicit-default-deny-firewalls)
  - [3.3 Restricted Google Endpoints (`restricted.googleapis.com`), Narrow Override & Regional PSC](#33-restricted-google-endpoints-restrictedgoogleapiscom-narrow-override--regional-psc)
  - [3.4 Declarative Toggleable VPC Service Controls (VPC-SC)](#34-declarative-toggleable-vpc-service-controls-vpc-sc)
  - [3.5 Automatic Free HTTPS Certificate & Cycle-Free IP Allocation](#35-automatic-free-https-certificate--cycle-free-ip-allocation)
- [4. Network Perimeter, WAF & VPC-SC Topology Diagram](#4-network-perimeter-waf--vpc-sc-topology-diagram)
- [5. Step-by-Step Implementation Phases](#5-step-by-step-implementation-phases)
  - [Phase 1: Networking APIs, IAM Roles & Variables (`Makefile` & `infra/terraform/`)](#phase-1-networking-apis-iam-roles--variables-makefile--infraterraform)
  - [Phase 2: Private VPC, `/24` Subnets, Explicit Firewalls, Restricted VIP & PSC (`modules/network`)](#phase-2-private-vpc-24-subnets-explicit-firewalls-restricted-vip--psc-modulesnetwork)
  - [Phase 3: Cloud Armor WAF Policies & Optional VPC-SC Perimeter (`modules/security`)](#phase-3-cloud-armor-waf-policies--optional-vpc-sc-perimeter-modulessecurity)
  - [Phase 4: Global External HTTPS Load Balancer (`modules/load_balancer`)](#phase-4-global-external-https-load-balancer-modulesload_balancer)
  - [Phase 5: Cloud Run Lockdown, Network Tags & Same-Origin Wiring (`modules/cloud_run`, `modules/auth`, `outputs.tf`)](#phase-5-cloud-run-lockdown-network-tags--same-origin-wiring-modulescloud_run-modulesauth-outputstf)
- [6. Network Security & Connectivity Verification Playbook](#6-network-security--connectivity-verification-playbook)

---

It is organized around four pillars:

1. **Cloud Armor Edge WAF & Single HTTPS Front Door** — Replaces direct internet access to individual containers with a single **Global External Application Load Balancer** protected by **Cloud Armor WAF** policies (`waf` and `ingest_waf`), enforcing OWASP CRS v3.3 rules (`sensitivity = 1`), per-IP rate limiting (`deny(429)`), a binary multipart upload carve-out on `/api/ingest`, and verbose WAF logging.
2. **Zero-Internet VPC, `/24` Subnets & Explicit East-West Firewalls** — Places backend services inside a custom Virtual Private Cloud (VPC) with its default internet route removed, segments workloads into `/24` subnets (`ingest-subnet` `10.10.1.0/24` and `agent-subnet` `10.10.2.0/24`) plus a `/28` PSC subnet (`10.10.3.0/28`), and overrides GCP's implicit allow-all egress (`65535`) with priority `65534` logged default-deny egress and ingress firewall rules blocking lateral east-west movement.
3. **Restricted Google Endpoints & Regional PSC** — Routes `*.googleapis.com` over Google's VPC-SC-compatible Restricted VIP (`restricted.googleapis.com`, `199.36.153.4/30`), keeps a narrow `www.googleapis.com` override (`199.36.153.8/30`) for Firebase x509 certificate fetches, and routes regional Model Armor calls (`modelarmor.<region>.rep.googleapis.com`) through a dedicated Regional Private Service Connect endpoint.
4. **Declarative, Toggleable VPC Service Controls (VPC-SC)** — Provides an opt-in Access Context Manager perimeter (`enable_vpc_sc`, defaulting to dry-run `vpc_sc_dry_run_only = true`) wrapping `projects/<project_number>` and data-bearing GCP APIs without requiring org-level prerequisites for baseline deployments.

---

## 1. Target Architecture (Before vs. After)

### Before
- **Multiple Public Service Endpoints & No Edge WAF:** Services were reachable via individual URLs with no Cloud Armor OWASP CRS inspection, no edge IP throttling, and no `log_config` on `frontend_backend`.
- **Unrestricted Outbound Internet Access & Implicit Firewall Defaults:** Containers used default outbound connectivity without explicit `deny_all_egress` / `deny_all_ingress` firewall rules or firewall metadata logging.
- **Smaller Subnets & Standard Private VIP Only:** Initial designs used narrower subnet sizing and routed `*.googleapis.com` only to `private.googleapis.com` (`199.36.153.8/30`) without `restricted.googleapis.com` or declarative VPC-SC perimeter support.

### After
- **Single WAF-Protected HTTPS Entry Point:** Only the Global External HTTPS Load Balancer (`enable_cdn = false`, HTTP access logging on all 3 backends) is reachable from the internet, shielded by Cloud Armor OWASP CRS v3.3 (`sensitivity = 1`, active enforcement `preview = false`), IP rate limiting (`deny(429)`), and `/api/ingest` multipart upload protection. Direct `*.run.app` access is blocked at Google's edge (`INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER`).
- **Zero Outbound Internet & Logged East-West Isolation:** Backend services route `ALL_TRAFFIC` via Direct VPC Egress into `/24` subnets (`10.10.1.0/24` and `10.10.2.0/24`) inside a route-stripped VPC with priority `65534` `deny_all_egress` and `deny_all_ingress` firewall rules (`INCLUDE_ALL_METADATA`) blocking lateral east-west traffic between `ingest-api` and `agent-api`.
- **Restricted VIP (`199.36.153.4/30`), Regional PSC & Optional Dry-Run VPC-SC:** Data-bearing Google APIs flow strictly through `restricted.googleapis.com` (`199.36.153.4/30`, priority `1000`), `www.googleapis.com` uses a narrow `private.googleapis.com` override (`199.36.153.8/30`, priority `1010`), Model Armor traverses the `/28` Regional PSC subnet (`10.10.3.0/28`, priority `1020`), and operators can enable a dry-run or enforced VPC-SC service perimeter declaratively.

---

## 2. Scope Boundaries (What We Implement vs. Exclude)

To achieve defense-in-depth network isolation without adding always-on NAT gateways or proxy VMs, the table below summarizes what is implemented and what is intentionally excluded.

| Network Pillar | In Scope (Implemented) | Out of Scope (Intentionally Excluded) |
| :--- | :--- | :--- |
| **1. Edge WAF & Load Balancing** | • **Global External Application Load Balancer** with static IP (`lb_ip` in `modules/network`), `:80` $\rightarrow$ `:443` `301` redirect, managed TLS, `enable_cdn = false`, and HTTP `log_config` on all 3 backends<br>• **Cloud Armor WAF** on all 3 backends (`waf` + `ingest_waf` with `/api/ingest` multipart body exclusion), 9 OWASP CRS v3.3 rules (`sensitivity = 1`), IP rate limits (`deny(429)`), `VERBOSE` logging, and optional Adaptive Protection<br>• Cloud Run ingress locked to `INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER` | • Paying for a custom registered domain by default (uses `<IP-with-dashes>.sslip.io`, though custom domains remain supported) |
| **2. Private VPC & Firewalls** | • Custom zero-internet VPC (`delete_default_routes_on_create = true`) + Direct VPC Egress (`ALL_TRAFFIC`, `$0` idle VM cost)<br>• `/24` subnets (`ingest-subnet` `10.10.1.0/24`, `agent-subnet` `10.10.2.0/24`, 251 usable IPs each) + `/28` `psc-subnet` (`10.10.3.0/28`) + optional VPC Flow Logs<br>• Explicit logged VPC firewalls: priority `65534` `deny_all_egress` & `deny_all_ingress` + tagged TCP `443` allow rules (`1000`/`1010`/`1020`) blocking lateral movement | • Cloud NAT gateways or outbound internet proxy servers (backends never call external non-Google websites) |
| **3. Private Google Endpoints** | • `restricted.googleapis.com` (`199.36.153.4/30`) default Private DNS & route for `*.googleapis.com.`<br>• Narrow `private_googleapis_override_hosts = ["www.googleapis.com"]` (`199.36.153.8/30`) for Firebase x509 signing certs<br>• Dedicated Regional PSC endpoint (`modelarmor.<region>.rep.googleapis.com`) | • Site-to-site VPN or Cloud Interconnect to on-premises data centers |
| **4. VPC Service Controls** | • Declarative toggleable `google_access_context_manager_service_perimeter` (`enable_vpc_sc = false` default, `vpc_sc_dry_run_only = true` safe dry-run mode) wrapping `projects/<project_number>` | • Auto-creating an org-wide Access Policy (organizations permit only one default Access Policy; takes existing `vpc_sc_access_policy_id`) |

---

## 3. Key Design Decisions (In Plain English)

### 3.1 Edge Protection with Cloud Armor WAF & Single HTTPS Front Door
- **Active OWASP CRS v3.3 Inspection Without Breaking Legitimate Traffic:** Cloud Armor inspects incoming HTTP headers, URIs, and JSON payloads across 9 OWASP Core Rule Set v3.3 signatures (`sqli`, `xss`, `lfi`, `rfi`, `rce`, `methodenforcement`, `scannerdetection`, `protocolattack`, `sessionfixation`) at `sensitivity = 1` (`preview = false`), avoiding false positives on technical SQL/code snippets inside RAG questions while blocking common web exploits with `HTTP 403`.
- **Multipart PDF Carve-Out on `ingest-api` (`ingest_waf`):** Binary PDF uploads sent to `POST /api/ingest/ingest` can contain arbitrary byte sequences that trigger body-inspecting SQLi/XSS/LFI/RCE/protocol-attack signatures. A dedicated `ingest_waf` policy applies `ingest_multipart_guard` (`!(request.path.startsWith('/api/ingest') && 'content-type' in request.headers && request.headers['content-type'].matches('(?i)^multipart/form-data'))`) on body-inspecting rules while still enforcing IP rate limiting (`120` req/60s `deny(429)`), method enforcement, scanner detection, RFI, and RFI/session rules—backed downstream by `%PDF-` magic-byte checks, 20 MiB upload caps, and Model Armor/DLP screening.
- **Per-IP Rate Limiting & Verbose Audit Telemetry:** `waf` limits `frontend` and `agent-api` to `300` req/60s per IP (`deny(429)`), leaving generous headroom for multi-region Cloud Monitoring uptime probes, while `advanced_options_config` enables `json_parsing = "STANDARD"` and `log_level = "VERBOSE"` so WAF decisions automatically flow into `http_load_balancer` logs archived by `compliance_audit_sink`.
- **Same-Origin Routing & Blocked Direct Container Access:** Path-based URL rewriting (`/api/ingest/*` $\rightarrow$ `ingest-api`, `/api/agent/*` $\rightarrow$ `agent-api`, `/*` $\rightarrow$ `frontend`) keeps all traffic on one HTTPS domain with `enable_cdn = false`, while `INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER` blocks direct requests to `*.run.app`.

### 3.2 A Zero-Internet VPC with Segmented `/24` Subnets & Explicit Default-Deny Firewalls
- **Eliminating Outbound Data Exfiltration:** Deleting the VPC's `0.0.0.0/0` default route and routing `ALL_TRAFFIC` via Direct VPC Egress leaves backend containers with zero path to external internet hosts. Anonymous third-party telemetry (`ANONYMIZED_TELEMETRY = "FALSE"`) is also disabled.
- **Why `/24` Subnets Replaced `/26`:** Direct VPC Egress assigns private IPs to each scaling Cloud Run instance and overlapping rolling deployment revision. Sizing `ingest_subnet` (`10.10.1.0/24`) and `agent_subnet` (`10.10.2.0/24`) as `/24` networks provides **251 usable IPs per tier** (validated `<= /26` in `variables.tf`), preventing IP exhaustion during scale-out.
- **Explicit Priority-65534 Default-Deny Firewalls Blocking Lateral Movement:** GCP's default implicit egress rule (`65535`) allows all outbound traffic if any route exists. `modules/network/main.tf` explicitly overrides it with logged priority `65534` **`deny_all_egress`** and **`deny_all_ingress`** firewall rules (`INCLUDE_ALL_METADATA`), completely blocking east-west traffic between `ingest-subnet` and `agent-subnet` while allowing tagged workloads (`ingest_network_tag`, `agent_network_tag`) to reach only TCP `443` on Google VIPs (`1000`, `1010`) and the PSC subnet (`1020`). (Load Balancer $\rightarrow$ Cloud Run Serverless NEG traffic enters via Cloud Run's control plane, not VPC ingress, so external HTTPS requests work unaffected.)

### 3.3 Restricted Google Endpoints (`restricted.googleapis.com`), Narrow Override & Regional PSC
- **Restricted VIP (`199.36.153.4/30`) for VPC-SC-Compatible APIs:** By default (`use_restricted_googleapis_vip = true`), `*.googleapis.com.` resolves via private Cloud DNS CNAME to `restricted.googleapis.com.` (`199.36.153.4/30`), ensuring Cloud Storage, Vertex AI, Cloud DLP, Cloud KMS, Cloud Logging, Monitoring, Cloud Trace, Secret Manager, and Identity Platform traverse Google's VPC-SC-compliant private backbone.
- **Why `www.googleapis.com` Uses a Narrow Override (`199.36.153.8/30`):** During RS256 JWT verification, `firebase_admin.auth.verify_id_token()` fetches Google's public x509 signing certificates from `https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com`. Exact-host Cloud DNS override `private_googleapis_override_hosts = ["www.googleapis.com"]` routes that single non-VPC-SC metadata host over `private.googleapis.com.` (`199.36.153.8/30`) while keeping 100% of data-bearing GCP APIs pinned to `restricted.googleapis.com.`!
- **Regional Private Service Connect for Model Armor:** Regional `*.rep.googleapis.com` endpoints require PSC rather than Google VIP ranges. A `/28` `psc-subnet` (`10.10.3.0/28`), Regional PSC endpoint (`modelarmor.<region>.rep.googleapis.com`), and dedicated private DNS zone keep all AI screening traffic internal.

### 3.4 Declarative Toggleable VPC Service Controls (VPC-SC)
- **Zero-Prerequisite Baseline with Org-Ready Opt-In:** Creating a live VPC-SC Service Perimeter requires a GCP Organization, `accesscontextmanager.googleapis.com`, an existing org Access Policy (`vpc_sc_access_policy_id`), and **org-level** `roles/accesscontextmanager.policyAdmin` on `TF_DEPLOYER_SA`. Therefore `enable_vpc_sc` defaults to `false` so standalone project deployments succeed cleanly while `restricted.googleapis.com` VIPs and firewalls remain active.
- **Dry-Run First Safety (`vpc_sc_dry_run_only = true`):** When `enable_vpc_sc = true`, `modules/security/main.tf` sets `use_explicit_dry_run_spec = true` and populates only `spec {}` (`resources = ["projects/${var.project_number}"]`, `restricted_services = var.vpc_sc_restricted_services`) so operators verify Access Context Manager audit logs before setting `vpc_sc_dry_run_only = false` to populate enforced `status {}`.

### 3.5 Automatic Free HTTPS Certificate & Cycle-Free IP Allocation
- **Zero-Cost Managed TLS & Cycle-Free Module DAG:** `google_compute_global_address.lb_ip` is provisioned inside `modules/network` rather than `modules/load_balancer` so both `modules/auth` (`authorized_domains`) and `modules/cloud_run` (`ALLOWED_ORIGINS`) consume `<IP-with-dashes>.sslip.io` upfront without creating a 3-way circular dependency (`load_balancer` $\rightarrow$ `cloud_run` $\rightarrow$ `auth` $\rightarrow$ `load_balancer`).

---

## 4. Network Perimeter, WAF & VPC-SC Topology Diagram

<p align="center">
  <img src="diagrams/network-waf-vpcsc-topology.svg" alt="Network Perimeter, Cloud Armor WAF, Zero-Internet VPC, Firewalls &amp; VPC-SC Topology" />
  <br />
  <em>Editable Draw.io source: <a href="diagrams/network-waf-vpcsc-topology.drawio"><code>docs/diagrams/network-waf-vpcsc-topology.drawio</code></a></em>
</p>

---

## 5. Step-by-Step Implementation Phases

### Phase 1: Networking APIs, IAM Roles & Variables (`Makefile` & `infra/terraform/`)
**Goal:** Enable Google Cloud networking, DNS, PSC, and optional Access Context Manager APIs and validate subnet, WAF, and VPC-SC variables.

- [x] **Enable APIs & Deployer Permissions (`Makefile` & `infra/terraform/apis.tf`):**
  - Enable `compute.googleapis.com`, `dns.googleapis.com`, and `networkconnectivity.googleapis.com` (plus conditional `accesscontextmanager.googleapis.com` when `enable_vpc_sc = true`).
  - Grant `roles/compute.networkAdmin`, `roles/compute.loadBalancerAdmin`, `roles/compute.securityAdmin`, `roles/dns.admin`, and `roles/networkconnectivity.regionalEndpointAdmin` to `TF_DEPLOYER_SA`.
- [x] **Network, WAF & VPC-SC Variables (`infra/terraform/variables.tf` & `infra/terraform/terraform.tfvars.example`):**
  - Define `/24` defaults for `ingest_subnet_cidr` (`10.10.1.0/24`), `agent_subnet_cidr` (`10.10.2.0/24`), and `/28` `psc_subnet_cidr` (`10.10.3.0/28`), plus `use_restricted_googleapis_vip`, `private_googleapis_override_hosts`, `enable_vpc_flow_logs`, Cloud Armor WAF sensitivity/rate limits/adaptive protection variables, and `enable_vpc_sc` / `vpc_sc_dry_run_only` / `vpc_sc_access_policy_id` / `vpc_sc_restricted_services`.

---

### Phase 2: Private VPC, `/24` Subnets, Explicit Firewalls, Restricted VIP & PSC (`modules/network`)
**Goal:** Provision the zero-internet VPC, segmented `/24` subnets, logged explicit firewalls, `restricted.googleapis.com` routing, Regional PSC endpoint, and decoupled `lb_ip`.

- [x] **Custom Zero-Internet VPC & Workload Subnets (`infra/terraform/modules/network/main.tf`):**
  - Provision `google_compute_network.main` with `auto_create_subnetworks = false` and `delete_default_routes_on_create = true`.
  - Provision `ingest-subnet` (`10.10.1.0/24`) and `agent-subnet` (`10.10.2.0/24`) plus `psc-subnet` (`10.10.3.0/28`) in `var.region` with `private_ip_google_access = true` and optional `log_config` (`enable_vpc_flow_logs`).
- [x] **Explicit Zero-Trust Firewall Rules (`infra/terraform/modules/network/main.tf`):**
  - Provision `deny_all_egress` (`65534`), `deny_all_ingress` (`65534`), `allow_egress_restricted_googleapis` (`1000`, `199.36.153.4/30`), conditional `allow_egress_private_googleapis` (`1010`, `199.36.153.8/30`), and `allow_egress_modelarmor_psc` (`1020`, `var.psc_subnet_cidr`), all with `log_config { metadata = "INCLUDE_ALL_METADATA" }`.
- [x] **Restricted VIP Route, Narrow DNS Override, Regional PSC & `lb_ip` (`infra/terraform/modules/network/main.tf`):**
  - Provision `199.36.153.4/30` (`restricted.googleapis.com.`), `199.36.153.8/30` (`private.googleapis.com.` + `www.googleapis.com.` override), `google_network_connectivity_regional_endpoint.modelarmor_psc`, private DNS zone `modelarmor.${var.region}.rep.googleapis.com.`, and cycle-breaking `google_compute_global_address.lb_ip`.

---

### Phase 3: Cloud Armor WAF Policies & Optional VPC-SC Perimeter (`modules/security`)
**Goal:** Enforce OWASP CRS v3.3 WAF inspection and IP rate limiting at the edge and provide declarative dry-run/enforced VPC Service Controls.

- [x] **Cloud Armor WAF Policies (`infra/terraform/modules/security/main.tf`):**
  - Provision `google_compute_security_policy.waf` (attached to `frontend_backend` and `agent_backend`) and `google_compute_security_policy.ingest_waf` (attached to `ingest_backend` with `ingest_multipart_guard` excluding binary `multipart/form-data` upload bodies on `/api/ingest`).
  - Configure 9 OWASP CRS v3.3 rules (`sensitivity = 1`, `preview = false`), IP rate limiting (`deny(429)`), `json_parsing = "STANDARD"`, `log_level = "VERBOSE"`, and optional `adaptive_protection_config`.
- [x] **Declarative VPC-SC Perimeter (`infra/terraform/modules/security/main.tf`):**
  - Provision conditional `google_access_context_manager_service_perimeter.perimeter` (`enable_vpc_sc`, `vpc_sc_dry_run_only = true` default, numeric `projects/${var.project_number}`, underscore-only perimeter ID).

---

### Phase 4: Global External HTTPS Load Balancer (`modules/load_balancer`)
**Goal:** Expose the entire application through one HTTPS Load Balancer attaching Cloud Armor WAF policies and HTTP access logging across all three backend services.

- [x] **Managed SSL Certificate, NEGs, WAF-Protected Backends & URL Maps (`infra/terraform/modules/load_balancer/main.tf`):**
  - Provision `google_compute_managed_ssl_certificate.lb_cert` (`create_before_destroy = true`), Serverless NEGs (`frontend_neg`, `ingest_neg`, `agent_neg`), and `EXTERNAL_MANAGED` backend services (`frontend_backend`, `ingest_backend`, `agent_backend`) with `enable_cdn = false`, `security_policy` attached to all three backends, and `log_config` enabled on all three backends.
  - Configure HTTPS URL map (`/api/ingest/*` $\rightarrow$ `/`, `/api/agent/*` $\rightarrow$ `/`, `/*` $\rightarrow$ `frontend_backend`), port `443` HTTPS forwarding, and port `80` `301` redirect rules.

---

### Phase 5: Cloud Run Lockdown, Network Tags & Same-Origin Wiring (`modules/cloud_run`, `modules/auth`, `outputs.tf`)
**Goal:** Block direct internet access to Cloud Run containers, attach Direct VPC Egress subnets and firewall network tags, and connect auth/outputs cleanly.

- [x] **Lock Down Cloud Run Ingress & Direct VPC Egress (`infra/terraform/modules/cloud_run/main.tf`):**
  - Set `ingress = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"` on `frontend`, `ingest_api`, and `agent_api`.
  - Attach `vpc_access` (`egress = "ALL_TRAFFIC"`) connecting `ingest_api` to `ingest_subnet` (tag `ingest_network_tag`) and `agent_api` to `agent_subnet` (tag `agent_network_tag`).
  - Set `ANONYMIZED_TELEMETRY = "FALSE"` on backends and configure `frontend` with `/api/ingest` and `/api/agent` same-origin paths.
- [x] **Authorize Load Balancer Domain & Export Outputs (`infra/terraform/modules/auth/main.tf` & `infra/terraform/outputs.tf`):**
  - Include `lb_domain` in Identity Platform `authorized_domains` and export `load_balancer_url`, `load_balancer_ip`, `waf_policy_ids`, `vpc_sc_perimeter_name`, and `model_armor_psc_endpoint_ip`.

---

## 6. Network Security & Connectivity Verification Playbook

First, run the offline static policy gate (verifies Cloud Armor WAF attachment on all 3 backends, explicit `deny_all_egress`/`deny_all_ingress` firewalls, `/24` subnets, and `restricted.googleapis.com` routing) and retrieve deployed outputs:

```bash
make check-static-policy
make test
make outputs PROJECT_ID="${PROJECT_ID}" REGION="${REGION}"
```

### 1. Verify Direct Cloud Run URLs Are Blocked from the Internet
Attempting to call any underlying `*.run.app` service URL directly from outside the Load Balancer must be rejected at Google's network edge:

```bash
curl -i "${INGESTION_RUN_APP_URL}/health"
curl -i "${AGENT_RUN_APP_URL}/health"
curl -i "${FRONTEND_RUN_APP_URL}/healthz"
# Expect on all 3: HTTP/2 404 or 403 rejection from Google Front End (request never reaches the container)
```

### 2. Verify HTTPS Load Balancer Routing, Cloud Armor WAF & HTTP-to-HTTPS Redirect
Confirm that the single public Load Balancer front door serves the frontend, rewrites `/api/ingest/*` and `/api/agent/*`, and enforces Cloud Armor WAF rules:

```bash
# 1. Verify port 80 HTTP requests redirect (301) to HTTPS
curl -i "http://${LB_DOMAIN}/"
# Expect: HTTP/1.1 301 Moved Permanently -> Location: https://${LB_DOMAIN}/

# 2. Verify all three services respond with HTTP 200 OK through the HTTPS Load Balancer
curl -i "${LB_URL}/healthz"
curl -i "${LB_URL}/api/ingest/health"
curl -i "${LB_URL}/api/agent/health"
# Expect on all 3: HTTP/2 200 OK

# 3. Verify Cloud Armor OWASP WAF blocks obvious SQLi/XSS query probes at the edge (HTTP 403)
curl -i "${LB_URL}/api/agent/health?probe=%27%20OR%201%3D1--"
# Expect: HTTP/2 403 Forbidden from Cloud Armor before reaching Cloud Run
```

### 3. Verify Unauthenticated API Calls Still Require Authentication
Confirm that routing through the Load Balancer preserves zero-trust authentication on all protected endpoints:

```bash
curl -i "${LB_URL}/api/agent/collections"
curl -i -X POST "${LB_URL}/api/agent/agent" \
  -H "Content-Type: application/json" \
  -d '{"query": "Test", "collection_name": "docs"}'
# Expect on both: HTTP/2 401 Unauthorized
```

### 4. Verify Private Internal Tunnels (`restricted.googleapis.com` + Regional PSC)
Verify that the isolated backend containers (which have zero outbound internet access and explicit priority-65534 default-deny egress firewalls) can reach Cloud Storage, Vertex AI, Identity Platform keys, Cloud Logging, and the Regional Model Armor PSC endpoint:

```bash
# 1. Upload a multipart PDF through the Load Balancer (verifies ingest_waf multipart carve-out + Restricted VIP GCS/Vertex AI)
curl -s -X POST "${LB_URL}/api/ingest/ingest" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -F "collection_name=network_test" \
  -F "files=@sample.pdf;type=application/pdf" | jq .

# 2. Query the Agent through the Load Balancer (verifies Regional PSC to Model Armor + Restricted VIP to Vertex AI & GCS)
curl -s -X POST "${LB_URL}/api/agent/agent" \
  -H "Authorization: Bearer ${ID_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{"query": "Summarize this document.", "collection_name": "network_test", "stream": false}' | jq .
```
