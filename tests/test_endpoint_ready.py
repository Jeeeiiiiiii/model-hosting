"""Ready means usable. The HTTPS tests use a real TLS server and real certificates."""
import base64
import copy
import datetime as dt
import http.server
import json
import ssl
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import endpoint_ready as er  # noqa: E402

HOST = "nb.example.com"
OURS = {"namespace": "gw", "name": "gw"}
OTHER = {"namespace": "gw", "name": "other"}
NOW = dt.datetime.now(dt.timezone.utc)


def issue(host, ca=None):
    """(certificate, key); signed by `ca`, or a new CA when there is none."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    b = (x509.CertificateBuilder().subject_name(name).issuer_name(ca[0].subject if ca else name).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(NOW - dt.timedelta(days=1))
         .not_valid_after(NOW + dt.timedelta(days=1))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), False)
         .add_extension(x509.BasicConstraints(ca=ca is None, path_length=None), True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key((ca[1] if ca else key).public_key()), False)
         .add_extension(x509.KeyUsage(True, False, False, False, False, ca is None, ca is None, False, False), True))
    return b.sign(ca[1] if ca else key, hashes.SHA256()), key


def pem(cert) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


class Lab:
    """A pretend cluster whose objects can change, in front of a real HTTPS server."""

    def __init__(self, tmp):
        self.tmp, self.status, self.promised = tmp, 200, 0
        self.ca = issue("Lab CA")
        (tmp / "ca.crt").write_bytes(pem(self.ca[0]))
        lab = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(lab.status)
                self.send_header("content-length", str(lab.promised))
                self.end_headers()

            def log_message(self, *_):
                pass

        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.serve(issue(HOST))                       # a stand-in certificate nobody trusts
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.handle_error = lambda *_: None
        self.server.socket = self.context.wrap_socket(self.server.socket, server_side=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.args = SimpleNamespace(host=HOST, path="/", deployment="ns/nb", route="ns/nb", gateway="gw/gw", certificate="gw/nb",
                                    address=f"127.0.0.1:{self.server.server_port}", ca=str(tmp / "ca.crt"))
        ok = lambda *kinds: [{"type": k, "status": "True", "observedGeneration": 1} for k in kinds]
        self.objects = {
            ("deployments", "ns/nb"): {"metadata": {"generation": 1}, "spec": {"replicas": 1}, "status": {
                "observedGeneration": 1, "replicas": 1, "updatedReplicas": 1, "availableReplicas": 1}},
            ("httproutes", "ns/nb"): {"metadata": {"generation": 1, "namespace": "ns"},
                                      "spec": {"hostnames": [HOST], "parentRefs": [dict(OURS)]},
                                      "status": {"parents": [{"parentRef": dict(OURS), "conditions": ok("Accepted", "ResolvedRefs")}]}},
            ("gateways", "gw/gw"): {"metadata": {"generation": 1}, "spec": {"listeners": [
                {"name": "web", "protocol": "HTTP"}, {"name": "tls", "protocol": "HTTPS", "hostname": "*.example.com"}]},
                "status": {"conditions": ok("Programmed"), "listeners": [
                    {"name": "tls", "conditions": ok("ResolvedRefs", "Programmed")}]}},
            ("certificates.cert-manager.io", "gw/nb"): {
                "metadata": {"generation": 1}, "spec": {"secretName": "nb-tls", "dnsNames": [HOST]}, "status": {"conditions": [
                    {"type": "Ready", "status": "False", "observedGeneration": 1, "message": "waiting for the issuer"}]}}}

    def serve(self, pair):
        f = self.tmp / "served.pem"
        f.write_bytes(pem(pair[0]) + pair[1].private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                           serialization.NoEncryption()))
        self.context.load_cert_chain(f)

    def issued(self, pair):
        """What cert-manager does: fill the secret, then mark the certificate ready."""
        self.objects["secrets", "gw/nb-tls"] = {"data": {"tls.crt": base64.b64encode(pem(pair[0])).decode()}}
        self.objects["certificates.cert-manager.io", "gw/nb"]["status"] = {
            "notAfter": (NOW + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "conditions": [{"type": "Ready", "status": "True", "observedGeneration": 1}]}

    def waiting(self):
        return {p.name: p.detail for p in er.assess(lambda *k: self.objects.get(k), self.args) if not p.ok}


@pytest.fixture
def lab(tmp_path):
    lab = Lab(tmp_path)
    yield lab
    lab.server.shutdown()
    lab.server.server_close()


@pytest.fixture
def ready(lab):
    pair = issue(HOST, lab.ca)
    lab.issued(pair)
    lab.serve(pair)
    assert lab.waiting() == {}
    return lab


def test_running_pod_with_a_pending_certificate_is_not_ready(lab):
    w = lab.waiting()
    assert set(w) == {"certificate", "request"}
    assert "waiting for the issuer" in w["certificate"] and "isn't trusted" in w["request"]


def test_becomes_ready_by_itself_once_the_certificate_arrives(lab):
    pair, said, calls = issue(HOST, lab.ca), [], []

    def check():
        calls.append(1)
        if len(calls) == 3:
            lab.issued(pair)
        if len(calls) == 5:
            lab.serve(pair)
        return er.assess(lambda *k: lab.objects.get(k), lab.args)

    assert er.watch(check, timeout=20, interval=0, say=said.append)
    assert len(said) == 3 and "certificate: Ready is False" in said[0] and "certificate:" not in said[1] and said[2] == "READY"


def test_replaced_certificate_is_not_ready_until_the_gateway_serves_it(ready):
    new = issue(HOST, ready.ca)
    ready.issued(new)
    assert ready.waiting() == {"request": "the gateway still serves a different certificate than the one in the secret"}
    ready.serve(new)
    assert ready.waiting() == {}


CERT, ROUTE, DEPLOY, GATE = (("certificates.cert-manager.io", "gw/nb"), ("httproutes", "ns/nb"), ("deployments", "ns/nb"),
                             ("gateways", "gw/gw"))


@pytest.mark.parametrize("key,change,part,why", [
    (DEPLOY, lambda o: o["status"].update(availableReplicas=0), "deployment", "0 available"),
    (DEPLOY, lambda o: o["status"].update(replicas=2), "deployment", "2 in total"),
    (DEPLOY, lambda o: o["metadata"].update(generation=2), "deployment", "picked up"),
    (DEPLOY, lambda o: o["spec"].update(replicas=0), "deployment", "scaled to zero"),
    (ROUTE, lambda o: o["status"].update(parents=[]), "route", "hasn't accepted"),
    (DEPLOY, lambda o: o["status"].update(updatedReplicas=0), "deployment", "0 of 1 pods updated"),
    (ROUTE, lambda o: o["status"]["parents"][0]["conditions"].pop(0), "route", "Accepted not reported"),
    (ROUTE, lambda o: o["status"]["parents"][0]["conditions"].append({"type": "PartiallyInvalid", "status": "True", "message": "rule 2"}), "route", "rule 2"),
    (ROUTE, lambda o: (o["spec"].update(parentRefs=[OTHER]), o["status"]["parents"][0].update(parentRef=OTHER)), "route", "isn't attached"),
    (ROUTE, lambda o: (o["spec"]["parentRefs"].append(OTHER), o["status"]["parents"][0].update(parentRef=OTHER)), "route", "hasn't accepted"),
    (GATE, lambda o: o["spec"]["listeners"].pop(), "gateway", "no HTTPS listener"),
    (GATE, lambda o: o["status"]["listeners"][0]["conditions"][0].update(status="False", message="no such secret"), "gateway", "no such secret"),
    (ROUTE, lambda o: o["status"]["parents"][0]["conditions"][1].update(status="False", message="no such Service"), "route", "no such Service"),
    (ROUTE, lambda o: o["metadata"].update(generation=2), "route", "older version"),
    (ROUTE, lambda o: o["spec"].update(hostnames=["other.example.com"]), "route", "doesn't serve"),
    (GATE, lambda o: o["status"].clear(), "gateway", "Programmed not reported"),
    (CERT, lambda o: o["status"].update(notAfter="2020-01-01T00:00:00Z"), "certificate", "expired"),
    (CERT, lambda o: o["metadata"].update(generation=2), "certificate", "older version"),
    (CERT, lambda o: o["spec"].update(dnsNames=["other.example.com"]), "certificate", "doesn't cover"),
    (CERT, lambda o: o["spec"].update(secretName="gone"), "certificate", "secret is missing")])
def test_each_problem_names_its_part(ready, key, change, part, why):
    change(ready.objects[key])
    w = ready.waiting()
    assert set(w) == {part} and why in w[part]


@pytest.mark.parametrize("key", [DEPLOY, ROUTE, GATE, CERT])
def test_missing_objects_are_named(ready, key):
    del ready.objects[key]
    assert list(ready.waiting().values()) == ["not found"]


def test_an_error_page_or_no_answer_is_not_ready(ready):
    ready.status = 503
    assert ready.waiting() == {"request": "/ answered 503"}
    ready.status = 302
    assert ready.waiting() == {"request": "/ answered 302"}
    ready.status, ready.promised = 200, 1000
    assert "IncompleteRead" in ready.waiting()["request"]
    ready.args.address = "127.0.0.1:1"
    assert "no answer over HTTPS" in ready.waiting()["request"]


def test_wildcards_mean_different_things_to_routes_and_certificates():
    for f in (er.in_route, er.in_certificate):
        assert f("a.example.com", "*.example.com") and not f("example.com", "*.example.com")
    assert er.in_route("a.b.example.com", "*.example.com") and not er.in_certificate("a.b.example.com", "*.example.com")


def test_another_gateways_opinion_and_missing_hostnames_do_not_matter(ready):
    r = ready.objects[ROUTE]
    r["spec"]["parentRefs"].append(OTHER)
    r["status"]["parents"].insert(0, {"parentRef": OTHER, "conditions": [{"type": "Accepted", "status": "False"}]})
    del r["spec"]["hostnames"]
    assert ready.waiting() == {}


def test_trusted_certificate_for_another_name_is_not_ready(ready):
    ready.serve(issue("other.example.com", ready.ca))
    assert "isn't trusted" in ready.waiting()["request"]


def test_one_gateway_pod_with_the_old_certificate_is_not_ready(monkeypatch):
    seen = iter([True, True, False, True, True])
    monkeypatch.setattr(er, "request", lambda *a: er.Part("request", next(seen), "x"))
    assert not er.requests().ok


def test_things_being_deleted_and_broken_secrets(ready):
    ready.objects["secrets", "gw/nb-tls"]["data"]["tls.crt"] = base64.b64encode(b"nonsense").decode()
    assert ready.waiting() == {"request": "the secret's tls.crt isn't a certificate"}
    ready.objects[ROUTE]["metadata"]["deletionTimestamp"] = "x"
    assert ready.waiting()["route"] == "not found"


def test_waiting_survives_a_cluster_that_cannot_be_read_for_a_moment():
    answers = iter([er.CantRead("TLS handshake timeout"), [er.Part("x", True, "ok")]])

    def check():
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a
    said = []
    assert er.watch(check, timeout=10, interval=0, say=said.append)
    assert said == ["UNKNOWN: TLS handshake timeout", "READY"]
    assert er.watch(lambda: [er.Part("x", False, "no")], timeout=0, say=said.append) is False


def test_command_line(ready, monkeypatch, capsys):
    a = ready.args
    args = ["--kubeconfig", "k", *(x for n in ("host", "deployment", "route", "gateway", "certificate", "address", "ca")
                                   for x in (f"--{n}", getattr(a, n)))]
    broken = []

    def kubectl(cmd, **kw):
        assert kw["encoding"] == "utf-8" and kw["timeout"]
        if broken:
            return SimpleNamespace(returncode=1, stdout="", stderr=broken[0])
        o = ready.objects.get((cmd[6], f"{cmd[4]}/{cmd[7]}"))
        return SimpleNamespace(returncode=0 if o else 1, stdout=json.dumps(o), stderr="Error (NotFound): x")
    monkeypatch.setattr(er.subprocess, "run", kubectl)
    assert er.main(args) == 0
    saved = ready.objects.pop(ROUTE)
    assert er.main(args) == 1 and "route: not found" in capsys.readouterr().out
    ready.objects[ROUTE] = saved
    broken.append("Forbidden")
    assert er.main(args) == 2 and "Forbidden" in capsys.readouterr().err
    for name, bad in (("--route", "nb"), ("--address", "localhost"), ("--ca", "nope.crt")):
        with pytest.raises(SystemExit) as e:
            er.main([*args, name, bad])
        assert e.value.code == 2
