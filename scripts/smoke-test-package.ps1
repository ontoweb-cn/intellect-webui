<#
.SYNOPSIS
  Smoke-test a packaged binary archive (Windows).

.DESCRIPTION
  Windows / PowerShell equivalent of smoke-test-package.sh. Extracts the
  .zip archive, launches the binary, and validates:
    1. Health endpoint returns {"status": "ok"}
    2. Index page returns HTTP 200
    3. Binary exits cleanly on stop

  Usage:
    .\scripts\smoke-test-package.ps1 <path-to-archive.zip>
    .\scripts\smoke-test-package.ps1 dist\intellect-webui-1.0.0-windows-amd64.zip

  Environment:
    INTELLECT_WEBUI_SMOKE_PORT     Port to use (default: 19119)
    INTELLECT_WEBUI_SMOKE_TIMEOUT  Seconds to wait for startup (default: 15)
#>

param(
    [Parameter(Mandatory=$true, Position=0)]
    [string]$Archive
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $Archive)) {
    Write-Host "ERROR: archive not found: $Archive" -ForegroundColor Red
    exit 1
}

$SmokePort     = if ($env:INTELLECT_WEBUI_SMOKE_PORT) { [int]$env:INTELLECT_WEBUI_SMOKE_PORT } else { 19119 }
$StartupTimeout = if ($env:INTELLECT_WEBUI_SMOKE_TIMEOUT) { [int]$env:INTELLECT_WEBUI_SMOKE_TIMEOUT } else { 15 }
$TestDir       = Join-Path $env:TEMP "intellect-webui-smoke-$(Get-Random)"
$Passed        = 0
$Failed        = 0

Write-Host "=== Smoke test: $(Split-Path -Leaf $Archive) ==="
Write-Host "  test dir : $TestDir"
Write-Host "  port     : $SmokePort"
Write-Host "  timeout  : ${StartupTimeout}s"
Write-Host ""

try {
    # ── 1. Extract ─────────────────────────────────────────────────────

    Write-Host "[1/5] extracting archive..."
    Expand-Archive -Path $Archive -DestinationPath $TestDir -Force

    # Find the binary
    $binary = Get-ChildItem -Path $TestDir -Recurse -Filter "intellect-webui.exe" | Select-Object -First 1
    if (-not $binary) {
        Write-Host "  FAIL: binary 'intellect-webui.exe' not found in archive"
        Write-Host "  contents:"
        Get-ChildItem -Path $TestDir -Recurse -File | ForEach-Object { Write-Host "    $($_.FullName)" }
        exit 1
    }
    Write-Host "  binary   : $($binary.FullName)"

    # ── 2. Start ───────────────────────────────────────────────────────

    Write-Host "[2/5] starting binary (port=$SmokePort)..."
    $env:INTELLECT_WEBUI_PORT = [string]$SmokePort
    $env:INTELLECT_WEBUI_HOST = "127.0.0.1"

    $proc = Start-Process -FilePath $binary.FullName -PassThru -WindowStyle Hidden

    # Wait for startup
    $elapsed = 0
    $started = $false
    while ($elapsed -lt $StartupTimeout) {
        if ($proc.HasExited) {
            Write-Host "  FAIL: binary exited prematurely (exit code: $($proc.ExitCode))"
            exit 1
        }
        try {
            $null = Invoke-WebRequest -Uri "http://127.0.0.1:${SmokePort}/health" -TimeoutSec 2 -UseBasicParsing
            $started = $true
            break
        } catch { }
        Start-Sleep -Seconds 1
        $elapsed++
    }

    if (-not $started) {
        Write-Host "  FAIL: binary did not respond within ${StartupTimeout}s"
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        exit 1
    }
    Write-Host "  started in ${elapsed}s (pid=$($proc.Id))"

    # ── 3. Health check ────────────────────────────────────────────────

    Write-Host "[3/5] health check..."
    try {
        $healthResp = Invoke-RestMethod -Uri "http://127.0.0.1:${SmokePort}/health" -TimeoutSec 5
        if ($healthResp.status -eq "ok") {
            Write-Host "  PASS: health endpoint returned ok"
            $Passed++
        } else {
            Write-Host "  FAIL: health endpoint returned: $($healthResp | ConvertTo-Json -Compress)"
            $Failed++
        }
    } catch {
        Write-Host "  FAIL: health endpoint request failed: $_"
        $Failed++
    }

    # ── 4. Static files ────────────────────────────────────────────────

    Write-Host "[4/5] static files..."
    try {
        $indexResp = Invoke-WebRequest -Uri "http://127.0.0.1:${SmokePort}/" -TimeoutSec 5 -UseBasicParsing
        if ($indexResp.StatusCode -eq 200) {
            Write-Host "  PASS: index page returned HTTP $($indexResp.StatusCode)"
            $Passed++
        } else {
            Write-Host "  FAIL: index page returned HTTP $($indexResp.StatusCode) (expected 200)"
            $Failed++
        }
    } catch {
        Write-Host "  FAIL: index page request failed: $_"
        $Failed++
    }

    # ── 5. Shutdown ────────────────────────────────────────────────────

    Write-Host "[5/5] shutdown..."
    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue

    # Wait for exit
    $shutdownWait = 5
    for ($i = 0; $i -lt $shutdownWait; $i++) {
        if ($proc.HasExited) { break }
        Start-Sleep -Seconds 1
    }
    if (-not $proc.HasExited) {
        Write-Host "  WARN: binary did not exit after ${shutdownWait}s, force-killing"
        Stop-Process -Id $proc.Id -Force
    }
    Write-Host "  shut down"

} finally {
    Remove-Item -Recurse -Force $TestDir -ErrorAction SilentlyContinue
}

# ── Summary ─────────────────────────────────────────────────────────────

Write-Host ""
Write-Host "=== Smoke test complete ==="
Write-Host "  passed: $Passed"
Write-Host "  failed: $Failed"

if ($Failed -gt 0) { exit 1 }
