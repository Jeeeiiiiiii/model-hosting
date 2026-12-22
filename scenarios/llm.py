"""The LLM gateway: keys, budgets per team, fallback, overhead.

1. No key or a wrong key is refused.
2. A team's request goes to the hosted provider and reports its token usage.
3. A team that spends its hourly token budget gets 429; another team is unaffected, even when the
   first one sends the other's team name in a header.
4. The hosted provider fails: the same request is answered by the local model.
5. Gateway overhead: the same request directly to the provider vs through the gateway.
Writes docs/results/llm-gateway.md.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scenarios"))
import paved_road as pr  # noqa: E402

KEYS = json.loads((REPO / ".local" / "llm-keys.json").read_text())
checks: list[tuple[str, bool, str]] = []
PROMPT = "In one sentence, what should an on-call engineer check first when a payment double charge alert fires?"


def check(name, ok, detail):
    checks.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + ": " + detail, flush=True)


class Forward:
    def __init__(self, ns: str, target: str, port: int, remote: int):
        self.args = ["kubectl", "--kubeconfig", str(pr.KUBECONFIG), "-n", ns, "port-forward", target, f"{port}:{remote}"]
        self.port = port

    def __enter__(self):
        self.proc = subprocess.Popen(self.args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(30):
            try:
                httpx.get(f"http://127.0.0.1:{self.port}/", timeout=2)
                break
            except httpx.TransportError:
                time.sleep(1)
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *exc):
        self.proc.terminate()


def ask(base: str, key: str | None, extra: dict | None = None, max_tokens: int = 40) -> httpx.Response:
    headers = {"x-ai-eg-model": "assistant", **(extra or {})}
    if key:
        headers["x-api-key"] = key
    return httpx.post(f"{base}/v1/chat/completions", headers=headers, timeout=120, json={
        "model": "assistant", "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": PROMPT}]})


def main():
    envoy = pr.kubectl("-n", "envoy-gateway-system", "get", "svc", "-l",
                       "gateway.envoyproxy.io/owning-gateway-name=llm-gateway", "-o", "name")
    pr.kubectl("-n", "redis-system", "exec", "deploy/redis", "--", "redis-cli", "FLUSHALL")   # fresh budgets
    with Forward("envoy-gateway-system", envoy, 18083, 80) as gw, \
         Forward("llm", "svc/hosted-provider", 18084, 80) as hosted:
        httpx.put(f"{hosted}/admin/fault", json={"mode": "normal"})

        # 1. keys
        codes = [ask(gw, None).status_code, ask(gw, "sk-lab-not-a-real-key").status_code]
        check("Requests without a valid team key are refused", codes == [401, 401], f"status codes {codes}")

        # 2. a normal request
        r = ask(gw, KEYS["credit-risk"])
        body = r.json() if r.status_code == 200 else {}
        check("A team's request is answered by the hosted provider", r.status_code == 200
              and body.get("model") == "hosted-stand-in",
              f"{r.status_code}, model {body.get('model')}, usage {body.get('usage')}")

        # 3. budgets: credit-risk spends its budget while claiming to be fraud
        spent, n, code = body.get("usage", {}).get("total_tokens", 0), 1, 200
        while code == 200 and n < 60:
            r = ask(gw, KEYS["credit-risk"], {"x-team": "fraud"})
            code = r.status_code
            if code == 200:
                spent += r.json()["usage"]["total_tokens"]
                n += 1
        check("A team that spends its hourly token budget gets 429", code == 429,
              f"429 after {n} answered requests and {spent} tokens (budget 300 tokens/hour)")
        r = ask(gw, KEYS["fraud"])
        check("Another team's budget is untouched, even when the first sent its team name", r.status_code == 200,
              f"fraud: {r.status_code}; the gateway sets x-team from the key, so the spoofed header didn't count")

        # 4. fallback
        httpx.put(f"{hosted}/admin/fault", json={"mode": "http_500"})
        t = time.perf_counter()
        r = ask(gw, KEYS["fraud"], max_tokens=30)
        took = time.perf_counter() - t
        body = r.json() if r.status_code == 200 else {}
        answer = (body.get("choices") or [{}])[0].get("message", {}).get("content", "")
        check("When the hosted provider fails, the local model answers", r.status_code == 200
              and body.get("model", "").startswith("qwen"),
              f"{r.status_code} in {took:.1f} s from {body.get('model')}: \"{answer[:90]}\"")
        httpx.put(f"{hosted}/admin/fault", json={"mode": "normal"})

        # 5. overhead, measured inside the cluster (port-forward from Windows adds ~900 ms per connection)
        pr.kubectl("-n", "redis-system", "exec", "deploy/redis", "--", "redis-cli", "FLUSHALL")
        gw_host = envoy.split("/")[-1] + ".envoy-gateway-system.svc.cluster.local"
        body = '{"model":"assistant","max_tokens":5,"messages":[{"role":"user","content":"hi"}]}'
        script = (
            "t() { for i in $(seq 40); do curl -s -o /dev/null -w '%{time_total}\n' \"$@\" -d '" + body + "'"
            " -H 'content-type: application/json'; done | sort -n | sed -n 20p; };"
            " echo direct $(t http://hosted-provider.llm.svc.cluster.local/v1/chat/completions);"
            " echo gateway $(t http://" + gw_host + "/v1/chat/completions -H 'x-ai-eg-model: assistant'"
            " -H 'x-api-key: " + KEYS["fraud"] + "')")
        manifest = {
            "apiVersion": "v1", "kind": "Pod", "metadata": {"name": "llm-latency", "namespace": "llm"},
            "spec": {"restartPolicy": "Never",
                     "securityContext": {"runAsNonRoot": True, "runAsUser": 100, "seccompProfile": {"type": "RuntimeDefault"}},
                     "containers": [{"name": "curl", "image": "curlimages/curl:8.17.0", "command": ["sh", "-c", script],
                                     "securityContext": {"allowPrivilegeEscalation": False,
                                                         "capabilities": {"drop": ["ALL"]}}}]}}
        tmp = REPO / ".local" / "llm-latency.json"
        tmp.write_text(json.dumps(manifest))
        pr.kubectl("-n", "llm", "delete", "pod", "llm-latency", "--ignore-not-found")
        pr.kubectl("apply", "-f", str(tmp))
        pr.kubectl("-n", "llm", "wait", "--for=jsonpath={.status.phase}=Succeeded", "pod/llm-latency", "--timeout=180s")
        out = dict(line.split() for line in pr.kubectl("-n", "llm", "logs", "llm-latency").splitlines() if line.strip())
        pr.kubectl("-n", "llm", "delete", "pod", "llm-latency")
        d, v = float(out["direct"]) * 1000, float(out["gateway"]) * 1000
        check("Gateway overhead per request is small", v - d < 20,
              f"median {d:.1f} ms direct to the provider vs {v:.1f} ms through the gateway (+{v - d:.1f} ms: key check, "
              "budget lookup in Redis, token counting), 40 requests each from a pod in the cluster")

    passed = sum(ok for _, ok, _ in checks)
    out = REPO / "docs" / "results" / "llm-gateway.md"
    out.write_text("\n".join([
        "# LLM gateway: results", "",
        f"Generated by `scenarios/llm.py`. {passed} of {len(checks)} checks passed. The hosted provider is a "
        "stand-in (no API key in this lab); the local model is qwen2.5:0.5b on Ollama, on CPU.", "",
        "| Check | Result | Detail |", "|---|---|---|",
        *[f"| {n} | {'PASS' if ok else 'FAIL'} | {d} |" for n, ok, d in checks], "",
    ]), encoding="utf-8")
    print(f"\n{passed}/{len(checks)} checks passed -> {out.relative_to(REPO)}")
    sys.exit(0 if passed == len(checks) else 1)


if __name__ == "__main__":
    main()
