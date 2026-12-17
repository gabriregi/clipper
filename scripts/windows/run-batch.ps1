<#
.SYNOPSIS
    Un run di `clipper batch`, con log su file. Lo lancia l'attività pianificata
    creata da install-batch-task.ps1 (ADR 0020); si può anche lanciare a mano.

.EXAMPLE
    .\scripts\windows\run-batch.ps1 -Inbox "D:\Video\da-clippare"
#>
param(
    [Parameter(Mandatory = $true)] [string] $Inbox,
    [string] $Out = "",
    [string] $Uv = "uv",
    [int] $KeepLogDays = 14
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$logDir = Join-Path $repo "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

# Log di più di $KeepLogDays giorni: via, un file per run si accumula in fretta.
Get-ChildItem -Path $logDir -Filter "batch-*.log" |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepLogDays) } |
    Remove-Item -Force

$stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
$argList = @("run", "clipper", "batch", "`"$Inbox`"")
if ($Out) { $argList += @("--out", "`"$Out`"") }

# Output di Python in UTF-8 anche quando è rediretto su file (accenti nei nomi e nei log).
$env:PYTHONUTF8 = "1"
$proc = Start-Process -FilePath $Uv -ArgumentList $argList -WorkingDirectory $repo `
    -NoNewWindow -Wait -PassThru `
    -RedirectStandardOutput (Join-Path $logDir "batch-$stamp.log") `
    -RedirectStandardError (Join-Path $logDir "batch-$stamp.err.log")
exit $proc.ExitCode
