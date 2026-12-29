<#
.SYNOPSIS
    CONFLUENCE AI V1.8 — Start Local Laboratory Services (Localhost Only, Non-Executing Default)
.DESCRIPTION
    Performs startup reconciliation (revoking any prior-boot demo grants so restarts NEVER carry
    execution authorization) and launches the localhost-only Laravel web server (127.0.0.1:8000)
    and optional database queue worker. Auto-startup remains disabled by default.
#>
[CmdletBinding()]
param(
    [string]$DataRoot = 'E:\CONFLUENCE-DATA',
    [int]$Port = 8000,
    [switch]$WithQueueWorker,
    [switch]$WithEngineA,
    [switch]$WithEngineB,
    [string]$BridgeRoot = ''
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$WebRoot = Join-Path $RepoRoot 'web'
$PythonBin = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$PhpBin = 'C:\xampp\php\php.exe'
$PidDir = Join-Path $DataRoot 'checkpoints\runtime_pids'
New-Item -ItemType Directory -Force -Path $PidDir | Out-Null

# Ensure Apache is not exposing the workspace publicly
if (Get-Process httpd -ErrorAction SilentlyContinue) {
    Write-Warning 'XAMPP Apache (httpd) is running! Stop Apache before operating CONFLUENCE AI to prevent LAN exposure.'
}

# Mandatory startup reconciliation: revokes stale prior-boot demo grants & sets mode to non-executing
Write-Output '[V1.8] Running startup reconciliation (revoking prior-boot execution grants)...'
& $PythonBin -m engine.cli --data-root $DataRoot v18-dual-engine-control --action startup_reconcile

# Start localhost-only Laravel server if port not already bound
$listening = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $listening) {
    Write-Output ("[V1.8] Starting Laravel server on http://127.0.0.1:{0} ..." -f $Port)
    $webProc = Start-Process -FilePath $PhpBin -WorkingDirectory $WebRoot `
        -ArgumentList ('artisan serve --host=127.0.0.1 --port=' + $Port) -PassThru -WindowStyle Hidden
    $webProc.Id | Set-Content -Path (Join-Path $PidDir 'laravel_web.pid') -Encoding ASCII
    Write-Output ("[V1.8] Laravel web PID={0}" -f $webProc.Id)
} else {
    Write-Output ("[V1.8] Port 127.0.0.1:{0} is already listening." -f $Port)
}

if ($WithQueueWorker) {
    Write-Output '[V1.8] Starting bounded Laravel database queue worker (timeout=780, tries=1)...'
    $qProc = Start-Process -FilePath $PhpBin -WorkingDirectory $WebRoot `
        -ArgumentList 'artisan queue:work database --sleep=3 --tries=1 --timeout=780' -PassThru -WindowStyle Hidden
    $qProc.Id | Set-Content -Path (Join-Path $PidDir 'laravel_queue.pid') -Encoding ASCII
    Write-Output ("[V1.8] Laravel queue worker PID={0}" -f $qProc.Id)
}

if ($WithEngineA) {
    $eaArgs = ('-m engine.cli --data-root "' + $DataRoot + '" engine-a-run --mode MT5_OBSERVATION --poll-interval 2.0 --clock-refresh-interval 540.0')
    if ($BridgeRoot -ne '') { $eaArgs += (' --bridge-root "' + $BridgeRoot + '"') }
    Write-Output '[V2.0] Starting headless Engine A (MT5_OBSERVATION, non-executing, periodic clock maintenance=540s)...'
    $eaProc = Start-Process -FilePath $PythonBin -WorkingDirectory $RepoRoot -ArgumentList $eaArgs -PassThru -WindowStyle Hidden
    $eaProc.Id | Set-Content -Path (Join-Path $PidDir 'engine_a.pid') -Encoding ASCII
    Write-Output ("[V2.0] Engine A PID={0}" -f $eaProc.Id)
}

if ($WithEngineB) {
    # Enforce explicit isolated Engine B role markers (no bridge root, no execution authority)
    $ebLaunch = (
        'import os, subprocess, sys; ' +
        'from engine.execution.isolation import build_isolated_engine_b_env; ' +
        'env = build_isolated_engine_b_env(allow_nvidia_key=False); ' +
        'env["PYTHONPATH"] = r"' + $RepoRoot + '"; ' +
        'raise SystemExit(subprocess.call([sys.executable, "-m", "engine.cli", "--data-root", r"' + $DataRoot + '", "engine-b-run", "--poll-interval", "5.0"], cwd=r"' + $RepoRoot + '", env=env))'
    )
    Write-Output '[V2.0] Starting isolated headless Engine B (historical research & post-trade review, execution authority DENIED)...'
    $ebProc = Start-Process -FilePath $PythonBin -WorkingDirectory $RepoRoot -ArgumentList @('-c', $ebLaunch) -PassThru -WindowStyle Hidden
    $ebProc.Id | Set-Content -Path (Join-Path $PidDir 'engine_b.pid') -Encoding ASCII
    Write-Output ("[V2.0] Engine B isolated supervisor PID={0}" -f $ebProc.Id)
}

Write-Output '[V2.0] Startup complete. Operating mode defaults to NON-EXECUTING. Demo orders remain disabled.'
