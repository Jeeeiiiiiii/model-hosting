"""Check serving/*.yaml before anything reaches the cluster. CI runs this on every pull request.

    python scripts/validate.py                 schema and consistency only
    python scripts/validate.py --registry      also ask MLflow: does the version exist and did it pass the gate?
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

REPO = Path(__file__).resolve().parent.parent
SCHEMA = json.loads((REPO / "schema" / "serving.schema.json").read_text())


def problems(path: Path, data: dict, registry=None) -> list[str]:
    out = [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}"
           for e in Draft202012Validator(SCHEMA).iter_errors(data)]
    if out:
        return out
    if data["model"] != path.stem:
        out.append(f"model '{data['model']}' must match the file name '{path.stem}'")
    if data["replicas"]["min"] > data["replicas"]["max"]:
        out.append("replicas.min is larger than replicas.max")
    sched = data.get("schedule")
    if sched and sched["start"] >= sched["end"]:
        out.append("schedule.start must be before schedule.end (windows across midnight aren't supported)")
    canary = (data.get("canary") or {}).get("version")
    if canary is not None and canary == data["version"]:
        out.append("canary.version is the same as version")
    if registry is not None:
        for v in [data["version"]] + ([canary] if canary else []):
            try:
                tags = registry(data["model"], v)
            except Exception as e:  # noqa: BLE001 - report any registry failure as a problem
                out.append(f"{data['model']} v{v} not found in the registry ({type(e).__name__})")
                continue
            ok, why = servable(tags)
            if not ok:
                out.append(f"{data['model']} v{v}: {why}; only versions released through Model Sign-off can be served")
    return out


def servable(tags: dict) -> tuple[bool, str]:
    """A version may be served if it passed the gate, or was flagged for review and every
    flagged group was acknowledged by name when it was approved."""
    result = tags.get("gate.result")
    if result == "pass":
        return True, "passed the gate"
    if result == "review":
        flagged = [f for f in tags.get("gate.flags", "").split(";") if f]
        acknowledged = set(f for f in tags.get("review.acknowledged", "").split(";") if f)
        missing = [f for f in flagged if f not in acknowledged]
        if not missing:
            return True, "flagged for review and acknowledged"
        return False, f"gate result 'review' and not acknowledged: {', '.join(missing)}"
    return False, f"gate result {result!r}"


def mlflow_tags(name: str, version: int) -> dict:
    from mlflow import MlflowClient
    return dict(MlflowClient().get_model_version(name, str(version)).tags)


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("files", nargs="*", type=Path)
    p.add_argument("--registry", action="store_true")
    a = p.parse_args(argv)
    files = a.files or sorted((REPO / "serving").glob("*.yaml"))
    bad = 0
    for f in files:
        issues = problems(f, yaml.safe_load(f.read_text(encoding="utf-8")) or {}, mlflow_tags if a.registry else None)
        print(f"{'OK  ' if not issues else 'FAIL'} {f.name}" + "".join(f"\n     - {i}" for i in issues))
        bad += bool(issues)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
