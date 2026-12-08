$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Run .\scripts\setup.ps1 first." }
$node = (Get-Command node -ErrorAction Stop).Source
$vite = Join-Path $root "frontend\node_modules\vite\bin\vite.js"
if (-not (Test-Path $vite)) { throw "Frontend dependencies are missing. Run .\scripts\setup.ps1 first." }

foreach ($port in @(18080, 5173)) {
  if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $port is already in use. This script will not stop another process."
  }
}

$state = Join-Path $PSScriptRoot ".demo-processes.json"
if (Test-Path $state) {
  $old = Get-Content $state -Raw | ConvertFrom-Json
  foreach ($id in @($old.backend, $old.frontend)) {
    if ($id -and (Get-Process -Id $id -ErrorAction SilentlyContinue)) {
      throw "A process started by this demo is already running (PID $id). Use .\scripts\stop.ps1 first."
    }
  }
}
$logs = Join-Path $root "backend\logs"
New-Item -ItemType Directory -Force $logs | Out-Null
$backend = Start-Process -FilePath $python -ArgumentList "-m uvicorn app.main:app --host 127.0.0.1 --port 18080" -WorkingDirectory (Join-Path $root "backend") -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs "api.log") -RedirectStandardError (Join-Path $logs "api-error.log")
$frontend = Start-Process -FilePath $node -ArgumentList "`"$vite`" --host 127.0.0.1 --port 5173" -WorkingDirectory (Join-Path $root "frontend") -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs "frontend.log") -RedirectStandardError (Join-Path $logs "frontend-error.log")
@{ backend = $backend.Id; frontend = $frontend.Id } | ConvertTo-Json | Set-Content $state
$backendReady = $false
$frontendReady = $false
$lastReadinessError = "No readiness response received."
for ($attempt = 0; $attempt -lt 30; $attempt++) {
  if (-not (Get-Process -Id $backend.Id -ErrorAction SilentlyContinue) -or -not (Get-Process -Id $frontend.Id -ErrorAction SilentlyContinue)) {
    & (Join-Path $PSScriptRoot "stop.ps1")
    throw "A demo service exited during startup. Check backend\logs for details."
  }
  try {
    $health = Invoke-RestMethod "http://127.0.0.1:18080/api/v1/health" -TimeoutSec 2
    if ($health.service -ne "careform-wms" -or $health.ok -ne $true -or $health.status -ne "healthy" -or $health.database -ne "connected") {
      throw "Backend health response does not match the CareForm WMS ready contract."
    }
    $page = Invoke-WebRequest "http://127.0.0.1:5173" -UseBasicParsing -TimeoutSec 2
    if ($page.StatusCode -ne 200 -or $page.Content -notmatch '<div id="root"></div>') {
      throw "Frontend did not return the expected WMS application page."
    }
    $backendReady = $true
    $frontendReady = $true
    break
  } catch {
    $lastReadinessError = $_.Exception.Message
    Start-Sleep -Seconds 1
  }
}
if (-not $backendReady -or -not $frontendReady) {
  & (Join-Path $PSScriptRoot "stop.ps1")
  throw "WMS services did not become ready in 30 seconds. Last readiness check: $lastReadinessError Check backend\logs."
}
Write-Host "[WMS] Service identity: careform-wms"
Write-Host "[WMS] Database status: connected"
Write-Host "Frontend: http://127.0.0.1:5173"
Write-Host "Backend:  http://127.0.0.1:18080"
Write-Host "Swagger:  http://127.0.0.1:18080/docs"
Write-Host "ReDoc:    http://127.0.0.1:18080/redoc"
