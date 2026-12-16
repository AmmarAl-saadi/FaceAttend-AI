@echo off
TITLE FaceAttend AI Agent -- Clean Reset Utility
COLOR 0C
CLS

echo ======================================================================
echo    FaceAttend AI Agent -- Clean Reset Utility
echo ======================================================================
echo.
echo WARNING: This script will stop the agent and clear:
echo   - Local SQLite database and embedding cache (.data)
echo   - Temporary local snapshots (.snapshots)
echo   - Log files (logs)
echo   - Python bytecode cache (__pycache__)
echo.
echo Your API Key and Python Virtual Environment will be preserved!
echo.
pause

echo.
echo [1/4] Stopping any running AI Agent processes ...
taskkill /F /IM python.exe 2>nul

echo.
echo [2/4] Clearing local database, snapshot cache, and log files ...
if exist ".data" (
    rmdir /S /Q ".data" 2>nul
    echo   + Deleted local cache database (.data)
)
if exist ".snapshots" (
    rmdir /S /Q ".snapshots" 2>nul
    echo   + Deleted local snapshots cache (.snapshots)
)
if exist "logs" (
    rmdir /S /Q "logs" 2>nul
    echo   + Deleted log directory (logs)
)

echo.
echo [3/4] Clearing Python bytecode cache ...
for /d /r . %%d in (__pycache__) do (
    if exist "%%d" rmdir /S /Q "%%d" 2>nul
)
echo   + Cleared Python __pycache__ folders

echo.
echo [4/4] Creating fresh cache directories ...
mkdir ".data" 2>nul
mkdir "logs" 2>nul

echo.
echo ======================================================================
echo  SUCCESS: Agent cache and settings have been completely reset!
echo  You can now launch 'start_agent.bat' or 'run_live_terminal.bat'.
echo ======================================================================
echo.
pause
