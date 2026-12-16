@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul 2>nul
TITLE FaceAttend - Offline Appliance Setup
COLOR 0B

echo =======================================================
echo          FaceAttend Offline Appliance Setup
echo =======================================================
echo.

REM Obtain short 8.3 paths to completely eliminate ampersand and space parsing issues
set "BASE_DIR=%~sdp0"
set "BUNDLED_DIR=%BASE_DIR%bundled"
set "PYEXE=%BUNDLED_DIR%\python-3.11-embed\python.exe"

REM --- 1. License Check ---
if exist "%BASE_DIR%license.key" (
    echo [INFO] System is already activated. Skipping activation.
    goto :start_install
)

:license_prompt
set /p USER_CODE="Enter Activation Code: "

"%PYEXE%" -c "import hashlib, sys; print(hashlib.sha256(sys.argv[1].encode('utf-8')).hexdigest())" "%USER_CODE%" > "%BASE_DIR%hash_out.txt"
set /p HASH_OUT=<"%BASE_DIR%hash_out.txt"
del "%BASE_DIR%hash_out.txt" >nul 2>&1

set "EXPECTED=7218343fc96c93852ba319af0f1b36a10986608dc20c704ec12963781d0677ae"

if "%HASH_OUT%"=="%EXPECTED%" (
    echo.
    echo [SUCCESS] Activation code valid!
    echo Activated > "%BASE_DIR%license.key"
) else (
    echo.
    echo [ERROR] Invalid activation code. Please try again.
    goto :license_prompt
)

:start_install
echo.
echo [INFO] Starting Installation...
echo.

REM --- Mode Selection ---
echo =======================================================
echo   Select System Mode
echo   [1] Corporate (Time and Attendance, Employees)
echo   [2] Hospitality (VIP Guests, Instant Alerts)
echo =======================================================
:mode_prompt
set /p MODE_CHOICE="Enter 1 or 2: "
if "%MODE_CHOICE%"=="1" set "APP_MODE=CORPORATE"
if "%MODE_CHOICE%"=="2" set "APP_MODE=HOSPITALITY"
if not defined APP_MODE (
    echo Invalid choice. Please enter 1 or 2.
    goto :mode_prompt
)
echo Selected Mode: %APP_MODE%
echo.

REM --- 2. Setup Portable Environments ---
if exist "%BASE_DIR%setenv.bat" (
    echo [SKIP] Runtime environment already configured.
) else (
    echo [1/4] Setting up portable runtimes...
    (
        echo @echo off
        echo set "PATH=%BUNDLED_DIR%\python-3.11-embed;%BUNDLED_DIR%\python-3.11-embed\Scripts;%BUNDLED_DIR%\php-8.2;%%PATH%%"
    ) > "%BASE_DIR%setenv.bat"
    echo [OK] setenv.bat created.
)

REM --- 3. Setup Python AI Agent ---
echo Checking Python AI dependencies...
"%PYEXE%" -c "import insightface" >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [SKIP] Python AI dependencies already installed.
) else (
    echo [2/4] Installing AI Agent dependencies offline...
    "%PYEXE%" -m pip install --no-index --find-links "%BUNDLED_DIR%\wheels" -r "%BASE_DIR%agent\requirements.txt" insightface
    echo [OK] Python AI Agent configured.
)

call "%BASE_DIR%setenv.bat"

REM --- 4. Firewall Rules ---
netsh advfirewall firewall show rule name="FaceAttend Laravel" >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [SKIP] Firewall rules already exist.
) else (
    echo [3/4] Configuring Windows Firewall (Ports + Binary whitelist to avoid popups)...
    netsh advfirewall firewall add rule name="FaceAttend Laravel" dir=in action=allow protocol=TCP localport=8000 >nul 2>&1
    netsh advfirewall firewall add rule name="FaceAttend Python Agent" dir=in action=allow protocol=TCP localport=8765 >nul 2>&1
    netsh advfirewall firewall add rule name="FaceAttend Python Runtime" dir=in action=allow program="%BUNDLED_DIR%\python-3.11-embed\python.exe" enable=yes >nul 2>&1
    netsh advfirewall firewall add rule name="FaceAttend PHP Runtime" dir=in action=allow program="%BUNDLED_DIR%\php-8.2\php.exe" enable=yes >nul 2>&1
    echo [OK] Firewall rules added.
)

REM --- 5. Setup Database ---
if exist "%BASE_DIR%data\database.sqlite" (
    echo [SKIP] Database already exists.
) else (
    echo [3/4] Configuring local database...
    type nul > "%BASE_DIR%data\database.sqlite"
    echo [OK] Database created.
)

REM --- 6. Write config files ---
if not exist "%BASE_DIR%backend\.env" (
    copy "%BASE_DIR%backend\.env.local" "%BASE_DIR%backend\.env" >nul 2>&1
    echo APP_MODE=%APP_MODE%>> "%BASE_DIR%backend\.env"
    echo [OK] Backend .env configured.
) else (
    echo [SKIP] Backend .env already exists.
)
echo APP_MODE=%APP_MODE%> "%BASE_DIR%agent\.env"

REM --- 7. Auto-start on Boot ---
schtasks /query /tn "FaceAttend_Appliance" >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo [SKIP] Auto-start service already registered.
) else (
    echo [4/4] Registering Auto-Start Service...
    (
        echo Set WshShell = CreateObject("WScript.Shell"^)
        echo WshShell.Run chr(34^) ^& "%BASE_DIR%START.bat" ^& chr(34^), 0, False
    ) > "%BASE_DIR%silent_start.vbs"
    schtasks /create /tn "FaceAttend_Appliance" /tr "wscript.exe '%BASE_DIR%silent_start.vbs'" /sc onlogon /rl highest /f >nul 2>&1
    echo [OK] Auto-start service registered.
)

echo.
echo =======================================================
echo   SUCCESS - Setup Complete!
echo.
echo   The system will now auto-start every time the PC turns on.
echo   You can also manually start it by running START.bat.
echo =======================================================
echo.
pause
