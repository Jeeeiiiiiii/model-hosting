"""Who pays when an AI call falls back to a second provider?

If the first provider does the work but answers too late, it bills for it. The gateway only counts tokens
from the answer it delivered, so that money belongs to no team. This joins two records by request ID:

  the gateway's access log   one line per user request: team, attempts, tokens of the answer delivered
  the provider's usage       one line per call it billed

and reports, per team, what the gateway counted, what was really billed, and the difference. When the two
can't be matched completely the report says INCOMPLETE and names what is missing; the total billed is
always shown in full.

    python llm-gateway/cost_report.py access.log usage.jsonl llm-gateway/prices.yaml
Exit codes: 0 complete, 1 incomplete.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import yaml

MILLION = Decimal(1_000_000)


@dataclass
class Team:
    requests: int = 0
    attempts: int = 0
    failed: int = 0                          # the user got an error, whoever was billed
    counted: Decimal = Decimal(0)            # cost of the answers the gateway delivered
    billed: Decimal = Decimal(0)             # cost of all work done, delivered or not

    @property
    def hidden(self) -> Decimal:
        return self.billed - self.counted


@dataclass
class Report:
    teams: dict[str, Team]
    unassigned: Decimal                      # billed, but no logged request to attach it to
    problems: list[str] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum((t.billed for t in self.teams.values()), Decimal(0)) + self.unassigned


def _value(x):
    return None if x in (None, "", "-") else x


def read_log(text: str) -> list[dict]:
    """The gateway's cost lines. Envoy writes `-` or null for a value it doesn't have."""
    rows = []
    for line in text.splitlines():
        if '"llm_cost_log"' not in line:
            continue                         # Envoy's own messages share the same output
        row = {k: _value(v) for k, v in json.loads(line).items()}
        for k in ("status", "attempts", "input_tokens", "output_tokens"):
            row[k] = None if row.get(k) is None else int(row[k])
        rows.append(row)
    return rows


def cost(prices: dict, model: str, tokens_in: int, tokens_out: int) -> Decimal:
    p = prices[model]
    return (Decimal(str(p["input"])) * tokens_in + Decimal(str(p["output"])) * tokens_out) / MILLION


def reconcile(log: list[dict], usage: list[dict], prices: dict) -> Report:
    """Pure: both records and the prices in, the report out."""
    problems = []

    def flag(ids, text):
        if ids:
            shown = ", ".join(sorted(map(str, ids))[:5]) + (", …" if len(ids) > 5 else "")
            problems.append(f"{len(ids)} {text}: {shown}")

    unpriced = {m for m in [r.get("model") for r in log if r.get("model")] + [u["model"] for u in usage] if m not in prices}
    if unpriced:                             # a missing price would silently count as free
        raise ValueError(f"no price for: {', '.join(sorted(unpriced))}")

    ids = Counter(r.get("request_id") for r in log)
    flag([i for i, n in ids.items() if n > 1 or i is None], "request ID(s) logged twice or missing")
    flag([r["request_id"] for r in log if not r.get("team") and r.get("attempts")], "request(s) sent on without a team")

    billed: dict[str, list[dict]] = defaultdict(list)
    for u in usage:
        billed[u.get("request_id")].append(u)

    teams: dict[str, Team] = defaultdict(Team)
    unexplained, differs = [], []
    seen = set()
    for r in log:
        rid = r.get("request_id")
        if rid in seen or not r.get("attempts"):
            continue                         # refused before reaching a provider (no key, no budget): no cost
        seen.add(rid)
        t = teams[r.get("team") or "(no team)"]
        t.requests += 1
        t.attempts += r["attempts"]
        t.failed += (r.get("status") or 0) >= 400 or not r.get("status")
        rows = billed.get(rid, []) if rid else []
        t.billed += sum((cost(prices, u["model"], u["input_tokens"], u["output_tokens"]) for u in rows), Decimal(0))
        model = r.get("model")
        if model and r["input_tokens"] is not None and r["output_tokens"] is not None:
            delivered = cost(prices, model, r["input_tokens"], r["output_tokens"])
            t.counted += delivered
            if prices[model].get("self_hosted"):
                t.billed += delivered        # our own model sends no bill; its price is our running cost
            elif not any(u["model"] == model for u in rows):
                unexplained.append(rid)
            elif not any((u["model"], u["input_tokens"], u["output_tokens"])
                         == (model, r["input_tokens"], r["output_tokens"]) for u in rows):
                differs.append(rid)
        elif (r.get("status") or 0) == 200:
            unexplained.append(rid)
    flag(unexplained, "answered request(s) without matching usage")
    flag(differs, "request(s) where gateway and provider disagree on tokens")

    strays = [u for i, rows in billed.items() if i not in seen or i is None for u in rows]
    flag([u.get("request_id") for u in strays], "billed call(s) the gateway has no record of")
    unassigned = sum((cost(prices, u["model"], u["input_tokens"], u["output_tokens"]) for u in strays), Decimal(0))
    return Report(dict(teams), unassigned, problems)


def markdown(r: Report) -> str:
    money = lambda d: f"${d:.6f}"
    lines = [f"**{'INCOMPLETE' if r.problems else 'COMPLETE'}**", "",
             "| Team | Requests | Provider attempts | Failed for the user | Gateway counted | Really billed | Hidden |",
             "|---|---|---|---|---|---|---|"]
    for name, t in sorted(r.teams.items()):
        lines.append(f"| {name} | {t.requests} | {t.attempts} | {t.failed} | {money(t.counted)} | {money(t.billed)} "
                     f"| {money(t.hidden)} |")
    lines += [f"| *not assigned* | | | | | {money(r.unassigned)} | |", f"| **Total** | | | | | **{money(r.total)}** | |"]
    if r.problems:
        lines += ["", "Don't charge teams from this report until these are explained:", "", *[f"- {p}" for p in r.problems]]
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    log, usage, prices = map(Path, argv)
    r = reconcile(read_log(log.read_text(encoding="utf-8")),
                  [json.loads(line) for line in usage.read_text(encoding="utf-8").splitlines() if line.strip()],
                  yaml.safe_load(prices.read_text(encoding="utf-8")))
    sys.stdout.reconfigure(encoding="utf-8")
    print(markdown(r))
    return 1 if r.problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
