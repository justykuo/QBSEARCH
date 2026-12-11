@echo off
setlocal
set "UNINST_DIR=%~dp0"
cd /d "%TEMP%"
if exist "%UNINST_DIR%installer\uninstall.ps1" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%UNINST_DIR%installer\uninstall.ps1" %*
) else if exist "%UNINST_DIR%uninstall.ps1" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%UNINST_DIR%uninstall.ps1" %*
) else (
    echo [ERROR] uninstall.ps1 not found.
)
echo.
pause
