<#
.SYNOPSIS
    CONFLUENCE AI V1.8 — Read-Only Local Environment Verification (Phase 14)
.DESCRIPTION
    Verifies Python .venv, PHP, MariaDB, localhost binding, Apache stopped, E:\CONFLUENCE-DATA
    accessibility, MetaEditor64/MT5 availability, and read-only Windows Time status without
    modifying system settings or submitting any external requests.
#>
[CmdletBinding()]
param(
    [string]$DataRoot = 'E:\CONFLUENCE-DATA'
)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$PythonBin = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$PhpBin = 'C:\xampp\php\php.exe'

Write-Output '=== CONFLUENCE AI V1.8 Environment Verification (Read-Only) ==='
Write-Output ("RepoRoot         : {0}" -f $RepoRoot)
Write-Output ("DataRoot         : {0} (Exists={1})" -f $DataRoot, (Test-Path $DataRoot))
Write-Output ("Python .venv     : {0} (Exists={1})" -f $PythonBin, (Test-Path $PythonBin))
Write-Output ("PHP              : {0} (Exists={1})" -f $PhpBin, (Test-Path $PhpBin))
Write-Output ("Apache httpd     : Running={0} (MUST BE False)" -f ([bool](Get-Process httpd -ErrorAction SilentlyContinue)))
Write-Output ("MariaDB mysqld   : Running={0}" -f ([bool](Get-Process mysqld -ErrorAction SilentlyContinue)))
Write-Output ("MT5 terminal64   : Running={0}" -f ([bool](Get-Process terminal64 -ErrorAction SilentlyContinue)))
Write-Output ("MQL5 Bridge .mq5 : Exists={0}" -f (Test-Path (Join-Path $RepoRoot 'mql5\ConfluenceAI_ExecutionBridge.mq5')))
Write-Output ("MQL5 Bridge .ex5 : Exists={0}" -f (Test-Path (Join-Path $RepoRoot 'mql5\ConfluenceAI_ExecutionBridge.ex5')))

Write-Output "`n=== Windows Time Status (Read-Only) ==="
$w32 = Get-Service W32Time -ErrorAction SilentlyContinue
Write-Output ("W32Time Service  : Status={0}, StartType={1}" -f $w32.Status, $w32.StartType)

Write-Output "`n=== V1.8 Python Laboratory Snapshot ==="
& $PythonBin -m engine.cli --data-root $DataRoot v18-clock-check
