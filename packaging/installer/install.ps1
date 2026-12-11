param(
    [string]$InstallDir = "$env:LOCALAPPDATA\Programs\TorrentSearch",
    [string]$StartMenuDir = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\TorrentSearch",
    [string]$DesktopDir = [Environment]::GetFolderPath("Desktop"),
    [switch]$NoDesktop,
    [switch]$NoStartMenu,
    [switch]$NoRegistry,
    [switch]$Silent
)

$ErrorActionPreference = "Stop"

$PackageRoot = Split-Path -Parent $PSScriptRoot
$SourceAppDir = Join-Path $PackageRoot "app"
$SourcePythonW = Join-Path $SourceAppDir "runtime\pythonw.exe"
$SourceMainPy = Join-Path $SourceAppDir "main.py"

if (-not (Test-Path $SourcePythonW) -or -not (Test-Path $SourceMainPy)) {
    throw "找不到安裝來源檔案：$SourceAppDir`n請確認已將完整壓縮檔解壓縮後再執行 Install.bat。"
}

Write-Host "=== 開始安裝 TorrentSearch 1.0.0 ===" -ForegroundColor Cyan
Write-Host "安裝目錄：$InstallDir"

# 關閉正在執行的安裝目錄程式
Get-Process -Name "python", "pythonw" -ErrorAction SilentlyContinue | ForEach-Object {
    try {
        if ($_.Path -and $_.Path.StartsWith($InstallDir, [System.StringComparison]::OrdinalIgnoreCase)) {
            Write-Host "正在關閉執行中的 TorrentSearch..."
            $_ | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 400
        }
    } catch {}
}

New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null

# 使用 robocopy 高速穩定複製（支援防毒即時掃描重試）
$null = & robocopy $SourceAppDir $InstallDir /E /R:5 /W:1 /NFL /NDL /NJH /NJS /NP
if ($LASTEXITCODE -ge 8) {
    throw "複製檔案至安裝目錄失敗 (robocopy exit code: $LASTEXITCODE)"
}

# 複製解除安裝程式與建立本機啟動檔
Copy-Item -Path (Join-Path $PackageRoot "Uninstall.bat") -Destination (Join-Path $InstallDir "Uninstall.bat") -Force
Copy-Item -Path (Join-Path $PSScriptRoot "uninstall.ps1") -Destination (Join-Path $InstallDir "uninstall.ps1") -Force

$LauncherBat = "@echo off`r`ncd /d `"%~dp0`"`r`nstart `"`" `"%~dp0runtime\pythonw.exe`" `"%~dp0main.py`"`r`n"
[System.IO.File]::WriteAllText((Join-Path $InstallDir "TorrentSearch.bat"), $LauncherBat, [System.Text.Encoding]::ASCII)

$TargetPythonW = Join-Path $InstallDir "runtime\pythonw.exe"
$TargetMainPy = Join-Path $InstallDir "main.py"
$TargetIcon = Join-Path $InstallDir "assets\app.ico"
$TargetUninstall = Join-Path $InstallDir "Uninstall.bat"
$WshShell = New-Object -ComObject WScript.Shell

if (-not $NoStartMenu) {
    New-Item -ItemType Directory -Path $StartMenuDir -Force | Out-Null
    $SmApp = $WshShell.CreateShortcut((Join-Path $StartMenuDir "TorrentSearch.lnk"))
    $SmApp.TargetPath = $TargetPythonW
    $SmApp.Arguments = "`"$TargetMainPy`""
    $SmApp.WorkingDirectory = $InstallDir
    $SmApp.IconLocation = "$TargetIcon,0"
    $SmApp.Description = "TorrentSearch - qBittorrent 插件整合搜尋器"
    $SmApp.Save()

    $SmUninst = $WshShell.CreateShortcut((Join-Path $StartMenuDir "解除安裝 TorrentSearch.lnk"))
    $SmUninst.TargetPath = $TargetUninstall
    $SmUninst.WorkingDirectory = $InstallDir
    $SmUninst.Description = "解除安裝 TorrentSearch"
    $SmUninst.Save()
    Write-Host "已建立開始功能表捷徑：$StartMenuDir"
}

if (-not $NoDesktop) {
    if (-not (Test-Path $DesktopDir)) {
        New-Item -ItemType Directory -Path $DesktopDir -Force | Out-Null
    }
    $DeskShortcut = $WshShell.CreateShortcut((Join-Path $DesktopDir "TorrentSearch.lnk"))
    $DeskShortcut.TargetPath = $TargetPythonW
    $DeskShortcut.Arguments = "`"$TargetMainPy`""
    $DeskShortcut.WorkingDirectory = $InstallDir
    $DeskShortcut.IconLocation = "$TargetIcon,0"
    $DeskShortcut.Description = "TorrentSearch - qBittorrent 插件整合搜尋器"
    $DeskShortcut.Save()
    Write-Host "已建立桌面捷徑：$(Join-Path $DesktopDir 'TorrentSearch.lnk')"
}

if (-not $NoRegistry) {
    $RegPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\TorrentSearch"
    New-Item -Path $RegPath -Force | Out-Null
    $TotalBytes = (Get-ChildItem -Path $InstallDir -Recurse -File | Measure-Object -Property Length -Sum).Sum
    $EstKB = [int][Math]::Max(1, [Math]::Round($TotalBytes / 1KB))

    New-ItemProperty -Path $RegPath -Name "DisplayName" -Value "TorrentSearch" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $RegPath -Name "DisplayVersion" -Value "1.0.0" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $RegPath -Name "Publisher" -Value "TorrentSearch" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $RegPath -Name "InstallLocation" -Value $InstallDir -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $RegPath -Name "DisplayIcon" -Value "$TargetIcon,0" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $RegPath -Name "UninstallString" -Value "`"$TargetUninstall`"" -PropertyType String -Force | Out-Null
    New-ItemProperty -Path $RegPath -Name "EstimatedSize" -Value $EstKB -PropertyType DWord -Force | Out-Null
    New-ItemProperty -Path $RegPath -Name "NoModify" -Value 1 -PropertyType DWord -Force | Out-Null
    New-ItemProperty -Path $RegPath -Name "NoRepair" -Value 1 -PropertyType DWord -Force | Out-Null
    Write-Host "已登錄至 Windows 已安裝的應用程式清單。"
}

Write-Host ""
Write-Host "安裝完成！您現在可以從桌面或開始功能表啟動 TorrentSearch。" -ForegroundColor Green

if (-not $Silent) {
    $ans = Read-Host "是否立即啟動 TorrentSearch？(Y/N，預設 N)"
    if ($ans -match "^[Yy]") {
        Start-Process -FilePath $TargetPythonW -ArgumentList "`"$TargetMainPy`"" -WorkingDirectory $InstallDir
    }
}
