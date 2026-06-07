<#
.SYNOPSIS
  Intellect WebUI daemon control (Windows / PowerShell equivalent of ctl.sh).

.DESCRIPTION
  Start, stop, restart, check status, or tail logs for the Intellect WebUI
  server running as a background process on Windows.

  Environment variables (same as ctl.sh):
    INTELLECT_HOME              Base directory (default: %LOCALAPPDATA%\.intellect)
    INTELLECT_WEBUI_PID_FILE    Override PID file path
    INTELLECT_WEBUI_LOG_FILE    Override log file path
    INTELLECT_WEBUI_HOST        Bind host (default: 127.0.0.1)
    INTELLECT_WEBUI_PORT        Bind port (default: 9119)
    INTELLECT_WEBUI_STATE_DIR   State directory (default: %INTELLECT_HOME%\webui)
    INTELLECT_WEBUI_PYTHON      Python executable override

.COMMANDS
  start [args]    Start the WebUI as a background process
  stop            Stop the running daemon
  restart [args]  Stop then start
  status          Show daemon status, host/port, log, health
  logs [options]  Tail the daemon log (default: last 100 lines, follow)
#>

param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "restart", "status", "logs", "help")]
    [string]$Command = "help",

    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RemainingArgs
)

$ErrorActionPreference = "Stop"

# ── Paths ────────────────────────────────────────────────────────────────────
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$IntellectHome = if ($env:INTELLECT_HOME) {
    $env:INTELLECT_HOME
} elseif ($IsWindows -or $env:OS -eq "Windows_NT") {
    Join-Path $env:LOCALAPPDATA ".intellect"
} else {
    Join-Path $HOME ".intellect"
}

$PidFile   = if ($env:INTELLECT_WEBUI_PID_FILE)  { $env:INTELLECT_WEBUI_PID_FILE }  else { Join-Path $IntellectHome "webui.pid" }
$LogFile   = if ($env:INTELLECT_WEBUI_LOG_FILE)  { $env:INTELLECT_WEBUI_LOG_FILE }  else { Join-Path $IntellectHome "webui.log" }
$StateFile = if ($env:INTELLECT_WEBUI_CTL_STATE) { $env:INTELLECT_WEBUI_CTL_STATE } else { Join-Path $IntellectHome "webui.ctl.env" }
$StateDir  = if ($env:INTELLECT_WEBUI_STATE_DIR) { $env:INTELLECT_WEBUI_STATE_DIR } else { Join-Path $IntellectHome "webui" }

# ── Helpers ───────────────────────────────────────────────────────────────────

function Write-Ctl {
    param([string]$Message, [string]$Color = "White")
    Write-Host "[ctl] $Message" -ForegroundColor $Color
}

function Write-CtlError {
    param([string]$Message)
    Write-Host "[ctl] $Message" -ForegroundColor Red
}

function Ensure-Home {
    $dirs = @($IntellectHome, $StateDir)
    foreach ($d in $dirs) {
        if (-not (Test-Path $d)) {
            New-Item -ItemType Directory -Path $d -Force | Out-Null
        }
    }
}

function Find-Python {
    if ($env:INTELLECT_WEBUI_PYTHON) {
        return $env:INTELLECT_WEBUI_PYTHON
    }
    foreach ($name in @("python3", "python", "py")) {
        $found = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue
        if ($found) {
            return $found.Source
        }
    }
    Write-CtlError "Python 3 is required but was not found in PATH."
    throw "Python not found"
}

function Read-PidFile {
    if (-not (Test-Path $PidFile)) { return $null }
    try {
        $raw = (Get-Content -Path $PidFile -Raw).Trim()
        if ($raw -match '^\d+$') {
            return [int]$raw
        }
    } catch { }
    return $null
}

function Test-ProcessAlive {
    param([int]$Pid)
    try {
        $p = Get-Process -Id $Pid -ErrorAction Stop
        return $true
    } catch {
        return $false
    }
}

function Get-ProcessArgs {
    param([int]$Pid)
    try {
        $p = Get-WmiObject Win32_Process -Filter "ProcessId = $Pid" -ErrorAction SilentlyContinue
        if ($p) { return $p.CommandLine }
    } catch { }
    # Fallback: use Get-Process
    try {
        $proc = Get-Process -Id $Pid -ErrorAction SilentlyContinue
        if ($proc) {
            return (Get-Process -Id $Pid | Select-Object -First 1 | Format-List * | Out-String)
        }
    } catch { }
    return ""
}

function Test-OwnedWebuiPid {
    param([int]$Pid)
    if (-not (Test-Path $StateFile)) { return $false }
    if (-not (Test-ProcessAlive $Pid)) { return $false }
    $args = Get-ProcessArgs $Pid
    if ($args -match "bootstrap\.py|server\.py|start\.ps1|start\.sh") {
        return $true
    }
    return $true  # Be permissive if we can't verify args
}

function Get-CurrentPid {
    $pidVal = Read-PidFile
    if (-not $pidVal) { return $null }
    if (Test-ProcessAlive $pidVal) {
        return $pidVal
    }
    return $null
}

function Clear-StalePid {
    if (Test-Path $PidFile) {
        Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path $StateFile) {
        Remove-Item -Path $StateFile -Force -ErrorAction SilentlyContinue
    }
    Write-Ctl "Removed stale PID file: $PidFile"
}

function Write-StateFile {
    param([int]$Pid, [string]$HostName, [int]$Port, [string]$PythonExe)
    $state = @"
PID=$Pid
REPO_ROOT=$ScriptDir
PYTHON_EXE=$PythonExe
HOST=$HostName
PORT=$Port
LOG_FILE=$LogFile
STATE_DIR=$StateDir
STARTED_AT=$(Get-Date -Format "yyyy-MM-ddTHH:mm:ssZ")
"@
    $state | Out-File -FilePath $StateFile -Encoding utf8 -Force
}

function Read-StateFile {
    if (-not (Test-Path $StateFile)) { return @{} }
    $result = @{}
    Get-Content $StateFile | ForEach-Object {
        if ($_ -match '^([A-Z_]+)=(.*)$') {
            $result[$Matches[1]] = $Matches[2]
        }
    }
    return $result
}

function Parse-LaunchBinding {
    param([string[]]$Args)
    $hostName = if ($env:INTELLECT_WEBUI_HOST) { $env:INTELLECT_WEBUI_HOST } else { "127.0.0.1" }
    $port     = if ($env:INTELLECT_WEBUI_PORT) { [int]$env:INTELLECT_WEBUI_PORT } else { 9119 }
    $nextIsHost = $false
    $sawPort = $false
    for ($i = 0; $i -lt $Args.Count; $i++) {
        $a = $Args[$i]
        if ($nextIsHost) { $hostName = $a; $nextIsHost = $false; continue }
        if ($a -eq "--host") { $nextIsHost = $true; continue }
        if ($a -like "--host=*") { $hostName = $a.Substring(7); continue }
        if (-not $sawPort -and $a -match '^\d+$') {
            $port = [int]$a
            $sawPort = $true
        }
    }
    return @{ Host = $hostName; Port = $port }
}

# ── Commands ──────────────────────────────────────────────────────────────────

function Start-Cmd {
    param([string[]]$Args)

    Ensure-Home

    # Load repo .env (preserving existing env vars — PowerShell pattern)
    $envFile = Join-Path $ScriptDir ".env"
    if (Test-Path $envFile) {
        Get-Content $envFile | ForEach-Object {
            $line = $_.Trim()
            if (-not $line -or $line.StartsWith("#") -or ($line -notmatch "=")) { return }
            # Strip optional "export " prefix
            if ($line -like "export *") { $line = $line.Substring(7).Trim() }
            $key, $value = $line -split "=", 2
            $key = $key.Trim()
            if ($key -match '^[A-Za-z_][A-Za-z0-9_]*$') {
                # Only set if not already present (preserve existing env)
                if (-not (Get-Item "env:$key" -ErrorAction SilentlyContinue)) {
                    [Environment]::SetEnvironmentVariable($key, $value.Trim('"').Trim("'"), "Process")
                }
            }
        }
    }

    $env:INTELLECT_WEBUI_STATE_DIR = if ($env:INTELLECT_WEBUI_STATE_DIR) { $env:INTELLECT_WEBUI_STATE_DIR } else { $StateDir }
    New-Item -ItemType Directory -Path $env:INTELLECT_WEBUI_STATE_DIR -Force | Out-Null

    $binding = Parse-LaunchBinding $Args
    $hostName = $binding.Host
    $port     = $binding.Port

    $env:INTELLECT_WEBUI_HOST = $hostName
    $env:INTELLECT_WEBUI_PORT = [string]$port

    $existing = Get-CurrentPid
    if ($existing) {
        Write-Ctl "Intellect WebUI is already running (PID $existing)" "Yellow"
        return
    }
    Clear-StalePid

    $pythonExe = Find-Python
    "" | Out-File -FilePath $LogFile -Append -Encoding utf8

    # Build filter list: strip --host and port args so bootstrap.py gets clean args
    $bootstrapArgs = @()
    $nextIsHost = $false
    $sawPort = $false
    for ($i = 0; $i -lt $Args.Count; $i++) {
        $a = $Args[$i]
        if ($nextIsHost) { $nextIsHost = $false; continue }
        if ($a -eq "--host") { $nextIsHost = $true; continue }
        if ($a -like "--host=*") { continue }
        if (-not $sawPort -and $a -match '^\d+$') { $sawPort = $true; continue }
        $bootstrapArgs += $a
    }

    # Set env to tell bootstrap.py to preserve env vars
    $env:INTELLECT_WEBUI_PRESERVE_ENV = "1"

    # Launch as background process
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $pythonExe
    $psi.Arguments = "`"$ScriptDir\bootstrap.py`" --no-browser --foreground --host $hostName $port $bootstrapArgs"
    $psi.WorkingDirectory = $ScriptDir
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    # Preserve current env
    foreach ($key in [Environment]::GetEnvironmentVariables("Process").Keys) {
        $psi.EnvironmentVariables[$key] = [Environment]::GetEnvironmentVariable($key, "Process")
    }

    $proc = [System.Diagnostics.Process]::Start($psi)

    $pidVal = $proc.Id
    [string]$pidVal | Out-File -FilePath $PidFile -Force -Encoding ascii
    Write-StateFile -Pid $pidVal -HostName $hostName -Port $port -PythonExe $pythonExe

    Start-Sleep -Milliseconds 500

    if (-not (Test-ProcessAlive $pidVal)) {
        Write-CtlError "Intellect WebUI failed to stay running. Log: $LogFile"
        Clear-StalePid
        throw "Startup failed"
    }

    Write-Ctl "Started Intellect WebUI (PID $pidVal)" "Green"
    Write-Ctl "Bound: ${hostName}:${port}"
    Write-Ctl "Log: $LogFile"

    # Start async log writer
    $logWriter = {
        param($proc, $logPath)
        try {
            $stdout = $proc.StandardOutput.ReadToEnd()
            $stderr = $proc.StandardError.ReadToEnd()
            if ($stdout) { $stdout | Out-File -FilePath $logPath -Append -Encoding utf8 }
            if ($stderr) { $stderr | Out-File -FilePath $logPath -Append -Encoding utf8 }
        } catch { }
    }
    Start-Job -ScriptBlock $logWriter -ArgumentList $proc, $LogFile -Name "WebUILogWriter" | Out-Null
}

function Stop-Cmd {
    Ensure-Home
    $pidVal = Read-PidFile
    if (-not $pidVal) {
        Write-Ctl "Intellect WebUI is stopped"
        Clear-StalePid
        return
    }

    if (-not (Test-ProcessAlive $pidVal)) {
        Clear-StalePid
        return
    }

    Write-Ctl "Stopping Intellect WebUI (PID $pidVal)" "Yellow"
    try {
        Stop-Process -Id $pidVal -Force -ErrorAction Stop
    } catch {
        Write-CtlError "Failed to stop process: $_"
    }

    $timeout = 50
    for ($i = 0; $i -lt $timeout; $i++) {
        if (-not (Test-ProcessAlive $pidVal)) {
            Clear-StalePid
            Write-Ctl "Stopped" "Green"
            return
        }
        Start-Sleep -Milliseconds 100
    }

    Write-CtlError "Process did not exit; force-killing"
    try {
        Stop-Process -Id $pidVal -Force -ErrorAction Stop
    } catch { }
    Clear-StalePid
}

function Restart-Cmd {
    param([string[]]$Args)
    Stop-Cmd
    Start-Sleep -Seconds 1
    Start-Cmd $Args
}

function Status-Cmd {
    Ensure-Home
    $state = Read-StateFile
    $hostName = if ($state.HOST) { $state.HOST } elseif ($env:INTELLECT_WEBUI_HOST) { $env:INTELLECT_WEBUI_HOST } else { "127.0.0.1" }
    $port     = if ($state.PORT) { $state.PORT } elseif ($env:INTELLECT_WEBUI_PORT) { [int]$env:INTELLECT_WEBUI_PORT } else { 9119 }
    $logPath  = if ($state.LOG_FILE) { $state.LOG_FILE } else { $LogFile }

    $pidVal = Get-CurrentPid
    if ($pidVal) {
        $proc = Get-Process -Id $pidVal -ErrorAction SilentlyContinue
        $uptime = ""
        if ($proc) {
            $elapsed = (Get-Date) - $proc.StartTime
            $uptime = "{0}d {1:D2}h:{2:D2}m:{3:D2}s" -f $elapsed.Days, $elapsed.Hours, $elapsed.Minutes, $elapsed.Seconds
        }

        # Health check
        $health = "not checked"
        try {
            $url = "http://${hostName}:${port}/health"
            $resp = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
            $body = $resp.Content | ConvertFrom-Json -ErrorAction SilentlyContinue
            if ($body) {
                $sessions = if ($body.sessions) { $body.sessions } elseif ($body.session_count) { $body.session_count } else { "?" }
                $status = if ($body.status) { $body.status } else { "ok" }
                $health = "$status ($sessions sessions)"
            } else {
                $health = "ok"
            }
        } catch {
            $health = "unreachable (http://${hostName}:${port}/health)"
        }

        Write-Host "● intellect-webui — running" -ForegroundColor Green
        Write-Host "  PID:     $pidVal"
        Write-Host "  Uptime:  $uptime"
        Write-Host "  Bound:   ${hostName}:${port}"
        Write-Host "  Log:     $logPath"
        Write-Host "  Health:  $health"
    } else {
        if (Test-Path $PidFile) { Clear-StalePid }
        Write-Host "● intellect-webui — stopped" -ForegroundColor Gray
        Write-Host "  PID:     -"
        Write-Host "  Bound:   ${hostName}:${port}"
        Write-Host "  Log:     $logPath"
        Write-Host "  Health:  not checked"
    }
}

function Logs-Cmd {
    param([string[]]$Args)
    Ensure-Home

    $lines  = 100
    $follow = $true

    for ($i = 0; $i -lt $Args.Count; $i++) {
        switch ($Args[$i]) {
            "--lines" {
                $i++
                $lines = [int]$Args[$i]
                if ($lines -le 0) { Write-CtlError "--lines requires a positive number"; return }
            }
            { $_ -like "--lines=*" } {
                $lines = [int]($Args[$i] -replace '--lines=','')
                if ($lines -le 0) { Write-CtlError "--lines requires a positive number"; return }
            }
            "--follow"  { $follow = $true }
            "-f"        { $follow = $true }
            "--no-follow" { $follow = $false }
            default {
                Write-CtlError "Unknown logs option: $($Args[$i])"
                return
            }
        }
    }

    if (-not (Test-Path $LogFile)) {
        "" | Out-File -FilePath $LogFile -Force -Encoding utf8
    }

    if ($follow) {
        Get-Content -Path $LogFile -Tail $lines -Wait -ErrorAction SilentlyContinue
    } else {
        Get-Content -Path $LogFile -Tail $lines -ErrorAction SilentlyContinue
    }
}

function Show-Usage {
    Write-Host @"
Usage: .\ctl.ps1 <command> [args]

Commands:
  start [args]    Start Intellect WebUI as a background process
  stop            Stop the daemon started by ctl.ps1
  restart [args]  Stop, then start again
  status          Show daemon, host/port, log, and health status
  logs [--lines N] [--follow|--no-follow]
                  Show the daemon log (default: last 100 lines, follow)

Environment:
  INTELLECT_HOME              Base directory (default: %LOCALAPPDATA%\.intellect)
  INTELLECT_WEBUI_PID_FILE    Override PID file path
  INTELLECT_WEBUI_LOG_FILE    Override log file path
  INTELLECT_WEBUI_HOST        Bind host (default: 127.0.0.1)
  INTELLECT_WEBUI_PORT        Bind port (default: 9119)
  INTELLECT_WEBUI_PYTHON      Python executable override
"@
}

# ── Main dispatch ─────────────────────────────────────────────────────────────

switch ($Command) {
    "start"   { Start-Cmd   $RemainingArgs }
    "stop"    { Stop-Cmd }
    "restart" { Restart-Cmd $RemainingArgs }
    "status"  { Status-Cmd }
    "logs"    { Logs-Cmd    $RemainingArgs }
    "help"    { Show-Usage }
    default   { Show-Usage }
}
