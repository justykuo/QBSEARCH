@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if exist "%~dp0installer\uninstall.ps1" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\uninstall.ps1"
) else if exist "%~dp0uninstall.ps1" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0uninstall.ps1"
) else (
    echo [錯誤] 找不到 uninstall.ps1。
)
echo.
pause
