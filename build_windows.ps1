Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

if (-not (Test-Path ".\venv")) {
    python -m venv .\venv
}

$PythonExe = Join-Path $ProjectRoot "venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw "未找到虚拟环境 Python: $PythonExe"
}

& $PythonExe -m pip install --upgrade pip
& $PythonExe -m pip install -r ".\requirements.txt"
& $PythonExe -m pip install pyinstaller pillow

$IconPng = ".\assets\uavrc_logo.png"
$IconIco = ".\assets\uavrc_logo.ico"
$AddonsStubRoot = ".\app\addons_stub"
$Gl3224StubMeta = ".\app\addons_stub\gl3224_upgrade\.uavrc_addon.json"
$VendorUpgradeRoot = ".\extend\GL3224 update tool v1.0"
$VendorUpgradeExe = ".\extend\GL3224 update tool v1.0\FWUpgradeTool.exe"
$BridgePs1 = ".\tools\run_gl3224_bridge_x86.ps1"
$BridgePy = ".\tools\gl3224_bridge_x86.py"
$SpecPath = ".\packaging\uavrc_desktop.spec"
if (-not (Test-Path $IconPng)) {
    throw "未找到图标 PNG 文件: $IconPng"
}
if (-not (Test-Path $AddonsStubRoot)) {
    throw "未找到桌面拓展检测桩目录: $AddonsStubRoot"
}
if (-not (Test-Path $Gl3224StubMeta)) {
    throw "未找到 EMMC U3 PLUS 检测桩: $Gl3224StubMeta"
}
if (-not (Test-Path $VendorUpgradeRoot)) {
    throw "未找到 EMMC U3 PLUS 厂商目录: $VendorUpgradeRoot"
}
if (-not (Test-Path $VendorUpgradeExe)) {
    throw "未找到 EMMC U3 PLUS 主程序: $VendorUpgradeExe"
}
if (-not (Test-Path $BridgePs1)) {
    throw "未找到 GL3224 bridge 脚本: $BridgePs1"
}
if (-not (Test-Path $BridgePy)) {
    throw "未找到 GL3224 bridge Python: $BridgePy"
}
if (-not (Test-Path $SpecPath)) {
    throw "未找到打包规格: $SpecPath"
}

& $PythonExe -c "from PIL import Image; img=Image.open(r'$IconPng').convert('RGBA'); img.save(r'$IconIco', format='ICO', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"

if (Test-Path ".\build") { Remove-Item ".\build" -Recurse -Force }
if (Test-Path ".\dist") { Remove-Item ".\dist" -Recurse -Force }

$mainSrc = Get-Content -Raw -LiteralPath ".\app\main.py"
if ($mainSrc -notmatch 'APP_VERSION\s*=\s*"([^"]+)"') {
    throw "无法在 app\main.py 中解析 APP_VERSION"
}
$AppVersion = $Matches[1]
$ExeBaseName = "UAVRC_EMMC_UFS_Tool_v$AppVersion"
$env:UAVRC_EXE_BASENAME = $ExeBaseName
# Default onedir (faster cold start). Set UAVRC_ONEFILE=1 for legacy single-file.
$OneFile = $env:UAVRC_ONEFILE
$ModeLabel = if ($OneFile -and @("1","true","yes","on") -contains $OneFile.ToLower()) { "onefile" } else { "onedir" }

Write-Host "Building $ExeBaseName ($ModeLabel via $SpecPath)..."

& $PythonExe -m PyInstaller `
    --noconfirm `
    --clean `
    $SpecPath

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller 打包失败，退出码: $LASTEXITCODE"
}

$outDir = Join-Path $ProjectRoot "dist\$ExeBaseName"
$outExeOneDir = Join-Path $outDir "$ExeBaseName.exe"
$outExeOneFile = Join-Path $ProjectRoot "dist\$ExeBaseName.exe"
$portableZip = Join-Path $ProjectRoot "dist\${ExeBaseName}_portable.zip"

if (Test-Path -LiteralPath $outExeOneDir) {
    $mb = [math]::Round(((Get-ChildItem -LiteralPath $outDir -Recurse -File | Measure-Object -Property Length -Sum).Sum) / 1MB, 2)
    Write-Host ""
    Write-Host ("Build OK (onedir): {0}" -f $outExeOneDir)
    Write-Host ("Folder size: {0} MB" -f $mb)
    if (Test-Path -LiteralPath $portableZip) { Remove-Item -LiteralPath $portableZip -Force }
    Compress-Archive -Path $outDir -DestinationPath $portableZip -CompressionLevel Optimal
    $zipMb = [math]::Round((Get-Item -LiteralPath $portableZip).Length / 1MB, 2)
    Write-Host ("Portable zip: {0} ({1} MB)" -f $portableZip, $zipMb)
} elseif (Test-Path -LiteralPath $outExeOneFile) {
    $mb = [math]::Round((Get-Item -LiteralPath $outExeOneFile).Length / 1MB, 2)
    Write-Host ""
    Write-Host ("Build OK (onefile): {0}" -f $outExeOneFile)
    Write-Host ("Size: {0} MB" -f $mb)
} else {
    throw "未找到输出: dist\$ExeBaseName\ 或 dist\$ExeBaseName.exe"
}
