"""A small model server for MLflow scikit-learn models, speaking KServe's V1 protocol.

One process serves one exact model version (MODEL_NAME + MODEL_VERSION), loaded from the
MLflow registry at startup. The version is pinned in Git (serving/<model>.yaml), so what runs
is always what was reviewed; it never follows an alias on its own.

    GET  /v1/models/{name}            readiness, plus which version is loaded
    POST /v1/models/{name}:predict    {"instances": [{feature: value, ...}, ...]}
    GET  /metrics                     Prometheus: request latency, predictions, errors
"""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager

import pandas as pd
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

NAME = os.environ.get("MODEL_NAME", "")
VERSION = os.environ.get("MODEL_VERSION", "")
# The commit the image was built from, set at build time. (Not a full identity: base image and libraries can differ.)
REVISION = os.environ.get("IMAGE_REVISION", "unknown")
# Optional: a fixed extra delay per request, to rehearse a slow release (scenarios only).
EXTRA_LATENCY_MS = float(os.environ.get("EXTRA_LATENCY_MS", "0"))

LATENCY = Histogram("model_request_seconds", "Predict request latency", ["model", "version"],
                    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5))
PREDICTIONS = Counter("model_predictions_total", "Rows scored", ["model", "version"])
ERRORS = Counter("model_errors_total", "Requests that failed", ["model", "version", "reason"])
LOADED = Gauge("model_loaded_version", "Model version currently loaded", ["model"])

state: dict = {}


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


def load() -> None:
    import mlflow
    from mlflow import MlflowClient

    if not NAME or not VERSION:
        raise RuntimeError("MODEL_NAME and MODEL_VERSION are required")
    client = MlflowClient()
    mv = client.get_model_version(NAME, VERSION)
    tags = dict(mv.tags)
    ok, why = servable(tags)
    if not ok:
        # Defence in depth: CI should already have rejected a serving file pinning this version.
        raise RuntimeError(f"{NAME} v{VERSION}: {why}; refusing to serve it")
    state.update(
        model=mlflow.sklearn.load_model(f"models:/{NAME}/{VERSION}"),
        features=tags["features"].split(","),
        threshold=float(tags.get("decision_threshold", 0.5)),
        tags=tags,
    )
    LOADED.labels(NAME).set(int(VERSION))


@asynccontextmanager
async def lifespan(_: FastAPI):
    load()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None)


@app.get("/v1/models/{name}")
def ready(name: str):
    if name != NAME:
        raise HTTPException(404, f"model {name} not served here")
    return {"name": NAME, "ready": "model" in state, "version": int(VERSION), "revision": REVISION,
            "algo": state["tags"].get("algo"), "feature_set": state["tags"].get("feature_set")}


@app.post("/v1/models/{name}:predict")
async def predict(name: str, request: Request):
    start = time.perf_counter()
    labels = (NAME, VERSION)
    try:
        if name != NAME:
            ERRORS.labels(*labels, "unknown_model").inc()
            raise HTTPException(404, f"model {name} not served here")
        body = await request.json()
        rows = body.get("instances")
        if not isinstance(rows, list) or not rows:
            ERRORS.labels(*labels, "bad_request").inc()
            raise HTTPException(400, "body must be {\"instances\": [ {feature: value, ...}, ... ]}")
        df = pd.DataFrame(rows)
        missing = [f for f in state["features"] if f not in df.columns]
        if missing:
            ERRORS.labels(*labels, "missing_features").inc()
            raise HTTPException(400, f"missing features: {', '.join(missing)}")
        if EXTRA_LATENCY_MS:
            time.sleep(EXTRA_LATENCY_MS / 1000)
        try:
            scores = state["model"].predict_proba(df[state["features"]])[:, 1]
        except Exception:
            ERRORS.labels(*labels, "internal").inc()
            raise
        PREDICTIONS.labels(*labels).inc(len(rows))
        return {
            "model_name": NAME,
            "model_version": int(VERSION),
            "revision": REVISION,
            "predictions": [round(float(s), 6) for s in scores],
            "decisions": ["review" if s >= state["threshold"] else "approve" for s in scores],
        }
    finally:
        LATENCY.labels(*labels).observe(time.perf_counter() - start)


@app.get("/metrics")
def metrics():
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)
