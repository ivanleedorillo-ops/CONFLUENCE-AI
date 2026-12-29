<#
.SYNOPSIS
    CONFLUENCE AI V1.8 — Inspect Live Local Laboratory Status (Read-Only)
#>
[CmdletBinding()]
param(
    [string]$DataRoot = 'E:\CONFLUENCE-DATA',
    [string]$BridgeRoot = ''
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PythonBin = Join-Path $RepoRoot '.venv\Scripts\python.exe'

Write-Output '=== Managed Local Processes ==='
$PidDir = Join-Path $DataRoot 'checkpoints\runtime_pids'
foreach ($pidFile in @('laravel_web.pid', 'laravel_queue.pid', 'engine_a.pid', 'engine_b.pid', 'observation.pid')) {
    $full = Join-Path $PidDir $pidFile
    if (Test-Path $full) {
        $procId = (Get-Content $full -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
        $alive = [bool](Get-Process -Id ([int]$procId) -ErrorAction SilentlyContinue)
        Write-Output ("  {0,-20}: PID={1} Alive={2}" -f $pidFile, $procId, $alive)
    } else {
        Write-Output ("  {0,-20}: not started via supervisor" -f $pidFile)
    }
}

Write-Output "`n=== V2.0 Laboratory Status JSON ==="
$cliArgs = @('-m', 'engine.cli', '--data-root', $DataRoot, 'v18-status')
if ($BridgeRoot -ne '') {
    $cliArgs += @('--bridge-root', $BridgeRoot)
}
& $PythonBin @cliArgs

Write-Output "`n=== V2.0 Engine B Isolation Audit ==="
$isoArgs = @('-m', 'engine.cli', '--data-root', $DataRoot, 'v20-isolation-audit')
if ($BridgeRoot -ne '') {
    $isoArgs += @('--bridge-root', $BridgeRoot)
}
& $PythonBin @isoArgs
