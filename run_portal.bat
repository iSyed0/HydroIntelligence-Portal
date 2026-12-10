@echo off
rem ===================================================================
rem  HydroAI portal launcher (Docker)
rem
rem    run_portal.bat          start everything and open the portal
rem    run_portal.bat stop     stop everything (data is kept)
rem
rem  Starts Docker Desktop if needed, then the database, API, portal,
rem  MLflow and Airflow containers, waits until the API is healthy and
rem  opens http://localhost:8080 in your browser.
rem ===================================================================
setlocal
cd /d "%~dp0"
title HydroAI portal

where docker >nul 2>&1
if errorlevel 1 (
    echo [X] Docker is not installed or not on PATH. Install Docker Desktop first.
    goto :fail
)

if not exist ".env" (
    echo [X] .env not found. Copy .env.example to .env and set POSTGRES_PASSWORD.
    goto :fail
)

if /i "%~1"=="stop" goto :stop

rem ---- 1. Docker engine -------------------------------------------------
docker info >nul 2>&1
if not errorlevel 1 goto :engine_ready
echo [..] Starting Docker Desktop...
if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" (
    start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
) else (
    echo [X] Docker Desktop not found. Start it yourself, then run this file again.
    goto :fail
)
set /a tries=0
:wait_engine
ping -n 6 127.0.0.1 >nul
docker info >nul 2>&1
if not errorlevel 1 goto :engine_ready
set /a tries+=1
if %tries% geq 36 (
    echo [X] Docker did not start within 3 minutes.
    goto :fail
)
goto :wait_engine
:engine_ready
echo [OK] Docker engine is running.

rem ---- 2. Containers ----------------------------------------------------
echo [..] Starting HydroAI containers (first run builds images - can take a few minutes)...
docker compose up -d
if errorlevel 1 (
    echo [X] docker compose failed - see the messages above.
    goto :fail
)

rem ---- 3. Wait for the API ----------------------------------------------
echo [..] Waiting for the HydroAI API...
set /a tries=0
:wait_api
curl.exe -s -f http://localhost:8080/health >nul 2>&1
if not errorlevel 1 goto :api_ready
set /a tries+=1
if %tries% geq 60 (
    echo [X] The API did not become healthy within 2 minutes.
    echo     Check: docker compose logs api
    goto :fail
)
ping -n 3 127.0.0.1 >nul
goto :wait_api
:api_ready
echo [OK] API healthy.

rem ---- 4. Open the portal -----------------------------------------------
echo.
echo  HydroAI is running:
echo    Portal     http://localhost:8080
echo    API docs   http://localhost:8080/docs
echo    MLflow     http://localhost:5000
echo    Airflow    http://localhost:8081
echo.
echo  To stop it:  run_portal.bat stop
start "" http://localhost:8080
endlocal
exit /b 0

:stop
echo [..] Stopping HydroAI containers (data is kept in Docker volumes)...
docker compose down
echo [OK] Stopped.
endlocal
exit /b 0

:fail
echo.
pause
endlocal
exit /b 1
