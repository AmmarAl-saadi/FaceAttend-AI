@echo off
REG ADD "HKCU\Console" /v QuickEdit /t REG_DWORD /d 1 /f >nul 2>&1
REG ADD "HKCU\Console" /v EnableColorSelection /t REG_DWORD /d 1 /f >nul 2>&1
REG ADD "HKCU\Console" /v ExtendedEditKey /t REG_DWORD /d 1 /f >nul 2>&1
TITLE Ammar Al-saadi - AI Face Recognition Attendance Agent - Installer
COLOR 0A
cls
echo ============================================================
echo   Ammar Al-saadi - AI Face Recognition Attendance Agent
echo ============================================================
echo.

cd /d "%~dp0"
set INSTALL_DIR=%~dp0
if "%INSTALL_DIR:~-1%"=="\" set INSTALL_DIR=%INSTALL_DIR:~0,-1%

:: Ensure .env exists - copy from .env.example if not present
if not exist "%INSTALL_DIR%\.env" (
    if exist "%INSTALL_DIR%\.env.example" (
        copy "%INSTALL_DIR%\.env.example" "%INSTALL_DIR%\.env" /Y >nul
        echo [OK] Configuration template copied to .env.
    ) else (
        echo API_BASE_URL=https://api.faceattend.example.com/api/v1 > "%INSTALL_DIR%\.env"
        echo API_SECRET=FA-loc-428efc8a8c18467b81dd2e1f8eda8c8f >> "%INSTALL_DIR%\.env"
        echo CAM_CHECK_IN=0 >> "%INSTALL_DIR%\.env"
        echo CAM_CHECK_OUT= >> "%INSTALL_DIR%\.env"
        echo [OK] New .env file initialized.
    )
)

echo.
echo ------------------------------------------------------------
echo  CLIENT INITIAL CONFIGURATION
echo ------------------------------------------------------------
set /p CLIENT_SECRET="Enter your Company API Secret Key: "

echo.
echo [!] Setup Tip: You can configure your RTSP Camera Links anytime
echo     directly on your dashboard under 'Camera Setup'.
echo ------------------------------------------------------------
echo.

:: -- Always write the API key via PowerShell (reliable on all Windows 10/11) --
if not "%CLIENT_SECRET%"=="" (
    powershell -NoProfile -Command ^
        "$env_path = '%INSTALL_DIR%\.env';" ^
        "$key = '%CLIENT_SECRET%';" ^
        "if (-not (Test-Path $env_path)) { Set-Content -Path $env_path -Value \"API_BASE_URL=https://api.faceattend.example.com/api/v1`nAPI_SECRET=$key`nCAM_CHECK_IN=0`nCAM_CHECK_OUT=`n\" -Encoding UTF8; } else {" ^
        "    $content = Get-Content $env_path -Raw -Encoding UTF8;" ^
        "    if ($content -match 'API_SECRET=.*') {" ^
        "        $content = $content -replace 'API_SECRET=.*', ('API_SECRET=' + $key);" ^
        "    } else {" ^
        "        $content = $content.TrimEnd() + \"`nAPI_SECRET=$key`n\";" ^
        "    }" ^
        "    Set-Content -Path $env_path -Value $content -Encoding UTF8 -NoNewline;" ^
        "}" ^
        "Write-Host '[OK] API Secret Key saved to .env successfully.'"
)

:: -- Check if already installed - skip dependency setup if venv exists --
if exist "%INSTALL_DIR%\venv\Scripts\python.exe" (
    echo [OK] AI packages already installed - skipping dependency setup.
    goto SKIP_INSTALL
)

:: 1. Locate or install Python
set PY_BIN=python
python --version >nul 2>&1
if %errorlevel% neq 0 (
    if exist "C:\Program Files\Python311\python.exe" (
        set PY_BIN="C:\Program Files\Python311\python.exe"
    ) else if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (
        set PY_BIN="%LocalAppData%\Programs\Python\Python311\python.exe"
    ) else (
        echo [!] Python is NOT detected on this PC.
        echo [!] Downloading and installing Python 3.11 automatically...

        powershell -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.11.8/python-3.11.8-amd64.exe' -OutFile 'python_installer.exe'"

        echo [!] Installing Python silently...
        python_installer.exe /quiet InstallAllUsers=1 PrependPath=1 Include_test=0
        del python_installer.exe /q

        if exist "C:\Program Files\Python311\python.exe" (
            set PY_BIN="C:\Program Files\Python311\python.exe"
        ) else if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (
            set PY_BIN="%LocalAppData%\Programs\Python\Python311\python.exe"
        )

        echo [OK] Python installed successfully!
    )
)

echo [OK] Using Python: %PY_BIN%

echo [1/2] Setting up Python virtual environment...
if not exist "%INSTALL_DIR%\venv" (
    %PY_BIN% -m venv "%INSTALL_DIR%\venv"
)

echo [2/2] Installing AI dependencies (InsightFace + OpenCV)...
"%INSTALL_DIR%\venv\Scripts\python.exe" -m pip install --upgrade pip setuptools wheel
"%INSTALL_DIR%\venv\Scripts\pip.exe" install -r "%INSTALL_DIR%\requirements.txt"

:SKIP_INSTALL

:: -- Register Windows Auto-Start (runs silently on PC boot) --
echo [OK] Registering Windows Auto-Start Service...
echo Set WshShell = CreateObject("WScript.Shell") > "%INSTALL_DIR%\start_agent.vbs"
echo WshShell.Run """%INSTALL_DIR%\venv\Scripts\python.exe"" ""%INSTALL_DIR%\main.py""", 0, false >> "%INSTALL_DIR%\start_agent.vbs"

set STARTUP_FOLDER=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
copy "%INSTALL_DIR%\start_agent.vbs" "%STARTUP_FOLDER%\FaceAttend_Agent_AutoStart.vbs" /Y >nul

if exist "%INSTALL_DIR%\venv\Scripts\python.exe" (
    attrib +h "%INSTALL_DIR%\venv" /s /d >nul 2>&1
    attrib +h "%INSTALL_DIR%\logs" /s /d >nul 2>&1
    attrib +h "%INSTALL_DIR%\snapshots" /s /d >nul 2>&1
    attrib +h "%INSTALL_DIR%\start_agent.vbs" >nul 2>&1
)

echo.
echo ============================================================
echo   INSTALLATION COMPLETED SUCCESSFULLY!
echo ============================================================
echo.
echo [!] Starting Live Face Recognition Service now...
start "" "%INSTALL_DIR%\start_agent.bat"
timeout /t 3 >nul
exit