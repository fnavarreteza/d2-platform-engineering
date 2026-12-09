output "runtime_url" {
  description = "Internal Cloud Run URL for the ADK Day-2 Control Plane."
  value       = google_cloud_run_v2_service.day2_runtime.uri
}

output "observer_service_account" {
  description = "Least-privilege L0 Service Account email."
  value       = google_service_account.day2_observer.email
}

output "events_topic" {
  description = "Pub/Sub topic receiving GKE SLO, FinOps, and CVE triggers."
  value       = google_pubsub_topic.day2_events.id
}

output "admin_reports_topic" {
  description = "Pub/Sub topic delivering report-only recommendations to platform admins."
  value       = google_pubsub_topic.day2_admin_reports.id
}
