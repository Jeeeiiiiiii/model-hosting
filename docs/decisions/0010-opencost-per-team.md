# 0010: Cost per team with OpenCost and a team label

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** cost

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
OpenCost chart 2.5.33, custom prices, kube-state-metrics label allowlist

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| Cloud bill only | No setup | No per-team view | Single-team clusters |
| Kubecost (commercial) | More features | Licence cost | Enterprise support needed |

## Consequences
- Pros we get: Cost per team from what pods request.
- Cons we accept: Prices and label allowlists must be set (both pitfalls were hit).
- What changes at real scale: Real cloud pricing; GPU pricing.

## Interview line
"OpenCost prices pods and groups them by a team label. The two pitfalls are the default prices and the kube-state-metrics label allowlist."

## Last revalidated
- 2026-11-17: KEEP. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
