variable "project_id" {
  description = "Primary GCP project hosting the GKE Day-2 agentic platform."
  type        = string
}

variable "region" {
  description = "Primary GCP region (e.g., us-central1 or europe-west1)."
  type        = string
  default     = "us-central1"
}

variable "gke_cluster_name" {
  description = "Existing GKE cluster targeted by Day-2 operations."
  type        = string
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
  description = "Cluster backend (memory for Cloud Run MVP smoke tests or gke when Kubernetes API credentials are configured)."
  type        = string
  default     = "memory"

  validation {
    condition     = contains(["memory", "gke"], var.cluster_mode)
    error_message = "cluster_mode must be memory or gke."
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

variable "container_image" {
  description = "Artifact Registry image URI for the ADK Day-2 runtime."
  type        = string
}
