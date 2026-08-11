<#
.SYNOPSIS
  Build a standalone native binary for Intellect Web UI via Nuitka (Windows).

.DESCRIPTION
  Windows / PowerShell equivalent of build.sh. Supports standalone and onefile
  modes, with optional agent bundling.

  Usage:
    .\build.ps1                         # standalone build → server.dist\
    .\build.ps1 -Onefile                # single-file build → server.exe
    .\build.ps1 -Onefile -BundleAgent   # release build with intellect-team[all] (x86_64 only; arm64 is always slim)
    .\build.ps1 -Clean                  # remove all build artifacts

  Environment:
    INTELLECT_AGENT_REPO    Path to intellect-team checkout (default: ..\intellect-team)
    INTELLECT_WEBUI_OUTPUT  Output directory for onefile builds
    HINDSIGHT_CLIENT_VERSION Pin for hindsight-client (default: 0.6.1)
#>

param(
    [switch]$Onefile,
    [switch]$Standalone,
    [switch]$Clean,
    [switch]$BundleAgent
)

$ErrorActionPreference = "Stop"

# ── Mode ──────────────────────────────────────────────────────────────────────

$Mode = "standalone"
if ($Onefile) { $Mode = "onefile" }

# ── Platform detection ────────────────────────────────────────────────────────

$OS = if ($IsWindows -or $env:OS -eq "Windows_NT") { "Windows" } else { "Unknown" }
$Arch = if ([Environment]::Is64BitOperatingSystem) { "amd64" } else { "x86" }

# Normalize: use arm64 detection if available
try {
    $archInfo = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture
    if ($archInfo -eq "Arm64") { $Arch = "arm64" }
} catch { }

# ── arm64/aarch64 guard: -BundleAgent is unsupported ─────────────────────
# Nuitka compiles the bundled agent stack to ~230MB of .text; on aarch64 the
# BL instruction can only reach ±128MB and the linker emits no long-branch
# veneers for internal calls, so the link fails with
# "relocation truncated to fit: R_AARCH64_CALL26". On arm64 the compiled
# binary is always slim (webui core only). Full agent on arm64 uses the
# pure-pip Docker images (Dockerfile.intranet / Dockerfile).
if ($BundleAgent -and $Arch -eq "arm64") {
    Write-Host "WARNING: -BundleAgent is NOT supported on arm64/aarch64." -ForegroundColor Yellow
    Write-Host "         The agent stack compiles to ~230MB of .text, beyond the aarch64"
    Write-Host "         BL instruction's ±128MB branch range; the link fails with"
    Write-Host "         'relocation truncated to fit: R_AARCH64_CALL26'."
    Write-Host "         Building a SLIM binary (webui core only, NO agent bundled)."
    Write-Host "         For full agent features on arm64, use the pure-pip Docker images"
    Write-Host "         (Dockerfile.intranet / Dockerfile)."
    $BundleAgent = $false
}

$Platform = if ($OS -eq "Windows") { "windows" } else { $OS.ToLower() }
$Target = "${Platform}-${Arch}"

$StaticDir  = if ($env:INTELLECT_WEBUI_STATIC_DIR) { $env:INTELLECT_WEBUI_STATIC_DIR } else { "webui" }
$OutputDir  = if ($env:INTELLECT_WEBUI_OUTPUT)     { $env:INTELLECT_WEBUI_OUTPUT }     else { "." }
$ScriptDir  = Split-Path -Parent $MyInvocation.MyCommand.Path
$AgentRepo  = if ($env:INTELLECT_AGENT_REPO) { $env:INTELLECT_AGENT_REPO } else { Join-Path $ScriptDir "..\intellect-team" }
$BuildVenv  = if ($env:INTELLECT_WEBUI_BUILD_VENV) { $env:INTELLECT_WEBUI_BUILD_VENV } else { Join-Path $env:TEMP "intellect-webui-build-venv" }
$HindsightVersion = if ($env:HINDSIGHT_CLIENT_VERSION) { $env:HINDSIGHT_CLIENT_VERSION } else { "0.6.1" }

Write-Host "=== Intellect WebUI binary build ==="
Write-Host "  platform     : $Target"
Write-Host "  mode         : $Mode"
Write-Host "  bundle-agent : $BundleAgent"
Write-Host ""

# ── Clean ─────────────────────────────────────────────────────────────────────

if ($Clean) {
    Write-Host "[clean] removing previous build artifacts..."
    @("$ScriptDir\server.build", "$ScriptDir\server.onefile-build",
      "$ScriptDir\server.exe", "$ScriptDir\server.dist") | ForEach-Object {
        if (Test-Path $_) { Remove-Item -Recurse -Force $_ }
    }
    if (Test-Path $BuildVenv) { Remove-Item -Recurse -Force $BuildVenv }
}

# ── Mode flag ─────────────────────────────────────────────────────────────────

$ModeFlag = "--standalone"
$OutputName = "intellect-webui-${Target}"
if ($Mode -eq "onefile") {
    $ModeFlag = "--onefile"
}

Push-Location $ScriptDir
try {
    # ── Python / dependencies ─────────────────────────────────────────────────

    if ($BundleAgent) {
        $uvCmd = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue
        if (-not $uvCmd) {
            Write-Host "ERROR: uv required for -BundleAgent (install: https://docs.astral.sh/uv/)" -ForegroundColor Red
            exit 1
        }

        $agentPyproject = Join-Path $AgentRepo "pyproject.toml"
        if (-not (Test-Path $agentPyproject)) {
            Write-Host "ERROR: intellect-team not found at $AgentRepo" -ForegroundColor Red
            exit 1
        }

        Write-Host "[venv] creating build virtualenv at $BuildVenv..."
        & uv venv $BuildVenv
        if ($LASTEXITCODE -ne 0) { throw "uv venv failed" }

        $venvPython = Join-Path $BuildVenv "Scripts\python.exe"

        Write-Host "[venv] installing dependencies..."
        & uv pip install --python $venvPython --no-cache `
            -r requirements.txt `
            nuitka cython ordered-set pyyaml cryptography
        if ($LASTEXITCODE -ne 0) { throw "uv pip install (core) failed" }

        & uv pip install --python $venvPython --no-cache `
            "$AgentRepo[all]" `
            "hindsight-client==$HindsightVersion"
        if ($LASTEXITCODE -ne 0) { throw "uv pip install (agent) failed" }

        Write-Host "[venv] verifying imports..."
        & $venvPython -c "import agent; import yaml; import intellect_cli"
        if ($LASTEXITCODE -ne 0) { throw "import verification failed" }

        $Python = $venvPython
    } else {
        $pythonCmd = Get-Command python3 -CommandType Application -ErrorAction SilentlyContinue
        if (-not $pythonCmd) {
            $pythonCmd = Get-Command python -CommandType Application -ErrorAction SilentlyContinue
        }
        if (-not $pythonCmd) {
            Write-Host "ERROR: python3 not found" -ForegroundColor Red
            exit 1
        }
        $Python = $pythonCmd.Source

        # Verify nuitka
        & $Python -c "import nuitka" 2>$null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "ERROR: nuitka not installed. Run: pip install nuitka" -ForegroundColor Red
            exit 1
        }

        # Verify required packages
        foreach ($pkg in @("yaml", "cryptography")) {
            & $Python -c "import $pkg" 2>$null
            if ($LASTEXITCODE -ne 0) {
                Write-Host "ERROR: $pkg not installed. Run: pip install -r requirements.txt" -ForegroundColor Red
                exit 1
            }
        }
    }

    # ── Nuitka build ──────────────────────────────────────────────────────────

    $nuitkaArgs = @(
        "-m", "nuitka",
        $ModeFlag,
        "--include-data-dir=static=$StaticDir",
        "--assume-yes-for-downloads"
    )

    if ($BundleAgent) {
        $nuitkaArgs += "--include-package-data=agent"
    }

    $nuitkaArgs += "server.py"

    Write-Host "[nuitka] building with: $Python $($nuitkaArgs -join ' ')"
    & $Python $nuitkaArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: Nuitka build failed" -ForegroundColor Red
        exit 1
    }

    # ── Output ────────────────────────────────────────────────────────────────

    New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null

    if ($Mode -eq "standalone") {
        $distExe = Join-Path $ScriptDir "server.dist\server.exe"
        if (Test-Path $distExe) {
            $size = "{0:N1} MB" -f ((Get-Item $distExe).Length / 1MB)
            Write-Host ""
            Write-Host "=== Build complete ==="
            Write-Host "  binary : server.dist\server.exe ($size)"
            Write-Host "  dist   : server.dist\"
            Write-Host "  target : $Target"
        } else {
            Write-Host "ERROR: build failed — server.dist\server.exe not found" -ForegroundColor Red
            exit 1
        }
    } else {
        $onefileExe = Join-Path $ScriptDir "server.exe"
        if (Test-Path $onefileExe) {
            $destFile = Join-Path $OutputDir "${OutputName}.exe"
            Copy-Item $onefileExe $destFile -Force
            $size = "{0:N1} MB" -f ((Get-Item $destFile).Length / 1MB)
            Write-Host ""
            Write-Host "=== Build complete ==="
            Write-Host "  binary : $destFile ($size)"
            Write-Host "  target : $Target"
        } else {
            Write-Host "ERROR: build failed — server.exe not found" -ForegroundColor Red
            exit 1
        }
    }
} finally {
    Pop-Location
}
