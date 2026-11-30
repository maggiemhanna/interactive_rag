# ==============================================================================
# Network Module — Input Variables
# ==============================================================================

variable "project_id" {
  description = "GCP Project ID."
  type        = string
}

variable "region" {
  description = "Concrete single GCP region for subnets and regional PSC endpoints."
  type        = string
}

variable "app_name" {
  description = "Application resource naming prefix."
  type        = string
}

variable "environment" {
  description = "Deployment environment label (e.g., dev, staging, prod)."
  type        = string
}

variable "ingest_subnet_cidr" {
  description = "Private IPv4 CIDR block for ingest-api Direct VPC Egress."
  type        = string
}

variable "agent_subnet_cidr" {
  description = "Private IPv4 CIDR block for agent-api Direct VPC Egress."
  type        = string
}

variable "psc_subnet_cidr" {
  description = "Private IPv4 CIDR block for regional Private Service Connect endpoints."
  type        = string
}

variable "use_restricted_googleapis_vip" {
  description = "Route *.googleapis.com to VPC-SC-compatible restricted.googleapis.com (199.36.153.4/30) instead of private.googleapis.com."
  type        = bool
  default     = true
}

variable "private_googleapis_override_hosts" {
  description = "Narrow list of *.googleapis.com hostnames routed to private.googleapis.com (e.g., www.googleapis.com for Firebase x509 cert fetches)."
  type        = list(string)
  default     = ["www.googleapis.com"]
}

variable "enable_vpc_flow_logs" {
  description = "Enable VPC Flow Logs across the ingest, agent, and PSC subnets."
  type        = bool
  default     = false
}

variable "apis_enabled" {
  description = "Implicit dependency anchor ensuring compute, dns, networkconnectivity, and modelarmor APIs are enabled first."
  type        = list(string)
  default     = []
}
