# Terraform: the platform on AWS

Two modules and one environment. **Validated (`terraform validate`, `terraform fmt`), not applied yet**:
an apply needs an AWS account and costs money while the cluster exists.

| Module | What it creates | Why |
|---|---|---|
| `modules/platform-cluster` | VPC (2 AZs, private subnets, one NAT gateway), EKS 1.34 with one managed node group, the Pod Identity agent | The shared cluster every team uses |
| `modules/model-namespace` | Per team: namespace at `restricted` Pod Security, resource quota, versioned + encrypted + non-public S3 bucket, IAM role bound to the team's service account with EKS Pod Identity | A second team gets everything the first has with one more map entry, no new code |
| `envs/eks-lab` | The cluster + two teams (`credit-risk`, `fraud`) | The one real run |

Pinned: AWS provider `~> 6.72`, `terraform-aws-modules/vpc` 6.7.2, `terraform-aws-modules/eks` 21.28.1.

## Choices

- **EKS Pod Identity, not IRSA.** No OIDC provider or per-role trust policy to edit: the role trusts
  `pods.eks.amazonaws.com`, and an association binds it to one namespace + service account.
- **The bucket policy is the role's policy.** Each team's role can read and write only its own bucket.
- **API endpoint public but restricted.** `api_allowed_cidrs` must be given and `0.0.0.0/0` is rejected by a
  validation rule, so a laptop can run kubectl without opening the API to the internet.
- **One NAT gateway.** Cheaper for a lab; in production one per AZ, or VPC endpoints for S3/ECR/STS.

## Running it (when an account is available)

```powershell
cd terraform/envs/eks-lab
terraform init
terraform apply -var 'api_allowed_cidrs=["<your-ip>/32"]'
aws eks update-kubeconfig --name model-hosting-lab --region ap-southeast-1
# install the platform (scripts/deploy.ps1 with KUBECONFIG pointed here), run scenarios/paved_road.py
terraform destroy -var 'api_allowed_cidrs=["<your-ip>/32"]'
```

## What it should cost

An estimate to check against the bill afterwards, not a measurement (on-demand list prices,
ap-southeast-1, as of November 2026; confirm in the AWS Pricing Calculator):

| Item | Rough hourly cost |
|---|---|
| EKS control plane (standard support) | $0.10 |
| 2 × t3.large nodes | about $0.21 |
| NAT gateway (plus data processed) | about $0.06 |
| **Total** | **about $0.37 an hour** — a 3-hour run is roughly $1–2 |

The plan is to apply, run the hosting scenarios, destroy, and publish the real bill next to this table.
