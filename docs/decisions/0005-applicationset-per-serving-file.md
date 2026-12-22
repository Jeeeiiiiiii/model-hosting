# 0005: One Argo CD ApplicationSet over serving/*.yaml

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** delivery

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
Argo CD v3.5.7 ApplicationSet (git files generator, requeueAfterSeconds 20)

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| One Application per model, by hand | Explicit | Platform work for every model | Very few models |
| Flux Kustomizations | Lighter | Different team tooling | A Flux shop |

## Consequences
- Pros we get: Adding a model is adding a file.
- Cons we accept: The generator polling interval must be tuned (default 3 minutes).
- What changes at real scale: Webhook-triggered refresh instead of polling.

## Interview line
"I used one ApplicationSet so a new model needs no Argo CD change. I'd use Flux if the company already did."

## Last revalidated
- 2026-11-17: KEEP. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
