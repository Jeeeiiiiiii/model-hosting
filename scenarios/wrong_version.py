"""A release that crashes at startup, and a test that would have passed anyway.

Runs real model servers as local processes with real models from ../model-signoff's registry; no cluster.
A small proxy plays the part of the Kubernetes Service: it sends traffic to the candidate when it is up,
and to the stable server otherwise. The broken candidate is v3, which Model Sign-off never approved, so
the server refuses to start with it. Writes docs/results/wrong-version.md.
"""
from __future__ import annotations

import contextlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scenarios"))
from sample import LATE, ON_TIME  # noqa: E402

DB = REPO.parent / "model-signoff" / ".local" / "mlflow.db"
MODEL, SHARED = "credit-default", 18200
checks: list[tuple[str, bool, str]] = []


def check(name, ok, detail):
    checks.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + f"{name}: {detail}", flush=True)


@contextlib.contextmanager
def server(version: int, revision: str, port: int):
    env = {**os.environ, "MODEL_NAME": MODEL, "MODEL_VERSION": str(version), "IMAGE_REVISION": revision,
           "MLFLOW_TRACKING_URI": f"sqlite:///{DB.as_posix()}", "MLFLOW_DISABLE_AGENT_HINT": "1"}
    with tempfile.TemporaryFile("w+", encoding="utf-8") as log:
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(port), "--log-level", "warning"],
                             cwd=REPO / "model-server", env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            end = time.time() + 90
            while p.poll() is None and time.time() < end and not up(port):
                time.sleep(0.5)
            log.seek(0)
            yield p, log.read()
        finally:
            p.terminate()
            p.wait()


def up(port: int) -> bool:
    try:
        return httpx.get(f"http://127.0.0.1:{port}/v1/models/{MODEL}", timeout=2).status_code == 200
    except httpx.TransportError:
        return False


class Service(http.server.BaseHTTPRequestHandler):
    """Like a Service during a rollout: the new pod once it is ready, the old one until then."""
    stable, candidate = 0, 0

    def forward(self):
        port = self.candidate if up(self.candidate) else self.stable
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        r = httpx.request(self.command, f"http://127.0.0.1:{port}{self.path}", content=body, timeout=10)
        self.send_response(r.status_code)
        self.send_header("content-length", str(len(r.content)))
        self.end_headers()
        self.wfile.write(r.content)

    do_GET = do_POST = forward

    def log_message(self, *_):
        pass


def gate(port: int, version: int, revision: str, requests: Path) -> tuple[int, str]:
    p = subprocess.run([sys.executable, str(REPO / "scripts" / "assert_release.py"), "--url", f"http://127.0.0.1:{port}",
                        "--model", MODEL, "--version", str(version), "--revision", revision, "--requests", str(requests),
                        "--timeout", "4"], capture_output=True, text=True)
    return p.returncode, p.stdout.strip()


def main() -> int:
    Service.stable, Service.candidate = 18201, 18202
    svc = http.server.ThreadingHTTPServer(("127.0.0.1", SHARED), Service)
    threading.Thread(target=svc.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp, server(2, "commit-1", 18201):
        ask = lambda port: httpx.post(f"http://127.0.0.1:{port}/v1/models/{MODEL}:predict",
                                      json={"instances": [LATE, ON_TIME]}, timeout=10)
        first = ask(18201).json()
        requests = Path(tmp) / "requests.json"
        requests.write_text(json.dumps([{"instances": [LATE, ON_TIME], "expected": first["predictions"]}]))

        with server(3, "commit-2", 18202) as (p, log):
            why = next((x.strip() for x in log.splitlines() if "Error: " in x and "refusing to serve it" in x), "it stopped for another reason")
            check("The candidate crashes at startup", p.poll() is not None and "refusing" in why, why[:200])
            r = ask(SHARED)
            check("A plain test on the shared address passes anyway", r.status_code == 200 and r.json()["predictions"] == first["predictions"],
                  f"200 and the right answers, from v{r.json()['model_version']} at {r.json()['revision']}")
            code, out = gate(SHARED, 3, "commit-2", requests)
            check("The release check fails on the shared address", code == 4, out)
            code, out = gate(18202, 3, "commit-2", requests)
            check("The release check fails on the candidate's own address", code == 4, out)
            check("The stable version still answers", ask(18201).status_code == 200, "v2")

        with server(2, "commit-2", 18202):
            code, out = gate(18202, 2, "commit-2", requests)
            check("A healthy new image passes", code == 0, out)
        with server(1, "commit-1", 18202):
            code, out = gate(18202, 2, "commit-1", requests)
            check("A change of model only, same image, is noticed", code == 4, out)
    svc.shutdown()

    ok = sum(c[1] for c in checks)
    (REPO / "docs" / "results" / "wrong-version.md").write_text("\n".join([
        "# Testing the wrong version: results", "", f"Generated by `scenarios/wrong_version.py`. {ok} of {len(checks)} checks "
        "passed. Real model servers and models, run as local processes; a small proxy stands in for the Kubernetes Service.",
        "", "| Check | Result | Detail |", "|---|---|---|", *[f"| {n} | {'PASS' if o else 'FAIL'} | {d} |" for n, o, d in checks],
        ""]), encoding="utf-8")
    print(f"\n{ok}/{len(checks)} checks passed")
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
