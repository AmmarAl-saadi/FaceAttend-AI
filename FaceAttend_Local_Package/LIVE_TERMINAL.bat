@echo off
TITLE FaceAttend - Live AI Terminal and Logs
COLOR 0B

set "BASE_DIR=%~sdp0"

echo =======================================================
echo     FaceAttend Live AI Terminal and Recognition Logs
echo =======================================================
echo.

REM Forcefully liberate Port 8080 and stop lingering processes
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8080 2^>nul') do (
    taskkill /F /PID %%a >nul 2>&1
)
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8080 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }" >nul 2>&1
powershell -NoProfile -Command "Stop-Process -Name python -Force -ErrorAction SilentlyContinue; Stop-Process -Name pythonw -Force -ErrorAction SilentlyContinue" >nul 2>&1

"%BASE_DIR%bundled\python-3.11-embed\python.exe" "%BASE_DIR%run_server.py"

pause
