$batPath = Join-Path $PSScriptRoot "start_agent.bat"
$content = @"
@echo off
TITLE Start FaceAttend AI Agent
COLOR 0A
cls

chcp 65001 >nul 2>nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8

echo ============================================================
echo   Starting FaceAttend AI Camera Agent...
echo ============================================================
echo.

cd /d "%~dp0"
set INSTALL_DIR=%~dp0
if "%INSTALL_DIR:~-1%"=="\" set INSTALL_DIR=%INSTALL_DIR:~0,-1%

if exist "%INSTALL_DIR%\start_agent.vbs" (
    wscript "%INSTALL_DIR%\start_agent.vbs"
    echo [OK] AI Camera Agent started in background!
) else if exist "%INSTALL_DIR%\venv\Scripts\python.exe" (
    start "" /B "%INSTALL_DIR%\venv\Scripts\python.exe" "%INSTALL_DIR%\main.py"
    echo [OK] AI Camera Agent started!
) else (
    echo [!] Agent not installed yet. Please run install_agent.bat first.
)

echo.
pause
"@

$ascii = [System.Text.Encoding]::ASCII
[System.IO.File]::WriteAllText($batPath, $content, $ascii)
Write-Host "Done - start_agent.bat saved as ASCII"
