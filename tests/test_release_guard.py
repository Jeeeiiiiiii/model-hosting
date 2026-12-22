"""The release guard's decisions: histogram maths and step verdicts."""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "release-guard"))
from decide import Policy, Snapshot, judge, parse, quantile  # noqa: E402

METRICS = """# HELP model_request_seconds Predict request latency
model_request_seconds_bucket{le="0.01",model="m",version="1"} 80.0
model_request_seconds_bucket{le="0.025",model="m",version="1"} 95.0
model_request_seconds_bucket{le="0.25",model="m",version="1"} 100.0
model_request_seconds_bucket{le="+Inf",model="m",version="1"} 100.0
model_request_seconds_count{model="m",version="1"} 100.0
model_errors_total{model="m",reason="bad_request",version="1"} 2.0
"""
POLICY = Policy(steps=(10, 50, 100), latency_p95_ms=100)


def snap(buckets, errors=0.0):
    return Snapshot(dict(buckets), max(buckets.values()), errors)


def test_parse_sums_buckets_count_and_errors():
    s = parse(METRICS)
    assert s.count == 100 and s.errors == 2 and s.buckets[0.01] == 80 and s.buckets[math.inf] == 100


def test_quantile_interpolates_within_a_bucket():
    s = parse(METRICS)
    assert abs(quantile(s, 0.95) - 0.025) < 1e-9          # exactly at a bucket edge
    assert 0.01 < quantile(s, 0.90) < 0.025


def test_window_ignores_requests_before_the_step():
    before = snap({0.01: 1000, 0.5: 1000, math.inf: 1000})          # fast history
    after = snap({0.01: 1000, 0.5: 1100, math.inf: 1100})           # 100 new, all slow
    p95 = quantile(after - before, 0.95)
    assert p95 > 0.1


def test_pod_restart_never_gives_negative_traffic():
    w = snap({0.01: 5, math.inf: 5}) - snap({0.01: 50, math.inf: 50})
    assert w.count == 0 and all(v >= 0 for v in w.buckets.values())


def test_slow_canary_is_rolled_back():
    v = judge(snap({0.1: 0, 0.25: 40, math.inf: 40}), 0, POLICY)
    assert v.action == "rollback" and "p95" in v.reason


def test_errors_roll_back_even_when_fast():
    v = judge(snap({0.01: 100, math.inf: 100}, errors=5), 0, POLICY)
    assert v.action == "rollback" and "error rate" in v.reason


def test_too_little_traffic_waits():
    assert judge(snap({0.01: 5, math.inf: 5}), 0, POLICY).action == "wait"


def test_healthy_canary_advances_then_promotes():
    fast = snap({0.01: 100, math.inf: 100})
    assert judge(fast, 0, POLICY).action == "advance"
    assert judge(fast, 2, POLICY).action == "promote"
