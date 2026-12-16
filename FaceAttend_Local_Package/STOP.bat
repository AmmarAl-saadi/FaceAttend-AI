@echo off
TITLE FaceAttend - Stopping Services
COLOR 0C

set "BASE_DIR=%~sdp0"

echo =======================================================
echo     Stopping FaceAttend Enterprise Appliance
echo =======================================================
echo.

echo [1/2] Stopping FaceAttend Python processes...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*run_server.py*' -or $_.CommandLine -like '*app.main:app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
powershell -NoProfile -Command "Stop-Process -Name python -Force -ErrorAction SilentlyContinue; Stop-Process -Name pythonw -Force -ErrorAction SilentlyContinue" >nul 2>&1

echo [2/2] Releasing network port 8080...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8080 2^>nul') do (
    taskkill /F /PID %%a >nul 2>&1
)
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8080 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }" >nul 2>&1

echo.
echo =======================================================
echo   FaceAttend services stopped cleanly!
echo =======================================================
echo.
ping -n 3 127.0.0.1 >nul 2>&1
exit
