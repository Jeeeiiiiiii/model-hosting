# 0004: Use a small custom model server

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** serving

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
FastAPI + mlflow-skinny 3.18.0 + skops, KServe V1 protocol

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| KServe sklearn/xgboost servers | No code | Expect joblib/pickle, not MLflow 3 skops | Models saved as joblib |
| MLServer (MLflow runtime) | Maintained server with MLflow support | Not yet evaluated against skops plus the gate check | If it handles skops and a gate hook |
| mlflow models serve | One command | Few platform features | Quick local tests |

## Consequences
- Pros we get: Loads skops safely with named trusted types, refuses gate-failed versions, exports metrics.
- Cons we accept: Code to maintain.
- What changes at real scale: Same, built and signed in CI.

## Interview line
"I wrote a small server because MLflow 3 saves sklearn models with skops and the stock KServe servers expect pickle files. I'd switch to MLServer if its MLflow runtime covered skops and the gate check."

## Build vs. reuse
- What a real team would normally use for this job: KServe's stock servers, or MLServer with its MLflow runtime.
- Why this project built it instead: the stock servers expect pickle/joblib and don't check the gate; MLServer's last release was June 2025 and its skops support is unchecked.

## Last revalidated
- 2026-11-18: JUSTIFIED BUILD (build-vs-reuse step). MLServer still active (Apache-2.0) but last released June 2025.
- 2026-11-17: KEEP (MLServer not evaluated yet). See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
