output "namespace" {
  value = kubernetes_namespace_v1.team.metadata[0].name
}

output "bucket" {
  value = aws_s3_bucket.artifacts.bucket
}

output "role_arn" {
  value = aws_iam_role.models.arn
}
