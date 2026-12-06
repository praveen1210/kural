# Deploys Kural to Cloud Run (project kural-hackathon). Run from P:\Development\Kural:
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1
# Safe to run again: every step checks before creating, and re-running just ships a new version.

# Windows PowerShell treats gcloud's progress messages (stderr) as errors under "Stop",
# so check gcloud's exit code instead.
$ErrorActionPreference = "Continue"
function G { & gcloud @args; if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: gcloud $args" -ForegroundColor Red; exit 1 } }
$PROJECT = "kural-hackathon"
$REGION  = "asia-south1"        # Mumbai: closest Cloud Run region to Chennai
$SERVICE = "kural"

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

# Read the Gemini/voice settings you tested locally from .env, so the cloud behaves the same.
$envFile = Join-Path $PSScriptRoot ".env"
$cfg = @{}
if (Test-Path $envFile) {
  Get-Content $envFile | Where-Object { $_ -match '^\s*([A-Z_]+)\s*=\s*(.*)\s*$' } | ForEach-Object {
    $cfg[$Matches[1]] = $Matches[2].Trim()
  }
}
function Cfg($key, $default) { if ($cfg.ContainsKey($key) -and $cfg[$key]) { $cfg[$key] } else { $default } }

$token = Cfg "ENGINEER_TOKEN" ""
$tokenFile = Join-Path $PSScriptRoot ".engineer-token"
if (-not $token -or $token -in @("change-me", "demo", "demo123")) {
  # a short demo token is fine on your laptop, not on a public URL. Keep the cloud token between deploys.
  if (Test-Path $tokenFile) {
    $token = (Get-Content $tokenFile -Raw).Trim()
    Write-Host "Using the saved cloud engineer token from .engineer-token" -ForegroundColor Yellow
  } else {
    $token = -join ((48..57) + (97..122) | Get-Random -Count 20 | ForEach-Object { [char]$_ })
    Set-Content -Path $tokenFile -Value $token -NoNewline
    Write-Host "Generated a cloud engineer token (saved in .engineer-token): $token" -ForegroundColor Yellow
  }
}

Step "Using project $PROJECT"
G config set project $PROJECT

Step "Enabling services (already-enabled ones are skipped)"
G services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com `
  firestore.googleapis.com aiplatform.googleapis.com

Step "Firestore database"
$dbs = gcloud firestore databases list --format="value(name)"
if (-not $dbs) {
  G firestore databases create --location=$REGION --type=firestore-native
} else { Write-Host "Already exists." }

Step "Permissions for the Cloud Run / Cloud Build service account"
$num = gcloud projects describe $PROJECT --format="value(projectNumber)"
$sa  = "$num-compute@developer.gserviceaccount.com"
$roles = @("roles/aiplatform.user", "roles/datastore.user", "roles/cloudbuild.builds.builder",
           "roles/artifactregistry.writer", "roles/storage.objectViewer", "roles/logging.logWriter")
foreach ($r in $roles) {
  G projects add-iam-policy-binding $PROJECT --member="serviceAccount:$sa" --role=$r `
    --condition=None --quiet --format=none
  Write-Host "  $r"
}

$vars = @(
  "GOOGLE_CLOUD_PROJECT=$PROJECT",
  "GOOGLE_CLOUD_LOCATION=$(Cfg 'GOOGLE_CLOUD_LOCATION' 'us-central1')",
  "GEMINI_LIVE_MODEL=$(Cfg 'GEMINI_LIVE_MODEL' 'gemini-3.8-live')",
  "GEMINI_LIVE_FALLBACK=$(Cfg 'GEMINI_LIVE_FALLBACK' 'gemini-live-2.5-flash-native-audio')",
  "GEMINI_AGENT_MODEL=$(Cfg 'GEMINI_AGENT_MODEL' 'gemini-3.8-flash')",
  "GEMINI_VOICE=$(Cfg 'GEMINI_VOICE' 'Kore')",
  "VAD_START_SENSITIVITY=$(Cfg 'VAD_START_SENSITIVITY' 'LOW')",
  "VAD_END_SENSITIVITY=$(Cfg 'VAD_END_SENSITIVITY' 'HIGH')",
  "VAD_SILENCE_MS=$(Cfg 'VAD_SILENCE_MS' '600')",
  "NOISY_RMS=$(Cfg 'NOISY_RMS' '1000')",
  "SITE_NAME=$(Cfg 'SITE_NAME' 'Tower Site')",
  "SUPERVISORS=$((Cfg 'SUPERVISORS' 'Murugan,Raja,Suresh') -replace ',', ';')",
  "USE_FIRESTORE=1",
  "ALLOW_RESET=1",
  "KURAL_FAKE_LIVE=0",
  "ENGINEER_TOKEN=$token"
) -join ","

Step "Building and deploying (first time takes 3-6 minutes)"
# --max-instances 1: one instance holds every voice session, so live approval notices always arrive,
# and spending stays well inside the credit. --session-affinity + 1 h timeout keep WebSockets alive.
# --min-instances 1 keeps one instance warm, so the first tap never waits for a cold start (it is billed
# while idle; set MIN_INSTANCES=0 in .env after the finale). --cpu-boost speeds up start-up.
$minInst = Cfg 'MIN_INSTANCES' '1'
G run deploy $SERVICE --source . --region $REGION --allow-unauthenticated `
  --set-env-vars "^@^$($vars -replace ',', '@')" --timeout 3600 --session-affinity --max-instances 1 `
  --min-instances $minInst --cpu-boost --memory 512Mi --cpu 1 --quiet

$url = gcloud run services describe $SERVICE --region $REGION --format="value(status.url)"
Step "Done"
Write-Host "Supervisor app : $url" -ForegroundColor Green
Write-Host "Engineer page  : $url/engineer  (token: $token)" -ForegroundColor Green
Write-Host "Health check   : $url/health"
