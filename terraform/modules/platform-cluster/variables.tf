variable "name" {
  description = "Cluster and VPC name."
  type        = string
}

variable "kubernetes_version" {
  description = "EKS Kubernetes version."
  type        = string
  default     = "1.34"
}

variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "api_allowed_cidrs" {
  description = "Addresses allowed to reach the public Kubernetes API (your own IP as a /32)."
  type        = list(string)
  validation {
    condition     = length(var.api_allowed_cidrs) > 0 && !contains(var.api_allowed_cidrs, "0.0.0.0/0")
    error_message = "Give your own address(es); the API must not be open to the whole internet."
  }
}

variable "node_instance_types" {
  type    = list(string)
  default = ["t3.large"]
}

variable "node_count" {
  type    = object({ min = number, max = number, desired = number })
  default = { min = 1, max = 3, desired = 2 }
}

variable "tags" {
  type    = map(string)
  default = {}
}
