$serverDir = "C:\Users\86159\.local\share\intellect-webui"
$pidFile = "$serverDir\server.pid"

if (Test-Path $pidFile) {
    $oldPid = Get-Content $pidFile
    $process = Get-Process -Id $oldPid -ErrorAction SilentlyContinue
    if ($process) {
        Write-Host "Server already running (PID: $oldPid)" -ForegroundColor Yellow
        Write-Host "Access: http://localhost:9119"
        exit
    }
}

Set-Location $serverDir
$process = Start-Process -FilePath "python" -ArgumentList "server.py" -PassThru -WindowStyle Hidden
$process.Id | Out-File -FilePath $pidFile -Force

Start-Sleep -Seconds 2

Write-Host "==========================================" -ForegroundColor Green
Write-Host "  Intellect WebUI Started" -ForegroundColor Green
Write-Host "==========================================" -ForegroundColor Green
Write-Host "  PID:        $($process.Id)"
Write-Host "  Access:     http://localhost:9119"
Write-Host "  Stop:       .\stop.ps1"
Write-Host "==========================================" -ForegroundColor Green
