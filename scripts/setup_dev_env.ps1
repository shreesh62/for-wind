# Canonical dev setup: one combined resolve (sequential installs
# silently downgraded pins), core constraints, no Playwright
# Chromium download (JARVIS uses real Chrome only).
$ErrorActionPreference = "Stop"
if (-not (Test-Path ".\.venv312\Scripts\python.exe")) {
    py -3.12 -m venv --copies .venv312
}
.\.venv312\Scripts\python -m pip install -c constraints.txt -r requirements.txt -r requirements-windows.txt -r requirements-dev.txt
.\.venv312\Scripts\python -m pip check
.\.venv312\Scripts\python packaging\first_run.py --no-input
Write-Host "Start: .\.venv312\Scripts\python start_jarvis.py  then http://127.0.0.1:8801/panel"
