# Deploy from Windows PowerShell (5.1 or 7), without WSL: the Windows twin of deploy.sh.
#   .\deploy\deploy.ps1 -PiHost raspberrypi              # checks, upload, install
#   .\deploy\deploy.ps1 -PiHost raspberrypi -SkipChecks  # no tests/lint
# If scripts are blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned (once), or
#   powershell -ExecutionPolicy Bypass -File .\deploy\deploy.ps1 -PiHost raspberrypi
#
# Needs Git for Windows, Python >= 3.11 (for the checks), and the OpenSSH client and tar.exe that ship with
# Windows 10/11.
#
# 1. Refuses deploy/ files with CRLF line endings (bash on the Pi cannot run them; see .gitattributes).
# 2. Checks (unless -SkipChecks): backend ruff + pytest. The deploy/tests/*.sh suites need bash.
# 3. Packs backend/ + deploy/ + rules.example/ + version.txt with Windows' tar.exe, copies it with scp and
#    unpacks it into the staging dir on the Pi. The assistant keeps running meanwhile.
# 4. Runs deploy/remote_deploy.sh on the Pi (shared with deploy.sh).
# Keep this file ASCII only: Windows PowerShell 5.1 reads a script without BOM as ANSI.

[CmdletBinding()]
param(
    [string]$PiHost = $(if ($env:PI_HOST) { $env:PI_HOST } else { 'raspberrypi' }),
    [switch]$SkipChecks
)

Set-StrictMode -Version 3
$ErrorActionPreference = 'Stop'

$Staging = '/opt/assistant/.deploy-staging'
$Upload = '/opt/assistant/.deploy-upload.tgz'
$BackendExcludes = @('backend/tests', 'backend/data', 'deploy/tests', '__pycache__', '.venv', '.pytest_cache', '.ruff_cache', 'node_modules')
# Windows' own bsdtar. Git for Windows may put GNU tar first on PATH, which reads "C:\..." as host "C".
$Tar = Join-Path $env:SystemRoot 'System32\tar.exe'

function Invoke-Step {
    # Runs a native command and stops on a non-zero exit code (PowerShell does not, for native commands).
    param([string]$What, [scriptblock]$Command)
    $ErrorActionPreference = 'Continue'
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)" }
}

function Test-Crlf {
    # Files the Pi runs or reads must be LF. Returns the repo-relative paths that contain a CR.
    param([string]$Root)
    $found = @()
    $files = @(Get-ChildItem -Path (Join-Path $Root 'deploy') -Recurse -File |
        Where-Object { $_.Extension -notin @('.md', '.ps1') })
    $files += Get-Item (Join-Path $Root 'version.txt')
    foreach ($f in $files) {
        $bytes = [System.IO.File]::ReadAllBytes($f.FullName)
        if ([Array]::IndexOf($bytes, [byte]13) -ge 0) {
            $found += $f.FullName.Substring($Root.Length + 1)
        }
    }
    return $found
}

$Root = Split-Path -Parent $PSScriptRoot
$tgz = Join-Path ([System.IO.Path]::GetTempPath()) ("assistant-deploy-{0}.tgz" -f (Get-Date -Format 'yyyyMMddHHmmss'))
$uploaded = $false
Push-Location $Root
try {
    Write-Host "==> Checking line endings"
    $crlf = @(Test-Crlf -Root $Root)
    if ($crlf.Count -gt 0) {
        Write-Host ("These files have Windows (CRLF) line endings and would break on the Pi:`n  " +
            ($crlf -join "`n  "))
        Write-Host "Fix (commit or stash your changes first; this rewrites the working tree from git):"
        Write-Host "  git rm -r -q --cached ."
        Write-Host "  git reset -q --hard"
        throw "CRLF line endings in deploy files"
    }
    if (-not (Test-Path $Tar)) { throw "$Tar not found (Windows 10 1803 or newer ships it)" }
    foreach ($cmd in @('ssh', 'scp')) {
        if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "$cmd not found on PATH" }
    }

    if ($SkipChecks) {
        Write-Host "==> Checks skipped (-SkipChecks)"
    } else {
        $py = Join-Path $Root 'backend\.venv\Scripts\python.exe'
        if (-not (Test-Path $py)) {
            throw "backend\.venv not found. Create it (see backend/README.md) or deploy with -SkipChecks"
        }
        Write-Host "==> Backend lint and tests"
        Push-Location (Join-Path $Root 'backend')
        try {
            Invoke-Step 'ruff check' { & $py -m ruff check app tests }
            Invoke-Step 'ruff format --check' { & $py -m ruff format --check app tests }
            Invoke-Step 'pytest' { & $py -m pytest -q tests }
        } finally {
            Pop-Location
        }
        Write-Host "(deploy/tests/*.sh need bash: run them from Git Bash)"
    }

    Write-Host "==> Packing"
    $tarArgs = @('-czf', $tgz)
    foreach ($name in $BackendExcludes) { $tarArgs += @('--exclude', $name) }
    $tarArgs += @('backend', 'deploy', 'rules.example', 'version.txt')
    Invoke-Step 'tar' { & $Tar @tarArgs }

    Write-Host "==> Uploading to ${PiHost}:$Staging (the assistant keeps running)"
    Invoke-Step 'scp' { scp -q $tgz "${PiHost}:$Upload" }
    Invoke-Step 'unpack on the Pi' {
        ssh $PiHost "rm -rf $Staging && mkdir -p $Staging && tar -xzf $Upload -C $Staging --warning=no-unknown-keyword && rm -f $Upload"
    }
    $uploaded = $true

    Write-Host "==> Installing on $PiHost"
    Invoke-Step 'remote_deploy.sh' { ssh $PiHost "bash $Staging/deploy/remote_deploy.sh $Staging" }
} catch {
    if ($uploaded) {
        Write-Host "!! Deploy FAILED on ${PiHost}: see the messages above. Logs: ssh $PiHost sudo journalctl -u assistant -n 50"
    } else {
        Write-Host "!! Deploy FAILED before installing anything: the assistant on $PiHost is still running the old version."
    }
    Write-Host "!! $($_.Exception.Message)"
    exit 1
} finally {
    Pop-Location
    Remove-Item -Force -ErrorAction SilentlyContinue $tgz
}
