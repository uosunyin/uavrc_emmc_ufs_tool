Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

# Build onedir (and portable zip) first.
.\build_windows.ps1

$mainSrc = Get-Content -Raw -LiteralPath ".\app\main.py"
if ($mainSrc -notmatch 'APP_VERSION\s*=\s*"([^"]+)"') {
    throw "Cannot parse APP_VERSION from app\main.py"
}
$AppVersion = $Matches[1]
$MyAppExeName = "UAVRC_EMMC_UFS_Tool_v$AppVersion.exe"
$MyAppDirName = "UAVRC_EMMC_UFS_Tool_v$AppVersion"

$appDir = Join-Path $ProjectRoot "dist\$MyAppDirName"
$appExe = Join-Path $appDir $MyAppExeName
if (-not (Test-Path -LiteralPath $appExe)) {
    throw "onedir output missing: $appExe (do not set UAVRC_ONEFILE=1 for installer)"
}

$isccCmd = (Get-Command iscc -ErrorAction SilentlyContinue)
$isccPath = $null
if ($isccCmd) {
    $isccPath = $isccCmd.Source
} else {
    $knownPaths = @(
        'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
        'C:\Program Files\Inno Setup 6\ISCC.exe'
    )
    foreach ($p in $knownPaths) {
        if (Test-Path $p) {
            $isccPath = $p
            break
        }
    }
}

if (-not $isccPath) {
    Write-Host ""
    Write-Host "Inno Setup (iscc) not found. EXE build is completed."
    Write-Host "Install Inno Setup, then rerun .\build_installer.ps1 to generate setup.exe."
    exit 0
}

& $isccPath `
    "/DMyAppVersion=$AppVersion" `
    "/DMyAppExeName=$MyAppExeName" `
    "/DMyAppDirName=$MyAppDirName" `
    ".\installer.iss"

Write-Host ""
$setupExe = Get-ChildItem -Path "$ProjectRoot\dist" -Filter "UAVRC_EMMC_UFS_Tool_Setup*.exe" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
if ($setupExe) {
    Write-Host "Installer generated: $($setupExe.FullName)"
} else {
    Write-Host "Installer: check dist for UAVRC_EMMC_UFS_Tool_Setup*.exe"
}
