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
# The mock binds a fixed port (tests/mocks/mock_api.py). If
# something else already listens there, tests would silently
# run against that foreign server: refuse instead.
$portInUse = Get-NetTCPConnection -LocalPort 5001 -State Listen `
    -ErrorAction SilentlyContinue
if ($portInUse) {
    throw "port 5001 already in use (PID $($portInUse[0].OwningProcess)); refusing to test against a foreign server"
}
$mock = Start-Process -FilePath $python `
    -ArgumentList 'tests\mocks\mock_api.py' `
    -WorkingDirectory $root -WindowStyle Hidden -PassThru
$pytestExit = 1
try {
    # Poll until the mock actually answers (or dies), instead
    # of a fixed sleep that races slow starts and wastes fast
    # ones. Any HTTP response proves our process is serving;
    # the port check above proves it is ours.
    $deadline = (Get-Date).AddSeconds(30)
    $ready = $false
    while ((Get-Date) -lt $deadline) {
        if ($mock.HasExited) {
            throw "mock API exited early with code $($mock.ExitCode)"
        }
        try {
            Invoke-WebRequest -Uri 'http://127.0.0.1:5001/maps/api/geocode/json?address=thane' `
                -UseBasicParsing -TimeoutSec 2 | Out-Null
            $ready = $true
            break
        } catch {
            Start-Sleep -Milliseconds 250
        }
    }
    if (-not $ready) {
        throw "mock API did not answer on port 5001 within 30s"
    }
    & $python -m pytest -q
    $pytestExit = $LASTEXITCODE
} finally {
    if (-not $mock.HasExited) {
        Stop-Process -Id $mock.Id -Force -ErrorAction SilentlyContinue
    }
}
exit $pytestExit
