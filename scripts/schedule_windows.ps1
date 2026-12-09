# HydroAI - daily pipeline run with Windows Task Scheduler (no Docker needed).
#
#   .\scripts\schedule_windows.ps1              register: every day at 10:00 (routine refresh, no retraining)
#   .\scripts\schedule_windows.ps1 -At 09:30    choose another time
#   .\scripts\schedule_windows.ps1 -Remove      delete the scheduled task
#
# The task runs under your account, only while you are logged in, and writes its log to
# outputs\pipeline_runs\ (shown on the dashboard's Data Management page).
# Check it in "Task Scheduler" -> Task Scheduler Library -> "HydroAI daily pipeline".

param([string]$At = "10:00", [switch]$Remove)
$name = "HydroAI daily pipeline"
$root = Split-Path -Parent $PSScriptRoot

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Removed scheduled task '$name' (if it existed)."
    exit 0
}

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { Write-Host "No .venv found in $root" -ForegroundColor Red; exit 1 }

$action = New-ScheduledTaskAction -Execute $python -Argument "scripts\run_pipeline.py" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At $At
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "HydroAI routine refresh: recent GloFAS/ERA5/NASA data, Silver, Gold, data quality, forecasts. No retraining." `
    -Force | Out-Null
$task = Get-ScheduledTask -TaskName $name
Write-Host "Registered '$name': daily at $At (state: $($task.State)). Missed runs start when the PC is next on."
