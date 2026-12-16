@echo off
setlocal EnableDelayedExpansion
echo === STEP-BY-STEP INSTALL DEBUG ===
echo.

set "BASE_DIR=%~dp0"
set "BUNDLED_DIR=%BASE_DIR%bundled"
set "APP_MODE=HOSPITALITY"

echo [1] BASE_DIR = %BASE_DIR%
echo [2] BUNDLED_DIR = %BUNDLED_DIR%
echo [3] APP_MODE = %APP_MODE%
pause

echo.
echo [4] Checking setenv.bat...
if exist "%BASE_DIR%setenv.bat" (
    echo [SKIP] setenv.bat already exists
) else (
    echo [CREATE] setenv.bat...
    echo @echo off> "%BASE_DIR%setenv.bat"
    echo [4a] setenv first line written
    echo set "PATH=%BUNDLED_DIR%\python-3.11-embed;%%PATH%%">> "%BASE_DIR%setenv.bat"
    echo [4b] setenv second line written
)
pause

echo.
echo [5] Testing Python executable...
if exist "%BUNDLED_DIR%\python-3.11-embed\python.exe" (
    echo [FOUND] python.exe exists
) else (
    echo [MISSING] python.exe NOT found
    pause
    exit /b 1
)
pause

echo.
echo [6] Testing insightface import...
"%BUNDLED_DIR%\python-3.11-embed\python.exe" -c "import insightface" >nul 2>&1
echo [6] ERRORLEVEL after import = %ERRORLEVEL%
pause

echo.
echo [7] Entering pip install block (ERRORLEVEL was not 0)...
cd "%BASE_DIR%agent"
echo [7a] cd result ERRORLEVEL = %ERRORLEVEL%
pause

echo.
echo [8] Running numpy/opencv pinned install...
"%BUNDLED_DIR%\python-3.11-embed\python.exe" -m pip install --no-index --find-links="%BUNDLED_DIR%\wheels" "numpy==1.26.4"
echo [8] ERRORLEVEL = %ERRORLEVEL%
pause

echo.
echo [9] Installing insightface...
"%BUNDLED_DIR%\python-3.11-embed\python.exe" -m pip install --no-index --find-links="%BUNDLED_DIR%\wheels" "%BUNDLED_DIR%\wheels\insightface-0.7.3-cp311-cp311-win_amd64.whl" --no-deps
echo [9] ERRORLEVEL = %ERRORLEVEL%
pause

echo.
echo [10] Installing requirements.txt...
"%BUNDLED_DIR%\python-3.11-embed\python.exe" -m pip install --no-index --find-links="%BUNDLED_DIR%\wheels" -r requirements.txt
echo [10] ERRORLEVEL = %ERRORLEVEL%
pause

echo.
echo [11] Calling setenv.bat...
call "%BASE_DIR%setenv.bat"
echo [11] Done
pause

echo.
echo [12] Firewall check...
netsh advfirewall firewall show rule name="FaceAttend NextJS" >nul 2>&1
echo [12] ERRORLEVEL = %ERRORLEVEL%
pause

echo.
echo [13] Database check...
if exist "%BASE_DIR%data\database.sqlite" (
    echo [SKIP] database.sqlite exists
) else (
    type nul > "%BASE_DIR%data\database.sqlite"
    echo [13] database.sqlite created
)
pause

echo.
echo [14] Backend .env check...
if not exist "%BASE_DIR%backend\.env" (
    copy "%BASE_DIR%backend\.env.local" "%BASE_DIR%backend\.env" >nul 2>&1
    echo APP_MODE=%APP_MODE%>> "%BASE_DIR%backend\.env"
    echo [14] backend .env created
) else (
    echo [SKIP] backend .env exists
)
echo APP_MODE=%APP_MODE%> "%BASE_DIR%agent\.env"
echo [14] agent .env written
pause

echo.
echo [15] Task scheduler check...
schtasks /query /tn "FaceAttend_Appliance" >nul 2>&1
echo [15] ERRORLEVEL = %ERRORLEVEL%
pause

echo.
echo === ALL STEPS COMPLETE - NO CRASH ===
pause
