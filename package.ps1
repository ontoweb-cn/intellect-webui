<#
.SYNOPSIS
  Package a Nuitka-built binary into a distributable archive (Windows).

.DESCRIPTION
  Windows / PowerShell equivalent of package.sh. Archives the compiled
  server.exe along with auxiliary files into a .zip distributable.

  Usage:
    .\package.ps1                         # package existing server.exe
    .\package.ps1 -Build                  # build (onefile) then package
    .\package.ps1 -Build -BundleAgent     # build with agent then package

  Environment:
    INTELLECT_WEBUI_VERSION   Version string (default: git describe --tags --always)
    INTELLECT_WEBUI_OUTPUT    Output directory (default: dist\)
#>

param(
    [switch]$Build,
    [switch]$BundleAgent
)

$ErrorActionPreference = "Stop"

# ── Platform detection ──────────────────────────────────────────────────

$OS = if ($IsWindows -or $env:OS -eq "Windows_NT") { "Windows" } else { "Unknown" }
$Arch = if ([Environment]::Is64BitOperatingSystem) { "amd64" } else { "x86" }

try {
    $archInfo = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture
    if ($archInfo -eq "Arm64") { $Arch = "arm64" }
} catch { }

$Platform = if ($OS -eq "Windows") { "windows" } else { $OS.ToLower() }
$Target = "${Platform}-${Arch}"

# ── Version ─────────────────────────────────────────────────────────────

$Version = if ($env:INTELLECT_WEBUI_VERSION) {
    $env:INTELLECT_WEBUI_VERSION
} else {
    $gitTag = git describe --tags --always 2>$null
    if ($LASTEXITCODE -eq 0 -and $gitTag) {
        $gitTag.Trim()
    } else {
        "dev"
    }
}

# ── Paths ───────────────────────────────────────────────────────────────

$ScriptDir  = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutputDir  = if ($env:INTELLECT_WEBUI_OUTPUT) { $env:INTELLECT_WEBUI_OUTPUT } else { Join-Path $ScriptDir "dist" }
$BinarySrc  = Join-Path $ScriptDir "server.exe"
$PkgName    = "intellect-webui-${Version}-${Target}"
$Staging    = Join-Path $env:TEMP "intellect-webui-pkg-$(Get-Random)"

Write-Host "=== Intellect WebUI package ==="
Write-Host "  version      : $Version"
Write-Host "  platform     : $Target"
Write-Host "  output       : $OutputDir"
Write-Host ""

# ── Build (if requested) ────────────────────────────────────────────────

if ($Build) {
    $buildArgs = @("-Onefile", "-Clean")
    if ($BundleAgent) { $buildArgs += "-BundleAgent" }

    Write-Host "[build] running .\build.ps1 $($buildArgs -join ' ')..."
    & (Join-Path $ScriptDir "build.ps1") @buildArgs
    if ($LASTEXITCODE -ne 0) { throw "build.ps1 failed" }
}

# ── Verify binary ───────────────────────────────────────────────────────

if (-not (Test-Path $BinarySrc)) {
    Write-Host "ERROR: server.exe not found at $BinarySrc" -ForegroundColor Red
    Write-Host "Run '.\build.ps1 -Onefile' first, or use '.\package.ps1 -Build'." -ForegroundColor Red
    exit 1
}

$binarySize = "{0:N1} MB" -f ((Get-Item $BinarySrc).Length / 1MB)
Write-Host "[verify] binary found: $BinarySrc ($binarySize)"

# ── Stage ───────────────────────────────────────────────────────────────

$StagingPkg = Join-Path $Staging $PkgName
New-Item -ItemType Directory -Path $StagingPkg -Force | Out-Null

# binary
$destBinary = Join-Path $StagingPkg "intellect-webui.exe"
Copy-Item $BinarySrc $destBinary
Write-Host "[stage] intellect-webui.exe"

# auxiliary files
@(".env.example", "README.md", "start.sh", "start.ps1", "ctl.sh") | ForEach-Object {
    $src = Join-Path $ScriptDir $_
    if (Test-Path $src) {
        Copy-Item $src $StagingPkg
        Write-Host "[stage] $_"
    }
}

$licenseSrc = Join-Path $ScriptDir "LICENSE"
if (Test-Path $licenseSrc) {
    Copy-Item $licenseSrc $StagingPkg
    Write-Host "[stage] LICENSE"
}

# ── Archive ─────────────────────────────────────────────────────────────

New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
$archivePath = Join-Path $OutputDir "${PkgName}.zip"

if (Test-Path $archivePath) { Remove-Item $archivePath -Force }

Compress-Archive -Path $StagingPkg -DestinationPath $archivePath -CompressionLevel Optimal

$archiveSize = "{0:N1} MB" -f ((Get-Item $archivePath).Length / 1MB)
Write-Host "[archive] $archivePath ($archiveSize)"

# ── Checksum ────────────────────────────────────────────────────────────

try {
    $hash = (Get-FileHash -Path $archivePath -Algorithm SHA256).Hash.ToLower()
    $checksumPath = Join-Path $OutputDir "${PkgName}.zip.sha256"
    "${hash}  ${PkgName}.zip" | Out-File -FilePath $checksumPath -Encoding ASCII
    Write-Host "[checksum] $checksumPath"
} catch {
    Write-Host "[checksum] WARNING: could not compute SHA256 — $_" -ForegroundColor Yellow
}

# ── Cleanup ─────────────────────────────────────────────────────────────

Remove-Item -Recurse -Force $Staging -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "=== Package complete ==="
Write-Host "  archive  : $archivePath ($archiveSize)"
Write-Host "  checksum : $checksumPath"
Write-Host "  contents :"
try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::OpenRead($archivePath)
    $zip.Entries | ForEach-Object { Write-Host "    $($_.FullName)" }
    $zip.Dispose()
} catch {
    Write-Host "    (could not list contents)"
}
