# Deploy AskFirst to Cloud Run. The project owner runs this: it changes IAM and starts billing.
# Usage (PowerShell, from the repo root):
#   .\infra\deploy.ps1 -Project <project-id>                 # judging window: one warm instance
#   .\infra\deploy.ps1 -Project <project-id> -MinInstances 0 # afterwards: scale to zero, no idle cost
# Two access codes are asked for at run time, one for judges and an optional one for guests. They are
# typed hidden, never printed and never stored in the repo. Daily caps per group are counted in
# Firestore (app/quota.py); change them with the parameters below. The key that signs
# approver tokens is random, made here on every deploy, and passed only to the service.

param(
  [Parameter(Mandatory = $true)][string]$Project,
  [string]$Region = "asia-south1",
  [string]$Service = "askfirst",
  [int]$MinInstances = 1,
  [int]$MaxInstances = 2,
  [int]$JudgeSessionsPerDay = 25,
  [int]$JudgeMinutes = 10,
  [int]$GuestSessionsPerDay = 8,
  [int]$GuestMinutes = 4,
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

# Hidden while typing. Letters, digits and hyphens only: gcloud splits its list at commas.
function Read-AccessCode([string]$Prompt, [bool]$Optional) {
  while ($true) {
    $secure = Read-Host $Prompt -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $value = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr).Trim() }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
    if ($Optional -and $value -eq "") { return "" }
    if ($value -cmatch '^[A-Za-z0-9-]{10,64}$') { return $value }
    Write-Host "Use 10 to 64 letters, digits or hyphens. Please try again."
  }
}

$code = Read-AccessCode "Judges' access code (hidden)" $false
do {
  $guestCode = Read-AccessCode "Guest access code (hidden, Enter for no guests)" $true
  $same = $guestCode -ceq $code
  if ($same) { Write-Host "The two codes must be different. Please try again." }
} while ($same)
$guestVar = if ($guestCode) { "ASKFIRST_GUEST_CODE=$guestCode," } else { "" }

# 32 random bytes as hex. Both instances get the same key; a new deploy signs approvers out.
$bytes = New-Object byte[] 32
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes)
$rng.Dispose()
$approverSecret = -join ($bytes | ForEach-Object { $_.ToString("x2") })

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
  --set-env-vars "GOOGLE_CLOUD_PROJECT=$Project,ASKFIRST_PROJECT=$Project,ASKFIRST_DEMO_CODE=$code,${guestVar}ASKFIRST_MAX_SESSIONS_PER_HOUR=8,ASKFIRST_JUDGE_SESSIONS_PER_DAY=$JudgeSessionsPerDay,ASKFIRST_SESSION_LIMIT=$($JudgeMinutes * 60),ASKFIRST_GUEST_SESSIONS_PER_DAY=$GuestSessionsPerDay,ASKFIRST_GUEST_SESSION_LIMIT=$($GuestMinutes * 60),ASKFIRST_APPROVER_SECRET=$approverSecret"

$code = $guestCode = $guestVar = $approverSecret = $null

gcloud run services describe $Service --project $Project --region $Region --format "value(status.url)"
