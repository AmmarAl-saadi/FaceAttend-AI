@echo off
TITLE FaceAttend AI Agent - Live Terminal Monitor
COLOR 0B
cls

chcp 65001 >nul 2>nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

echo ============================================================
echo   FaceAttend AI Attendance Agent - Live Camera Log Monitor
echo ============================================================
echo.

cd /d "%~dp0"
set INSTALL_DIR=%~dp0
if "%INSTALL_DIR:~-1%"=="\" set INSTALL_DIR=%INSTALL_DIR:~0,-1%

if not exist "%INSTALL_DIR%\.env" (
    if exist "%INSTALL_DIR%\.env.production" (
        copy "%INSTALL_DIR%\.env.production" "%INSTALL_DIR%\.env" /Y >nul
    )
)

if exist "%INSTALL_DIR%\venv\Scripts\python.exe" (
    echo [OK] Launching AI Agent with live console output...
    echo [OK] Camera connection and face recognition logs will stream below:
    echo ------------------------------------------------------------
    "%INSTALL_DIR%\venv\Scripts\python.exe" "%INSTALL_DIR%\main.py" 2>&1 | findstr /V /C:"[hevc @" /C:"Could not find ref" /C:"The cu_qp_delta" /C:"Duplicate POC" /C:"nal_unit_type:"
    echo.
    echo ============================================================
    echo   [!] Agent stopped. See last log lines above for any errors.
    echo ============================================================
    pause
) else (
    echo [!] Agent not installed yet. Please run install_agent.bat first.
    pause
)