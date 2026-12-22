# 0007: Guard reads canary pod /metrics directly

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** delivery

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
HTTP scrape of the canary pods

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| Query Prometheus | Aggregation across replicas, history, finer queries | Prometheus must be running for every release | Production |

## Consequences
- Pros we get: No Prometheus dependency in the lab.
- Cons we accept: Single-pod view, coarse buckets.
- What changes at real scale: Use Prometheus.

## Interview line
"In the lab the guard reads pod metrics directly; in production I'd query Prometheus so it sees every replica and the history."

## Last revalidated
- 2026-11-17: OUT OF SCOPE. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
