# 0001: Serve models with KServe in Standard mode

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** serving

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
KServe v0.21.0, Standard mode (Deployments + HPA/KEDA, Gateway API routes)

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| KServe Serverless (Knative) | Request-driven scale-to-zero, revision canaries | Two more systems (Knative plus a networking layer) on a 7.5 GB laptop | Scale-to-zero on request matters more than simplicity |
| Own Helm chart, plain Deployments | Least to learn | No inference protocol, no ecosystem | A single model, no platform |
| BentoML / Ray Serve | Python-first, batching | Own deployment model next to Kubernetes | Python teams, Ray already in use |

## Consequences
- Pros we get: Every endpoint is a normal Deployment the team already understands.
- Cons we accept: No request-driven scale-from-zero.
- What changes at real scale: LLM workloads would move to KServe LLMInferenceService / llm-d.

## Interview line
"I used KServe in Standard mode. The alternatives were Serverless mode and a plain chart. I chose Standard because it's plain Deployments with no Knative to run. I'd choose Serverless if request-driven scale-to-zero mattered more than simplicity."

## Last revalidated
- 2026-11-17: KEEP. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
