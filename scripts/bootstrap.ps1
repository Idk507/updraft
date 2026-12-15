#Requires -Version 5.1
<#
.SYNOPSIS
  Sets up the Updraft Python workspace (shared, host, engine). Safe to re-run.
.EXAMPLE
  ./scripts/bootstrap.ps1
#>
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

function Require($cmd, $hint) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    Write-Host "Missing '$cmd'. Install with: $hint" -ForegroundColor Red
    exit 1
  }
}
Require uv     'winget install astral-sh.uv'
Require git    'winget install Git.Git'
Require python 'winget install Python.Python.3.12  (then turn off the python.exe App execution alias)'

function Ensure-Package($dir, $doc) {
  New-Item -ItemType Directory -Force $dir | Out-Null
  if (-not (Test-Path "$dir/__init__.py")) { Set-Content "$dir/__init__.py" $doc }
}

# shared protocol package
Ensure-Package 'shared/updraft_protocol' '"""Protocol v1 message models shared by host and engine."""'
New-Item -ItemType Directory -Force 'shared/tests' | Out-Null

# host package
Ensure-Package 'host/updraft_host' '"""Updraft Windows host."""'
foreach ($p in 'win32','capture','uia','input','guard','overlay','audio','ui','link') {
  Ensure-Package "host/updraft_host/$p" ''
}
Ensure-Package 'host/fixture' '"""Test app with known controls."""'
foreach ($t in 'safety','capture','uia','input','overlay','win32') { New-Item -ItemType Directory -Force "host/tests/$t" | Out-Null }

# engine package
Ensure-Package 'engine/updraft' '"""Updraft agent engine."""'
foreach ($p in 'planner','speculator','decide','router','grounding','skills','speech','providers','safety','mcp','tools') {
  Ensure-Package "engine/updraft/$p" ''
}
foreach ($t in 'safety','planner','providers','grounding','fakes') { New-Item -ItemType Directory -Force "engine/tests/$t" | Out-Null }
if (-not (Test-Path engine/config.toml)) { Copy-Item engine/config.example.toml engine/config.toml }

# other folders
foreach ($d in 'bench/tasks/updraft30','bench/tasks/live','bench/grounding/labelled','bench/safety/injection','bench/tools','bench/vm','docs/phases') {
  New-Item -ItemType Directory -Force $d | Out-Null
  if (-not (Get-ChildItem $d)) { New-Item -ItemType File "$d/.gitkeep" | Out-Null }
}

uv sync --all-packages

if (-not $env:NVIDIA_API_KEY) {
  Write-Host "`nNVIDIA_API_KEY is not set. Get a key at https://build.nvidia.com/settings, then run:" -ForegroundColor Yellow
  Write-Host '  setx NVIDIA_API_KEY "nvapi-..."   (open a new terminal afterwards)' -ForegroundColor Yellow
}
Write-Host "`nBootstrap complete. Next: uv run pytest -q ; claude" -ForegroundColor Green
