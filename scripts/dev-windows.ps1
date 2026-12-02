# One-time setup + run Vidyar in development mode on Windows.
# Usage (PowerShell, from the repository root):  .\scripts\dev-windows.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot\..

if (-not (Test-Path engine\.venv)) {
  python -m venv engine\.venv
  engine\.venv\Scripts\pip install -r engine\requirements-dev.txt
}
$env:VIDYAR_PYTHON = (Resolve-Path engine\.venv\Scripts\python.exe).Path

Set-Location app
if (-not (Test-Path node_modules)) { npm install }
npm run tauri dev
