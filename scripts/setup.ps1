$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
  throw "Python 3.11+ is required."
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
  throw "Node.js and npm are required."
}

$venvPython = Join-Path $root "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
  python -m venv (Join-Path $root "backend\.venv")
}
& $venvPython -m pip install --upgrade pip
& $venvPython -m pip install -r (Join-Path $root "backend\requirements.txt")
npm install --prefix (Join-Path $root "frontend")
npm install --prefix (Join-Path $root "desktop")
New-Item -ItemType Directory -Force (Join-Path $root "backend\data") | Out-Null
Write-Host "Setup complete. Run npm run dev:full from the project root."
