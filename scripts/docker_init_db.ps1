# HydroAI - copy your local "hydro" database into the Docker database (first time, or to refresh it).
#
# Run from the HydroAI folder, with the Docker stack running (docker compose up -d):
#   .\scripts\docker_init_db.ps1
#
# 1. pg_dump makes a compressed copy of the local database (PostgreSQL 18 on Windows).
# 2. The copy is restored into the "db" container (replaces the container's tables).
# Your local database is only READ, never changed.

# Native tools (docker, pg_dump) print progress on stderr, which Windows PowerShell 5.1 would treat
# as an error under "Stop" - so check each tool's exit code instead.
$ErrorActionPreference = "Continue"
function Check($what) { if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: $what (exit $LASTEXITCODE)" -ForegroundColor Red; exit 1 } }
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$password = (Get-Content .env | Where-Object { $_ -match '^POSTGRES_PASSWORD=' }) -replace '^POSTGRES_PASSWORD=', ''
$pgDump = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\pg_dump.exe" | Sort-Object FullName -Descending | Select-Object -First 1
if (-not $pgDump) { Write-Host "pg_dump.exe not found - is PostgreSQL installed in C:\Program Files\PostgreSQL?" -ForegroundColor Red; exit 1 }

$dump = Join-Path $env:TEMP "hydro_for_docker.dump"
Write-Host "1/3 Dumping the local 'hydro' database..."
$env:PGPASSWORD = $password
& $pgDump.FullName -h localhost -U postgres -d hydro -Fc -f $dump; Check "pg_dump"
Remove-Item Env:PGPASSWORD
Write-Host ("    {0:N1} MB" -f ((Get-Item $dump).Length / 1MB))

Write-Host "2/3 Copying into the db container..."
docker compose cp $dump db:/tmp/hydro.dump 2>&1 | Out-Null; Check "docker compose cp (is the stack running?)"

Write-Host "3/3 Restoring (existing tables in the container are replaced)..."
docker compose exec -T db pg_restore -U postgres -d hydro --clean --if-exists --no-owner /tmp/hydro.dump 2>&1 |
    Where-Object { "$_" -notmatch "does not exist|NOTICE" } | ForEach-Object { Write-Host "    $_" }
# Expected and harmless: "cannot drop extension postgis ... postgis_topology depends on it" - the
# PostGIS image pre-installs postgis_topology, so the existing PostGIS is simply kept.
# Check the result instead:
docker compose exec -T db psql -U postgres -d hydro -c "SELECT 'silver.discharge_daily' AS t, COUNT(*) FROM silver.discharge_daily UNION ALL SELECT 'ml.model_runs', COUNT(*) FROM ml.model_runs;"
Remove-Item $dump
Write-Host "Done. Restart the API so it re-checks: docker compose restart api"
