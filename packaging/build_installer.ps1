$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$PythonExe = Join-Path $RootDir ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw "Virtual environment python not found at $PythonExe"
}

& $PythonExe (Join-Path $PSScriptRoot "make_icon.py")
if ($LASTEXITCODE -ne 0) { throw "make_icon.py failed" }

& $PythonExe (Join-Path $PSScriptRoot "assemble_package.py")
if ($LASTEXITCODE -ne 0) { throw "assemble_package.py failed" }
