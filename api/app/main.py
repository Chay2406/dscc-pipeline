import os
import time
from typing import Literal

import joblib
from fastapi import FastAPI
from pydantic import BaseModel, Field

API_VERSION = "1.0.1"
MODEL_VERSION = os.getenv("MODEL_VERSION", "1.0.0")
MODEL_PATH = os.getenv("MODEL_PATH", f"model/model-{MODEL_VERSION}.joblib")
GIT_SHA = os.getenv("GIT_SHA", "local")

# Telemetry: only when the connection string is set (in Azure), never in tests.
if os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"):
    from azure.monitor.opentelemetry import configure_azure_monitor
    configure_azure_monitor()

t0 = time.perf_counter()
model = joblib.load(MODEL_PATH)
MODEL_LOAD_MS = round((time.perf_counter() - t0) * 1000, 1)

app = FastAPI(title="Churn API", version=API_VERSION)
STATS = {"calls": 0, "total_ms": 0.0}


class Customer(BaseModel):
    tenure: float = Field(ge=0, le=100)
    MonthlyCharges: float = Field(ge=0)
    TotalCharges: float = Field(ge=0)
    SeniorCitizen: Literal[0, 1]
    Contract: Literal["Month-to-month", "One year", "Two year"]
    InternetService: Literal["DSL", "Fiber optic", "No"]
    PaymentMethod: str
    PaperlessBilling: Literal["Yes", "No"]


class PredictRequest(BaseModel):
    records: list[Customer] = Field(min_length=1, max_length=1000)


@app.get("/health")
def health():
    return {"status": "ok", "model_load_ms": MODEL_LOAD_MS}


@app.get("/version")
def version():
    return {"api_version": API_VERSION, "model_version": MODEL_VERSION, "git_sha": GIT_SHA}


@app.post("/predict")
def predict(req: PredictRequest):
    start = time.perf_counter()
    rows = [r.model_dump() for r in req.records]
    probas = model.predict_proba(rows)[:, 1]
    ms = (time.perf_counter() - start) * 1000
    STATS["calls"] += 1
    STATS["total_ms"] += ms
    return {
        "model_version": MODEL_VERSION,
        "predictions": [{"churn_probability": round(float(p), 4), "churn": bool(p >= 0.5)} for p in probas],
        "latency_ms": round(ms, 2),
    }


@app.get("/metrics")
def metrics():
    calls = STATS["calls"]
    return {"calls": calls, "avg_latency_ms": round(STATS["total_ms"] / calls, 2) if calls else 0.0}