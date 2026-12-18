output "runtime_url" {
  description = "Internal Cloud Run URL (blocked from direct public internet access when behind External LB + IAP)."
  value       = google_cloud_run_v2_service.day2_runtime.uri
}

output "public_lb_ip" {
  description = "Reserved global IPv4 address for the External Application Load Balancer."
  value       = var.enable_public_lb ? google_compute_global_address.day2_lb_ip[0].address : ""
}

output "ui_domain" {
  description = "Domain configured on the External HTTPS Load Balancer SSL certificate."
  value       = local.effective_ui_domain
}

output "public_ui_url" {
  description = "Public HTTPS URL fronted by External Application Load Balancer and Google Cloud IAP."
  value       = var.enable_public_lb ? "https://${local.effective_ui_domain}" : ""
}

output "iap_backend_service_name" {
  description = "Backend service name protected by IAP."
  value       = var.enable_public_lb ? google_compute_backend_service.day2_backend[0].name : ""
}

output "iap_expected_audience" {
  description = "Expected IAP JWT aud claim for the External LB backend service."
  value       = var.enable_public_lb ? "/projects/${data.google_project.current.number}/global/backendServices/${google_compute_backend_service.day2_backend[0].generated_id}" : ""
}

output "iap_service_agent" {
  description = "Google-managed IAP service agent granted roles/run.invoker on Cloud Run."
  value       = var.enable_public_lb ? "service-${data.google_project.current.number}@gcp-sa-iap.iam.gserviceaccount.com" : ""
}

output "observer_service_account" {
  description = "Least-privilege L0 Service Account email."
  value       = google_service_account.day2_observer.email
}

output "builder_service_account" {
  description = "Dedicated Cloud Build Service Account email (replaces default Compute SA)."
  value       = google_service_account.day2_builder.email
}

output "builder_service_account_resource" {
  description = "Full resource name passed to gcloud builds submit --service-account."
  value       = google_service_account.day2_builder.name
}

output "build_staging_bucket" {
  description = "Dedicated regional GCS staging bucket for Cloud Build source archives (--gcs-source-staging-dir)."
  value       = google_storage_bucket.day2_build_staging.name
}

output "events_topic" {
  description = "Pub/Sub topic receiving GKE SLO, FinOps, and CVE triggers."
  value       = google_pubsub_topic.day2_events.id
}

output "admin_reports_topic" {
  description = "Pub/Sub topic delivering report-only recommendations to platform admins."
  value       = google_pubsub_topic.day2_admin_reports.id
}
