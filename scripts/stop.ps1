$ErrorActionPreference = "Stop"
$state = Join-Path $PSScriptRoot ".demo-processes.json"
if (-not (Test-Path $state)) { Write-Host "No demo process record found."; exit 0 }
$processes = Get-Content $state -Raw | ConvertFrom-Json
$root = Split-Path -Parent $PSScriptRoot
$expected = @(
  @{ Id = [int]$processes.backend; Path = (Join-Path $root "backend\.venv\Scripts\python.exe"); Pattern = "uvicorn app.main:app" },
  @{ Id = [int]$processes.frontend; Path = (Get-Command node -ErrorAction Stop).Source; Pattern = "frontend\node_modules\vite\bin\vite.js" }
)
foreach ($entry in $expected) {
  $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($entry.Id)" -ErrorAction SilentlyContinue
  if ($proc -and $proc.ExecutablePath -eq $entry.Path -and $proc.CommandLine -like "*$($entry.Pattern)*") {
    Stop-Process -Id $entry.Id
  } elseif ($proc) {
    throw "PID $($entry.Id) no longer matches this WMS process; leaving it untouched."
  }
}
Remove-Item $state
Write-Host "Stopped the recorded WMS processes."
