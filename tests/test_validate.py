import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import validate  # noqa: E402

GOOD_PATH = Path("serving/credit-default.yaml")
GOOD = yaml.safe_load((Path(__file__).resolve().parent.parent / GOOD_PATH).read_text())


def test_the_real_file_is_valid():
    assert validate.problems(GOOD_PATH, GOOD) == []


def test_unknown_keys_are_rejected():
    assert any("gpu" in p for p in validate.problems(GOOD_PATH, {**GOOD, "gpu": 1}))


def test_missing_latency_target_is_rejected():
    data = {k: v for k, v in GOOD.items() if k != "latency_p95_ms"}
    assert any("latency_p95_ms" in p for p in validate.problems(GOOD_PATH, data))


def test_min_above_max_is_rejected():
    assert "replicas.min is larger than replicas.max" in validate.problems(
        GOOD_PATH, {**GOOD, "replicas": {"min": 3, "max": 1}})


def test_file_name_must_match_model():
    assert any("file name" in p for p in validate.problems(Path("serving/other.yaml"), GOOD))


def test_oversized_resources_are_rejected():
    assert validate.problems(GOOD_PATH, {**GOOD, "resources": {"cpu": "16", "memory": "64Gi"}})


def test_registry_must_say_the_gate_passed():
    blocked = lambda name, version: {"gate.result": "fail"}  # noqa: E731
    assert any("gate result 'fail'" in p for p in validate.problems(GOOD_PATH, GOOD, blocked))


def test_review_needs_every_flag_acknowledged():
    flagged = {"gate.result": "review", "gate.flags": "edu=x;age=y"}
    assert not validate.servable(flagged)[0]
    assert not validate.servable({**flagged, "review.acknowledged": "edu=x"})[0]
    assert validate.servable({**flagged, "review.acknowledged": "age=y;edu=x"})[0]


def test_unknown_version_is_rejected():
    def missing(name, version):
        raise LookupError(version)
    assert any("not found" in p for p in validate.problems(GOOD_PATH, GOOD, missing))


def test_canary_must_be_a_different_version():
    assert "canary.version is the same as version" in validate.problems(GOOD_PATH, {**GOOD, "canary": {"version": GOOD["version"]}})


def test_canary_must_also_have_passed_the_gate():
    tags = lambda name, version: {"gate.result": "pass" if version == GOOD["version"] else "fail"}  # noqa: E731
    issues = validate.problems(GOOD_PATH, {**GOOD, "canary": {"version": 3}}, tags)
    assert any("v3: gate result 'fail'" in p for p in issues)


def test_schedule_must_be_a_valid_daytime_window():
    ok = {"days": "mon-fri", "start": "08:00", "end": "20:00", "timezone": "Asia/Manila"}
    assert validate.problems(GOOD_PATH, {**GOOD, "schedule": ok}) == []
    assert validate.problems(GOOD_PATH, {**GOOD, "schedule": {**ok, "start": "21:00"}})
    assert validate.problems(GOOD_PATH, {**GOOD, "schedule": {**ok, "start": "8am"}})
