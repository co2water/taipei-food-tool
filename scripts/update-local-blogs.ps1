# Collects the "collect": "local" and "both" blogs on this computer and uploads the facts
# for the daily site build. Meant for Windows Task Scheduler.
#   powershell -File scripts\update-local-blogs.ps1 -Repo OWNER/REPO [-Account LOGIN] [-Python PATH]
param(
    [Parameter(Mandatory = $true)][string]$Repo,
    [string]$Account,
    [string]$Python = 'python'
)
$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $root 'data\.cache\local'
$log = Join-Path $dir 'update.log'
New-Item -ItemType Directory -Force $dir | Out-Null
[Console]::OutputEncoding = [Text.Encoding]::UTF8
function Write-Log($text) { Add-Content -Path $log -Encoding utf8 -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $text" }

# After a missed start the task runs right after sign-in, maybe before the network is up
for ($i = 0; $i -lt 20; $i++) {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 'https://github.com/robots.txt' | Out-Null; break } catch { Start-Sleep 30 }
}
if ($Account) { $env:GH_TOKEN = gh auth token --user $Account }
Set-Location $root
Write-Log 'start'
& $Python -X utf8 -m pipeline.local_blogs --upload $Repo 2>&1 | ForEach-Object { Write-Log "$_" }
$code = $LASTEXITCODE
Write-Log "exit code $code"
exit $code
