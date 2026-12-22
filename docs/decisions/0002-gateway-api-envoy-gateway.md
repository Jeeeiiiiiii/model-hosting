# 0002: Route traffic with Gateway API on Envoy Gateway

**Status:** accepted
**Date decided:** 2026-11-12
**Area:** serving

## Context
Model Hosting Platform on a laptop kind cluster (Docker ~7.5 GB, no GPU, no cloud credentials). The README's Decisions table has the original one-line reason.

## Decision
Envoy Gateway v1.9.3 (Gateway API CRDs)

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| ingress-nginx | Familiar | Retired March 2026: no fixes or security patches | Never, for new work |
| kgateway / Istio gateway | Mesh features | More to run | A mesh is already in use |
| NGINX Gateway Fabric / Traefik | Familiar operators | Smaller AI-gateway ecosystem | The team already runs them |

## Consequences
- Pros we get: The current standard; the same Envoy serves the LLM gateway.
- Cons we accept: Upgrades are coupled to Agent Router's supported Envoy Gateway version.
- What changes at real scale: A managed load balancer and TLS in front.

## Interview line
"I used Gateway API on Envoy Gateway because ingress-nginx was retired in March 2026 and the same Envoy runs the LLM gateway. I'd choose Istio's gateway if the company already ran a mesh."

## Last revalidated
- 2026-11-17: WATCH (hold at 1.9.x until Agent Router supports 1.10). See [revalidation-2026-11-17.md](revalidation-2026-11-17.md).
