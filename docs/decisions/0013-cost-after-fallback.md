# 0013: Charge teams for work providers billed, not only for answers delivered

**Status:** accepted, live run pending
**Date decided:** 2026-12-23
**Area:** gateway

## Context
A provider can do the work, answer after the gateway's timeout, and still bill for it. The gateway counts tokens from the answer it delivered, which came from the fallback. The first provider's bill then belongs to no team.

## Decision
The gateway logs one line per user request (team, attempts, tokens). `llm-gateway/cost_report.py` joins it with the provider's usage by request ID. If the two don't match completely the report is INCOMPLETE and says why. The fallback also retries on `reset`, so a slow provider is covered and not only a broken one.

## Alternatives considered
| Option | Better at | Worse at | Would choose it when |
|---|---|---|---|
| Gateway token metrics only | Already there | Their docs don't say whether failed attempts are counted | Fallback is rare |
| Provider's bill split by API key | Exact totals | One shared key can't be split by team | Each team can have its own provider key |
| Envoy's upstream access log | One line per attempt | No token count for an answer that never arrived | Debugging attempts |
| LiteLLM's spend tracking | Ready-made | Another service beside the gateway | LiteLLM is already the gateway |

## Consequences
- Pros we get: hidden cost per team, and a total that always adds up to the bill.
- Cons we accept: a real provider may not report usage by our request ID. Then only the daily total can be compared, and the hidden part has to be shared out by attempts.
- The hourly token budget still counts only delivered answers.
- What changes at real scale: logs go to storage first, and late usage records need a cut-off time.
