locals {
  baseline_revision  = "${var.model_name}-${var.baseline_version}"
  candidate_revision = "${var.model_name}-${var.candidate_version}"

  # decision.json is written by the gate (--record). Absent on a plain validate.
  decision_path = "${path.module}/decision.json"
  has_decision  = fileexists(local.decision_path)
  decision_sha  = local.has_decision ? filesha256(local.decision_path) : ""
}

resource "google_service_account" "model" {
  account_id   = "${var.model_name}-sa"
  display_name = "${var.model_name} serving identity"
}

# One Cloud Run service, two revisions. The candidate revision always deploys and
# always gets a "candidate" tag URL, so it can be smoke-tested at 0% traffic.
# What share of real traffic it gets is the gate's decision, nothing else.
resource "google_cloud_run_v2_service" "model" {
  name     = var.model_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    revision        = local.candidate_revision
    service_account = google_service_account.model.email

    scaling {
      min_instance_count = 1
      max_instance_count = 10
    }

    containers {
      image = "${var.image_repo}:${var.candidate_version}"

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
      }

      env {
        name  = "MODEL_VERSION"
        value = var.candidate_version
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
      }
    }
  }

  traffic {
    type     = "TRAFFIC_TARGET_ALLOCATION_TYPE_REVISION"
    revision = local.baseline_revision
    percent  = 100 - var.candidate_traffic_percent
    tag      = "stable"
  }

  traffic {
    type     = "TRAFFIC_TARGET_ALLOCATION_TYPE_REVISION"
    revision = local.candidate_revision
    percent  = var.candidate_traffic_percent
    tag      = "candidate"
  }
}

# Every gate decision record lands here and cannot be deleted or overwritten
# until the retention period ends. This is the answer to "who shipped this model,
# on what data, and what did the evidence say at the time".
resource "google_storage_bucket" "decisions" {
  name                        = "${var.project_id}-${var.model_name}-release-decisions"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  versioning {
    enabled = true
  }

  retention_policy {
    retention_period = var.decision_record_retention_days * 24 * 60 * 60
  }
}

resource "google_storage_bucket_object" "decision_record" {
  count  = local.has_decision ? 1 : 0
  bucket = google_storage_bucket.decisions.name
  name   = "${var.model_name}/${var.candidate_version}/decision-${local.decision_sha}.json"
  source = local.decision_path
}
