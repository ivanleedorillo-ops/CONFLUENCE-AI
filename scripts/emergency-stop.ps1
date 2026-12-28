<#
.SYNOPSIS
    CONFLUENCE AI V1.8 — Immediate Operator Emergency Stop (Phase 13.2 / Phase 14)
.DESCRIPTION
    Immediately halts new demo entries, revokes ALL active DemoSessionGrants, flags emergency
    stop on the local MQL5 bridge directory if supplied, and halts the background research worker.
    Does NOT automatically liquidate existing broker positions or manually controlled trades.
#>
[CmdletBinding()]
param(
    [string]$DataRoot = 'E:\CONFLUENCE-DATA',
    [string]$BridgeRoot = '',
    [string]$Reason = 'operator_powershell_emergency_stop'
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PythonBin = Join-Path $RepoRoot '.venv\Scripts\python.exe'

Write-Output '[V1.8 EMERGENCY STOP] Revoking all active demo grants and halting engines...'
& $PythonBin -m engine.cli --data-root $DataRoot v18-dual-engine-control --action emergency_stop --reason $Reason
& $PythonBin -m engine.cli --data-root $DataRoot worker-control --action emergency_stop --reason $Reason

if ($BridgeRoot -ne '' -and (Test-Path $BridgeRoot)) {
    $stateDir = Join-Path $BridgeRoot 'state'
    New-Item -ItemType Directory -Force -Path $stateDir | Out-Null
    $payload = @{
        protocol_version = 'confluence-mt5-bridge-v1'
        emergency_stop_active = $true
        reason = $Reason
        updated_at_utc = (Get-Date).ToUniversalTime().ToString('o')
    } | ConvertTo-Json -Depth 4
    Set-Content -Path (Join-Path $stateDir 'emergency_stop.json') -Value $payload -Encoding UTF8
    Write-Output ("[V1.8 EMERGENCY STOP] Wrote emergency_stop.json into {0}" -f $stateDir)
}

Write-Output '[V1.8 EMERGENCY STOP] Complete. New entries blocked and grants revoked. Existing positions were NOT auto-liquidated.'
