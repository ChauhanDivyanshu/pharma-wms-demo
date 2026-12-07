$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not (Test-Path (Join-Path $root "backend\.venv\Scripts\python.exe"))) {
  & (Join-Path $root "scripts\setup.ps1")
}
& (Join-Path $root "scripts\start.ps1")
