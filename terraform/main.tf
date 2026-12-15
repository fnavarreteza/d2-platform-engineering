terraform {
  required_version = ">= 1.6.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.30"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  readonly_evaluation_roles = [
    "roles/container.viewer",
    "roles/run.viewer",
    "roles/cloudsql.viewer",
    "roles/compute.viewer",
    "roles/dataproc.viewer",
    "roles/aiplatform.viewer",
    "roles/cloudasset.viewer",
    "roles/monitoring.viewer",
    "roles/logging.viewer",
    "roles/essentialcontacts.viewer",
    "roles/securitycenter.findingsViewer",
    "roles/containeranalysis.occurrences.viewer",
  ]

  host_runtime_roles = toset(concat(local.readonly_evaluation_roles, [
    "roles/artifactregistry.reader",
    "roles/aiplatform.user",
  ]))

  extra_target_projects = var.scope_type == "multi_project" ? toset([
    for pid in var.target_project_ids : pid if pid != var.project_id
  ]) : toset([])

  multi_project_role_pairs = {
    for pair in setproduct(local.extra_target_projects, toset(local.readonly_evaluation_roles)) :
    "${pair[0]}::${pair[1]}" => {
      project = pair[0]
      role    = pair[1]
    }
  }

  folder_evaluation_roles = var.scope_type == "folder" && var.folder_id != "" ? toset(concat(local.readonly_evaluation_roles, [
    "roles/resourcemanager.folderViewer",
  ])) : toset([])

  org_evaluation_roles = var.scope_type == "organization" && var.organization_id != "" ? toset(concat(local.readonly_evaluation_roles, [
    "roles/resourcemanager.organizationViewer",
  ])) : toset([])

  effective_target_projects = length(var.target_project_ids) > 0 ? var.target_project_ids : [var.project_id]

  builder_roles = toset([
    "roles/logging.logWriter",
    "roles/storage.objectViewer",
    "roles/artifactregistry.writer",
    "roles/run.admin",
  ])
}

# 1. Artifact Registry for the Day-2 ADK platform image
resource "google_artifact_registry_repository" "day2_repo" {
  location      = var.region
  repository_id = "gke-day2-platform"
  description   = "Container images for the Gemini + ADK Day-2 Control Plane"
  format        = "DOCKER"
}

# 2. Least-privilege Service Account for L0 Read-Only Multi-Service Diagnosis
resource "google_service_account" "day2_observer" {
  account_id   = "day2-adk-observer"
  display_name = "GCP Day-2 ADK Observer (L0 Read-Only)"
}

resource "google_project_iam_member" "observer_roles" {
  for_each = local.host_runtime_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.day2_observer.email}"
}

resource "google_project_iam_member" "multi_project_observer_roles" {
  for_each = local.multi_project_role_pairs
  project  = each.value.project
  role     = each.value.role
  member   = "serviceAccount:${google_service_account.day2_observer.email}"
}

resource "google_folder_iam_member" "folder_observer_roles" {
  for_each = local.folder_evaluation_roles
  folder   = "folders/${trimprefix(var.folder_id, "folders/")}"
  role     = each.value
  member   = "serviceAccount:${google_service_account.day2_observer.email}"
}

resource "google_organization_iam_member" "org_observer_roles" {
  for_each = local.org_evaluation_roles
  org_id   = var.organization_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.day2_observer.email}"
}

# 2b. Dedicated least-privilege Cloud Build SA (avoids default Compute SA)
resource "google_service_account" "day2_builder" {
  account_id   = "day2-adk-builder"
  display_name = "GCP Day-2 Cloud Build Service Account"
}

resource "google_project_iam_member" "builder_roles" {
  for_each = local.builder_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.day2_builder.email}"
}

resource "google_service_account_iam_member" "builder_act_as_observer" {
  service_account_id = google_service_account.day2_observer.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.day2_builder.email}"
}

# 3. Pub/Sub topics for Day-2 triggers and per-project Essential Contacts reports
resource "google_pubsub_topic" "day2_events" {
  name = "gke-day2-events"
}

resource "google_pubsub_topic" "day2_admin_reports" {
  name = "gke-day2-admin-reports"
}

# 4. Cloud Run v2 runtime hosting the FastAPI API, Web Console, and ADK Orchestrator
resource "google_cloud_run_v2_service" "day2_runtime" {
  name     = "gke-day2-adk-runtime"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_ONLY"

  depends_on = [
    google_project_iam_member.observer_roles,
    google_project_iam_member.multi_project_observer_roles,
    google_folder_iam_member.folder_observer_roles,
    google_organization_iam_member.org_observer_roles,
  ]

  template {
    service_account = google_service_account.day2_observer.email
    scaling {
      min_instance_count = 0
      max_instance_count = 10
    }
    containers {
      image = var.container_image
      args = [
        "--mode=server",
        "--autonomy_level=${var.autonomy_level}",
        "--execution_mode=${var.execution_mode}",
        "--scope_type=${var.scope_type}",
        "--target_project_ids=${join(",", local.effective_target_projects)}",
        "--folder_id=${var.folder_id}",
        "--organization_id=${var.organization_id}",
        "--resource_types=${join(",", var.resource_types)}",
        "--cluster_mode=${var.cluster_mode}",
        "--inventory_mode=${var.inventory_mode}",
        "--contacts_mode=${var.contacts_mode}",
        "--security_mode=${var.security_mode}",
        "--telemetry_mode=${var.telemetry_mode}",
        "--default_project_id=${var.project_id}",
      ]

      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "true"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "ADMIN_REPORT_TOPIC"
        value = google_pubsub_topic.day2_admin_reports.id
      }

      resources {
        limits = {
          cpu    = "2"
          memory = "1Gi"
        }
      }
    }
  }
}

# 5. Invoker SA for Pub/Sub and Cloud Scheduler
resource "google_service_account" "day2_invoker" {
  account_id   = "day2-adk-invoker"
  display_name = "GKE Day-2 Pub/Sub & Scheduler Invoker"
}

resource "google_cloud_run_v2_service_iam_member" "invoker_binding" {
  location = google_cloud_run_v2_service.day2_runtime.location
  name     = google_cloud_run_v2_service.day2_runtime.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.day2_invoker.email}"
}

resource "google_pubsub_subscription" "day2_push" {
  name  = "gke-day2-events-push"
  topic = google_pubsub_topic.day2_events.name

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.day2_runtime.uri}/v1/day2/run"
    oidc_token {
      service_account_email = google_service_account.day2_invoker.email
    }
  }
}

# 6. Daily scheduled multi-service audit pinned to notification_only
resource "google_cloud_scheduler_job" "daily_day2_audit" {
  name      = "gke-day2-daily-audit"
  region    = var.region
  schedule  = "0 6 * * *"
  time_zone = "UTC"

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.day2_runtime.uri}/v1/day2/run"
    body = base64encode(jsonencode({
      user_id         = "cloud-scheduler"
      session_id      = "daily-audit"
      scope_type      = var.scope_type
      project_ids     = contains(["folder", "organization"], var.scope_type) ? [] : local.effective_target_projects
      folder_id       = var.scope_type == "folder" ? var.folder_id : ""
      organization_id = var.scope_type == "organization" ? var.organization_id : ""
      resource_types  = var.resource_types
      execution_mode  = "notification_only"
      prompt          = "Run drift, FinOps Foundation, Smoke Detector, and security evaluations across all discovered GKE, Cloud Run, Cloud SQL, GCE, Dataproc, and Vertex AI resources and deliver reports per project to Essential Contacts."
    }))
    headers = {
      "Content-Type" = "application/json"
    }
    oidc_token {
      service_account_email = google_service_account.day2_invoker.email
    }
  }
}
