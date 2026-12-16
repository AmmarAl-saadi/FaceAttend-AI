@echo off
TITLE FaceAttend AI Agent ? Reset & Clean Uninstaller
COLOR 0C
cls
echo ============================================================
echo   FaceAttend AI Agent ? Reset and Clean Tool
echo ============================================================
echo.
echo [!] Stopping running FaceAttend background processes...
taskkill /F /IM python.exe >nul 2>&1
taskkill /F /IM wscript.exe >nul 2>&1

cd /d "%~dp0"
set INSTALL_DIR=%~dp0
if "%INSTALL_DIR:~-1%"=="\" set INSTALL_DIR=%INSTALL_DIR:~0,-1%

echo [!] Removing Windows Startup auto-start tasks...
set STARTUP_FOLDER=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
if exist "%STARTUP_FOLDER%\FaceAttend_Agent_AutoStart.vbs" (
    del "%STARTUP_FOLDER%\FaceAttend_Agent_AutoStart.vbs" /F /Q >nul 2>&1
)

echo [!] Cleaning saved credentials, old keys and cached databases...
if exist "%INSTALL_DIR%\.env" del "%INSTALL_DIR%\.env" /F /Q >nul 2>&1
if exist "%INSTALL_DIR%\start_agent.vbs" del "%INSTALL_DIR%\start_agent.vbs" /F /Q >nul 2>&1
if exist "%INSTALL_DIR%\*.db*" del "%INSTALL_DIR%\*.db*" /F /Q >nul 2>&1
if exist "%INSTALL_DIR%\logs" rmdir /S /Q "%INSTALL_DIR%\logs" >nul 2>&1

echo.
echo ============================================================
echo   CLEANUP COMPLETE!
echo   All old keys, cached databases, and background tasks wiped.
echo   You can now run install_agent.bat for a fresh setup!
echo ============================================================
echo.
pause
