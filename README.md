# Event-driven ML pipeline on Azure: customer churn

A CSV of telecom customers dropped into Blob Storage is validated, queued, scored by a containerised ML API, stored in Cosmos DB and shown on a live dashboard. Everything is monitored, deployed from GitHub without secrets, and runs on an Azure for Students subscription for about EUR 0.03.

| Link | URL |
|---|---|
| Dashboard | https://stchay24pipe.z28.web.core.windows.net |
| ML API (docs) | https://api-chay24.bluebay-a86e581f.francecentral.azurecontainerapps.io/docs |
| Recent results (JSON) | https://func-chay24.azurewebsites.net/api/recent |
| Repository | https://github.com/Chay2406/dscc-pipeline |

## 1. Architecture

```mermaid
flowchart LR
  A[Blob input/] -->|BlobCreated| B[Event Grid]
  B --> C[dispatcher function]
  C -->|invalid| R[Blob rejected/ + reason]
  C -->|valid| Q[Storage Queue inference-requests]
  Q --> W[worker function]
  Q -->|after 5 failures| P[inference-requests-poison]
  W -->|HTTPS /predict| API[ML API - Container Apps 0-2 replicas]
  W --> O[Blob output/ JSON]
  W --> DB[(Cosmos DB Free Tier)]
  DB --> RE[recent function /api/recent]
  RE --> D[Dashboard on $web]
```

Cross-cutting: Application Insights (OpenTelemetry), GitHub Actions CI/CD with OIDC, managed identities, $25 budget with alerts.

## 2. Region choice

Region: **francecentral**. Our subscription policy allows francecentral, belgiumcentral, austriaeast, norwayeast and spaincentral. All five support Flex Consumption. We chose francecentral (closest to Paris) and created Cosmos DB there first, because it is the service most often refused on student accounts; it succeeded on the first try. Backup regions: norwayeast, spaincentral.

## 3. Dataset and model

- Dataset: IBM Telco Customer Churn, Kaggle (blastchar): https://www.kaggle.com/datasets/blastchar/telco-customer-churn
- Licence: as stated on the Kaggle page, "Data files © Original Authors". Used for education only; the data file is not committed (`data/` is in `.gitignore`).
- Size: 7,043 rows, about 1 MB.
- Task: binary classification, churn yes/no.
- Features (8): tenure, MonthlyCharges, TotalCharges, SeniorCitizen, Contract, InternetService, PaymentMethod, PaperlessBilling.
- Model: scikit-learn pipeline (DictVectorizer, StandardScaler, LogisticRegression), version **1.0.0**, file `model/model-1.0.0.joblib` (also uploaded to the `models` container).
- Split: 80/20 stratified, seed 42 (train 5,634 rows, test 1,409 rows). Script: `model/train.py`, pinned `model/requirements.txt`.

| Model (test set) | ROC AUC | F1 |
|---|---|---|
| Baseline (stratified random) | 0.516 | 0.290 |
| **Logistic regression v1.0.0** | **0.837** | **0.616** |

Inference time for one row: 0.69 ms, measured on a laptop CPU. Full output: `model/metrics.json`.

## 4. Deployment steps

1. Train: `python model/train.py --data data/telco.csv --version 1.0.0`
2. Push to GitHub. CI (`.github/workflows/ci.yml`) runs ruff and pytest, then builds and pushes the image to GHCR.
3. Create Azure resources (owner, once) with the commented script `infra/setup.ps1`: resource group with tags, Cosmos DB Free Tier, storage (containers, queue, versioning, static website), Log Analytics (0.2 GB/day cap) and Application Insights, Container Apps environment and API, Flex Consumption Function App, role assignments, Event Grid subscription, GitHub managed identity, alert. Variables are in `infra/vars.ps1`; probes in `infra/api-probes.yaml`.
4. Every push to main: CI runs, then `deploy.yml` waits for approval in the `production` environment, logs in with OIDC and updates the API, the functions and the dashboard.

## 5. API example

```bash
curl -X POST https://api-chay24.bluebay-a86e581f.francecentral.azurecontainerapps.io/predict \
  -H "Content-Type: application/json" \
  -d '{"records":[{"tenure":2,"MonthlyCharges":70.5,"TotalCharges":141,"SeniorCitizen":0,"Contract":"Month-to-month","InternetService":"Fiber optic","PaymentMethod":"Electronic check","PaperlessBilling":"Yes"}]}'
```

Response: `churn_probability` 0.88, `churn: true`.

Endpoints: `GET /health` (status and model load time), `GET /version` (API, model and commit SHA), `POST /predict`, `GET /metrics` (calls and average latency). Inputs are validated by Pydantic; invalid input returns 422.

Image: multi-stage, python:3.12-slim, non-root user, HEALTHCHECK, **459 MB** (first build was 609 MB). Container App: 0.25 vCPU / 0.5 GiB, 0 to 2 replicas, liveness and readiness probes on /health, configuration through environment variables only.

## 6. Event Grid event and queue message

Example Event Grid event (BlobCreated, filtered on `/blobServices/default/containers/input/`; main fields only):

```json
{
  "eventType": "Microsoft.Storage.BlobCreated",
  "subject": "/blobServices/default/containers/input/blobs/valid-test2.csv",
  "data": {
    "url": "https://stchay24pipe.blob.core.windows.net/input/valid-test2.csv",
    "eTag": "0x8DF4E6598FAEFF9"
  }
}
```

Queue message written by the dispatcher (decoded from base64):

```json
{"blobName": "demo-poison.csv", "etag": "0x8DF4E668DC257D2", "size": 180, "eventTime": "2026-11-29 22:17:28.185441+00:00"}
```

## 7. Validation, retries, poison queue, idempotence

- **Validation** (dispatcher): extension `.csv`, size up to 1 MB, all 9 columns present. Invalid files are copied to `rejected/` with a `reason` metadata (for example `bad_extension`, `missing_columns:...`).
- **Retries**: `host.json` sets `maxDequeueCount: 5`. After 5 failures the runtime moves the message to `inference-requests-poison`. Poison messages are kept for 7 days for inspection.
- **Failure scenario**: `samples/poison.csv` has tenure = -5. It passes the header check, the API answers 422, the worker raises, the queue retries 5 times, and the message lands in the poison queue (about 77 seconds after upload in our test). Fix: correct the file and upload it again.
- **Idempotence**: the document id is SHA-256 of `blob name + ETag`; Cosmos uses `upsert_item` and the output blob is overwritten. Replaying the same message gives the same single record. Uploading the same file again creates a new ETag, so it is processed as a new file.
- **Timeouts**: one reused `requests.Session`, timeout (5 s connect, 30 s read) because the API may cold-start from 0 replicas.

Dashboard: four summary tiles (files, customers, % at risk, median API time), a stacked bar chart of at-risk customers per file and a table of the last 20 results, refreshed every 30 seconds. CORS on `/api/recent` allows only the dashboard origin.

## 8. Observability

One workspace-based Application Insights (`appi-chay24`) with Log Analytics capped at 0.2 GB/day, used by both the API and the functions. Custom OpenTelemetry metrics: `inferences_total`, `model_latency_ms`, `rows_scored_total`, `files_rejected_total`.

Alert `alert-failed-requests`: failed requests > 3 in 5 minutes, email through action group `ag-chay24`. It fired on Mon 30 Nov at 04:49 after we uploaded a poison file and sent 15 invalid requests.

Query 1: inferences per hour

```kusto
customMetrics
| where name == "inferences_total"
| summarize inferences = sum(valueSum) by bin(timestamp, 1h)
| render timechart
```

Query 2: 5 slowest files

```kusto
traces
| where message == "inference_done"
| extend file = tostring(customDimensions.fileName), ms = todouble(customDimensions.duration_ms)
| top 5 by ms desc
| project timestamp, file, ms
```

Result: the first files after idle took 17,900 to 19,900 ms (cold start from 0 replicas); later files took 75 to 94 ms.

Query 3: HTTP codes per component

```kusto
requests
| where timestamp > ago(1d)
| summarize calls = count() by cloud_RoleName, resultCode
| order by calls desc
```

Result: 200 and 202 for normal runs, 422 for invalid requests (17), failed worker runs (15) for poison files.

## 9. CI/CD and security

- `ci.yml` (every push and pull request): ruff, 5 pytest tests, image to `ghcr.io/chay2406/dscc-pipeline/api` tagged with the version and the commit SHA.
- `deploy.yml`: after green CI on main, waits for a required reviewer in the `production` environment, then logs in with **OIDC** using a user-assigned managed identity. GitHub stores only 3 identifiers (client, tenant, subscription IDs): no password and no key.
- Proof: commit 242ac37 was deployed after approval and `GET /version` returned `api_version 1.0.1` with that SHA.
- **Least privilege**: the GitHub identity is Contributor on the resource group only and cannot assign roles. The Function App uses its own managed identity with only Storage Blob Data Owner, Storage Queue Data Contributor and Cosmos DB Data Contributor. The App Insights connection string is a Container Apps secret. No key or connection string is in the repository.

## 10. Azure for Students restrictions we hit

| Restriction | What we saw | What we did |
|---|---|---|
| Allowed regions only | Policy lists 5 regions | Chose francecentral, in both the policy list and the Flex list |
| No Entra ID admin rights | Cannot create a service principal | User-assigned managed identity with federated credentials (OIDC) |
| GitHub OIDC subject format | `AADSTS700213` no matching federated identity | GitHub now sends `repo:Chay2406@105224093/dscc-pipeline@1476718201:environment:production`; we added a credential with that exact subject |
| Image size limit 500 MB | First build 609 MB | `pip --no-compile` and removing test folders: 459 MB |
| No ACR Tasks | Not used | Build in GitHub Actions, push to GHCR (public package) |
| Static Web Apps region | Not used | Dashboard on the Blob `$web` static website |
| Function deployment action | The `Azure/functions-action` repository was reported disabled in 2026 | Deploy with `az functionapp deployment source config-zip --build-remote true` |

## 11. Costs and clean-up

Budget `budget-dscc`: $25 on the subscription with alerts at 20%, 50% and 80%. Actual cost on Tue 1 Dec 2026: **EUR 0.03** (Azure Monitor EUR 0.02, Container Apps EUR 0.01, Storage under EUR 0.01, everything else EUR 0.00). Details: `docs/cost-report.md`. After the defence, the resource group is deleted; proof screenshots are added to `docs/screenshots/`.

## 12. Screenshots

| File | Shows |
|---|---|
| 00-region-cosmos.png | Cosmos DB created in francecentral |
| 01-metrics.png | Model vs baseline metrics |
| 02-tests.png | 5 tests passed |
| 03-image-size-459mb.png | Docker image size |
| 04-ci-green.png | CI runs green |
| 05a-predict-local.png, 05b-api-swagger-azure.png | API working locally and on Azure |
| 06-scale-zero.png | Replica count back to 0 when idle |
| 07-rejected.png | Rejected files with reasons |
| 08-poison.png | Messages in the poison queue |
| 09-dashboard.png, 09a-api-recent.png | Dashboard and /api/recent |
| 10a to 10c | GitHub secrets (IDs only), approval gate, CI and deploy runs |
| 11-version-1.0.1.png | Production updated by a commit |
| 12-alert-fired.png | Alert fired |
| 13 to 15 | The 3 KQL queries |
| 16-budget.png, 17-cost-analysis.png | Budget and actual cost |

## 13. Repository layout

model/ train.py, requirements.txt, model-1.0.0.joblib, metrics.json
api/ app/main.py, tests/, Dockerfile, requirements*.txt
functions/ function_app.py (dispatcher, worker, recent), host.json, requirements.txt
web/ index.html (dashboard)
infra/ setup.ps1 (commented az script), vars.ps1, api-probes.yaml
samples/ valid.csv, invalid.txt, bad_schema.csv, poison.csv
docs/ screenshots/, cost-report.md, time-log.md
.github/ workflows/ci.yml, workflows/deploy.yml


## 14. Team

| Member | Main part |
|---|---|
| Chaitanya | Azure platform, region, CI/CD and OIDC, monitoring, alert, KQL, costs |
| Manoj | Dataset, model training, FastAPI, tests, Docker image |
| Saiteja | Event Grid, dispatcher and worker functions, queue and poison, Cosmos DB, dashboard |

Time log: `docs/time-log.md`. Video: <link>