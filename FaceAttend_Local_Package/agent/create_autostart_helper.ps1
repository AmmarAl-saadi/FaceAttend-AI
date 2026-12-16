$batPath = Join-Path $PSScriptRoot "setup_autostart.bat"
$content = @"
@echo off
TITLE FaceAttend AI Agent - Setup Windows Auto-Start
COLOR 0A
cls

chcp 65001 >nul 2>nul
set PYTHONUTF8=1

echo ============================================================
echo   FaceAttend AI Agent - Enable Windows Startup
echo ============================================================
echo.

cd /d "%~dp0"
set INSTALL_DIR=%~dp0
if "%INSTALL_DIR:~-1%"=="\" set INSTALL_DIR=%INSTALL_DIR:~0,-1%

set STARTUP_FOLDER=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
set VBS_SCRIPT=%INSTALL_DIR%\run_silent.vbs
set SHORTCUT_PATH=%STARTUP_FOLDER%\FaceAttend_Agent.lnk

:: Create run_silent.vbs to run start_agent.bat completely invisible
echo Set WshShell = CreateObject("WScript.Shell") > "%VBS_SCRIPT%"
echo WshShell.Run """" ^& "%INSTALL_DIR%\start_agent.bat" ^& """", 0, False >> "%VBS_SCRIPT%"

:: Create startup shortcut using PowerShell
powershell -Command "`$ws = New-Object -ComObject WScript.Shell; `$s = `$ws.CreateShortcut('%SHORTCUT_PATH%'); `$s.TargetPath = '%VBS_SCRIPT%'; `$s.WorkingDirectory = '%INSTALL_DIR%'; `$s.Save()" >nul 2>&1

if exist "%SHORTCUT_PATH%" (
    echo [SUCCESS] FaceAttend AI Agent is now set to START AUTOMATICALLY!
    echo [SUCCESS] Every time this PC turns on or restarts, the AI agent
    echo           will launch silently in the background.
) else (
    echo [!] Could not create startup shortcut. Please run as Administrator.
)

echo.
pause
"@

$ascii = [System.Text.Encoding]::ASCII
[System.IO.File]::WriteAllText($batPath, $content, $ascii)
Write-Host "Done - setup_autostart.bat created"
