"""Progressive release with automatic rollback, under steady traffic.

A. A healthy canary: traffic moves 10 % -> 50 % -> 100 %, and the guard promotes it.
B. A slow canary (150 ms injected per request, against a 100 ms p95 target): the guard rolls it
   back at the first step, without anyone touching Git.
For the rehearsal the canary is v1, the only other version that passed Model Sign-off's gate.
Traffic: one client, about 20 requests a second, to credit-default.example.com (the release route).
Writes docs/results/canary.md.
"""

from __future__ import annotations

import sys
import threading
import time
from collections import Counter
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scenarios"))
import paved_road as pr  # noqa: E402
from sample import LATE  # noqa: E402

RELEASE_HOST = "credit-default.example.com"
checks: list[tuple[str, bool, str]] = []
timeline: list[str] = []


class Traffic(threading.Thread):
    """Steady requests through the release route; records (time, version, latency_ms, ok)."""

    def __init__(self, gw: pr.Gateway):
        super().__init__(daemon=True)
        self.gw, self.samples, self.running = gw, [], True

    def run(self):
        while self.running:
            t = time.perf_counter()
            try:
                r = self.gw.predict([LATE])
                ok = r.status_code == 200
                v = r.json()["model_version"] if ok else None
            except (httpx.HTTPError, ValueError):
                ok, v = False, None
            self.samples.append((time.time(), v, (time.perf_counter() - t) * 1000, ok))
            time.sleep(0.05)

    def between(self, t0, t1):
        return [s for s in self.samples if t0 <= s[0] < t1]


def route_state() -> dict:
    import json
    raw = pr.kubectl("-n", "models", "get", "httproute", "credit-default-release", "-o", "json")
    r = json.loads(raw)
    ann = {k.split("/", 1)[1]: v for k, v in (r["metadata"].get("annotations") or {}).items()
           if k.startswith("model-hosting/")}
    weights = {b["name"]: b.get("weight", 1) for b in r["spec"]["rules"][0]["backendRefs"]}
    ann["canary-weight"] = weights.get("credit-default-canary-predictor", 0)
    return ann


def follow(until: set[str], timeout: int, label: str) -> tuple[dict, list[tuple[float, str, int]]]:
    """Poll the route until its state is in `until`; return final state and (time, state, weight) changes."""
    changes, last, t0 = [], None, time.time()
    while time.time() - t0 < timeout:
        st = route_state()
        key = (st.get("state"), st.get("canary-weight"))
        if key != last:
            changes.append((time.time(), st.get("state"), st.get("canary-weight")))
            timeline.append(f"{label}: {time.strftime('%H:%M:%S')} state={key[0]} canary={key[1]}% "
                            f"({st.get('reason', '')})")
            print(timeline[-1], flush=True)
            last = key
        if st.get("state") in until:
            return st, changes
        time.sleep(2)
    raise SystemExit(f"{label}: route never reached {until}; last {last}")


def check(name, ok, detail):
    checks.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ": " + detail, flush=True)


def share(samples, version) -> str:
    c = Counter(s[1] for s in samples if s[3])
    n = sum(c.values())
    return f"{c[version] / n:.0%} of {n}" if n else "no traffic"


def main():
    pr.set_serving(version=2)
    data = pr.yaml.safe_load(pr.SERVING.read_text())
    data.pop("canary", None)
    pr.SERVING.write_text(pr.yaml.safe_dump(data, sort_keys=False))
    pr.publish("Canary rehearsal: start from stable v2 only")
    follow({"stable"}, 240, "reset")

    with pr.Gateway(host=RELEASE_HOST, port=18082) as gw:
        traffic = Traffic(gw)
        traffic.start()
        time.sleep(10)

        # A. healthy canary ------------------------------------------------------------------------
        data["canary"] = {"version": 1}
        pr.SERVING.write_text(pr.yaml.safe_dump(data, sort_keys=False))
        t_commit = pr.publish("Release credit-default v1 as a canary")
        st, changes = follow({"promoted", "rolled-back"}, 600, "healthy canary")
        steps = [(t, w) for t, s, w in changes if s in ("progressing", "promoted")]
        phases = []
        for (t0, w), nxt in zip(steps, steps[1:] + [(time.time(), None)]):
            phases.append(f"{w}% step: v1 answered {share(traffic.between(t0 + 3, nxt[0]), 1)}")
        check("A healthy canary is promoted step by step", st["state"] == "promoted",
              f"{len(steps)} steps in {steps[-1][0] - steps[0][0]:.0f} s; " + "; ".join(phases))
        window = traffic.between(t_commit, time.time())
        check("No request failed during the healthy release", all(s[3] for s in window),
              f"{len(window)} requests, {sum(not s[3] for s in window)} failed")

        # back to stable only (in a real release this PR would make v1 the stable version)
        data.pop("canary")
        pr.SERVING.write_text(pr.yaml.safe_dump(data, sort_keys=False))
        pr.publish("End the rehearsal: stable v2 only")
        follow({"stable"}, 240, "reset")
        time.sleep(15)

        # B. slow canary -----------------------------------------------------------------------------
        data["canary"] = {"version": 1, "chaos_latency_ms": 150}
        pr.SERVING.write_text(pr.yaml.safe_dump(data, sort_keys=False))
        t_commit = pr.publish("Release credit-default v1 as a canary (150 ms slower)")
        st, changes = follow({"promoted", "rolled-back"}, 600, "slow canary")
        t_first = next(t for t, s, w in changes if s == "progressing")
        t_back = changes[-1][0]
        check("A slow canary is rolled back automatically", st["state"] == "rolled-back",
              f"{st.get('reason')}; {t_back - t_first:.0f} s after it got traffic, at "
              f"{next(w for t, s, w in changes if s == 'progressing')}% weight")
        exposed = [s for s in traffic.between(t_first, t_back) if s[1] == 1]
        slow = [s for s in exposed if s[2] > 100]
        total = traffic.between(t_first, t_back)
        check("Only a small share of requests saw the slow version",
              len(exposed) <= 0.2 * max(1, len(total)),
              f"{len(exposed)} of {len(total)} requests went to the canary ({len(slow)} over 100 ms)")
        time.sleep(20)
        after = traffic.between(t_back + 5, time.time())
        check("After the rollback all traffic is back on v2", after and all(s[1] == 2 for s in after if s[3]),
              f"{share(after, 2)} answered by v2 in the 15 s after")
        window = traffic.between(t_commit, time.time())
        check("No request failed during the bad release", all(s[3] for s in window),
              f"{len(window)} requests, {sum(not s[3] for s in window)} failed")
        events = pr.kubectl("-n", "models", "get", "events", "--field-selector", "reason=CanaryRolledBack",
                            "-o", "jsonpath={range .items[*]}{.message}{'\\n'}{end}")
        check("The rollback is recorded as a Kubernetes Warning event", "CanaryRolledBack" in pr.kubectl(
            "-n", "models", "get", "events", "--field-selector", "reason=CanaryRolledBack") ,
              events.strip().splitlines()[-1] if events.strip() else "no event")
        traffic.running = False

    data.pop("canary")
    pr.SERVING.write_text(pr.yaml.safe_dump(data, sort_keys=False))
    pr.publish("Remove the rolled-back canary")
    follow({"stable"}, 240, "cleanup")

    passed = sum(ok for _, ok, _ in checks)
    out = REPO / "docs" / "results" / "canary.md"
    out.write_text("\n".join([
        "# Progressive release: results", "",
        f"Generated by `scenarios/canary.py`. {passed} of {len(checks)} checks passed. Steps 10/50/100 %, "
        "30 s per step, p95 target 100 ms. Traffic: one client, ~20 requests a second, through the Gateway.", "",
        "| Check | Result | Detail |", "|---|---|---|",
        *[f"| {n} | {'PASS' if ok else 'FAIL'} | {d} |" for n, ok, d in checks], "",
        "## Timeline (route state as polled every 2 s)", "", "```text", *timeline, "```", "",
    ]), encoding="utf-8")
    print(f"\n{passed}/{len(checks)} checks passed -> {out.relative_to(REPO)}")
    sys.exit(0 if passed == len(checks) else 1)


if __name__ == "__main__":
    main()
