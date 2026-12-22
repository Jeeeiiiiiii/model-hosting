# 0012: Terraform modules for EKS with Pod Identity

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** infrastructure

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
terraform-aws-eks 21.28.1, terraform-aws-vpc 6.7.2, AWS provider ~> 6.72, EKS 1.34

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| IRSA | Widely documented | An OIDC provider to set up per cluster | Older clusters already using it |
| eksctl | Fast | Less reviewable | Throwaway clusters |

## Consequences
- Pros we get: A per-team role bound to a service account without OIDC wiring.
- Cons we accept: Validated, not applied (no AWS account here).
- What changes at real scale: Apply once, publish the bill, destroy.

## Interview line
"I used EKS Pod Identity so each team's namespace gets its own role without OIDC setup; I'd use IRSA on clusters that already rely on it."

## Last revalidated
- 2026-11-17: KEEP. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
