# 0003: Pin the model version in Git, not a registry alias

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** delivery

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
serving/<model>.yaml `version: N`

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| Follow the registry alias (@champion) | Faster promotion | Production changes with no deploy and no review | Low-risk models with automated gates only |
| Mutable storage path | Simple | No reproducibility; rollback by guesswork | Never |

## Consequences
- Pros we get: What runs is what was reviewed; rollback is a revert.
- Cons we accept: Promotion needs a pull request.
- What changes at real scale: Same in production, with branch protection.

## Interview line
"I pin versions in Git because a registry alias would change production without a deploy. I'd follow the alias only for low-risk models with strong automated gates."

## Last revalidated
- 2026-11-17: KEEP. See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
