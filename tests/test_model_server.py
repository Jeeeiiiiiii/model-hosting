"""The server's request handling, with a fake model (no MLflow)."""
import sys
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "model-server"))
import app as server  # noqa: E402


class Fake:
    def predict_proba(self, df):
        p = np.clip(df["PAY_0"].to_numpy() / 4 + 0.2, 0, 1)
        return np.c_[1 - p, p]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "NAME", "m")
    monkeypatch.setattr(server, "VERSION", "7")
    monkeypatch.setattr(server, "load", lambda: server.state.update(
        model=Fake(), features=["PAY_0", "LIMIT_BAL"], threshold=0.5, tags={"algo": "fake"}))
    with TestClient(server.app) as c:
        yield c


def test_predict_returns_scores_decisions_and_version(client):
    r = client.post("/v1/models/m:predict", json={"instances": [{"PAY_0": 2, "LIMIT_BAL": 1}, {"PAY_0": -1, "LIMIT_BAL": 1}]})
    assert r.status_code == 200
    body = r.json()
    assert body["model_version"] == 7
    assert body["decisions"] == ["review", "approve"]


def test_missing_features_are_a_400_not_a_500(client):
    r = client.post("/v1/models/m:predict", json={"instances": [{"PAY_0": 1}]})
    assert r.status_code == 400 and "LIMIT_BAL" in r.json()["detail"]


def test_wrong_model_name_is_a_404(client):
    assert client.post("/v1/models/other:predict", json={"instances": [{}]}).status_code == 404


def test_metrics_count_predictions(client):
    client.post("/v1/models/m:predict", json={"instances": [{"PAY_0": 0, "LIMIT_BAL": 1}] * 3})
    assert 'model_predictions_total{model="m",version="7"}' in client.get("/metrics").text


def test_refuses_a_version_that_failed_the_gate(monkeypatch):
    class Client:
        def get_model_version(self, name, version):
            return type("MV", (), {"tags": {"gate.result": "fail"}})()
    import mlflow
    monkeypatch.setattr(mlflow, "MlflowClient", Client)
    monkeypatch.setattr(server, "NAME", "m")
    monkeypatch.setattr(server, "VERSION", "3")
    with pytest.raises(RuntimeError, match="refusing to serve"):
        server.load()
