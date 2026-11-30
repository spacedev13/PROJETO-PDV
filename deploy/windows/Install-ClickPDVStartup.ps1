param(
    [Parameter(Mandatory = $true)][string]$InstallDirectory
)

$compose = Join-Path $InstallDirectory 'compose.yml'
if (-not (Test-Path -LiteralPath $compose)) { throw "compose.yml não encontrado em $InstallDirectory" }
$taskName = 'ClickPDV-Compose'
$action = New-ScheduledTaskAction -Execute 'docker.exe' -Argument 'compose up -d --remove-orphans' -WorkingDirectory $InstallDirectory
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -RunLevel Highest
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Output "Tarefa $taskName instalada. Os containers usam restart unless-stopped."
