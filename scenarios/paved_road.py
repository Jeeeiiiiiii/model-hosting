"""The paved road, end to end on the mlops cluster.

1. CI checks: bad serving files and a blocked model version are rejected before Git.
2. One file, one commit: time from the commit to an endpoint answering through the Gateway.
3. Latency against the file's own target, sequential and under concurrent load; does the HPA scale out?
4. A bad release that skipped CI (pinning the blocked v3): the new pod refuses to load it, the old
   version keeps serving, and no request fails. Then the revert.
Writes docs/results/paved-road.md. Needs scripts/deploy.ps1 and scripts/gitops.ps1 done, and
../model-signoff's cluster story run (so v2 passed and v3 was blocked in the registry).
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import yaml

REPO = Path(__file__).resolve().parent.parent
KUBECONFIG = REPO.parent / "model-signoff" / ".local" / "kubeconfig.yaml"
WORK = REPO / ".local" / "gitops" / "work"
SERVING = REPO / "serving" / "credit-default.yaml"
HOST = "credit-default-models.example.com"
PORT = 18081
sys.path.insert(0, str(REPO / "scenarios"))
sys.path.insert(0, str(REPO / "scripts"))
from sample import LATE, ON_TIME  # noqa: E402
import validate  # noqa: E402

checks: list[tuple[str, bool, str]] = []
os.environ.setdefault("MLFLOW_TRACKING_URI", "http://127.0.0.1:15000")
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")


def sh(*args: str, check: bool = True) -> str:
    p = subprocess.run(list(args), cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise SystemExit(f"{' '.join(args)} failed:\n{p.stdout}\n{p.stderr}")
    return p.stdout.strip()


def kubectl(*args: str, check: bool = True) -> str:
    return sh("kubectl", "--kubeconfig", str(KUBECONFIG), *args, check=check)


def publish(message: str) -> float:
    sh("powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(REPO / "scripts" / "gitops.ps1"),
       "-Publish", "-Message", message)
    return time.time()


def check(name: str, ok: bool, detail: str) -> None:
    checks.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ": " + detail, flush=True)


def set_serving(**changes) -> dict:
    data = yaml.safe_load(SERVING.read_text())
    data.update(changes)
    SERVING.write_text(yaml.safe_dump(data, sort_keys=False))
    return data


class Gateway:
    """kubectl port-forward to the Envoy Service behind the shared Gateway."""

    def __init__(self, host: str = HOST, port: int = PORT):
        self.host, self.port = host, port

    def _forward(self):
        svc = kubectl("-n", "envoy-gateway-system", "get", "svc", "-l",
                      "gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway", "-o", "name")
        self.proc = subprocess.Popen(["kubectl", "--kubeconfig", str(KUBECONFIG), "-n", "envoy-gateway-system",
                                      "port-forward", svc, f"{self.port}:80"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def __enter__(self):
        self._forward()
        self.client = httpx.Client(base_url=f"http://127.0.0.1:{self.port}", headers={"Host": self.host}, timeout=10)
        for _ in range(30):
            try:
                self.client.get("/")
                break
            except httpx.TransportError:
                time.sleep(1)
        return self

    def predict(self, rows) -> httpx.Response:
        # kubectl port-forward exits when the pod behind it goes away; the test client
        # restarts it rather than count that as the platform failing.
        if self.proc.poll() is not None:
            self._forward()
            time.sleep(2)
        return self.client.post("/v1/models/credit-default:predict", json={"instances": rows})

    def __exit__(self, *exc):
        self.client.close()
        self.proc.terminate()


def wait_answering(gw: Gateway, version: int, timeout: int = 300) -> float:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            r = gw.predict([LATE])
            if r.status_code == 200 and r.json()["model_version"] == version:
                return time.time()
        except httpx.TransportError:
            pass
        time.sleep(1)
    raise SystemExit(f"v{version} never answered through the Gateway")


def percentile(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def main() -> None:
    # 1. CI ------------------------------------------------------------------------------------------
    tmp = REPO / ".local" / "ci"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    good = yaml.safe_load(SERVING.read_text())
    cases = {
        "unknown key": {**good, "gpu": 1},
        "min > max replicas": {**good, "replicas": {"min": 3, "max": 1}},
        "v3, not released by Model Sign-off": {**good, "version": 3},
    }
    for name, data in cases.items():
        f = tmp / "credit-default.yaml"
        f.write_text(yaml.safe_dump(data))
        issues = validate.problems(f, data, validate.mlflow_tags)
        check(f"CI rejects a serving file with {name}", bool(issues), issues[0] if issues else "accepted!")
    issues = validate.problems(SERVING, good, validate.mlflow_tags)
    check("CI accepts the real file (v2, passed the gate)", not issues, "; ".join(issues) or "ok")

    # 2. one file, one commit ------------------------------------------------------------------------
    # Reset: remove the file from Git and wait until the endpoint is really gone, so the
    # measurement below starts from nothing (an earlier run measured 1 s: the old pod answered).
    set_serving(version=2)
    parked = REPO / ".local" / "credit-default.yaml.parked"   # outside serving/, so it isn't published
    SERVING.replace(parked)
    try:
        t_remove = publish("Remove credit-default (scenario reset)")
    finally:
        parked.replace(SERVING)
    deadline = time.time() + 300
    while time.time() < deadline:
        left = (kubectl("-n", "argocd", "get", "application", "endpoint-credit-default", "--ignore-not-found", "-o", "name")
                + kubectl("-n", "models", "get", "inferenceservice,pods", "-o", "name"))
        if not left:
            break
        time.sleep(3)
    check("Deleting the file from Git removes the endpoint", not left,
          f"application, InferenceService and pods gone {time.time() - t_remove:.0f} s after the commit")
    t_commit = publish("Serve credit-default v2")
    with Gateway() as gw:
        t_live = wait_answering(gw, 2, timeout=420)
        check("One commit puts the model online", True, f"answering through the Gateway {t_live - t_commit:.0f} s after the commit")

        # 3. latency ---------------------------------------------------------------------------------
        lat = []
        for _ in range(300):
            t = time.perf_counter()
            r = gw.predict([LATE])
            lat.append((time.perf_counter() - t) * 1000)
            assert r.status_code == 200
        target = good["latency_p95_ms"]
        p50, p95 = percentile(lat, 50), percentile(lat, 95)
        check("p95 latency within the file's target (sequential)", p95 <= target,
              f"p50 {p50:.1f} ms, p95 {p95:.1f} ms, target {target} ms, 300 requests")

        batch = [LATE, ON_TIME] * 100
        lat_c, errors, stop = [], 0, time.time() + 90

        def worker():
            nonlocal errors
            c = httpx.Client(base_url=f"http://127.0.0.1:{PORT}", headers={"Host": HOST}, timeout=20)
            while time.time() < stop:
                t = time.perf_counter()
                try:
                    ok = c.post("/v1/models/credit-default:predict", json={"instances": batch}).status_code == 200
                except httpx.TransportError:
                    ok = False
                lat_c.append((time.perf_counter() - t) * 1000)
                errors += not ok

        threads = [threading.Thread(target=worker) for _ in range(6)]
        [t.start() for t in threads]
        peak = 1
        while time.time() < stop:
            time.sleep(10)
            hpa = json.loads(kubectl("-n", "models", "get", "hpa", "credit-default-predictor", "-o", "json"))
            peak = max(peak, hpa["status"].get("currentReplicas", 1))
        [t.join() for t in threads]
        check("Under load (6 clients, 200 rows per request, 90 s) the HPA scales out", peak > 1,
              f"peak {peak} replicas; {len(lat_c)} requests, {errors} errors, p95 {percentile(lat_c, 95):.0f} ms")

        # 4. a bad release that skipped CI ----------------------------------------------------------
        served, failed, stop = {}, 0, time.time() + 120
        set_serving(version=3)
        publish("Serve credit-default v3 (skipped CI)")
        while time.time() < stop:
            try:
                r = gw.predict([LATE])
                if r.status_code == 200:
                    v = r.json()["model_version"]
                    served[v] = served.get(v, 0) + 1
                else:
                    failed += 1
            except httpx.TransportError:
                failed += 1
            time.sleep(0.2)
        pods = kubectl("-n", "models", "get", "pods", "-l", "model-hosting/model-version=3", "-o",
                       "jsonpath={range .items[*]}{.status.containerStatuses[0].restartCount} {end}")
        log = kubectl("-n", "models", "logs", "-l", "model-hosting/model-version=3", "--tail=50", check=False)
        refused = "refusing to serve it" in log
        check("The new pod refuses to load v3, which Model Sign-off did not release", refused, f"restarts so far: {pods.strip() or '0'}")
        check("The old version keeps serving during the bad release", failed == 0 and set(served) == {2},
              f"{sum(served.values())} requests answered by v2, {failed} failed, over 120 s")

        set_serving(version=2)
        t_revert = publish("Revert: credit-default back to v2")
        deadline = time.time() + 240
        while time.time() < deadline:
            v3 = kubectl("-n", "models", "get", "pods", "-l", "model-hosting/model-version=3", "-o", "name")
            if not v3:
                break
            time.sleep(3)
        check("Reverting the commit removes the broken pods", not v3, f"{time.time() - t_revert:.0f} s after the revert")

    passed = sum(ok for _, ok, _ in checks)
    out = REPO / "docs" / "results" / "paved-road.md"
    out.write_text("\n".join([
        "# Paved road: results", "",
        f"Generated by `scenarios/paved_road.py` on the kind cluster `mlops`. {passed} of {len(checks)} checks passed.",
        "Latency is measured from the laptop through `kubectl port-forward` to the Gateway, so it includes that hop.",
        "", "| Check | Result | Detail |", "|---|---|---|",
        *[f"| {n} | {'PASS' if ok else 'FAIL'} | {d} |" for n, ok, d in checks], "",
    ]), encoding="utf-8")
    print(f"\n{passed}/{len(checks)} checks passed -> {out.relative_to(REPO)}")
    sys.exit(0 if passed == len(checks) else 1)


if __name__ == "__main__":
    main()
