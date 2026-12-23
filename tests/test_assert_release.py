"""The release check, against a fake server that can change who it is."""
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import assert_release as ar  # noqa: E402

WANT = {"model": "m", "version": 2, "revision": "abc"}
CASE = [{"instances": [{}], "expected": [0.5]}]


def client(identities, prediction=0.5, status=200, ready=True, name="m"):
    """Each request is answered by the next (version, revision) in the list; the last one repeats."""
    seq = list(identities)

    def handle(request):
        version, revision = seq.pop(0) if len(seq) > 1 else seq[0]
        if request.method == "GET":
            return httpx.Response(200, json={"name": name, "ready": ready, "version": version, "revision": revision})
        if not isinstance(prediction, float):
            return httpx.Response(200, content=prediction)
        return httpx.Response(status, json={"model_name": name, "model_version": version, "revision": revision,
                                            "predictions": [prediction]} if prediction == prediction else None,
                              content=None if prediction == prediction else json.dumps(
                                  {"model_name": name, "model_version": version, "revision": revision, "predictions": [prediction]}))
    return httpx.Client(transport=httpx.MockTransport(handle), base_url="http://x")


def test_right_release_and_answers():
    c = client([(2, "abc")])
    ar.wait_for(c, WANT, 0)
    assert ar.test(c, WANT, CASE) == []


@pytest.mark.parametrize("who,field", [((1, "abc"), "version 2"), ((2, "old"), "revision 'abc'"), ((2, None), "revision 'abc'")])
def test_old_model_or_old_image_is_refused(who, field):
    with pytest.raises(ar.WrongRelease, match=field):
        ar.wait_for(client([who]), WANT, 0)


def test_waits_until_the_new_release_takes_over(monkeypatch):
    monkeypatch.setattr(ar.time, "sleep", lambda s: None)
    ar.wait_for(client([(1, "old"), (1, "old"), (2, "abc")]), WANT, 5)


@pytest.mark.parametrize("other", [(1, "abc"), (2, "old")])
@pytest.mark.parametrize("status", [200, 400])
def test_release_replaced_during_the_test_is_noticed(other, status):
    with pytest.raises(ar.WrongRelease):
        ar.test(client([(2, "abc"), other], status=status), WANT, CASE * 2)


def test_not_ready_and_other_models_are_refused():
    for c, why in ((client([(2, "abc")], ready=False), "isn't ready"), (client([(2, "abc")], name="x"), "expected model")):
        with pytest.raises(ar.WrongRelease, match=why):
            ar.wait_for(c, WANT, 0)


@pytest.mark.parametrize("prediction", [float("nan"), 0.6])
def test_nan_and_wrong_length_are_wrong_answers(prediction):
    assert ar.test(client([(2, "abc")], prediction=prediction), WANT, CASE)
    assert ar.test(client([(2, "abc")]), WANT, [{"instances": [{}, {}], "expected": [0.5, 0.5]}])


@pytest.mark.parametrize("content", ["<html>", "[]", "{}"])
def test_an_answer_from_something_else_is_the_wrong_release(content):
    with pytest.raises(ar.WrongRelease):
        ar.test(client([(2, "abc")], prediction=content), WANT, CASE)


def test_wrong_answers_and_errors_are_reported():
    assert "got [0.9]" in ar.test(client([(2, "abc")], prediction=0.9), WANT, CASE)[0]
    assert "status 500" in ar.test(client([(2, "abc")], status=500), WANT, CASE)[0]


@pytest.mark.parametrize("text", ["[]", "{", "{}", '[{"instances": [{}]}]', '[{"instances": [{}], "expected": []}]',
                                  '[{"instances": [{}], "expected": [NaN]}]', '[{"instances": [{}], "expected": ["1"]}]'])
def test_requests_that_test_nothing_are_a_setup_error(tmp_path, text, capsys):
    f = tmp_path / "r.json"
    f.write_text(text)
    assert ar.main(["--url", "http://x", "--model", "m", "--version", "2", "--revision", "abc", "--requests", str(f)]) == 2
    assert "WRONG SETUP" in capsys.readouterr().out


@pytest.mark.parametrize("revision", ["", " ", "unknown", "abc-dirty"])
def test_revisions_that_do_not_identify_a_commit_are_refused(tmp_path, revision):
    f = tmp_path / "r.json"
    f.write_text(json.dumps(CASE))
    assert ar.main(["--url", "http://x", "--model", "m", "--version", "2", "--revision", revision, "--requests", str(f)]) == 2


def test_candidate_that_stops_answering_mid_test(tmp_path, monkeypatch):
    f = tmp_path / "r.json"
    f.write_text(json.dumps(CASE))

    def handle(request):
        if request.method == "POST":
            raise httpx.ConnectError("gone")
        return httpx.Response(200, json={"name": "m", "ready": True, "version": 2, "revision": "abc"})
    c = httpx.Client(transport=httpx.MockTransport(handle), base_url="http://x")
    monkeypatch.setattr(ar.httpx, "Client", lambda **k: c)
    assert ar.main(["--url", "http://x", "--model", "m", "--version", "2", "--revision", "abc", "--requests", str(f)]) == 4


def test_command_line(tmp_path, monkeypatch):
    f = tmp_path / "r.json"
    f.write_text(json.dumps(CASE))
    args = ["--url", "http://x", "--model", "m", "--version", "2", "--revision", "abc", "--requests", str(f), "--timeout", "0"]
    for who, prediction, code in (((2, "abc"), 0.5, 0), ((2, "abc"), 0.9, 1), ((1, "abc"), 0.5, 4)):
        c = client([who], prediction)
        monkeypatch.setattr(ar.httpx, "Client", lambda **k: c)
        assert ar.main(args) == code
        monkeypatch.undo()
