"""Idle hours and cost per team.

1. A schedule that doesn't include now: the endpoint scales to zero; requests get 503.
2. A schedule that includes now: time from the commit to the first answer (the cold start a team accepts).
3. OpenCost: cost per team from the model-hosting/team label, and what a schedule saves per day.
4. Schedule removed: always on again.
Writes docs/results/idle.md.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scenarios"))
import paved_road as pr  # noqa: E402
from sample import LATE  # noqa: E402

checks: list[tuple[str, bool, str]] = []
notes: list[str] = []


def check(name, ok, detail):
    checks.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ": " + detail, flush=True)


def write_serving(schedule: dict | None) -> None:
    data = pr.yaml.safe_load(pr.SERVING.read_text())
    data.pop("canary", None)
    data.pop("schedule", None)
    if schedule:
        data["schedule"] = schedule
    pr.SERVING.write_text(pr.yaml.safe_dump(data, sort_keys=False))


def window(include_now: bool) -> dict:
    now = datetime.now(timezone.utc)
    if include_now:
        start, end = now - timedelta(minutes=2), now + timedelta(hours=2)
    else:
        start, end = now + timedelta(hours=2), now + timedelta(hours=3)
        if end.day != now.day or start.day != now.day:          # keep it inside one day
            start, end = now - timedelta(hours=3), now - timedelta(hours=2)
    if end.day != start.day:
        end = start.replace(hour=23, minute=59)
    return {"days": "every-day", "start": start.strftime("%H:%M"), "end": end.strftime("%H:%M"), "timezone": "UTC"}


def replicas() -> int:
    d = json.loads(pr.kubectl("-n", "models", "get", "deployment", "credit-default-predictor", "-o", "json"))
    return int(d["status"].get("readyReplicas") or 0), int(d["spec"].get("replicas") or 0)


def opencost(window_: str) -> dict:
    proc = subprocess.Popen(["kubectl", "--kubeconfig", str(pr.KUBECONFIG), "-n", "opencost", "port-forward",
                             "svc/opencost", "19003:9003"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(30):
            try:
                r = httpx.get("http://127.0.0.1:19003/allocation/compute",
                              params={"window": window_, "aggregate": "label:model_hosting_team",
                                      "accumulate": "true"}, timeout=30)
                if r.status_code == 200:
                    return r.json()
            except httpx.TransportError:
                pass
            time.sleep(2)
        raise SystemExit("OpenCost didn't answer")
    finally:
        proc.terminate()


def main():
    # 1. outside the window -------------------------------------------------------------------------
    sched = window(include_now=False)
    write_serving(sched)
    t = pr.publish(f"Schedule credit-default {sched['start']}-{sched['end']} UTC (not now)")
    deadline = time.time() + 420
    while time.time() < deadline and replicas()[1] != 0:
        time.sleep(5)
    t_zero = time.time() - t
    ready, wanted = replicas()
    check("Outside its schedule the endpoint scales to zero", wanted == 0 and ready == 0,
          f"0 replicas {t_zero:.0f} s after the commit (KEDA polls every 15 s, then a 60 s cooldown)")
    with pr.Gateway() as gw:
        codes = [gw.predict([LATE]).status_code for _ in range(5)]
    check("Requests outside the window get 503, not a hang", set(codes) == {503}, f"status codes {codes}")

    # 2. inside the window: cold start -------------------------------------------------------------
    sched = window(include_now=True)
    write_serving(sched)
    t = pr.publish(f"Schedule credit-default {sched['start']}-{sched['end']} UTC (now)")
    with pr.Gateway() as gw:
        t_ready = pr.wait_answering(gw, 2, timeout=420)
    cold = t_ready - t
    pods = json.loads(pr.kubectl("-n", "models", "get", "pods", "-l",
                                 "serving.kserve.io/inferenceservice=credit-default", "-o", "json"))["items"]
    pod = max(pods, key=lambda p: p["metadata"]["creationTimestamp"])   # the new one, not one terminating
    created = datetime.strptime(pod["metadata"]["creationTimestamp"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    ready_at = next(c["lastTransitionTime"] for c in pod["status"]["conditions"] if c["type"] == "Ready")
    ready_at = datetime.strptime(ready_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    t_utc = datetime.fromtimestamp(t, timezone.utc)
    check("Inside the window it comes back on its own", cold < 420,
          f"first answer {cold:.0f} s after the commit: pod created at +{(created - t_utc).total_seconds():.0f} s "
          f"(Argo CD and KEDA noticing the change), ready at +{(ready_at - t_utc).total_seconds():.0f} s")

    # 3. cost per team ------------------------------------------------------------------------------
    data = opencost("1h")
    sets = data.get("data") or []
    teams = sets[0] if sets else {}
    credit = next((v for k, v in teams.items() if "credit-risk" in k), None)
    if credit:
        per_hour = credit["totalCost"] / max(credit.get("minutes", 60) / 60, 1e-9)
        notes.append(f"OpenCost, last hour, team credit-risk: ${credit['totalCost']:.4f} over {credit.get('minutes', 0):.0f} "
                     f"running minutes (CPU ${credit.get('cpuCost', 0):.4f}, RAM ${credit.get('ramCost', 0):.4f})")
        hours_on = 12 * 5 / 7          # e.g. 08:00-20:00, Monday to Friday
        check("OpenCost reports cost per team", credit["totalCost"] > 0,
              f"credit-risk ≈ ${per_hour * 24:.3f}/day always on vs ≈ ${per_hour * hours_on:.3f}/day on a "
              f"weekday 08:00-20:00 schedule ({1 - hours_on / 24:.0%} less), at the lab prices in deploy/platform/values/opencost.yaml")
    else:
        check("OpenCost reports cost per team", False, f"no credit-risk entry in {list(teams)[:5]}")
    notes.append("Teams seen: " + ", ".join(sorted(teams)))

    # 4. always on again -----------------------------------------------------------------------------
    write_serving(None)
    pr.publish("credit-default: always on again")
    deadline = time.time() + 240
    so = "x"
    while time.time() < deadline and so:
        so = pr.kubectl("-n", "models", "get", "scaledobject", "--ignore-not-found", "-o", "name")
        time.sleep(5)
    check("Removing the schedule returns it to the normal autoscaler", not so and replicas()[0] >= 1,
          f"ScaledObject removed, {replicas()[0]} replica ready")

    passed = sum(ok for _, ok, _ in checks)
    out = REPO / "docs" / "results" / "idle.md"
    out.write_text("\n".join([
        "# Idle hours and cost per team: results", "",
        f"Generated by `scenarios/idle.py`. {passed} of {len(checks)} checks passed.", "",
        "| Check | Result | Detail |", "|---|---|---|",
        *[f"| {n} | {'PASS' if ok else 'FAIL'} | {d} |" for n, ok, d in checks], "",
        *[f"- {n}" for n in notes], "",
    ]), encoding="utf-8")
    print(f"\n{passed}/{len(checks)} checks passed -> {out.relative_to(REPO)}")
    sys.exit(0 if passed == len(checks) else 1)


if __name__ == "__main__":
    main()
