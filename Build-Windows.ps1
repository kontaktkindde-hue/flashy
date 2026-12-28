param(
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") { throw "Run this build on a Windows machine." }

$Source = Join-Path $PSScriptRoot "usr/lib/flashy"
$Build = Join-Path $PSScriptRoot "build-windows"
$Environment = Join-Path $Build "venv"
$BuildPython = Join-Path $Environment "Scripts/python.exe"

function Invoke-BuildPython {
    & $BuildPython @args
    if ($LASTEXITCODE -ne 0) { throw "Python failed with exit code $LASTEXITCODE." }
}

if (-not (Test-Path $BuildPython)) {
    & $Python -m venv $Environment
    if ($LASTEXITCODE -ne 0) { throw "Could not create the build environment." }
}
Invoke-BuildPython -m pip install "pywebview==5.4" "pyinstaller>=6,<7"

$Ui = Join-Path $Source "flashy/ui"
$Res = Join-Path $Source "flashy/res"
$License = Join-Path $Source "LICENSE"
$Copyright = Join-Path $PSScriptRoot "usr/share/doc/flashy/copyright"

Push-Location $Source
try {
    Invoke-BuildPython -m PyInstaller --noconfirm --clean --onefile --windowed --name Flashy `
        --icon (Join-Path $Res "flashy.ico") `
        --workpath (Join-Path $Build "work") --distpath (Join-Path $Build "dist") `
        --specpath $Build --paths $Source --collect-all webview `
        --add-data "${Ui};flashy/ui" --add-data "${Res};flashy/res" `
        --add-data "${License};." --add-data "${Copyright};licenses" `
        --hidden-import flashy.platform_windows --hidden-import flashy.uninstall_windows --hidden-import webview.platforms.edgechromium run.py

    $Dist = Join-Path $Build "dist"
    $Payload = Join-Path $Build "payload"
    Remove-Item $Payload -Recurse -Force -ErrorAction SilentlyContinue
    New-Item $Payload -ItemType Directory | Out-Null
    Copy-Item (Join-Path $Dist "Flashy.exe") $Payload
    Copy-Item $License (Join-Path $Payload "LICENSE.txt")
    Invoke-BuildPython -m PyInstaller --noconfirm --clean --onefile --windowed --uac-admin --name Flashy-Setup `
        --icon (Join-Path $Res "flashy.ico") `
        --workpath (Join-Path $Build "work") --distpath $Dist --specpath $Build --paths $Source `
        --add-data "${Res};flashy/res" --add-data "${Payload};payload" `
        (Join-Path $PSScriptRoot "installer/windows_setup.py")
} finally {
    Pop-Location
}
Write-Output (Join-Path $Build "dist/Flashy.exe")
Write-Output (Join-Path $Build "dist/Flashy-Setup.exe")
