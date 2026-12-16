@echo off
TITLE Stop FaceAttend AI Agent
COLOR 0C
cls
echo ============================================================
echo   Stopping FaceAttend AI Camera Agent...
echo ============================================================
echo.

taskkill /F /IM python.exe /T >nul 2>&1
taskkill /F /IM pythonw.exe /T >nul 2>&1
taskkill /F /IM wscript.exe /T >nul 2>&1

echo [OK] AI Camera Agent background process stopped successfully.
echo.
echo Press any key to close this window...
pause >nul
exit