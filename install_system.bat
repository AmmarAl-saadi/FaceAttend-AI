@echo off
TITLE FaceAttend AI System Installer
COLOR 0A
cls
echo ============================================================
echo   FaceAttend AI Attendance System — Automated Windows Installer
echo ============================================================
echo.

set INSTALL_DIR=%CD%

echo [1/4] Checking Python environment...
if not exist "%INSTALL_DIR%\recognition_service\venv" (
    echo Creating Python virtual environment...
    python -m venv "%INSTALL_DIR%\recognition_service\venv"
)

echo [2/4] Installing Python AI dependencies...
call "%INSTALL_DIR%\recognition_service\venv\Scripts\activate.bat"
pip install -r "%INSTALL_DIR%\recognition_service\requirements.txt" --quiet

echo [3/4] Registering Windows Auto-Start Services...
:: Create VBScript launcher to run Python recognition service silently in background without terminal window
echo Set WshShell = CreateObject("WScript.Shell") > "%INSTALL_DIR%\start_services_silent.vbs"
echo WshShell.Run """%INSTALL_DIR%\recognition_service\venv\Scripts\python.exe"" ""%INSTALL_DIR%\recognition_service\main.py""", 0, false >> "%INSTALL_DIR%\start_services_silent.vbs"
echo WshShell.Run "php artisan serve --host=0.0.0.0 --port=8000", 0, false >> "%INSTALL_DIR%\start_services_silent.vbs"

:: Add to Windows Startup folder for automatic boot on startup
set STARTUP_FOLDER=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
copy "%INSTALL_DIR%\start_services_silent.vbs" "%STARTUP_FOLDER%\FaceAttend_AutoStart.vbs" /Y >nul

echo [4/4] Starting services now...
wscript "%INSTALL_DIR%\start_services_silent.vbs"

echo.
echo ============================================================
echo   SETUP COMPLETE!
echo   - Web Dashboard is live at: http://localhost:8000
echo   - Services configured to start automatically on Windows boot.
echo ============================================================
echo.
pause
