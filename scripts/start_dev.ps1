# HydroAI - start the API and the dashboard for local use.
#
# Run from the HydroAI folder:   .\scripts\start_dev.ps1
#                                .\scripts\start_dev.ps1 -ApiPort 8010   (choose the API port)
#
# If the API port is already used by another program, the next free port (up to +20)
# is used instead and the dashboard is pointed at it automatically.
#
# Checks the prerequisites first and explains anything missing, then opens two
# PowerShell windows: the API (port 8000 or the next free one) and the dashboard (port 5173).
# Close those windows (or press Ctrl+C in them) to stop.

param([int]$ApiPort = 8000)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$ok = $true

function Fail($message) { Write-Host "  [X] $message" -ForegroundColor Red; $script:ok = $false }
function Pass($message) { Write-Host "  [OK] $message" -ForegroundColor Green }

Write-Host "Checking prerequisites..."
if (Test-Path ".venv\Scripts\python.exe") { Pass "Python virtual environment (.venv)" }
else { Fail "No .venv - run: python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt" }

if (Test-Path ".env") { Pass ".env settings file" }
else { Fail "No .env - copy .env.example to .env and set POSTGRES_PASSWORD" }

$pg = Get-Service -Name "postgresql*" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($pg -and $pg.Status -eq "Running") { Pass "PostgreSQL service ($($pg.Name)) running" }
elseif ($pg) { Fail "PostgreSQL service $($pg.Name) is $($pg.Status) - start it in Windows 'Services'" }
else { Fail "PostgreSQL service not found - install PostgreSQL 18 with PostGIS" }

if (Get-Command npm.cmd -ErrorAction SilentlyContinue) { Pass "Node.js / npm" }
else { Fail "Node.js not found - install Node.js 20 or newer from nodejs.org" }

if ($ok -and -not (Test-Path "frontend\node_modules")) {
    Write-Host "Installing dashboard packages (first run only)..."
    Push-Location frontend; npm.cmd install; Pop-Location
}
if (-not $ok) { Write-Host "`nFix the items marked [X] and run this script again." -ForegroundColor Yellow; exit 1 }

# Find a free port for the API (another program may already use 8000).
function PortInUse($port) { [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) }
$wanted = $ApiPort
while ((PortInUse $ApiPort) -and $ApiPort -lt $wanted + 20) { $ApiPort++ }
if (PortInUse $ApiPort) { Write-Host "No free port between $wanted and $ApiPort." -ForegroundColor Red; exit 1 }
if ($ApiPort -ne $wanted) {
    $owner = (Get-NetTCPConnection -LocalPort $wanted -State Listen | Select-Object -First 1).OwningProcess
    $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$owner").CommandLine
    Write-Host "Port $wanted is used by another program ($cmd) - using port $ApiPort for the HydroAI API." -ForegroundColor Yellow
}
if (PortInUse 5173) { Write-Host "Port 5173 is busy - the dashboard will use the next free port (shown in its window)." -ForegroundColor Yellow }

Write-Host "`nStarting the API (http://localhost:$ApiPort/docs) and the dashboard (http://localhost:5173)..."
Start-Process powershell -ArgumentList "-NoExit", "-Command",
    "Set-Location '$root'; `$host.UI.RawUI.WindowTitle = 'HydroAI API'; .\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload --port $ApiPort"
Start-Process powershell -ArgumentList "-NoExit", "-Command",
    "Set-Location '$root\frontend'; `$host.UI.RawUI.WindowTitle = 'HydroAI dashboard'; `$env:VITE_API_TARGET = 'http://localhost:$ApiPort'; npm.cmd run dev"

# Wait until the API answers, then open the dashboard in the browser.
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try { $health = Invoke-RestMethod "http://localhost:$ApiPort/health" -TimeoutSec 2; break } catch { }
}
if ($health) {
    Write-Host "API status: $($health.status)"
    foreach ($p in $health.problems) { Write-Host "  - $p" -ForegroundColor Yellow }
    Start-Process "http://localhost:5173"
} else {
    Write-Host "The API did not start within 30 s - look at the 'HydroAI API' window for the error." -ForegroundColor Red
}
