# Everything one team needs to serve models on the shared cluster:
# - a namespace at the `restricted` Pod Security level, with a resource quota
# - an S3 bucket for its model artifacts (versioned, encrypted, never public)
# - an IAM role only its service account can use (EKS Pod Identity: no keys, no OIDC trust policy to edit)
terraform {
  required_version = ">= 1.9"
  required_providers {
    aws        = { source = "hashicorp/aws", version = "~> 6.72" }
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.38" }
  }
}

locals {
  namespace = coalesce(var.namespace, "models-${var.team}")
  tags      = merge(var.tags, { "model-hosting/team" = var.team })
}

# ---- artifacts ---------------------------------------------------------------------------------
resource "aws_s3_bucket" "artifacts" {
  bucket_prefix = "${var.team}-models-"
  force_destroy = var.allow_destroy_with_objects
  tags          = local.tags
}

resource "aws_s3_bucket_public_access_block" "artifacts" {
  bucket                  = aws_s3_bucket.artifacts.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "artifacts" {
  bucket = aws_s3_bucket.artifacts.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "aws:kms"
    }
    bucket_key_enabled = true
  }
}

# ---- identity ----------------------------------------------------------------------------------
data "aws_iam_policy_document" "pod_identity_trust" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]
    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "models" {
  name_prefix        = "${var.team}-models-"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_trust.json
  tags               = local.tags
}

data "aws_iam_policy_document" "artifacts" {
  statement {
    sid       = "ReadWriteOwnArtifacts"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket"]
    resources = [aws_s3_bucket.artifacts.arn, "${aws_s3_bucket.artifacts.arn}/*"]
  }
}

resource "aws_iam_role_policy" "artifacts" {
  role   = aws_iam_role.models.id
  policy = data.aws_iam_policy_document.artifacts.json
}

resource "aws_eks_pod_identity_association" "models" {
  cluster_name    = var.cluster_name
  namespace       = local.namespace
  service_account = kubernetes_service_account_v1.models.metadata[0].name
  role_arn        = aws_iam_role.models.arn
  tags            = local.tags
}

# ---- Kubernetes --------------------------------------------------------------------------------
resource "kubernetes_namespace_v1" "team" {
  metadata {
    name = local.namespace
    labels = {
      "model-hosting/team"                 = var.team
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
  }
}

resource "kubernetes_service_account_v1" "models" {
  metadata {
    name      = "model-server"
    namespace = kubernetes_namespace_v1.team.metadata[0].name
  }
}

resource "kubernetes_resource_quota_v1" "team" {
  metadata {
    name      = "team-quota"
    namespace = kubernetes_namespace_v1.team.metadata[0].name
  }
  spec {
    hard = {
      "requests.cpu"    = var.quota.cpu
      "requests.memory" = var.quota.memory
      "limits.memory"   = var.quota.memory
      "pods"            = var.quota.pods
    }
  }
}
