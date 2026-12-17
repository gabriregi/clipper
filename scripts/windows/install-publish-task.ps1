<#
.SYNOPSIS
    Registra (o aggiorna) l'attività pianificata che lancia `clipper publish run` ogni
    15 minuti (ADR 0024). Pubblica davvero solo con DRY_RUN=false in .env e il kill switch
    disattivato (`uv run clipper publish kill-switch off`).

.EXAMPLE
    .\scripts\windows\install-publish-task.ps1

.EXAMPLE
    .\scripts\windows\install-publish-task.ps1 -Remove
#>
param(
    [string] $Clips = "",
    [int] $EveryMinutes = 15,
    [string] $TaskName = "clipper-publish",
    [switch] $Remove
)

$ErrorActionPreference = "Stop"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Attività '$TaskName' rimossa."
    return
}

$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$uv = (Get-Command uv).Source
$runner = Join-Path $PSScriptRoot "run-publish.ps1"
$argument = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden " +
    "-File `"$runner`" -Uv `"$uv`""
if ($Clips) {
    $argument += " -Clips `"$((Resolve-Path -LiteralPath $Clips).Path)`""
}
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argument -WorkingDirectory $repo
$first = (Get-Date).AddMinutes(1)
$trigger = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Minutes $EveryMinutes)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force `
    -Description "clipper publish run ogni $EveryMinutes minuti (repo $repo)" | Out-Null

Write-Host "Attività '$TaskName' registrata: ogni $EveryMinutes minuti, log in $repo\logs\publish-<data>.log"
Write-Host "Stato della coda: uv run clipper publish status"
