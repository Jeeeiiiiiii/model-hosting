"""The release guard's arithmetic and decisions, with no Kubernetes or HTTP: easy to test.

Metrics come from the model server's Prometheus text format:
    model_request_seconds_bucket{model=..,version=..,le="0.1"} 123
    model_request_seconds_count{...} 456
    model_errors_total{model=..,version=..,reason=..} 7
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

LINE = re.compile(r'^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(?P<labels>[^}]*)\})?\s+(?P<value>\S+)$')
LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


@dataclass
class Snapshot:
    """Cumulative counters, summed over every canary pod."""
    buckets: dict[float, float] = field(default_factory=dict)   # upper bound -> cumulative count
    count: float = 0.0
    errors: float = 0.0

    def __add__(self, other: "Snapshot") -> "Snapshot":
        b = dict(self.buckets)
        for le, v in other.buckets.items():
            b[le] = b.get(le, 0.0) + v
        return Snapshot(b, self.count + other.count, self.errors + other.errors)

    def __sub__(self, earlier: "Snapshot") -> "Snapshot":
        # A pod restart resets its counters; never report negative traffic.
        b = {le: max(0.0, v - earlier.buckets.get(le, 0.0)) for le, v in self.buckets.items()}
        return Snapshot(b, max(0.0, self.count - earlier.count), max(0.0, self.errors - earlier.errors))


def parse(text: str) -> Snapshot:
    s = Snapshot()
    for line in text.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        m = LINE.match(line.strip())
        if not m:
            continue
        name, value = m["name"], float(m["value"])
        labels = dict(LABEL.findall(m["labels"] or ""))
        if name == "model_request_seconds_bucket":
            le = math.inf if labels["le"] == "+Inf" else float(labels["le"])
            s.buckets[le] = s.buckets.get(le, 0.0) + value
        elif name == "model_request_seconds_count":
            s.count += value
        elif name == "model_errors_total":
            s.errors += value
    return s


def quantile(s: Snapshot, q: float) -> float | None:
    """Histogram quantile in seconds, linear within a bucket (like PromQL's histogram_quantile)."""
    if s.count <= 0 or not s.buckets:
        return None
    rank = q * s.count
    prev_le, prev_c = 0.0, 0.0
    for le in sorted(s.buckets):
        c = s.buckets[le]
        if c >= rank:
            if math.isinf(le):
                return prev_le          # beyond the last finite bucket: report its bound
            if c == prev_c:
                return le
            return prev_le + (le - prev_le) * (rank - prev_c) / (c - prev_c)
        prev_le, prev_c = le, c
    return prev_le


@dataclass(frozen=True)
class Policy:
    steps: tuple[int, ...]          # canary weights, e.g. (10, 50, 100)
    latency_p95_ms: float
    max_error_rate: float = 0.01
    min_requests: int = 20          # don't judge a step on fewer requests than this


@dataclass(frozen=True)
class Verdict:
    action: str                     # wait | advance | promote | rollback
    reason: str
    p95_ms: float | None = None
    requests: int = 0


def judge(window: Snapshot, step_index: int, policy: Policy) -> Verdict:
    """Decide what to do with the canary after one step's observation window."""
    n = int(window.count)
    p95 = quantile(window, 0.95)
    p95_ms = None if p95 is None else p95 * 1000
    if n and window.errors / n > policy.max_error_rate:
        return Verdict("rollback", f"error rate {window.errors / n:.1%} over {policy.max_error_rate:.0%}", p95_ms, n)
    if n < policy.min_requests:
        return Verdict("wait", f"only {n} canary requests so far (need {policy.min_requests})", p95_ms, n)
    if p95_ms is not None and p95_ms > policy.latency_p95_ms:
        return Verdict("rollback", f"p95 {p95_ms:.0f} ms over the {policy.latency_p95_ms:.0f} ms target", p95_ms, n)
    last = step_index >= len(policy.steps) - 1
    return Verdict("promote" if last else "advance",
                   f"p95 {p95_ms:.0f} ms within {policy.latency_p95_ms:.0f} ms over {n} requests", p95_ms, n)
