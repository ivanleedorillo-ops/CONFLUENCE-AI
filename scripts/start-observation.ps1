<#
.SYNOPSIS
    CONFLUENCE AI V1.8 — Start Read-Only MT5 Observation (Zero Broker Orders)
.DESCRIPTION
    Launches read-only MT5 market observation through `MT5ReadOnlyAdapter` only.
    Never places orders, never modifies MT5 settings, and respects clock quarantine.
#>
[CmdletBinding()]
param(
    [string]$DataRoot = 'E:\CONFLUENCE-DATA',
    [switch]$ConfirmReadOnlyObservation
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PythonBin = Join-Path $RepoRoot '.venv\Scripts\python.exe'

if (-not $ConfirmReadOnlyObservation) {
    Write-Output 'Dry-run only. Pass -ConfirmReadOnlyObservation to start a read-only MT5 observation check.'
    & $PythonBin -m engine.cli --data-root $DataRoot v18-clock-check
    return
}

Write-Output '[V1.8] Running strictly read-only MT5 diagnostics (zero orders)...'
& $PythonBin -m engine.cli --data-root $DataRoot diagnostics --symbols XAUUSD EURUSD
