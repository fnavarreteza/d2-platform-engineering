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

variable "container_image" {
  description = "Artifact Registry image URI for the ADK Day-2 runtime."
  type        = string
}
