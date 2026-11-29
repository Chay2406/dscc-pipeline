"""Train the churn model. Usage: python model/train.py --data data/telco.csv --version 1.0.0"""
import argparse
import json
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

SEED = 42
FEATURES = ["tenure", "MonthlyCharges", "TotalCharges", "SeniorCitizen",
            "Contract", "InternetService", "PaymentMethod", "PaperlessBilling"]
NUMERIC = ["tenure", "MonthlyCharges", "TotalCharges", "SeniorCitizen"]


def load(path):
    df = pd.read_csv(path)
    df["TotalCharges"] = pd.to_numeric(df["TotalCharges"], errors="coerce").fillna(0.0)
    for c in NUMERIC:
        df[c] = df[c].astype(float)
    y = (df["Churn"] == "Yes").astype(int).to_numpy()
    return df[FEATURES].to_dict(orient="records"), y


def metrics(model, X, y):
    proba = model.predict_proba(X)[:, 1]
    return {"roc_auc": round(roc_auc_score(y, proba), 4),
            "f1": round(f1_score(y, (proba >= 0.5).astype(int)), 4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/telco.csv")
    ap.add_argument("--version", default="1.0.0")
    ap.add_argument("--out", default="model")
    args = ap.parse_args()

    np.random.seed(SEED)
    X, y = load(args.data)
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, stratify=y, random_state=SEED)

    # Naive baseline: guesses at random with the class proportions
    baseline = make_pipeline(DictVectorizer(sparse=False),
                             DummyClassifier(strategy="stratified", random_state=SEED))
    baseline.fit(X_tr, y_tr)

    # Real model
    model = make_pipeline(DictVectorizer(sparse=False), StandardScaler(),
                          LogisticRegression(max_iter=1000, class_weight="balanced", random_state=SEED))
    model.fit(X_tr, y_tr)

    t0 = time.perf_counter()
    model.predict_proba(X_te[:1])
    latency_ms = (time.perf_counter() - t0) * 1000

    report = {"model_version": args.version, "features": FEATURES,
              "n_train": len(X_tr), "n_test": len(X_te),
              "baseline": metrics(baseline, X_te, y_te), "model": metrics(model, X_te, y_te),
              "single_row_latency_ms": round(latency_ms, 2)}
    out = Path(args.out)
    joblib.dump(model, out / f"model-{args.version}.joblib")
    (out / "metrics.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()