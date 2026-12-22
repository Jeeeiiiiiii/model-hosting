# 0006: Canary at the route, driven by a small guard

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** delivery

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
release-guard controller owning HTTPRoute <model>-release, weights 10/50/100, 30 s steps

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| KServe native Standard-mode canary (0.20+, HTTPRoute split in 0.21) | Built in; weighted HTTPRoute; readiness-gated | No metric analysis; manual promote and rollback; no canary autoscaling; the percentage lives in the spec Argo CD syncs | Manual, human-driven rollouts are acceptable |
| Argo Rollouts + Gateway API plugin | Mature analysis features | Plugin listed as alpha; manages the Deployment KServe owns | Plain Deployments without KServe |
| Flagger | Automated analysis | Same Deployment-ownership conflict | Plain Deployments |

## Consequences
- Pros we get: Automatic analysis and rollback without fighting Argo CD (the guard owns a separate route).
- Cons we accept: Code to maintain; one replica; coarse histogram buckets.
- What changes at real scale: Query Prometheus; compare against the stable version, not only the target.

## Interview line
"KServe 0.21 can split canary traffic itself, but it doesn't analyse or roll back, and its percentage lives in the spec Argo CD syncs. My guard adds the automatic analysis on a route it owns, so it doesn't fight GitOps. On plain Deployments I'd use Argo Rollouts."

## Last revalidated
- 2026-11-17: CHANGE: the recorded reason ('needs Knative') is outdated since KServe 0.20/0.21; the design stands for the reasons above. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
