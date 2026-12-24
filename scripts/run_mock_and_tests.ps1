# Run the mock API + full test suite. Anchored to the repo root,
# the mock this script starts is always stopped again (only that
# process, by PID), and pytest's exit code is the script's.
$ErrorActionPreference = "Stop"
if ($env:FRIDAY_DRY_RUN -match '(?i)^[\s\ufeff\u200b]*(1|true|yes|on)[\s\ufeff\u200b]*$' -or $env:JARVIS_DRY_RUN -match '(?i)^[\s\ufeff\u200b]*(1|true|yes|on)[\s\ufeff\u200b]*$') {
    Write-Host '[abort] FRIDAY_DRY_RUN=1: live script will not override the safety setting'
    exit 2
}
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $root
$python = Join-Path $root '.venv312\Scripts\python.exe'
if (-not (Test-Path $python -PathType Leaf)) {
    throw "venv python missing at $python; run scripts\setup_dev_env.ps1 first"
}
$env:DISTANCEMATRIX_BASE = 'http://127.0.0.1:5001/maps/api'
$env:GEOCODE_BASE = 'http://127.0.0.1:5001/maps/api'
$env:WEATHER_BASE = 'http://127.0.0.1:5001'
$mock = Start-Process -FilePath $python `
    -ArgumentList 'tests\mocks\mock_api.py' `
    -WorkingDirectory $root -WindowStyle Hidden -PassThru
try {
    Start-Sleep -Seconds 2
    if ($mock.HasExited) {
        throw "mock API exited early with code $($mock.ExitCode)"
    }
    & $python -m pytest -q
    $pytestExit = $LASTEXITCODE
} finally {
    if (-not $mock.HasExited) {
        Stop-Process -Id $mock.Id -Force -ErrorAction SilentlyContinue
    }
}
exit $pytestExit
