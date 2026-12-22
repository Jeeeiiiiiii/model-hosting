# One real EKS run: the shared cluster plus two teams, applied, measured, destroyed.
# Not applied yet. Needs an AWS account and costs money while it exists: see README.md here.
terraform {
  required_version = ">= 1.9"
  required_providers {
    aws        = { source = "hashicorp/aws", version = "~> 6.72" }
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.38" }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = {
      project     = "model-hosting"
      environment = "eks-lab"
      managed-by  = "terraform"
    }
  }
}

module "cluster" {
  source            = "../../modules/platform-cluster"
  name              = "model-hosting-lab"
  api_allowed_cidrs = var.api_allowed_cidrs
}

provider "kubernetes" {
  host                   = module.cluster.cluster_endpoint
  cluster_ca_certificate = base64decode(module.cluster.cluster_certificate_authority_data)
  exec {
    api_version = "client.authentication.k8s.io/v1beta1"
    command     = "aws"
    args        = ["eks", "get-token", "--cluster-name", module.cluster.cluster_name, "--region", var.region]
  }
}

# Two teams on the same modules: the second team gets everything the first has, with no new code.
module "team" {
  source   = "../../modules/model-namespace"
  for_each = var.teams

  team                       = each.key
  cluster_name               = module.cluster.cluster_name
  quota                      = each.value
  allow_destroy_with_objects = true
}

variable "region" {
  type    = string
  default = "ap-southeast-1"
}

variable "api_allowed_cidrs" {
  description = "Your public IP as a /32."
  type        = list(string)
}

variable "teams" {
  type = map(object({ cpu = string, memory = string, pods = string }))
  default = {
    credit-risk = { cpu = "2", memory = "4Gi", pods = "10" }
    fraud       = { cpu = "2", memory = "4Gi", pods = "10" }
  }
}

output "cluster_name" {
  value = module.cluster.cluster_name
}

output "teams" {
  value = { for k, t in module.team : k => { namespace = t.namespace, bucket = t.bucket, role = t.role_arn } }
}
