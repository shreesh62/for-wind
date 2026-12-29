# Canonical dev setup: one combined resolve (sequential installs
# silently downgraded pins), core constraints, no Playwright
# Chromium download (JARVIS uses real Chrome only).
# Anchored to the repo root (this script's parent), never the
# caller's cwd, and every native step's exit code is checked:
# $ErrorActionPreference does not stop native-command failures,
if ($env:FRIDAY_DRY_RUN -match '(?i)^[\s\ufeff\u200b]*(1|true|yes|on)[\s\ufeff\u200b]*$' -or $env:JARVIS_DRY_RUN -match '(?i)^[\s\ufeff\u200b]*(1|true|yes|on)[\s\ufeff\u200b]*$') {
    Write-Host '[abort] FRIDAY_DRY_RUN=1: live script will not override the safety setting'
    exit 2
}
# so an unchecked pip failure used to end in a success message.
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $root
function Invoke-Checked([string]$label, [scriptblock]$step) {
    & $step
    if ($LASTEXITCODE -ne 0) {
        throw "$label failed with exit code $LASTEXITCODE"
    }
}
$venvPython = Join-Path $root '.venv312\Scripts\python.exe'
if (-not (Test-Path $venvPython -PathType Leaf)) {
    Invoke-Checked 'py -3.12 -m venv' {
        py -3.12 -m venv --copies (Join-Path $root '.venv312')
    }
}
if (-not (Test-Path $venvPython -PathType Leaf)) {
    throw "venv python missing at $venvPython after creation"
}
Invoke-Checked 'pip install' {
    & $venvPython -m pip install -c constraints.txt `
        -r requirements.txt -r requirements-windows.txt `
        -r requirements-dev.txt
}
Invoke-Checked 'pip check' { & $venvPython -m pip check }
Invoke-Checked 'first_run' {
    & $venvPython packaging\first_run.py --no-input
}
Write-Host "Start: .\.venv312\Scripts\python start_jarvis.py  then http://127.0.0.1:8801/panel"
