# Cost report: rg-projet-chay24

Team: Chaitanya, Manoj, Saiteja
Subscription: Azure for Students (shared credit). Project envelope: $25, budget with alerts at 20%, 50% and 80%.
Region: francecentral. All resources in one resource group, tagged projet=dscc and equipe=chay24.

## 1. Initial estimate (15 days)

| Service | Free allowance | Estimate |
|---|---|---|
| Functions Flex Consumption | 250,000 executions and 100,000 GB-s per month | $0 |
| Container Apps (0 to 2 replicas) | 180,000 vCPU-s and 360,000 GiB-s per month; $0 at 0 replicas | $0 |
| Event Grid | 100,000 operations per month | $0 |
| Storage (blobs, queue, $web) | Pay per GB and per transaction | < $0.20 |
| Cosmos DB Free Tier (400 RU/s) | 1,000 RU/s and 25 GB free | $0 |
| Application Insights / Log Analytics (cap 0.2 GB/day) | 5 GB per month | $0 |
| Metric alert rule | About $0.10 per rule per month | < $0.50 |
| GitHub Actions and GHCR | Free for a public repository | $0 |
| **Total** | | **about $0 to $1** |

## 2. Actual cost

Read in the Azure portal: rg-projet-chay24 > Cost Management > Cost analysis.

Status on Tue 1 Dec 2026 (period 25 Nov to 1 Dec):

| Service | Actual |
|---|---|
| Azure Monitor (alert rule, logs) | EUR 0.02 |
| Azure Container Apps | EUR 0.01 |
| Storage | EUR 0.01 |
| Functions (App Service plan), Cosmos DB, Event Grid, bandwidth | EUR 0.00 |
| **Total** | **EUR 0.03** |

Final reading before the defence on <date>: EUR ... (to update).

Screenshot: docs/screenshots/cost-analysis-2026-12-01.png

## 3. Gap explained

The actual cost (EUR 0.03) is within the estimate of about $0 to $1, and far below the $25 envelope.

- Functions, Cosmos DB Free Tier and Event Grid stayed inside their free allowances.
- Container Apps cost almost nothing because the API scales to 0 replicas when idle.
- The small Azure Monitor cost comes from the alert rule, which is billed even when it does not fire.
- Log Analytics is capped at 0.2 GB per day, so log ingestion cannot grow by surprise.
- No Azure Container Registry was used (images are on GHCR, free for a public repository).
- Costs appear in Cost Management with a 24 to 48 hour delay, so the final reading is taken before the defence.

## 4. Clean-up proof

After the defence (within 48 hours):

    az group delete -n rg-projet-chay24 --yes
    az group exists -n rg-projet-chay24      -> false
    az group list -o table                   -> no rg-projet-chay24, no DefaultResourceGroup-*

Screenshots: docs/screenshots/cleanup-group-exists.png and docs/screenshots/cleanup-group-list.png
