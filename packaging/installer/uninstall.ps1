param(
    [string]$InstallDir = "",
    [string]$StartMenuDir = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\TorrentSearch",
    [string]$DesktopDir = [Environment]::GetFolderPath("Desktop"),
    [switch]$NoRegistry,
    [switch]$RemoveUserData,
    [switch]$Silent
)

$ErrorActionPreference = "Stop"

if (-not $InstallDir) {
    $ParentDir = Split-Path -Parent $PSScriptRoot
    if ((Test-Path (Join-Path $PSScriptRoot "runtime\pythonw.exe")) -and (Test-Path (Join-Path $PSScriptRoot "main.py"))) {
        $InstallDir = $PSScriptRoot
    } elseif ((Test-Path (Join-Path $ParentDir "runtime\pythonw.exe")) -and (Test-Path (Join-Path $ParentDir "main.py"))) {
        $InstallDir = $ParentDir
    } else {
        $InstallDir = "$env:LOCALAPPDATA\Programs\TorrentSearch"
    }
}

Write-Host "=== 解除安裝 TorrentSearch ===" -ForegroundColor Cyan

# 關閉執行中的 TorrentSearch
Get-Process -Name "python", "pythonw" -ErrorAction SilentlyContinue | ForEach-Object {
    try {
        if ($_.Path -and $_.Path.StartsWith($InstallDir, [System.StringComparison]::OrdinalIgnoreCase)) {
            Write-Host "正在關閉執行中的 TorrentSearch..."
            $_ | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 400
        }
    } catch {}
}

$DesktopLnk = Join-Path $DesktopDir "TorrentSearch.lnk"
if (Test-Path $DesktopLnk) {
    Remove-Item -Path $DesktopLnk -Force
    Write-Host "已移除桌面捷徑。"
}

if (Test-Path $StartMenuDir) {
    Remove-Item -Path $StartMenuDir -Recurse -Force
    Write-Host "已移除開始功能表捷徑。"
}

if (-not $NoRegistry) {
    $RegPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\TorrentSearch"
    if (Test-Path $RegPath) {
        Remove-Item -Path $RegPath -Recurse -Force
        Write-Host "已從 Windows 已安裝的應用程式清單移除。"
    }
}

$UserDataDir = Join-Path $env:LOCALAPPDATA "TorrentSearch"
if ($RemoveUserData) {
    if (Test-Path $UserDataDir) {
        Remove-Item -Path $UserDataDir -Recurse -Force
        Write-Host "已移除使用者設定與插件資料：$UserDataDir"
    }
} elseif (-not $Silent -and (Test-Path $UserDataDir)) {
    $ans = Read-Host "是否一併刪除使用者設定與已下載的插件 ($UserDataDir)？(Y/N，預設 N)"
    if ($ans -match "^[Yy]") {
        Remove-Item -Path $UserDataDir -Recurse -Force
        Write-Host "已移除使用者資料：$UserDataDir"
    } else {
        Write-Host "保留使用者資料：$UserDataDir"
    }
}

if (Test-Path $InstallDir) {
    $CurrentScriptDir = (Resolve-Path $PSScriptRoot).Path.TrimEnd("\")
    $ResolvedInstallDir = (Resolve-Path $InstallDir).Path.TrimEnd("\")
    if ($CurrentScriptDir.StartsWith($ResolvedInstallDir, [System.StringComparison]::OrdinalIgnoreCase) -and -not $Silent) {
        Get-ChildItem -Path $ResolvedInstallDir -Force | Where-Object {
            $_.Name -notin @("Uninstall.bat", "uninstall.ps1")
        } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        Start-Process -FilePath "cmd.exe" -ArgumentList "/c ping 127.0.0.1 -n 2 >nul & rmdir /s /q `"$ResolvedInstallDir`"" -WindowStyle Hidden
        Write-Host "已排程清除安裝目錄：$ResolvedInstallDir"
    } else {
        Remove-Item -Path $ResolvedInstallDir -Recurse -Force
        Write-Host "已移除安裝目錄：$ResolvedInstallDir"
    }
}

Write-Host ""
Write-Host "TorrentSearch 已解除安裝完成。" -ForegroundColor Green
