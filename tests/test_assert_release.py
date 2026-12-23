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


def client(identities, prediction=0.5, status=200):
    """Each request is answered by the next (version, revision) in the list; the last one repeats."""
    seq = list(identities)

    def handle(request):
        version, revision = seq.pop(0) if len(seq) > 1 else seq[0]
        if request.method == "GET":
            return httpx.Response(status, json={"name": "m", "ready": True, "version": version, "revision": revision})
        return httpx.Response(status, json={"model_name": "m", "model_version": version, "revision": revision,
                                            "predictions": [prediction]})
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


def test_release_replaced_during_the_test_is_noticed():
    with pytest.raises(ar.WrongRelease):
        ar.test(client([(2, "abc"), (1, "old")]), WANT, CASE * 2)


def test_wrong_answers_and_errors_are_reported():
    assert "got [0.9]" in ar.test(client([(2, "abc")], prediction=0.9), WANT, CASE)[0]
    assert "status 500" in ar.test(client([(2, "abc")], status=500), WANT, CASE)[0]


def test_no_test_requests_is_not_a_pass():
    with pytest.raises(ValueError, match="without testing"):
        ar.test(client([(2, "abc")]), WANT, [])


def test_command_line(tmp_path, monkeypatch):
    f = tmp_path / "r.json"
    f.write_text(json.dumps(CASE))
    args = ["--url", "http://x", "--model", "m", "--version", "2", "--revision", "abc", "--requests", str(f), "--timeout", "0"]
    for who, prediction, code in (((2, "abc"), 0.5, 0), ((2, "abc"), 0.9, 1), ((1, "abc"), 0.5, 4)):
        c = client([who], prediction)
        monkeypatch.setattr(ar.httpx, "Client", lambda **k: c)
        assert ar.main(args) == code
        monkeypatch.undo()
