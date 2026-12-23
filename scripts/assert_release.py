"""Is the thing being tested the thing that was just built?

When a new pod crashes, Kubernetes keeps the old one serving. A test that calls the shared address then
passes against the old version. This checks who answers before testing and with every test request.

    python scripts/assert_release.py --url http://candidate... --model credit-default --version 2 \
        --revision <commit> --requests tests.json
tests.json: [{"instances": [...], "expected": [0.12, ...]}, ...]
Exit codes: 0 right release and right answers, 1 wrong answers, 2 the check itself was set up wrong,
4 not the expected release, or nobody can tell.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import httpx

WRONG_ANSWER, WRONG_SETUP, WRONG_RELEASE = 1, 2, 4


class WrongRelease(Exception):
    pass


def load_cases(path: Path) -> list[dict]:
    """The test requests. Raises ValueError for anything that couldn't fail, or couldn't run."""
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("no test requests: that would pass without testing anything")
    for i, c in enumerate(cases):
        if not isinstance(c, dict) or not c.get("instances") or not c.get("expected") or not all(
                type(x) in (int, float) and math.isfinite(x) for x in c["expected"]):
            raise ValueError(f"request {i} needs `instances` and `expected` scores")
    return cases


def check_revision(revision: str) -> None:
    """Two different builds can both be called "<commit>-dirty" or "unknown", so those names prove nothing."""
    if not revision.strip() or revision == "unknown" or revision.endswith("-dirty"):
        raise ValueError(f"revision {revision!r} doesn't identify one commit; build from committed code")


def who(body) -> dict:
    """The identity in an answer from either address."""
    if not isinstance(body, dict):
        return {}
    return {"model": body.get("model_name", body.get("name")), "version": body.get("model_version", body.get("version")),
            "revision": body.get("revision")}


def check_identity(got: dict, want: dict) -> None:
    for field in ("model", "version", "revision"):
        if got.get(field) != want[field]:
            raise WrongRelease(f"expected {field} {want[field]!r}, but {got.get(field)!r} answered")


def wait_for(client: httpx.Client, want: dict, timeout: float) -> None:
    """Wait for the expected release. The last answer seen explains a timeout."""
    end, last = time.monotonic() + timeout, "nothing answered"
    while True:
        try:
            r = client.get(f"/v1/models/{want['model']}")
            if r.status_code == 200:
                body = r.json()
                check_identity(who(body), want)
                if body.get("ready") is True:
                    return
                last = "it isn't ready"
            else:
                last = f"status {r.status_code}"
        except httpx.TransportError as e:
            last = f"no connection ({type(e).__name__})"
        except (WrongRelease, ValueError) as e:
            last = str(e)
        if time.monotonic() >= end:
            raise WrongRelease(f"not the expected release after {timeout:g} s: {last}")
        time.sleep(0.5)


def test(client: httpx.Client, want: dict, cases: list[dict], tolerance: float = 1e-5) -> list[str]:
    """Wrong answers. Raises WrongRelease as soon as another release answers, e.g. when a pod is replaced mid-test."""
    wrong = []
    for i, case in enumerate(cases):
        r = client.post(f"/v1/models/{want['model']}:predict", json={"instances": case["instances"]})
        if r.status_code != 200:                 # an error doesn't say who sent it, so ask
            wait_for(client, want, 0)
            wrong.append(f"request {i}: status {r.status_code}")
            continue
        try:
            body = r.json()
        except ValueError:
            raise WrongRelease(f"request {i}: the answer isn't from a model server") from None
        check_identity(who(body), want)
        got = body.get("predictions")
        # `not <=` instead of `>`: a comparison with NaN is always false, and NaN must not pass.
        if (not isinstance(got, list) or len(got) != len(case["expected"])
                or any(type(a) not in (int, float) or not abs(a - b) <= tolerance for a, b in zip(got, case["expected"]))):
            wrong.append(f"request {i}: expected {case['expected']}, got {got}")
    return wrong


test.__test__ = False      # not a pytest test


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True, help="the candidate's own address, not the shared one")
    p.add_argument("--host", help="Host header, when going through the Gateway")
    p.add_argument("--model", required=True)
    p.add_argument("--version", type=int, required=True)
    p.add_argument("--revision", required=True)
    p.add_argument("--requests", type=Path, required=True)
    p.add_argument("--timeout", type=float, default=120)
    a = p.parse_args(argv)
    try:
        check_revision(a.revision)
        cases = load_cases(a.requests)
    except (OSError, ValueError) as e:
        print(f"WRONG SETUP: {e}")
        return WRONG_SETUP
    want = {"model": a.model, "version": a.version, "revision": a.revision}
    with httpx.Client(base_url=a.url, headers={"Host": a.host} if a.host else {}, timeout=10) as client:
        try:
            wait_for(client, want, a.timeout)
            wrong = test(client, want, cases)
        except WrongRelease as e:
            print(f"WRONG RELEASE: {e}")
            return WRONG_RELEASE
        except httpx.TransportError as e:
            print(f"WRONG RELEASE: the candidate stopped answering during the test ({type(e).__name__})")
            return WRONG_RELEASE
    print("\n".join(["WRONG ANSWERS:", *wrong]) if wrong else f"OK: {a.model} v{a.version}, revision {a.revision}")
    return WRONG_ANSWER if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
