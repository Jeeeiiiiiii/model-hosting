variable "team" {
  description = "Team name; also the `model-hosting/team` label OpenCost groups costs by."
  type        = string
  validation {
    condition     = can(regex("^[a-z0-9-]{2,30}$", var.team))
    error_message = "Lowercase letters, digits and hyphens, 2 to 30 characters."
  }
}

variable "cluster_name" {
  type = string
}

variable "namespace" {
  description = "Defaults to models-<team>."
  type        = string
  default     = null
}

variable "quota" {
  description = "Most this team's pods may request in total."
  type        = object({ cpu = string, memory = string, pods = string })
  default     = { cpu = "4", memory = "8Gi", pods = "20" }
}

variable "allow_destroy_with_objects" {
  description = "Lab only: let `terraform destroy` delete a bucket that still holds model files."
  type        = bool
  default     = false
}

variable "tags" {
  type    = map(string)
  default = {}
}
