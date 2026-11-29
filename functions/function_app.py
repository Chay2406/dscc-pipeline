"""One Flex Consumption app, three functions: dispatcher (Event Grid), worker (queue), recent (HTTP)."""
import csv
import hashlib
import io
import json
import logging
import os
import time
import urllib.parse
from datetime import datetime, timezone

import azure.functions as func
import requests
from azure.cosmos import CosmosClient
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

# ---------- settings (application settings in Azure) ----------
API_URL = os.getenv("API_URL", "http://localhost:8000/predict")
COSMOS_URL = os.getenv("COSMOS_URL", "")
MAX_BYTES = int(os.getenv("MAX_BYTES", "1000000"))  # 1 MB
REQUIRED_COLS = {"customerID", "tenure", "MonthlyCharges", "TotalCharges", "SeniorCitizen",
                 "Contract", "InternetService", "PaymentMethod", "PaperlessBilling"}

# ---------- telemetry: custom metrics via OpenTelemetry ----------
if os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING"):
    from azure.monitor.opentelemetry import configure_azure_monitor
    configure_azure_monitor()
from opentelemetry import metrics  # noqa: E402

meter = metrics.get_meter("pipeline")
INFERENCES = meter.create_counter("inferences_total", description="Files scored")
ROWS = meter.create_counter("rows_scored_total", description="Customer rows scored")
LATENCY = meter.create_histogram("model_latency_ms", unit="ms", description="API call duration")
ERRORS = meter.create_counter("inference_errors_total", description="Worker failures")
REJECTED = meter.create_counter("files_rejected_total", description="Files rejected by dispatcher")

# ---------- clients created once and reused ----------
_cred = None
_blob = None
_container = None
HTTP = requests.Session()


def credential():
    global _cred
    if _cred is None:
        _cred = DefaultAzureCredential()
    return _cred


def blob_service() -> BlobServiceClient:
    global _blob
    if _blob is None:
        local = os.getenv("LOCAL_STORAGE_CONNECTION")  # Azurite only
        if local:
            _blob = BlobServiceClient.from_connection_string(local)
        else:
            account = os.environ["PIPELINE_STORAGE__accountName"]
            _blob = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=credential())
    return _blob


def cosmos():
    global _container
    if _container is None and COSMOS_URL:
        client = CosmosClient(COSMOS_URL, credential=credential())
        _container = client.get_database_client("pipeline").get_container_client("inferences")
    return _container


def validate(name: str, size: int, content: bytes):
    """Return None if the file is OK, else the reason it is rejected."""
    if not name.lower().endswith(".csv"):
        return "bad_extension"
    if size > MAX_BYTES:
        return f"too_large:{size}"
    try:
        header = next(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    except (UnicodeDecodeError, StopIteration):
        return "unreadable"
    missing = REQUIRED_COLS - set(h.strip() for h in header)
    return f"missing_columns:{','.join(sorted(missing))}" if missing else None


def to_record(r: dict) -> dict:
    """CSV strings -> typed JSON for the API. Blank TotalCharges (new customers) -> 0."""
    total = r["TotalCharges"].strip()
    return {"tenure": float(r["tenure"]), "MonthlyCharges": float(r["MonthlyCharges"]),
            "TotalCharges": float(total) if total else 0.0, "SeniorCitizen": int(r["SeniorCitizen"]),
            "Contract": r["Contract"], "InternetService": r["InternetService"],
            "PaymentMethod": r["PaymentMethod"], "PaperlessBilling": r["PaperlessBilling"]}


app = func.FunctionApp()


# ---------- 1. dispatcher: Event Grid BlobCreated on input/ ----------
@app.function_name("dispatcher")
@app.event_grid_trigger(arg_name="event")
@app.queue_output(arg_name="out", queue_name="inference-requests", connection="PIPELINE_STORAGE")
def dispatcher(event: func.EventGridEvent, out: func.Out[str]):
    data = event.get_json()
    url = data["url"]
    name = urllib.parse.unquote(url.split("/input/", 1)[1])
    size = int(data.get("contentLength", 0))
    src = blob_service().get_blob_client("input", name)
    content = src.download_blob(max_concurrency=1).readall() if size <= MAX_BYTES else b""
    reason = validate(name, size, content)
    if reason:
        blob_service().get_blob_client("rejected", name).upload_blob(
            content, overwrite=True, metadata={"reason": reason.replace(",", "_")[:200]})
        REJECTED.add(1, {"reason": reason.split(":")[0]})
        logging.warning("file_rejected", extra={"fileName": name, "reason": reason})
        return
    msg = {"blobName": name, "etag": data.get("eTag"), "size": size, "eventTime": str(event.event_time)}
    out.set(json.dumps(msg))
    logging.info("file_queued", extra={"fileName": name})


# ---------- 2. worker: queue trigger, idempotent, retried 5x then -poison ----------
@app.function_name("worker")
@app.queue_trigger(arg_name="msg", queue_name="inference-requests", connection="PIPELINE_STORAGE")
def worker(msg: func.QueueMessage):
    job = json.loads(msg.get_body().decode())
    name, etag = job["blobName"], job["etag"]
    doc_id = hashlib.sha256(f"{name}|{etag}".encode()).hexdigest()[:32]   # idempotency key

    text = blob_service().get_blob_client("input", name).download_blob().readall().decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    ids = [r["customerID"] for r in rows]

    t0 = time.perf_counter()
    try:
        records = [to_record(r) for r in rows]
        resp = HTTP.post(API_URL, json={"records": records}, timeout=(5, 30))  # API may cold-start
        resp.raise_for_status()                        # 4xx/5xx -> exception -> retry -> poison
    except Exception:
        ERRORS.add(1)
        logging.exception("inference_failed", extra={"fileName": name, "dequeueCount": msg.dequeue_count})
        raise
    ms = (time.perf_counter() - t0) * 1000
    result = resp.json()
    preds = result["predictions"]

    out = {"id": doc_id, "fileName": name, "etag": etag, "model_version": result["model_version"],
           "results": [{"customerID": c, **p} for c, p in zip(ids, preds)]}
    blob_service().get_blob_client("output", f"{name}.json").upload_blob(json.dumps(out), overwrite=True)

    at_risk = sum(p["churn"] for p in preds)
    item = {"id": doc_id, "fileName": name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "prediction": f"{at_risk}/{len(preds)} at risk",
            "atRisk": at_risk, "rows": len(preds),
            "confidence": round(sum(p["churn_probability"] for p in preds) / len(preds), 4),
            "modelVersion": result["model_version"], "durationMs": round(ms, 1)}
    if cosmos():
        cosmos().upsert_item(item)                     # upsert = idempotent

    INFERENCES.add(1)
    ROWS.add(len(preds))
    LATENCY.record(ms)
    logging.info("inference_done", extra={"fileName": name, "duration_ms": round(ms, 1), "rows": len(preds)})


# ---------- 3. recent: last 20 inferences for the dashboard ----------
@app.function_name("recent")
@app.route(route="recent", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def recent(req: func.HttpRequest) -> func.HttpResponse:
    items = []
    if cosmos():
        items = list(cosmos().query_items(
            "SELECT TOP 20 c.id, c.fileName, c.timestamp, c.prediction, c.atRisk, c.rows, "
            "c.confidence, c.modelVersion, c.durationMs FROM c ORDER BY c._ts DESC",
            enable_cross_partition_query=True))
    return func.HttpResponse(json.dumps(items), mimetype="application/json")