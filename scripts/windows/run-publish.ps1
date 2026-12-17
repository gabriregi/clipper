<#
.SYNOPSIS
    Un giro di `clipper publish run`, con log su file. Lo lancia l'attività pianificata
    creata da install-publish-task.ps1 ogni 15 minuti (ADR 0024).
#>
param(
    [string] $Clips = "",
    [string] $Uv = "uv",
    [int] $KeepLogDays = 14
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$logDir = Join-Path $repo "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
Get-ChildItem -Path $logDir -Filter "publish-*.log" |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepLogDays) } |
    Remove-Item -Force

# Un file al giorno: i giri sono tanti e brevi.
$day = Get-Date -Format "yyyy-MM-dd"
$argList = @("run", "clipper", "publish", "run")
if ($Clips) { $argList += @("--clips", "`"$Clips`"") }

$env:PYTHONUTF8 = "1"
$out = Join-Path $logDir "publish-$day.tmp.log"
$err = Join-Path $logDir "publish-$day.tmp.err.log"
$proc = Start-Process -FilePath $Uv -ArgumentList $argList -WorkingDirectory $repo `
    -NoNewWindow -Wait -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
$log = Join-Path $logDir "publish-$day.log"
Add-Content -Path $log -Value ("==== {0:HH:mm} codice {1}" -f (Get-Date), $proc.ExitCode) -Encoding utf8
Get-Content -Path $out, $err -Encoding utf8 | Add-Content -Path $log -Encoding utf8
Remove-Item -Force $out, $err
exit $proc.ExitCode
