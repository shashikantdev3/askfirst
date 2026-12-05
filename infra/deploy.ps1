# Deploy AskFirst to Cloud Run. The project owner runs this: it changes IAM and starts billing.
# Usage (PowerShell, from the repo root):
#   .\infra\deploy.ps1 -Project <project-id>                 # first deploy, min instances 0
#   .\infra\deploy.ps1 -Project <project-id> -MinInstances 1 # judging window only
# The demo access code is asked for at run time and never stored in the repo.

param(
  [Parameter(Mandatory = $true)][string]$Project,
  [string]$Region = "asia-south1",
  [string]$Service = "askfirst",
  [int]$MinInstances = 0,
  [int]$MaxInstances = 2,
  [switch]$SkipIam
)

$ErrorActionPreference = "Stop"
$sa = "askfirst-run@$Project.iam.gserviceaccount.com"

if (-not $SkipIam) {
  # A dedicated, least-privilege identity for the service (no keys are created).
  $exists = gcloud iam service-accounts list --project $Project --filter "email:$sa" --format "value(email)"
  if (-not $exists) {
    gcloud iam service-accounts create askfirst-run --project $Project --display-name "AskFirst Cloud Run"
  }
  # Source deploys build with the default compute service account; new projects need this role.
  $num = gcloud projects describe $Project --format "value(projectNumber)"
  gcloud projects add-iam-policy-binding $Project --member "serviceAccount:$num-compute@developer.gserviceaccount.com" --role "roles/run.builder" --condition None | Out-Null
  foreach ($role in @("roles/aiplatform.user", "roles/datastore.user", "roles/bigquery.dataEditor", "roles/bigquery.jobUser", "roles/logging.logWriter", "roles/discoveryengine.viewer")) {
    gcloud projects add-iam-policy-binding $Project --member "serviceAccount:$sa" --role $role --condition None | Out-Null
  }
}

$code = Read-Host "Demo access code to set on the service (shared with judges, not a password)"

gcloud run deploy $Service `
  --project $Project `
  --region $Region `
  --source . `
  --service-account $sa `
  --allow-unauthenticated `
  --cpu 1 --memory 1Gi `
  --concurrency 20 `
  --timeout 3600 `
  --session-affinity `
  --min-instances $MinInstances `
  --max-instances $MaxInstances `
  --set-env-vars "GOOGLE_CLOUD_PROJECT=$Project,ASKFIRST_PROJECT=$Project,ASKFIRST_DEMO_CODE=$code,ASKFIRST_MAX_SESSIONS_PER_HOUR=6,ASKFIRST_SESSION_LIMIT=600"

gcloud run services describe $Service --project $Project --region $Region --format "value(status.url)"
