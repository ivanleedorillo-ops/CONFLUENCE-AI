[CmdletBinding(SupportsShouldProcess)]
param([switch]$Enable, [string]$DataRoot='E:\CONFLUENCE-DATA')
$ErrorActionPreference='Stop'
if (-not $Enable) { Write-Output 'Disabled. No task registered.'; return }
$python=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '.venv\Scripts\python.exe')).Path
$root=(Resolve-Path -LiteralPath $DataRoot).Path
$action=New-ScheduledTaskAction -Execute $python -WorkingDirectory $PSScriptRoot -Argument ('-m engine.paper recover --root "'+$root+'"')
$trigger=New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$settings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 3)
if ($PSCmdlet.ShouldProcess('Confluence Local Recovery','Register at logon')) {
    Register-ScheduledTask -TaskName 'Confluence Local Recovery' -Action $action -Trigger $trigger -Settings $settings
}
