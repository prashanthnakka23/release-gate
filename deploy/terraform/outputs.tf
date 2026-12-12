output "service_uri" {
  value = google_cloud_run_v2_service.model.uri
}

output "traffic_split" {
  value = {
    (local.baseline_revision)  = 100 - var.candidate_traffic_percent
    (local.candidate_revision) = var.candidate_traffic_percent
  }
}

output "decisions_bucket" {
  value = google_storage_bucket.decisions.name
}
