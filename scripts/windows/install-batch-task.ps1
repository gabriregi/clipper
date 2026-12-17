<#
.SYNOPSIS
    Registra (o aggiorna) l'attività pianificata che lancia `clipper batch` ogni ora
    (ADR 0020). Gira solo con l'utente connesso: serve la GPU e Ollama avviato al login.

.EXAMPLE
    # Ogni ora, giorno e notte
    .\scripts\windows\install-batch-task.ps1 -Inbox "D:\Video\da-clippare"

.EXAMPLE
    # Solo di notte: ogni ora dalle 23:00 per 8 ore (ultimo avvio alle 06:00)
    .\scripts\windows\install-batch-task.ps1 -Inbox "D:\Video\da-clippare" -Start "23:00" -Hours 8

.EXAMPLE
    # Rimuove l'attività
    .\scripts\windows\install-batch-task.ps1 -Remove
#>
param(
    [string] $Inbox = "",
    [string] $Out = "",
    [string] $Start = "",
    [int] $Hours = 0,
    [string] $TaskName = "clipper-batch",
    [switch] $Remove
)

$ErrorActionPreference = "Stop"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Attività '$TaskName' rimossa."
    return
}
if (-not $Inbox) { throw "Serve -Inbox: la cartella con i video da trasformare in clip." }

$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$inboxFull = (Resolve-Path -LiteralPath $Inbox).Path
$uv = (Get-Command uv).Source  # percorso completo: il PATH dell'attività può essere diverso
$runner = Join-Path $PSScriptRoot "run-batch.ps1"

$argument = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden " +
    "-File `"$runner`" -Inbox `"$inboxFull`" -Uv `"$uv`""
if ($Out) {
    $outFull = (New-Item -ItemType Directory -Force -Path $Out).FullName
    $argument += " -Out `"$outFull`""
}
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argument -WorkingDirectory $repo

$every = New-TimeSpan -Hours 1
if ($Hours -gt 0) {
    if (-not $Start) { throw "Con -Hours serve anche -Start, es. -Start '23:00'." }
    # Trigger giornaliero che si ripete ogni ora per $Hours ore (finestra notturna).
    $trigger = New-ScheduledTaskTrigger -Daily -At $Start
    $window = New-ScheduledTaskTrigger -Once -At $Start -RepetitionInterval $every `
        -RepetitionDuration (New-TimeSpan -Hours $Hours)
    $trigger.Repetition = $window.Repetition
} else {
    # Ogni ora a tempo indeterminato, a partire dalla prossima ora piena.
    $first = if ($Start) { [datetime]$Start } else { (Get-Date).Date.AddHours((Get-Date).Hour + 1) }
    $trigger = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval $every
}

# IgnoreNew: se il run precedente è ancora in corso quello nuovo non parte (c'è anche il
# lock in clips\.batch.lock). StartWhenAvailable: recupera un avvio perso a PC spento.
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6)
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Settings $settings -Principal $principal -Force `
    -Description "clipper batch su $inboxFull (repo $repo)" | Out-Null

Write-Host "Attività '$TaskName' registrata: video da $inboxFull, log in $repo\logs."
Write-Host "Prova subito: Start-ScheduledTask -TaskName $TaskName"
Write-Host "Stato:        Get-ScheduledTaskInfo -TaskName $TaskName"
