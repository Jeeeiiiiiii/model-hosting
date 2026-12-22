"""Release guard: progressive traffic shifting with automatic rollback for model endpoints.

KServe's Standard mode has no traffic splitting, and Argo Rollouts/Flagger want to own the
Deployment KServe already manages. So the platform owns the route instead:

- The chart renders, per model, a "release" ConfigMap (labelled model-hosting/release=true) that
  says which version is stable, which is the canary, the steps and the latency target.
- This guard owns one HTTPRoute per model (host <model>.example.com) and sets its backend weights.
- Every step it scrapes the canary pods' /metrics, looks only at requests made during that step,
  and advances, waits, promotes (100 %) or rolls back (0 %).

State lives in the HTTPRoute's annotations, so a restarted guard carries on where it was.
The route has an ownerReference to the ConfigMap, so removing the model removes the route.
"""

from __future__ import annotations

import json
import logging
import os
import time

import httpx
from kubernetes import client, config
from kubernetes.client.rest import ApiException
from prometheus_client import Counter, Gauge, start_http_server

from decide import Policy, Snapshot, judge, parse

NS = os.environ.get("WATCH_NAMESPACE", "models")
TICK = float(os.environ.get("TICK_SECONDS", "5"))
GROUP, VER, PLURAL = "gateway.networking.k8s.io", "v1", "httproutes"
A = "model-hosting/"   # annotation prefix

log = logging.getLogger("release-guard")
ROLLBACKS = Counter("release_guard_rollbacks_total", "Canaries rolled back", ["model"])
PROMOTIONS = Counter("release_guard_promotions_total", "Canaries that reached 100 %", ["model"])
WEIGHT = Gauge("release_guard_canary_weight", "Current canary traffic weight (%)", ["model"])

core: client.CoreV1Api
custom: client.CustomObjectsApi


def scrape(model: str) -> Snapshot:
    pods = core.list_namespaced_pod(NS, label_selector=f"serving.kserve.io/inferenceservice={model}-canary")
    total = Snapshot()
    for p in pods.items:
        if p.status.phase != "Running" or not p.status.pod_ip:
            continue
        try:
            total = total + parse(httpx.get(f"http://{p.status.pod_ip}:8080/metrics", timeout=3).text)
        except httpx.HTTPError as e:
            log.warning("scrape %s failed: %s", p.metadata.name, e)
    return total


def canary_ready(model: str) -> bool:
    pods = core.list_namespaced_pod(NS, label_selector=f"serving.kserve.io/inferenceservice={model}-canary")
    return any(c.type == "Ready" and c.status == "True"
               for p in pods.items for c in (p.status.conditions or []))


def event(cm, reason: str, message: str, kind: str = "Normal") -> None:
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    body = client.CoreV1Event(
        metadata=client.V1ObjectMeta(generate_name=f"{cm.metadata.name}-", namespace=NS),
        involved_object=client.V1ObjectReference(kind="ConfigMap", name=cm.metadata.name, namespace=NS,
                                                 uid=cm.metadata.uid, api_version="v1"),
        reason=reason, message=message, type=kind, first_timestamp=now, last_timestamp=now,
        source=client.V1EventSource(component="release-guard"))
    try:
        core.create_namespaced_event(NS, body)
    except ApiException as e:
        log.warning("event failed: %s", e.reason)


def route_body(cm, spec: dict, weight: int, state: dict) -> dict:
    model = spec["model"]
    backends = [{"name": f"{model}-predictor", "port": 80, "weight": 100 - weight}]
    if spec.get("canary_version"):
        backends.append({"name": f"{model}-canary-predictor", "port": 80, "weight": weight})
    return {
        "apiVersion": f"{GROUP}/{VER}", "kind": "HTTPRoute",
        "metadata": {
            "name": f"{model}-release", "namespace": NS,
            "labels": {"app.kubernetes.io/managed-by": "release-guard"},
            "annotations": {A + k: str(v) for k, v in state.items()},
            "ownerReferences": [{"apiVersion": "v1", "kind": "ConfigMap", "name": cm.metadata.name,
                                 "uid": cm.metadata.uid, "controller": True}],
        },
        "spec": {
            "parentRefs": [{"name": "kserve-ingress-gateway", "namespace": "kserve"}],
            "hostnames": [f"{model}.example.com"],
            "rules": [{"matches": [{"path": {"type": "PathPrefix", "value": "/"}}], "backendRefs": backends}],
        },
    }


def apply(cm, spec, weight, state) -> None:
    body = route_body(cm, spec, weight, state)
    name = body["metadata"]["name"]
    try:
        current = custom.get_namespaced_custom_object(GROUP, VER, NS, PLURAL, name)
        body["metadata"]["resourceVersion"] = current["metadata"]["resourceVersion"]
        custom.replace_namespaced_custom_object(GROUP, VER, NS, PLURAL, name, body)
    except ApiException as e:
        if e.status != 404:
            raise
        custom.create_namespaced_custom_object(GROUP, VER, NS, PLURAL, body)
    WEIGHT.labels(spec["model"]).set(weight)


def reconcile(cm, scrapes: dict) -> None:
    spec = json.loads(cm.data["release.json"])
    model, canary = spec["model"], spec.get("canary_version")
    try:
        route = custom.get_namespaced_custom_object(GROUP, VER, NS, PLURAL, f"{model}-release")
        st = {k[len(A):]: v for k, v in (route["metadata"].get("annotations") or {}).items() if k.startswith(A)}
    except ApiException as e:
        if e.status != 404:
            raise
        st = {}

    if not canary:
        if st.get("state") != "stable":
            apply(cm, spec, 0, {"state": "stable", "stable-version": spec["stable_version"]})
            log.info("%s: stable only (v%s)", model, spec["stable_version"])
        return

    policy = Policy(steps=tuple(spec["steps"]), latency_p95_ms=spec["latency_p95_ms"],
                    max_error_rate=spec.get("max_error_rate", 0.01))
    if st.get("canary-version") != str(canary):
        # A new canary. Send it nothing until a pod is ready, or 10 % of requests would fail.
        if not canary_ready(model):
            if st.get("state") != "waiting":
                apply(cm, spec, 0, {"state": "waiting", "stable-version": spec["stable_version"],
                                    "reason": f"waiting for v{canary} to become ready"})
            return
        # Start at the first step, from a fresh baseline.
        scrapes[model] = scrape(model)
        state = {"state": "progressing", "canary-version": canary, "stable-version": spec["stable_version"],
                 "step": 0, "step-started": int(time.time()), "reason": "new canary"}
        apply(cm, spec, policy.steps[0], state)
        event(cm, "CanaryStarted", f"v{canary} at {policy.steps[0]} % of traffic")
        log.info("%s: canary v%s started at %s%%", model, canary, policy.steps[0])
        return
    if st.get("state") != "progressing":
        return   # promoted or rolled back: hold until the serving file changes

    step = int(st["step"])
    if time.time() - int(st["step-started"]) < spec["step_seconds"]:
        return
    now = scrape(model)
    verdict = judge(now - scrapes.get(model, Snapshot()), step, policy)
    weight = policy.steps[step]
    if verdict.action == "wait":
        return
    if verdict.action == "rollback":
        apply(cm, spec, 0, {**st, "state": "rolled-back", "reason": verdict.reason,
                            "decided-at": int(time.time())})
        ROLLBACKS.labels(model).inc()
        event(cm, "CanaryRolledBack", f"v{canary} at {weight} %: {verdict.reason}", "Warning")
        log.warning("%s: ROLLBACK v%s at %s%%: %s", model, canary, weight, verdict.reason)
        return
    scrapes[model] = now
    if verdict.action == "promote":
        apply(cm, spec, 100, {**st, "state": "promoted", "reason": verdict.reason, "decided-at": int(time.time())})
        PROMOTIONS.labels(model).inc()
        event(cm, "CanaryPromoted", f"v{canary} serves 100 %: {verdict.reason}. Make it the stable version in Git.")
        log.info("%s: v%s promoted to 100%% (%s)", model, canary, verdict.reason)
        return
    nxt = step + 1
    apply(cm, spec, policy.steps[nxt], {**st, "step": nxt, "step-started": int(time.time()), "reason": verdict.reason})
    event(cm, "CanaryAdvanced", f"v{canary} {weight} % -> {policy.steps[nxt]} %: {verdict.reason}")
    log.info("%s: v%s %s%% -> %s%% (%s)", model, canary, weight, policy.steps[nxt], verdict.reason)


def main() -> None:
    global core, custom
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config.load_incluster_config()
    core, custom = client.CoreV1Api(), client.CustomObjectsApi()
    start_http_server(9090)
    scrapes: dict[str, Snapshot] = {}
    log.info("watching release ConfigMaps in %s every %ss", NS, TICK)
    while True:
        for cm in core.list_namespaced_config_map(NS, label_selector="model-hosting/release=true").items:
            try:
                reconcile(cm, scrapes)
            except Exception:   # noqa: BLE001 - one bad model must not stop the others
                log.exception("reconcile %s failed", cm.metadata.name)
        time.sleep(TICK)


if __name__ == "__main__":
    main()
