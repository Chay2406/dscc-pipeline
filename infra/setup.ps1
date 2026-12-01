# =====================================================================
# setup.ps1 - Azure foundation for the churn pipeline (PowerShell)
# Run once, section by section, as the subscription OWNER.
# No secrets are printed or stored: keys only live in PowerShell variables.
# =====================================================================
. "$PSScriptRoot\vars.ps1"   # EQ, LOC, RG, ST, COSMOS, ENV_NAME, FUNC, ID, LAW, AI, API, GH

# --- 0. Providers (once per subscription) ---------------------------------
foreach ($p in "Microsoft.Web","Microsoft.App","Microsoft.EventGrid","Microsoft.DocumentDB",
               "Microsoft.OperationalInsights","Microsoft.Insights","Microsoft.ManagedIdentity","Microsoft.Storage") {
  az provider register --namespace $p }

# --- 1. Resource group with the required tags -----------------------------
az group create -n $RG -l $LOC --tags projet=dscc equipe=$EQ

# --- 2. Cosmos DB FIRST (most often refused on student accounts) ----------
# Free Tier must be chosen at creation. 1 database at 400 RU/s, partition key /fileName.
az cosmosdb create -n $COSMOS -g $RG --enable-free-tier true --locations regionName=$LOC failoverPriority=0 isZoneRedundant=False
az cosmosdb sql database create -a $COSMOS -g $RG -n pipeline --throughput 400
az cosmosdb sql container create -a $COSMOS -g $RG -d pipeline -n inferences --partition-key-path /fileName

# --- 3. Storage: containers, queue, versioning, static website ------------
az storage account create -n $ST -g $RG -l $LOC --sku Standard_LRS --kind StorageV2 --min-tls-version TLS1_2 --allow-blob-public-access false
az storage account blob-service-properties update -n $ST -g $RG --enable-versioning true
foreach ($c in "input","output","rejected","models") { az storage container create --account-name $ST -n $c --auth-mode key }
az storage queue create --account-name $ST -n inference-requests --auth-mode key
az storage blob service-properties update --account-name $ST --auth-mode key --static-website --index-document index.html
az storage blob upload --account-name $ST --auth-mode key -c models -f model/model-1.0.0.joblib -n model-1.0.0.joblib --overwrite

# --- 4. Monitoring FIRST: workspace capped at 0.2 GB/day + App Insights ---
az monitor log-analytics workspace create -g $RG -n $LAW -l $LOC --quota 0.2
$LAW_ID = az monitor log-analytics workspace show -g $RG -n $LAW --query id -o tsv
az monitor app-insights component create --app $AI -g $RG -l $LOC --workspace $LAW_ID

# --- 5. Container Apps: ONE environment, API 0.25 vCPU / 0.5 GiB, 0-2 replicas
$AI_CONN  = az monitor app-insights component show --app $AI -g $RG --query connectionString -o tsv
$LAW_CUST = az monitor log-analytics workspace show -g $RG -n $LAW --query customerId -o tsv
$LAW_KEY  = az monitor log-analytics workspace get-shared-keys -g $RG -n $LAW --query primarySharedKey -o tsv
az containerapp env create -n $ENV_NAME -g $RG -l $LOC --logs-workspace-id $LAW_CUST --logs-workspace-key $LAW_KEY
# Public GHCR image, pulled without credentials. Connection string stored as a SECRET.
az containerapp create -n $API -g $RG --environment $ENV_NAME --image ghcr.io/$GH/api:1.0.0 --target-port 8000 --ingress external --cpu 0.25 --memory 0.5Gi --min-replicas 0 --max-replicas 2 --secrets "appi-conn=$AI_CONN" --env-vars APPLICATIONINSIGHTS_CONNECTION_STRING=secretref:appi-conn MODEL_VERSION=1.0.0
az containerapp update -n $API -g $RG --yaml infra/api-probes.yaml          # liveness + readiness on /health
az containerapp update -n $API -g $RG --set-env-vars OTEL_SERVICE_NAME=churn-api
$FQDN = az containerapp show -n $API -g $RG --query properties.configuration.ingress.fqdn -o tsv

# --- 6. Function App: Flex Consumption, Python 3.12, 512 MB ---------------
az functionapp create -n $FUNC -g $RG --storage-account $ST --app-insights $AI --flexconsumption-location $LOC --runtime python --runtime-version 3.12 --instance-memory 512

# Identity-based connections: system identity + data roles (done once by the owner)
az functionapp identity assign -n $FUNC -g $RG
$FUNC_PID = az functionapp identity show -n $FUNC -g $RG --query principalId -o tsv
$ST_ID    = az storage account show -n $ST -g $RG --query id -o tsv
foreach ($r in "Storage Blob Data Owner","Storage Queue Data Contributor") {
  az role assignment create --role $r --assignee-object-id $FUNC_PID --assignee-principal-type ServicePrincipal --scope $ST_ID }
az cosmosdb sql role assignment create -a $COSMOS -g $RG --scope "/" --principal-id $FUNC_PID --role-definition-id 00000000-0000-0000-0000-000000000002

# App settings: names and URLs only, no keys
az functionapp config appsettings set -n $FUNC -g $RG --settings "PIPELINE_STORAGE__accountName=$ST" "API_URL=https://$FQDN/predict" "COSMOS_URL=https://$COSMOS.documents.azure.com:443/" "MAX_BYTES=1000000" "PYTHON_APPLICATIONINSIGHTS_ENABLE_TELEMETRY=true"

# CORS: only the dashboard origin may call /api/recent
$WEB_URL = (az storage account show -n $ST -g $RG --query primaryEndpoints.web -o tsv).TrimEnd('/')
az functionapp cors add -n $FUNC -g $RG --allowed-origins $WEB_URL

# First deployment of the code (later deployments: deploy.yml)
Compress-Archive -Path functions\* -DestinationPath functions.zip -Force
az functionapp deployment source config-zip -g $RG -n $FUNC --src functions.zip --build-remote true

# --- 7. Event Grid -> dispatcher (only after the dispatcher is deployed) --
$FUNC_ID = az functionapp show -n $FUNC -g $RG --query id -o tsv
az eventgrid event-subscription create -n blob-to-dispatcher --source-resource-id $ST_ID --endpoint-type azurefunction --endpoint "$FUNC_ID/functions/dispatcher" --included-event-types Microsoft.Storage.BlobCreated --subject-begins-with /blobServices/default/containers/input/

# --- 8. Dashboard ---------------------------------------------------------
az storage blob upload-batch --account-name $ST --auth-mode key -d '$web' -s web --overwrite

# --- 9. GitHub OIDC: user-assigned identity, federated credential, Contributor on the RG only
az identity create -n $ID -g $RG
# GitHub now sends a subject with owner and repo IDs; both forms registered:
az identity federated-credential create -n github-prod --identity-name $ID -g $RG --issuer https://token.actions.githubusercontent.com --subject "repo:Chay2406/dscc-pipeline:environment:production" --audiences api://AzureADTokenExchange
az identity federated-credential create -n github-prod-ids --identity-name $ID -g $RG --issuer https://token.actions.githubusercontent.com --subject "repo:Chay2406@105224093/dscc-pipeline@1476718201:environment:production" --audiences api://AzureADTokenExchange
$ID_PID = az identity show -n $ID -g $RG --query principalId -o tsv
$RG_ID  = az group show -n $RG --query id -o tsv
az role assignment create --role Contributor --assignee-object-id $ID_PID --assignee-principal-type ServicePrincipal --scope $RG_ID
# GitHub secrets (identifiers only): AZURE_CLIENT_ID, AZURE_TENANT_ID, AZURE_SUBSCRIPTION_ID

# --- 10. Alert: failed requests > 3 in 5 min, email ------------------------
az monitor action-group create -g $RG -n ag-$EQ --short-name dscc --action email me <your-email>
$AI_ID = az monitor app-insights component show --app $AI -g $RG --query id -o tsv
az monitor metrics alert create -n alert-failed-requests -g $RG --scopes $AI_ID --condition "count requests/failed > 3" --window-size 5m --evaluation-frequency 5m --action ag-$EQ --severity 2

# --- 11. Clean-up after the defence ---------------------------------------
# az group delete -n $RG --yes
# az group exists -n $RG          # must return false
# az group list -o table          # no leftover group
