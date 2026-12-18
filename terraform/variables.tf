variable "project_id" {
  description = "Host GCP project running the Day-2 control plane (and default target in single_project scope)."
  type        = string
}

variable "region" {
  description = "Primary GCP region (e.g., us-central1 or europe-west1)."
  type        = string
  default     = "us-central1"
}

variable "scope_type" {
  description = "Target hierarchy scope: single_project, multi_project, folder, or organization."
  type        = string
  default     = "single_project"

  validation {
    condition     = contains(["single_project", "multi_project", "folder", "organization"], var.scope_type)
    error_message = "scope_type must be single_project, multi_project, folder, or organization."
  }
}

variable "target_project_ids" {
  description = "Explicit GCP project IDs evaluated when scope_type is multi_project (defaults to [project_id] if empty)."
  type        = list(string)
  default     = []
}

variable "folder_id" {
  description = "Numeric GCP folder ID required when scope_type is folder."
  type        = string
  default     = ""
}

variable "organization_id" {
  description = "Numeric GCP organization ID required when scope_type is organization."
  type        = string
  default     = ""
}

variable "resource_types" {
  description = "GCP services automatically discovered and evaluated within the selected scope."
  type        = list(string)
  default     = ["gke", "cloud_run", "cloud_sql", "gce", "dataproc", "vertex_ai"]

  validation {
    condition = length(var.resource_types) > 0 && alltrue([
      for rt in var.resource_types : contains(["gke", "cloud_run", "cloud_sql", "gce", "dataproc", "vertex_ai"], rt)
    ])
    error_message = "resource_types entries must be from gke, cloud_run, cloud_sql, gce, dataproc, vertex_ai."
  }
}

variable "autonomy_level" {
  description = "Bounded autonomy level enforced at runtime (L0, L1, L2, L3)."
  type        = string
  default     = "L0"

  validation {
    condition     = contains(["L0", "L1", "L2", "L3"], var.autonomy_level)
    error_message = "autonomy_level must be one of L0, L1, L2, L3."
  }
}

variable "execution_mode" {
  description = "Operating mode: dry_run, notification_only (report), or automatic."
  type        = string
  default     = "notification_only"

  validation {
    condition     = contains(["dry_run", "notification_only", "automatic"], var.execution_mode)
    error_message = "execution_mode must be dry_run, notification_only, or automatic."
  }
}

variable "cluster_mode" {
  description = "GKE cluster backend (memory for Cloud Run MVP smoke tests or gke when Kubernetes API credentials are configured)."
  type        = string
  default     = "memory"

  validation {
    condition     = contains(["memory", "gke"], var.cluster_mode)
    error_message = "cluster_mode must be memory or gke."
  }
}

variable "inventory_mode" {
  description = "Org project discovery and Cloud SQL/GCE/Dataproc/Vertex AI inventory backend (memory or gcp for Cloud Asset Inventory v1)."
  type        = string
  default     = "memory"

  validation {
    condition     = contains(["memory", "gcp"], var.inventory_mode)
    error_message = "inventory_mode must be memory or gcp."
  }
}

variable "contacts_mode" {
  description = "Essential Contacts backend (memory for fixtures or gcp for live API)."
  type        = string
  default     = "gcp"

  validation {
    condition     = contains(["memory", "gcp"], var.contacts_mode)
    error_message = "contacts_mode must be memory or gcp."
  }
}

variable "security_mode" {
  description = "Security/CVE scanner backend (memory for posture baselines + CVE fixtures, baseline for posture baselines on live snapshots without SCC, or gcp for posture baselines + Security Command Center v1 + Artifact Analysis)."
  type        = string
  default     = "memory"

  validation {
    condition     = contains(["memory", "baseline", "gcp"], var.security_mode)
    error_message = "security_mode must be memory, baseline, or gcp."
  }
}

variable "telemetry_mode" {
  description = "Smoke Detector metric history backend (memory for sample trajectories or gcp for Cloud Monitoring v3 ListTimeSeries)."
  type        = string
  default     = "memory"

  validation {
    condition     = contains(["memory", "gcp"], var.telemetry_mode)
    error_message = "telemetry_mode must be memory or gcp."
  }
}

variable "state_mode" {
  description = "Persistence backend for reports, runs, findings, remediations, and console users (memory or firestore)."
  type        = string
  default     = "firestore"

  validation {
    condition     = contains(["memory", "firestore"], var.state_mode)
    error_message = "state_mode must be memory or firestore."
  }
}

variable "firestore_database" {
  description = "Cloud Firestore Native database ID when state_mode = firestore (default '(default)' qualifies for the Always Free tier)."
  type        = string
  default     = "(default)"
}

variable "container_image" {
  description = "Artifact Registry image URI for the ADK Day-2 runtime."
  type        = string
}

variable "enable_public_lb" {
  description = "Expose the web console publicly via a Global External Application Load Balancer + HTTPS + IAP while locking Cloud Run ingress to INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER."
  type        = bool
  default     = true
}

variable "ui_domain" {
  description = "Custom DNS domain for the External HTTPS Load Balancer Google-managed SSL certificate (e.g., day2.example.com). When empty, defaults to <LB_IP>.nip.io."
  type        = string
  default     = ""
}

variable "ssl_certificate_id" {
  description = "Optional self-link/ID of a pre-existing SSL certificate resource to attach to the External HTTPS Load Balancer instead of creating a managed certificate."
  type        = string
  default     = ""
}

variable "iap_allowed_members" {
  description = "Google Cloud IAM principals allowed through IAP (roles/iap.httpsResourceAccessor), e.g., [\"user:alice@example.com\", \"group:sre@example.com\", \"domain:example.com\"]."
  type        = list(string)
  default     = []
}

variable "iap_oauth2_client_id" {
  description = "Optional custom OAuth 2.0 Client ID for IAP (leave empty to use a Google-managed OAuth client)."
  type        = string
  default     = ""
}

variable "iap_oauth2_client_secret" {
  description = "Optional custom OAuth 2.0 Client Secret for IAP (leave empty to use a Google-managed OAuth client)."
  type        = string
  default     = ""
  sensitive   = true
}

variable "auth_mode" {
  description = "HTTP auth mode passed to the runtime (empty auto-selects iap_strict when enable_public_lb is true, otherwise iap_header)."
  type        = string
  default     = ""

  validation {
    condition     = contains(["", "iap_strict", "iap_header", "dev"], var.auth_mode)
    error_message = "auth_mode must be empty, iap_strict, iap_header, or dev."
  }
}

variable "bootstrap_admin_email" {
  description = "Comma-separated Google Cloud account email(s) seeded as console admins on startup."
  type        = string
  default     = ""
}

variable "auto_provision_iap_viewer" {
  description = "When true, IAP-authenticated Google accounts not yet in the console user directory are auto-provisioned as viewers."
  type        = bool
  default     = false
}
