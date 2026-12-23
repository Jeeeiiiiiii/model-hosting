"""Every dollar billed ends up with a team, or the report says it's incomplete."""
import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

LLM = Path(__file__).resolve().parent.parent / "llm-gateway"
sys.path.insert(0, str(LLM))
from cost_report import markdown, main, read_log, reconcile  # noqa: E402

HOSTED, LOCAL = "hosted-stand-in", "qwen2.5:0.5b"
PRICES = {HOSTED: {"input": 3, "output": 15}, LOCAL: {"input": 1, "output": 1, "self_hosted": True}}
CALL = Decimal("0.0045")      # 1000 in + 100 out at the hosted price
LOCAL_CALL = Decimal("0.0011")


def req(rid, team="fraud", model=HOSTED, attempts=1, status=200, tin=1000, tout=100):
    return {"request_id": rid, "team": team, "model": model, "attempts": attempts, "status": status,
            "input_tokens": tin, "output_tokens": tout}


def bill(rid, tin=1000, tout=100):
    return {"request_id": rid, "model": HOSTED, "input_tokens": tin, "output_tokens": tout}


def test_normal_calls_have_nothing_hidden():
    r = reconcile([req("a"), req("b", team="risk")], [bill("a"), bill("b")], PRICES)
    assert not r.problems and r.teams["fraud"].billed == CALL and r.teams["fraud"].hidden == 0


def test_late_provider_is_charged_to_the_team_that_asked():
    r = reconcile([req("a", model=LOCAL, attempts=2)], [bill("a")], PRICES)
    t = r.teams["fraud"]
    assert (t.requests, t.attempts) == (1, 2)          # one user request, two attempts
    assert t.counted == LOCAL_CALL and t.hidden == CALL and t.billed == LOCAL_CALL + CALL
    assert not r.problems


def test_provider_that_failed_without_billing_costs_nothing_extra():
    r = reconcile([req("a", model=LOCAL, attempts=2)], [], PRICES)
    assert r.teams["fraud"].hidden == 0 and not r.problems


def test_user_got_an_error_but_we_were_billed():
    r = reconcile([req("a", model=None, attempts=2, status=504, tin=None, tout=None)], [bill("a")], PRICES)
    t = r.teams["fraud"]
    assert t.failed == 1 and t.counted == 0 and t.hidden == CALL and not r.problems


def test_two_billed_attempts_for_one_answer():
    r = reconcile([req("a", attempts=2)], [bill("a"), bill("a")], PRICES)
    assert r.teams["fraud"].hidden == CALL


def test_refused_requests_cost_nothing():
    r = reconcile([req("a", team=None, model=None, attempts=0, status=401, tin=None, tout=None)], [], PRICES)
    assert r.teams == {} and r.total == 0 and not r.problems


@pytest.mark.parametrize("log,usage,problem", [
    ([], [bill("x")], "no record of"),
    ([req("a")], [bill("a"), bill(None)], "no record of"),
    ([req("a")], [], "without matching usage"),
    ([req("a")], [bill("a", tin=999)], "disagree on tokens"),
    ([req("a"), req("a")], [bill("a")], "logged twice"),
    ([req("a", team=None)], [bill("a")], "without a team"),
    ([req("a", tin=None)], [bill("a")], "without matching usage"),
])
def test_anything_that_does_not_match_makes_it_incomplete(log, usage, problem):
    r = reconcile(log, usage, PRICES)
    assert any(problem in p for p in r.problems)
    assert "INCOMPLETE" in markdown(r)
    assert r.total == sum(Decimal(u["input_tokens"] * 3 + u["output_tokens"] * 15) / 1_000_000 for u in usage)


def test_missing_price_stops_the_report():
    with pytest.raises(ValueError, match="no price for: new-model"):
        reconcile([req("a", model="new-model")], [], PRICES)


def test_envoy_lines_are_read_and_other_output_is_ignored(tmp_path, capsys):
    line = {"llm_cost_log": "1", "request_id": "a", "team": "fraud", "status": "200", "attempts": "2", "model": LOCAL,
            "input_tokens": "10", "output_tokens": 5}
    refused = line | {"request_id": "b", "status": 401, "attempts": 0, "team": None, "model": "-", "input_tokens": "-",
                      "output_tokens": None}
    text = "[info] starting\n" + json.dumps(line) + "\n" + json.dumps(refused) + "\n"
    rows = read_log(text)
    assert rows[0]["attempts"] == 2 and rows[1]["model"] is None and rows[1]["input_tokens"] is None
    (tmp_path / "log").write_text(text)
    (tmp_path / "usage").write_text(json.dumps({**bill("a"), "input_tokens": 10}) + "\n")
    assert main([tmp_path / "log", tmp_path / "usage", LLM / "prices.yaml"]) == 0
    assert "| fraud | 1 | 2 |" in capsys.readouterr().out


def test_gateway_logs_every_field_the_report_reads():
    docs = [d for d in yaml.safe_load_all((LLM / "gateway.yaml").read_text(encoding="utf-8")) if d]
    proxy = next(d for d in docs if d["kind"] == "EnvoyProxy")
    fields = proxy["spec"]["telemetry"]["accessLog"]["settings"][0]["format"]["json"]
    assert {"llm_cost_log", "request_id", "team", "status", "attempts", "model", "input_tokens", "output_tokens"} <= set(fields)
    route = next(d for d in docs if d["kind"] == "AIGatewayRoute")
    for c in route["spec"]["llmRequestCosts"][:2]:
        assert any(c["metadataKey"] in v for v in fields.values())


def test_stand_in_bills_for_a_late_answer_but_not_for_a_failed_one():
    spec = importlib.util.spec_from_file_location("mock_provider", LLM / "mock-provider" / "app.py")
    mock = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mock)
    ask = {"messages": [{"role": "user", "content": "two words"}]}
    with TestClient(mock.app) as c:
        for mode, n in (("http_500", 0), ("late", 1), ("normal", 2)):
            c.put("/admin/fault", json={"mode": mode, "seconds": 0.05})
            c.post("/v1/chat/completions", json=ask, headers={"x-request-id": mode})
            assert len(c.get("/admin/usage").json()) == n
        assert [u["request_id"] for u in c.get("/admin/usage").json()] == ["late", "normal"]
        assert c.delete("/admin/usage").json() == []
