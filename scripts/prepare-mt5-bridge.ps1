<#
.SYNOPSIS
    CONFLUENCE AI V1.8.1 — Prepare Non-Executing MT5 Local Bridge Configuration (Phase C)
.DESCRIPTION
    Dry-run by default. Pass -WriteFiles to create inbox/outbox/state/transactions and a local
    64-hex bridge.key inside the specified MT5 MQL5\Files\ConfluenceAI directory (never prints
    the secret key, never modifies MT5 settings, never enables auto-trading or submits orders).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BridgeRoot,
    [string]$DataRoot = 'E:\CONFLUENCE-DATA',
    [switch]$WriteFiles
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PythonBin = Join-Path $RepoRoot '.venv\Scripts\python.exe'

$cliArgs = @('-m', 'engine.cli', '--data-root', $DataRoot, 'v18-prepare-bridge', '--bridge-root', $BridgeRoot)
if ($WriteFiles) {
    $cliArgs += '--write-files'
}
& $PythonBin @cliArgs
