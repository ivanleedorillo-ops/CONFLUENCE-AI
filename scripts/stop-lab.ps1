<#
.SYNOPSIS
    CONFLUENCE AI V1.8 — Graceful Local Laboratory Shutdown (Phase 14)
.DESCRIPTION
    Flushes durable checkpoints, revokes any active demo session grants, and stops local
    managed Laravel web/queue processes cleanly. Existing broker-hosted stops remain broker-side.
#>
[CmdletBinding()]
param(
    [string]$DataRoot = 'E:\CONFLUENCE-DATA',
    [string]$Reason = 'operator_stop_lab'
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PythonBin = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$PidDir = Join-Path $DataRoot 'checkpoints\runtime_pids'

Write-Output '[V1.8] Flushing checkpoints and revoking active demo grants...'
& $PythonBin -m engine.cli --data-root $DataRoot v18-dual-engine-control --action shutdown --reason $Reason

foreach ($pidFile in @('engine_a.pid', 'engine_b.pid', 'laravel_queue.pid', 'laravel_web.pid', 'observation.pid')) {
    $full = Join-Path $PidDir $pidFile
    if (Test-Path $full) {
        $procId = (Get-Content $full -ErrorAction SilentlyContinue | Select-Object -First 1).Trim()
        if ($procId -match '^\d+$') {
            # Use taskkill /T /F so child processes (e.g. php -S spawned by artisan serve) are also terminated cleanly
            & taskkill.exe /PID ([int]$procId) /T /F 2>$null | Out-Null
            Stop-Process -Id ([int]$procId) -Force -ErrorAction SilentlyContinue
            Write-Output ("[V1.8] Stopped process tree PID={0} ({1})" -f $procId, $pidFile)
        }
        Remove-Item -Force -ErrorAction SilentlyContinue $full
    }
}
Write-Output '[V1.8] Local laboratory stopped cleanly. Fresh authorization is required on next startup.'
