# 0008: The platform owns probes, security and labels

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** platform

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
Shared chart charts/model-endpoint

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| Teams write their own manifests | Flexibility | Every endpoint differs; every outage is new | Mature teams with policy enforcement |

## Consequences
- Pros we get: Every endpoint gets the same probes, securityContext, labels and metrics.
- Cons we accept: Less flexibility for teams.
- What changes at real scale: Add admission policy (Kyverno or OPA) as a second line.

## Interview line
"The chart gives every endpoint the same probes and security so teams can't forget them; in production I'd add admission policies as well."

## Last revalidated
- 2026-11-17: KEEP. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
