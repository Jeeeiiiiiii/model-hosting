# 0009: Scale to zero on a schedule with KEDA cron

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** cost

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
KEDA 2.20.2, chart-rendered ScaledObject, KServe autoscalerClass external

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| Request-driven scale-from-zero (Knative) | Scales on demand | Needs Serverless mode | Spiky, unpredictable traffic |
| KEDA HTTP add-on | Request-driven on Standard mode | Beta; its maintainers don't recommend it for production | Experiments only |
| KServe autoscalerClass: keda | Less chart code | Cron-trigger support not verified | If it supports cron triggers |

## Consequences
- Pros we get: Predictable; no request is held while a pod starts.
- Cons we accept: Off-hours requests get 503.
- What changes at real scale: Request-driven scaling from gateway metrics for spiky traffic.

## Interview line
"I scale internal models to zero on a schedule with KEDA cron because request-driven scale-from-zero needs Knative, and the KEDA HTTP add-on is still beta. I'd use Knative for spiky public traffic."

## Last revalidated
- 2026-11-17: KEEP. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
