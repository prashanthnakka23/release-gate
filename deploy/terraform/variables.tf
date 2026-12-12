variable "project_id" {
  type        = string
  description = "GCP project that runs the model service."
}

variable "region" {
  type    = string
  default = "asia-south1"
}

variable "image_repo" {
  type        = string
  description = "Artifact Registry path without tag, e.g. asia-south1-docker.pkg.dev/my-proj/models/ticket-router"
}

# The four variables below are written by the gate (gate.py --tfvars traffic.auto.tfvars.json).
# Nobody edits them by hand: the traffic split is the gate's decision, applied.

variable "model_name" {
  type = string
}

variable "baseline_version" {
  type = string
}

variable "candidate_version" {
  type = string
}

variable "candidate_traffic_percent" {
  type = number
  validation {
    condition     = var.candidate_traffic_percent >= 0 && var.candidate_traffic_percent <= 100
    error_message = "candidate_traffic_percent must be between 0 and 100."
  }
}

variable "decision_record_retention_days" {
  type        = number
  default     = 365
  description = "How long promotion records are locked against deletion."
}
