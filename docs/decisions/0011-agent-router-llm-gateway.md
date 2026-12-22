# 0011: LLM gateway with Agent Router on Envoy Gateway

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** gateway

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
Agent Router v1.2.1 (formerly Envoy AI Gateway), Redis-backed token budgets

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| LiteLLM proxy | Quickest start, most users | Another service; users report upgrade outages and maintenance overhead | App-centric teams without Envoy |
| agentgateway | Purpose-built, MCP/A2A, strong community pull | Another proxy beside Envoy Gateway | MCP/agent traffic first, or a kgateway/Istio shop |
| Managed gateway | No operations | Data leaves the network; markup | Compliance allows it |

## Consequences
- Pros we get: Keys, token budgets and fallback in one Envoy.
- Cons we accept: Coupled to Envoy Gateway versions.
- What changes at real scale: Real providers; budgets changed through config review.

## Interview line
"I used Agent Router because the platform already ran Envoy Gateway. LiteLLM is quicker and more popular; agentgateway is strong for MCP. I'd pick LiteLLM for a Python team without Envoy."

## Last revalidated
- 2026-11-17: WATCH (agentgateway momentum; revisit for MCP in plan 03). See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
