"""Can people actually use this endpoint yet? If not, what is it waiting for?

A running pod isn't a usable endpoint: the route may not be accepted, the certificate may not be issued, or the
gateway may still serve the old certificate after a renewal. This looks at each part separately and then
makes a real HTTPS request. "Ready" means every line is ok.

    python scripts/endpoint_ready.py --kubeconfig <kc> --host notebook.example.com --deployment models/nb \
        --route models/nb --gateway kserve/gw --certificate kserve/nb-tls --address 127.0.0.1:8443 --ca ca.crt --wait 300
Exit codes: 0 ready, 1 not ready, 2 the cluster couldn't be read, so we don't know.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import http.client
import json
import socket
import ssl
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


class CantRead(Exception):
    """The cluster didn't answer. That is not the same as "missing"."""


@dataclass(frozen=True)
class Part:
    name: str
    ok: bool
    detail: str


def _condition(conditions: list | None, kind: str, generation: int | None) -> tuple[bool, str]:
    """A condition counts only if it is True. One that says it describes an older version of the object doesn't."""
    c = next((c for c in conditions or [] if c.get("type") == kind), None)
    if c is None:
        return False, f"{kind} not reported yet"
    if c.get("observedGeneration", generation) != generation:
        return False, f"{kind} is about an older version of the object"
    if c.get("status") != "True":
        return False, f"{kind} is {c.get('status')}: {c.get('message') or c.get('reason') or 'no reason given'}"
    return True, kind


def _all(name: str, results: list[tuple[bool, str]]) -> Part:
    bad = [d for ok, d in results if not ok]
    return Part(name, not bad, "; ".join(bad) if bad else "ok")


def deployment(d: dict | None) -> Part:
    if d is None:
        return Part("deployment", False, "not found")
    s, want = d.get("status", {}), d["spec"].get("replicas", 1)
    if want == 0:
        return Part("deployment", False, "scaled to zero")
    if s.get("observedGeneration") != d["metadata"]["generation"]:
        return Part("deployment", False, "the latest change hasn't been picked up yet")
    if s.get("updatedReplicas", 0) < want or s.get("availableReplicas", 0) < want or s.get("replicas", 0) > want:
        return Part("deployment", False, f"{s.get('updatedReplicas', 0)} of {want} pods updated, "
                                         f"{s.get('availableReplicas', 0)} available, {s.get('replicas', 0)} in total")
    return Part("deployment", True, "ok")


def in_route(host: str, pattern: str) -> bool:
    """Gateway API: `*.example.com` also covers a.b.example.com."""
    return host.lower().endswith(pattern[1:].lower()) if pattern.startswith("*.") else host.lower() == pattern.lower()


def in_certificate(host: str, pattern: str) -> bool:
    """TLS: `*.example.com` covers one level only."""
    if pattern.startswith("*."):
        return "." in host and host.split(".", 1)[1].lower() == pattern[2:].lower()
    return host.lower() == pattern.lower()


def route(r: dict | None, host: str, gateway_ref: str) -> Part:
    """Only what `gateway_ref` says about the route counts; it may be attached to other gateways too."""
    if r is None:
        return Part("route", False, "not found")
    names = r["spec"].get("hostnames")           # optional: without it the route takes the listener's hostname
    if names and not any(in_route(host, h) for h in names):
        return Part("route", False, f"doesn't serve {host}")

    def ours(ref: dict) -> bool:
        return (ref.get("kind", "Gateway") == "Gateway"
                and f"{ref.get('namespace', r['metadata']['namespace'])}/{ref['name']}" == gateway_ref)

    if not any(ours(p) for p in r["spec"].get("parentRefs") or []):
        return Part("route", False, f"isn't attached to gateway {gateway_ref}")
    parents = [p for p in r.get("status", {}).get("parents") or [] if ours(p["parentRef"])]
    if not parents:
        return Part("route", False, f"gateway {gateway_ref} hasn't accepted it yet")
    gen = r["metadata"]["generation"]
    results = [_condition(p.get("conditions"), k, gen) for p in parents for k in ("Accepted", "ResolvedRefs")]
    results += [(False, f"part of it is ignored: {c.get('message')}") for p in parents for c in p.get("conditions") or []
                if c["type"] == "PartiallyInvalid" and c["status"] == "True"]
    return _all("route", results)


def gateway(g: dict | None, host: str) -> Part:
    if g is None:
        return Part("gateway", False, "not found")
    gen, status = g["metadata"]["generation"], g.get("status", {})
    names = [x["name"] for x in g["spec"].get("listeners", [])
             if x["protocol"] == "HTTPS" and (not x.get("hostname") or in_route(host, x["hostname"]))]
    if not names:
        return Part("gateway", False, f"has no HTTPS listener for {host}")
    states = {x["name"]: x.get("conditions") for x in status.get("listeners") or []}
    return _all("gateway", [_condition(status.get("conditions"), "Programmed", gen)]
                + [_condition(states.get(n), k, gen) for n in names for k in ("ResolvedRefs", "Programmed")])


def certificate(c: dict | None, secret: dict | None, host: str, now: dt.datetime) -> Part:
    if c is None:
        return Part("certificate", False, "not found")
    ok, detail = _condition(c.get("status", {}).get("conditions"), "Ready", c["metadata"]["generation"])
    if not ok:
        return Part("certificate", False, detail)
    if not any(in_certificate(host, n) for n in c["spec"].get("dnsNames", [])):
        return Part("certificate", False, f"doesn't cover {host}")
    until = c["status"].get("notAfter")
    if until and dt.datetime.fromisoformat(until.replace("Z", "+00:00")) <= now:
        return Part("certificate", False, f"expired on {until}")
    if not (secret or {}).get("data", {}).get("tls.crt"):
        return Part("certificate", False, "issued, but its secret is missing")
    return Part("certificate", True, "ok")


def request(host: str, path: str, address: tuple[str, int], ca: str | None, secret: dict | None) -> Part:
    """What a user would experience: trusted certificate, right name, and an answer. Also: is it the new certificate?"""
    try:
        context = ssl.create_default_context(cafile=ca)
        with socket.create_connection(address, timeout=5) as raw, context.wrap_socket(raw, server_hostname=host) as s:
            served = s.getpeercert(binary_form=True)
            s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
            r = http.client.HTTPResponse(s)
            r.begin()
            r.read()                             # an answer that is cut off is not an answer
    except ssl.SSLCertVerificationError as e:
        return Part("request", False, f"the certificate isn't trusted: {e.verify_message}")
    except (OSError, http.client.HTTPException) as e:
        return Part("request", False, f"no answer over HTTPS ({type(e).__name__})")
    if not 200 <= r.status < 300:
        return Part("request", False, f"{path} answered {r.status}")
    pem = (secret or {}).get("data", {}).get("tls.crt")
    if pem:
        try:
            first = base64.b64decode(pem).decode().split("-----END CERTIFICATE-----")[0] + "-----END CERTIFICATE-----\n"
            expected = ssl.PEM_cert_to_DER_cert(first[first.index("-----BEGIN"):])
        except ValueError:
            return Part("request", False, "the secret's tls.crt isn't a certificate")
        if expected != served:
            return Part("request", False, "the gateway still serves a different certificate than the one in the secret")
    return Part("request", True, "ok")


def requests(*args, connections: int = 5) -> Part:
    """Several fresh connections: one gateway pod may still serve the old certificate. A sample, not proof for every pod."""
    parts = [request(*args) for _ in range(connections)]
    return next((p for p in parts if not p.ok), parts[0])


def assess(read, a, now: dt.datetime | None = None) -> list[Part]:
    """`read(kind, "namespace/name")` returns the object or None. Every part is checked, so all reasons show at once."""
    def get(kind, ref):
        found = read(kind, ref)                  # something on its way out counts as gone
        return None if found and found.get("metadata", {}).get("deletionTimestamp") else found

    now = now or dt.datetime.now(dt.timezone.utc)
    cert = get("certificates.cert-manager.io", a.certificate)
    secret = get("secrets", f"{a.certificate.split('/')[0]}/{cert['spec']['secretName']}") if cert else None
    host, _, port = a.address.rpartition(":")
    return [deployment(get("deployments", a.deployment)), route(get("httproutes", a.route), a.host, a.gateway),
            gateway(get("gateways", a.gateway), a.host), certificate(cert, secret, a.host, now),
            requests(a.host, a.path, (host, int(port)), a.ca, secret)]


def watch(check, timeout: float, interval: float = 2, say=print) -> bool:
    """Print the state whenever it changes, until it is ready or the time is up. A cluster that can't be read for a
    moment doesn't end the wait; if it still can't at the end, CantRead is raised."""
    end, last = time.monotonic() + timeout, None
    while True:
        try:
            parts = check()
        except CantRead as e:
            if time.monotonic() >= end:
                raise
            if str(e) != last:
                say(f"UNKNOWN: {e}")
                last = str(e)
            time.sleep(interval)
            continue
        if parts != last:
            waiting = [f"{p.name}: {p.detail}" for p in parts if not p.ok]
            say("READY" if not waiting else "NOT READY, waiting for " + " | ".join(waiting))
            last = parts
        if all(p.ok for p in parts):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(interval)


def kubectl_get(kubeconfig: str):
    def get(kind: str, ref: str) -> dict | None:
        ns, name = ref.split("/")
        try:
            p = subprocess.run(["kubectl", "--kubeconfig", kubeconfig, "-n", ns, "get", kind, name, "-o", "json"],
                               capture_output=True, encoding="utf-8", errors="replace", timeout=20)
        except subprocess.TimeoutExpired:
            raise CantRead(f"{kind} {ref}: no answer in 20 s") from None
        if p.returncode == 0:
            return json.loads(p.stdout)
        if "NotFound" in p.stderr:
            return None
        raise CantRead(f"{kind} {ref}: {p.stderr.strip()}")
    return get


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    for name in ("kubeconfig", "host", "deployment", "route", "gateway", "certificate", "address"):
        p.add_argument(f"--{name}", required=True)
    p.add_argument("--path", default="/")
    p.add_argument("--ca", help="CA file, when the certificate isn't from a public one")
    p.add_argument("--wait", type=float, default=0)
    a = p.parse_args(argv)
    for name in ("deployment", "route", "gateway", "certificate"):
        if getattr(a, name).count("/") != 1:
            p.error(f"--{name} must be namespace/name")
    if not a.address.rpartition(":")[2].isdigit() or not a.address.rpartition(":")[0]:
        p.error("--address must be host:port")
    if a.ca and not Path(a.ca).is_file():
        p.error(f"--ca: {a.ca} doesn't exist")
    get = kubectl_get(a.kubeconfig)
    try:
        return 0 if watch(lambda: assess(get, a), a.wait) else 1
    except CantRead as e:
        print(f"UNKNOWN: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
