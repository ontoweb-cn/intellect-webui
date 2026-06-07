<#
.SYNOPSIS
  Quartz Vault Build Script (Windows / PowerShell equivalent of build.sh).

.DESCRIPTION
  Builds a static Quartz site from a markdown wiki directory on Windows.
  Called by the WebUI server during vault builds.

  Usage:
    .\quartz\build.ps1 <wiki_source_path> <vault_output_path> [site_title] [base_path]

  Arguments:
    wiki_source_path  — Path to the markdown wiki (e.g. C:\Users\me\wiki)
    vault_output_path — Where to write the built static site
    site_title        — HTML <title> and site name (default: "LLM Wiki")
    base_path         — URL base path prefix (default: "/vault")

  Prerequisites:
    - Node.js >= 18
    - git, npm
    - Network access to clone https://github.com/jackyzha0/quartz

  Exit codes:
    0 — Build succeeded
    1 — Usage / argument error
    2 — Prerequisites not met
    3 — Quartz build failed
    4 — Output copy failed
#>

param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$WikiSource,

    [Parameter(Mandatory = $true, Position = 1)]
    [string]$VaultOutput,

    [Parameter(Position = 2)]
    [string]$SiteTitle = "LLM Wiki",

    [Parameter(Position = 3)]
    [string]$BasePath = "/vault"
)

$ErrorActionPreference = "Stop"

# ── Resolve paths ─────────────────────────────────────────────────────────────

# Resolve to absolute paths
try {
    $WikiSource = (Resolve-Path $WikiSource -ErrorAction Stop).Path
} catch {
    Write-Host "Error: wiki source directory does not exist: $WikiSource"
    exit 1
}

if (-not (Test-Path $WikiSource -PathType Container)) {
    Write-Host "Error: wiki source directory does not exist: $WikiSource"
    exit 1
}

# Create output directory if needed, then resolve
New-Item -ItemType Directory -Path $VaultOutput -Force | Out-Null
$VaultOutput = (Resolve-Path $VaultOutput).Path

# ── Prerequisites ─────────────────────────────────────────────────────────────

if (-not (Get-Command node -CommandType Application -ErrorAction SilentlyContinue)) {
    Write-Host "Error: Node.js is required but not found in PATH"
    exit 2
}

try {
    $nodeVersion = (node -v) -replace 'v', ''
    $nodeMajor = [int]($nodeVersion -split '\.')[0]
    if ($nodeMajor -lt 18) {
        Write-Host "Error: Node.js >= 18 required, found node $nodeVersion"
        exit 2
    }
} catch {
    Write-Host "Error: Could not determine Node.js version"
    exit 2
}

# Quartz v4.5+ requires Node >= 22; we use --ignore-engines so npm install
# succeeds on Node 18/20. To pin a specific Quartz release, set the env var:
#   $env:QUARTZ_GIT_REF = "v4.4.0"

# ── Quartz project directory ──────────────────────────────────────────────────

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$QuartzHome = if ($env:QUARTZ_HOME) { $env:QUARTZ_HOME } else { Join-Path $env:USERPROFILE ".quartz" }
$QuartzProject = Join-Path $QuartzHome "project"
$QuartzGitUrl = if ($env:QUARTZ_GIT_URL) { $env:QUARTZ_GIT_URL } else { "https://github.com/jackyzha0/quartz.git" }
$QuartzGitRef = if ($env:QUARTZ_GIT_REF) { $env:QUARTZ_GIT_REF } else { "v4" }

function Test-QuartzSsgProject {
    param([string]$Path)
    return (Test-Path (Join-Path $Path "quartz\bootstrap-cli.mjs"))
}

function Invoke-QuartzBootstrap {
    param([string]$Dest)

    if (-not (Get-Command git -CommandType Application -ErrorAction SilentlyContinue)) {
        Write-Host "Error: git is required to clone Quartz (jackyzha0/quartz)"
        exit 2
    }

    Write-Host "── Cloning Quartz SSG from $QuartzGitUrl (ref: $QuartzGitRef) ──"
    Remove-Item -Recurse -Force $Dest -ErrorAction SilentlyContinue

    $cloned = $false
    try {
        git clone --depth 1 --branch $QuartzGitRef $QuartzGitUrl $Dest 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { $cloned = $true }
    } catch { }

    if (-not $cloned) {
        Write-Host "── Ref $QuartzGitRef unavailable; cloning default branch ──"
        try {
            git clone --depth 1 $QuartzGitUrl $Dest 2>&1 | Out-Null
            if ($LASTEXITCODE -ne 0) { throw }
        } catch {
            Write-Host "Error: failed to clone Quartz from $QuartzGitUrl"
            Write-Host "Hint: the npm package 'quartz' is NOT the SSG — set QUARTZ_GIT_URL to a reachable mirror."
            exit 2
        }
    }

    Push-Location $Dest
    try {
        if (Test-Path "package-lock.json") {
            npm ci --ignore-engines
            if ($LASTEXITCODE -ne 0) { npm install --ignore-engines }
        } else {
            npm install --ignore-engines
        }
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Error: npm install failed"
            exit 2
        }
        npx quartz plugin install --from-config 2>$null
    } finally {
        Pop-Location
    }
    Write-Host "── Quartz SSG ready at $Dest ──"
}

if (-not (Test-QuartzSsgProject $QuartzProject)) {
    if (Test-Path $QuartzProject) {
        Write-Host "── Removing invalid Quartz install at $QuartzProject ──"
        Write-Host "   (npm install quartz installs the wrong package — must clone jackyzha0/quartz)"
        Remove-Item -Recurse -Force $QuartzProject
    }
    New-Item -ItemType Directory -Path $QuartzHome -Force | Out-Null
    Invoke-QuartzBootstrap $QuartzProject
}

# ── Prepare build workspace ───────────────────────────────────────────────────

Push-Location $QuartzProject
try {
    # Always apply Intellect vault config (title, baseUrl, wiki ignorePatterns)
    $configTs = Join-Path $ScriptDir "quartz.config.ts"
    if (Test-Path $configTs) {
        Copy-Item $configTs "quartz.config.ts" -Force
    }

    # Copy quartz.layout.ts template
    $layoutTs = Join-Path $ScriptDir "quartz.layout.ts"
    if ((Test-Path $layoutTs) -and (-not (Test-Path "quartz.layout.ts"))) {
        Copy-Item $layoutTs "quartz.layout.ts"
    }

    # Override site title, host, and base path for this build
    $env:QUARTZ_SITE_TITLE = $SiteTitle
    $env:QUARTZ_BASE_PATH  = $BasePath
    $env:QUARTZ_BASE_HOST  = if ($env:QUARTZ_BASE_HOST) { $env:QUARTZ_BASE_HOST } else { "127.0.0.1:9119" }

    # Replace content symlink with current wiki source
    # Windows: use directory junction (mklink /J), fall back to robocopy
    Remove-Item -Recurse -Force "content" -ErrorAction SilentlyContinue
    try {
        New-Item -ItemType Junction -Path "content" -Target $WikiSource -ErrorAction Stop | Out-Null
        Write-Host "── Content junction created: content -> $WikiSource ──"
    } catch {
        # Junction failed (requires admin or Developer Mode) — use copy
        Write-Host "── Junction not available; copying wiki content (one-time) ──"
        Copy-Item -Path "$WikiSource\*" -Destination "content" -Recurse -Force
    }

    # ── Build ─────────────────────────────────────────────────────────────────

    Write-Host "── Building Quartz vault ──"
    Write-Host "  Source:  $WikiSource"
    Write-Host "  Output:  $VaultOutput"
    Write-Host "  Title:   $SiteTitle"
    Write-Host "  Base:    $BasePath"

    $buildOutput = npx quartz build 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Host $buildOutput
        Write-Host "Error: Quartz build failed (exit 3). Check Node >= 18, git clone, and wiki markdown."
        exit 3
    }
    Write-Host "── Build succeeded ──"

    # ── Copy output ───────────────────────────────────────────────────────────

    $publicDir = Join-Path $QuartzProject "public"
    if (Test-Path $publicDir) {
        Write-Host "── Copying output to $VaultOutput ──"
        # Clean output directory
        Get-ChildItem -Path $VaultOutput -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
        # Copy public contents
        Copy-Item -Path "$publicDir\*" -Destination $VaultOutput -Recurse -Force -ErrorAction Stop
        Write-Host "── Vault ready at $VaultOutput ──"
    } else {
        if (Test-Path (Join-Path $VaultOutput "index.html")) {
            Write-Host "── Vault ready at $VaultOutput ──"
        } else {
            Write-Host "Warning: no output found. Check Quartz configuration."
            exit 3
        }
    }
} finally {
    Pop-Location
}
