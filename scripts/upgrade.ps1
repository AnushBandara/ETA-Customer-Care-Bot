# Upgrade this machine to a release tag, with a backup first and a rollback if the smoke
# check fails (Docs/runbook.md, "Upgrade"). Windows PowerShell. macOS: scripts/upgrade.sh.
#
#   powershell -ExecutionPolicy Bypass -File scripts\upgrade.ps1 release-20261110-1
param([Parameter(Mandatory = $true)][string]$Tag)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

# Output goes to the screen, never into the return value: a function's output is its
# result in PowerShell, and any text would make a failed step look like a success.
function Invoke-Step([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments | Out-Host
    return ($LASTEXITCODE -eq 0)
}
function Invoke-Ops([string]$Module) {
    return Invoke-Step "docker" @("compose", "run", "--rm", "--no-deps", "migrate", "python", "-m", $Module)
}
function Test-Smoke {
    if (-not (Invoke-Ops "app.ops.smoke")) { return $false }
    return Invoke-Step "curl.exe" @("-fsk", "-o", "NUL", "https://localhost/login")
}
function Start-Stack {
    return Invoke-Step "docker" @("compose", "up", "-d", "--build", "--wait")
}
# Rollback: everything but `migrate`. The old code does not know a migration the new one may
# have applied, and migrations stay compatible with the previous release (design §19.4).
function Start-Previous {
    $services = @(docker compose config --services | Where-Object { $_ -ne "migrate" })
    return Invoke-Step "docker" (@("compose", "up", "-d", "--build", "--wait", "--no-deps") + $services)
}

& git rev-parse -q --verify "refs/tags/$Tag" | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Error "No release tag $Tag." }
if (git status --porcelain --untracked-files=no) {
    Write-Error "This copy has local changes. Stop and ask the developer."
}
$previous = (git rev-parse HEAD).Trim()

Write-Host "1/4 Backing up the database"
if (-not (Invoke-Step "docker" @("compose", "run", "--rm", "--no-deps", "migrate", "python", "-m", "app.ops.backup", "--label", "pre-upgrade"))) {
    Write-Error "Backup failed. Nothing was changed."
}
Write-Host "2/4 Switching to $Tag"
git checkout -q $Tag
if ($LASTEXITCODE -ne 0) { Write-Error "Could not switch to $Tag. Nothing was changed." }
Write-Host "3/4 Building and starting (migrations run first)"
if ((Start-Stack) -and (Test-Smoke)) {
    Write-Host "4/4 Upgrade to $Tag done."
    exit 0
}

Write-Warning "The new version failed its checks. Rolling back to $previous."
git checkout -q $previous
if ((Start-Previous) -and (Test-Smoke)) {
    Write-Warning "Rolled back. The old version is running. Tell the developer."
} else {
    Write-Warning "Rollback started but its checks failed too. Follow 'Restore' in Docs/runbook.md."
}
exit 1
