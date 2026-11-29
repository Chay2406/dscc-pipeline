from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)

GOOD = {"tenure": 2, "MonthlyCharges": 70.5, "TotalCharges": 141.0, "SeniorCitizen": 0,
        "Contract": "Month-to-month", "InternetService": "Fiber optic",
        "PaymentMethod": "Electronic check", "PaperlessBilling": "Yes"}


def test_health_and_version():
    assert client.get("/health").json()["status"] == "ok"
    assert "model_version" in client.get("/version").json()


def test_predict_success():
    r = client.post("/predict", json={"records": [GOOD, GOOD]})
    assert r.status_code == 200
    preds = r.json()["predictions"]
    assert len(preds) == 2
    assert 0.0 <= preds[0]["churn_probability"] <= 1.0


def test_predict_invalid_input():
    bad = {**GOOD, "tenure": "abc"}
    assert client.post("/predict", json={"records": [bad]}).status_code == 422


def test_predict_missing_body():
    assert client.post("/predict").status_code == 422


def test_metrics_counts_calls():
    client.post("/predict", json={"records": [GOOD]})
    assert client.get("/metrics").json()["calls"] >= 1