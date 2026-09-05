$ErrorActionPreference = "Stop"

# NOTE:
# We intentionally avoid PowerShell 'param(...)' here because it must be the first
# statement in a script; some environments also behave unexpectedly when running
# under wrappers. We parse $Args manually for maximum compatibility.
#
# Usage examples:
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 probe
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 usb-scan 05E3
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 ustor-open-close 0
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 ustor-get-fwinfo-raw 0 256
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 ustor-get-bootinfo-raw 0 512
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 ustor-read-config 0
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 ustor-read-eep-extrom 0 0 512
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 ustor-get-serial 0
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 gl3224-preflight 0
#   powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 ustor-write-external-rom 0 "C:\path\to\1209.bin" 4096 1
#   6th: simulate | nosim (nosim = real USB)
#   7th: prep_boot 1|0  (default 1 -> --prep-boot)
#   8th: continue_on_erase_fail 1|0
#   9th: allow_verify_fail 1|0
#   10th: verify 1|0  (default 1 -> --verify)

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $scriptDir "..")).Path

# frozen 场景下可由主程序设置，将 x86 embed Python 缓存放到用户可写目录
$customRuntime = [string]$env:UAVRC_GL3224_RUNTIME_ROOT
if ($customRuntime -and $customRuntime.Trim().Length -gt 0) {
  $runtimeDir = $customRuntime.Trim()
} else {
  $runtimeDir = Join-Path $RepoRoot ".cache\gl3224_x86_runtime"
}

$PyVersion = "3.10.11"
$Cmd = "probe"
$Vid = ""
$Index = 0

if ($Args.Count -ge 1) { $Cmd = [string]$Args[0] }
if ($Args.Count -ge 2) {
  if ($Cmd -eq "usb-scan") { $Vid = [string]$Args[1] }
  if ($Cmd -eq "ustor-open-close") { $Index = [int]$Args[1] }
  if ($Cmd -eq "ustor-read-flashid") { $Index = [int]$Args[1] }
  if ($Cmd -eq "ustor-read-config") { $Index = [int]$Args[1] }
  if ($Cmd -eq "ustor-read-eep-extrom") { $Index = [int]$Args[1] }
  if ($Cmd -eq "ustor-get-serial") { $Index = [int]$Args[1] }
  if ($Cmd -eq "gl3224-preflight") { $Index = [int]$Args[1] }
}
if ($Args.Count -ge 3) {
  if ($Cmd -eq "ustor-read-flashid") { $FlashLen = [int]$Args[2] }
  if ($Cmd -eq "ustor-get-fwinfo-raw") { $FwRawSize = [int]$Args[2] }
  if ($Cmd -eq "ustor-get-bootinfo-raw") { $BootSize = [int]$Args[2] }
  if ($Cmd -eq "ustor-read-eep-extrom") { $EepOffset = [int]$Args[2] }
}
if ($Args.Count -ge 4) {
  if ($Cmd -eq "ustor-read-eep-extrom") { $EepLen = [int]$Args[3] }
}

$pyDir = Join-Path $runtimeDir ("python-" + $PyVersion + "-embed-win32")
$pyExe = Join-Path $pyDir "python.exe"

if (!(Test-Path $pyExe)) {
  New-Item -ItemType Directory -Force -Path $runtimeDir | Out-Null
  $zipName = "python-$PyVersion-embed-win32.zip"
  $zipPath = Join-Path $runtimeDir $zipName
  $url = "https://www.python.org/ftp/python/$PyVersion/$zipName"

  Write-Host "Downloading x86 embeddable Python: $url" -ForegroundColor Cyan
  Invoke-WebRequest -Uri $url -OutFile $zipPath

  if (Test-Path $pyDir) { Remove-Item -Recurse -Force $pyDir }
  New-Item -ItemType Directory -Force -Path $pyDir | Out-Null
  Expand-Archive -LiteralPath $zipPath -DestinationPath $pyDir -Force
}

# Sanity check: ensure x86 python
& $pyExe -c "import sys,struct; print('python_bits=',struct.calcsize('P')*8); assert struct.calcsize('P')*8==32"

$bridge = Join-Path $RepoRoot "tools\\gl3224_bridge_x86.py"
if (!(Test-Path $bridge)) { throw "bridge not found: $bridge" }

# Use $pyArgs only — never assign to $args, it overwrites PowerShell's automatic $Args.
$pyArgs = @($bridge, "--repo-root", $RepoRoot, $Cmd)
if ($Cmd -eq "usb-scan" -and $Vid) { $pyArgs += @("--vid", $Vid) }
if ($Cmd -eq "ustor-open-close") { $pyArgs += @("--index", "$Index") }
if ($Cmd -eq "ustor-read-flashid") {
  $pyArgs += @("--index", "$Index")
  if ($FlashLen) { $pyArgs += @("--len", "$FlashLen") }
}
if ($Cmd -eq "ustor-get-fwinfo-raw") {
  $pyArgs += @("--index", "$Index")
  if ($FwRawSize) { $pyArgs += @("--size", "$FwRawSize") }
}
if ($Cmd -eq "ustor-get-bootinfo-raw") {
  $pyArgs += @("--index", "$Index")
  if ($BootSize) { $pyArgs += @("--size", "$BootSize") }
}
if ($Cmd -eq "ustor-read-config") {
  $pyArgs += @("--index", "$Index")
}
if ($Cmd -eq "ustor-read-eep-extrom") {
  $pyArgs += @("--index", "$Index")
  if ($EepOffset -ne $null) { $pyArgs += @("--offset", "$EepOffset") }
  if ($EepLen) { $pyArgs += @("--len", "$EepLen") }
}
if ($Cmd -eq "ustor-get-serial") {
  $pyArgs += @("--index", "$Index")
}
if ($Cmd -eq "gl3224-preflight") {
  $pyArgs += @("--index", "$Index")
}

# Self-service flash: overwrite $pyArgs completely (index, file path, chunk bytes, erase 1|0).
if ($Cmd -eq "ustor-write-external-rom") {
  if ($Args.Count -lt 3) {
    throw "ustor-write-external-rom: need <index> <filePath> [chunk=4096] [erase=1|0]"
  }
  $wIndex = [int]$Args[1]
  $wFile = [string]$Args[2]
  $wChunk = 4096
  if ($Args.Count -ge 4) { $wChunk = [int]$Args[3] }
  $wErase = 1
  if ($Args.Count -ge 5) { $wErase = [int]$Args[4] }
  $wSim = 0
  if ($Args.Count -ge 6) {
    $sx = [string]$Args[5]
    if ($sx -eq "simulate" -or $sx -eq "1" -or $sx -eq "true") { $wSim = 1 }
  }
  $wPrep = 1
  if ($Args.Count -ge 7) {
    $pv = [string]$Args[6]
    if ($pv -eq "0" -or $pv -eq "no" -or $pv -eq "false") { $wPrep = 0 }
  }
  $wContErase = 0
  if ($Args.Count -ge 8) {
    try { if ([int]$Args[7] -ne 0) { $wContErase = 1 } } catch {}
  }
  $wAllowVF = 0
  if ($Args.Count -ge 9) {
    try { if ([int]$Args[8] -ne 0) { $wAllowVF = 1 } } catch {}
  }
  $wVerify = 1
  if ($Args.Count -ge 10) {
    try { if ([int]$Args[9] -eq 0) { $wVerify = 0 } } catch {}
  }
  $pyArgs = @($bridge, "--repo-root", $RepoRoot, "ustor-write-external-rom", "--index", "$wIndex", "--file", $wFile, "--chunk", "$wChunk")
  if ($wErase -ne 0) { $pyArgs += "--erase" } else { $pyArgs += "--no-erase" }
  if ($wPrep -ne 0) { $pyArgs += "--prep-boot" } else { $pyArgs += "--no-prep-boot" }
  if ($wContErase -ne 0) { $pyArgs += "--continue-on-erase-fail" }
  if ($wAllowVF -ne 0) { $pyArgs += "--allow-verify-fail" }
  if ($wVerify -ne 0) { $pyArgs += "--verify" } else { $pyArgs += "--no-verify" }
  if ($wSim -ne 0) { $pyArgs += "--simulate-success" }
}

Write-Host ("Running: " + $pyExe + " " + ($pyArgs -join " ")) -ForegroundColor DarkGray
& $pyExe @pyArgs

