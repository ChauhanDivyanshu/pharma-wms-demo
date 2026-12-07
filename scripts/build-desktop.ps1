$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
  throw "Node.js and npm are required to build the frontend desktop application."
}

$frontend = Join-Path $root "frontend"
$desktop = Join-Path $root "desktop"
if (-not (Test-Path (Join-Path $frontend "node_modules\vite\bin\vite.js"))) {
  throw "Frontend dependencies are missing. Run .\scripts\setup.ps1 first."
}
if (-not (Test-Path (Join-Path $desktop "node_modules\electron-builder\out\cli\cli.js"))) {
  throw "Electron Builder dependencies are missing. Run .\scripts\setup.ps1 first."
}

& npm run build --prefix $frontend
if ($LASTEXITCODE -ne 0) { throw "Frontend type-check or production build failed." }

$indexPath = Join-Path $frontend "dist\index.html"
if (-not (Test-Path $indexPath)) { throw "Frontend build output is missing: $indexPath" }

& npm run build --prefix $desktop
if ($LASTEXITCODE -ne 0) { throw "Electron Windows installer build failed." }

Write-Host "Frontend-only installer output: $(Join-Path $desktop 'release-frontend')"
