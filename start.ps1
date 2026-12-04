$serverDir = "C:\Users\86159\.local\share\intellect-webui"
$pidFile = "$serverDir\server.pid"

.DESCRIPTION
    Mirrors start.sh's discovery: load optional .env, find Python,
    locate the intellect-team install, set sensible env defaults, then
    invoke server.py directly. The bootstrap.py path is skipped
    because it currently raises on platform.system() == 'Windows';
    server.py itself runs cleanly on native Windows.

    Assumes Python + intellect-team + the WebUI Python deps are already
    installed natively on Windows - same assumption start.sh makes
    when invoked outside a fresh bootstrap. For first-time setup, the
    native Windows path is to install Python 3.11+, then create a
    Windows venv (`python -m venv venv`) and `pip install -r
    requirements.txt` from the intellect-team root in PowerShell - this
    script then finds `venv\Scripts\python.exe` automatically. A venv
    created inside WSL2 is a Linux virtual environment (`venv/bin/python`)
    and cannot be used by native Windows Python, so the bootstrap.py-
    inside-WSL2 path produces a venv `start.ps1` can't invoke.

.PARAMETER Port
    TCP port the WebUI binds to. Overrides INTELLECT_WEBUI_PORT env.
    Default: 8787.

.PARAMETER BindHost
    Bind address. Overrides INTELLECT_WEBUI_HOST env.
    Default: 127.0.0.1.

.EXAMPLE
    .\start.ps1
    # Bind to 127.0.0.1:8787, foreground.

.EXAMPLE
    .\start.ps1 -Port 9000
    # Bind to 127.0.0.1:9000.

.EXAMPLE
    $env:INTELLECT_WEBUI_HOST = '0.0.0.0'
    .\start.ps1
    # Bind to all interfaces (set a password first via env or Settings).

.LINK
    https://gitee.com/ontoweb/intellect-webui/issues/1952
#>

[CmdletBinding()]
param(
    [int]$Port = 0,
    [string]$BindHost = ''
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSCommandPath

# === Load .env (mirroring start.sh's filtering) ========================
$envFile = Join-Path $RepoRoot '.env'
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile -Encoding UTF8) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) { continue }
        $kv = $trimmed -split '=', 2
        $key = ($kv[0].Trim() -replace '^export\s+', '')
        # Filter out shell-readonly vars (UID, GID, EUID, EGID, PPID) per start.sh
        if ($key -in @('UID', 'GID', 'EUID', 'EGID', 'PPID')) { continue }
        if ($key -notmatch '^[A-Za-z_][A-Za-z0-9_]*$') { continue }
        # Explicit $null check — an env var explicitly set to '' should still
        # be considered "set" and NOT overridden by .env (empty string is
        # falsey in PowerShell, so a plain truthy check would mis-skip).
        if ($null -ne [Environment]::GetEnvironmentVariable($key)) { continue }
        $val = $kv[1]
        if ($val -match '^"(.*)"$') { $val = $Matches[1] }
        elseif ($val -match "^'(.*)'$") { $val = $Matches[1] }
        [Environment]::SetEnvironmentVariable($key, $val)
    }
}

Set-Location $serverDir
$process = Start-Process -FilePath "python" -ArgumentList "server.py" -PassThru -WindowStyle Hidden
$process.Id | Out-File -FilePath $pidFile -Force

# === Find Intellect Agent dir (server.py imports from it) =================
# When INTELLECT_WEBUI_AGENT_DIR is set we still validate it on disk —
# an explicit override pointing at a missing dir should fail FAST
# with a clear message, not silently progress into a python3 launch
# that's about to crash on missing imports. Smoke-test feedback on
# PR #2783: ontoweb/intellect-webui requested this guard.
#
# 2026-12-04（拆仓 D7）：启动器不再自动猜测 agent 目录。此前这里会在
# `..\intellect-team`、Program Files 等位置探测并直接 exit 1，与 WebUI 侧
# 「只认显式配置 + 标准安装位」的口径冲突；且探测结果 $AgentDir 从未被使用。
# 目录解析统一交给 api/config.py（显式 env → $INTELLECT_HOME/intellect-team →
# ~/.intellect/intellect-team → ~/intellect-team），Windows 上 HOME 由
# USERPROFILE 提供，落位一致。
$AgentDir = $env:INTELLECT_WEBUI_AGENT_DIR
if ($AgentDir -and -not (Test-Path (Join-Path $AgentDir 'intellect_cli') -PathType Container)) {
    Write-Error "INTELLECT_WEBUI_AGENT_DIR is set to '$AgentDir' but no intellect_cli/ folder exists there. Fix the path or unset the variable (the server then probes the standard install locations)."
    exit 1
}

Start-Sleep -Seconds 2

Write-Host "==========================================" -ForegroundColor Green
Write-Host "  Intellect WebUI Started" -ForegroundColor Green
Write-Host "==========================================" -ForegroundColor Green
Write-Host "  PID:        $($process.Id)"
Write-Host "  Access:     http://localhost:9119"
Write-Host "  Stop:       .\stop.ps1"
Write-Host "==========================================" -ForegroundColor Green
