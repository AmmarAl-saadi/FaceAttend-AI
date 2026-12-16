@echo off
setlocal EnableDelayedExpansion
TITLE FaceAttend Enterprise Appliance
COLOR 0A

set "BASE_DIR=%~sdp0"

echo =======================================================
echo     Starting FaceAttend Enterprise Appliance (100%% Python)
echo =======================================================
echo.

REM 1. Stop any old instances and forcefully liberate Port 8080
echo [1/3] Ensuring clean environment (liberating Port 8080)...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8080 2^>nul') do (
    taskkill /F /PID %%a >nul 2>&1
)
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8080 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }" >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*run_server.py*' -or $_.CommandLine -like '*app.main:app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1

REM 2. Start Unified FastAPI & In-Process AI Engine Silently in Background
echo [2/3] Starting Unified AI Platform (Web and Vision Engine)...
powershell -NoProfile -Command "Start-Process -FilePath '%BASE_DIR%bundled\python-3.11-embed\python.exe' -ArgumentList '""%BASE_DIR%run_server.py""' -WorkingDirectory '%BASE_DIR%' -RedirectStandardOutput '%BASE_DIR%server.log' -RedirectStandardError '%BASE_DIR%server_err.log' -WindowStyle Hidden"

REM 3. Wait for server initialization and open Dashboard
echo [3/3] Initializing models and opening Dashboard...
powershell -NoProfile -Command "$started = $false; for ($i=0; $i -lt 30; $i++) { Start-Sleep -Milliseconds 500; if (Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue) { $started = $true; break } }; if ($started) { Write-Host 'Server is live on port 8080!' } else { Write-Host 'Starting browser...' }"
start http://localhost:8080

echo.
echo =======================================================
echo   FaceAttend is now running in the background!
echo   Dashboard: http://localhost:8080
echo   To view live logs: run LIVE_TERMINAL.bat
echo   To stop it anytime: run STOP.bat
echo =======================================================
echo.
ping -n 3 127.0.0.1 >nul 2>&1
exit
