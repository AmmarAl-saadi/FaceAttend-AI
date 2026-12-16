@echo off
TITLE FaceAttend - Uninstall Appliance
COLOR 0C

echo =======================================================
echo          Uninstalling FaceAttend Appliance
echo =======================================================
echo.
echo WARNING: This will completely remove FaceAttend from your system.
echo It will stop all services, delete the firewall rules, remove the 
echo auto-start task, and wipe your local database and settings!
echo.
set /p CONFIRM="Are you sure you want to completely uninstall? (Y/N): "
if /I "%CONFIRM%" NEQ "Y" (
    echo.
    echo Uninstall cancelled.
    pause
    exit
)

echo.
echo [1/4] Stopping all active services...
taskkill /F /IM python.exe /T >nul 2>&1
taskkill /F /IM php.exe /T >nul 2>&1
taskkill /F /IM node.exe /T >nul 2>&1

echo [2/4] Removing Auto-Start Service...
schtasks /delete /tn "FaceAttend_Appliance" /f >nul 2>&1
del /F /Q "%~dp0silent_start.vbs" >nul 2>&1

echo [3/4] Removing Firewall Rules...
netsh advfirewall firewall delete rule name="FaceAttend NextJS" >nul 2>&1
netsh advfirewall firewall delete rule name="FaceAttend Laravel" >nul 2>&1

echo [4/4] Wiping configuration and database...
del /F /Q "%~dp0data\database.sqlite" >nul 2>&1
del /F /Q "%~dp0backend\.env" >nul 2>&1
del /F /Q "%~dp0agent\.env" >nul 2>&1
del /F /Q "%~dp0license.key" >nul 2>&1
del /F /Q "%~dp0setenv.bat" >nul 2>&1

echo.
echo =======================================================
echo   ??? Uninstallation Complete!
echo   The software has been completely removed from Windows.
echo   You can now safely delete this folder from your PC.
echo =======================================================
echo.
pause
