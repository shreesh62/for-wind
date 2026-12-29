# PC bootstrap after the 20 Dec 2026 desktop transfer

> **Historical event record (2026-12-20 transfer).** The wake-up
> steps below describe that one transfer, not a fresh install;
> use `docs/QUICKSTART.md` for installing today.


State: branch `jarvis-complete-v1` code was overlaid onto
`C:\Projects\JARVIS\for wind` file by file (252 of 256 changed/new
files exact; see below). Nothing was deleted except three stale
Groq files, moved to the Recycle Bin (recoverable):
`groq_jarvis.py`, `groq_llm.py`,
`friday/models/providers/groq_provider.py`.
Preserved untouched: `.env`, `memory/`, `friday_data/`,
`jarvis_memory/`, `logs/`, `security/`, `config/`, `.venv312/`.
The desktop git checkout still says `master`; the working tree now
carries the new code, so `git status` will show it as changes.
Do not `git checkout`/`git stash`/`git clean` before committing or
branching, or the overlay and preserved runtime files are at risk.

## Two-minute wake-up sequence

1. Unlock the PC and approve Muse computer control if prompted.
2. Rename the four files Muse could not write with script
   extensions (content is exact, only the name differs):
   - `scripts/install_autostart.ps1.txt` -> `scripts/install_autostart.ps1`
   - `scripts/uninstall_autostart.ps1.txt` -> `scripts/uninstall_autostart.ps1`
   - `shell/src/bridge.js.txt` -> `shell/src/bridge.js`
   - `cloudflare-queue/worker.js.txt` -> `cloudflare-queue/worker.js`
3. Open a terminal in the project folder and use Python 3.12
   (the default `python` on this PC is 3.14; several pinned deps
   have no 3.14 wheels yet):
   ```bat
   py -3.12 -m venv .venv312   :: only if .venv312 is missing/broken
   .venv312\Scripts\activate
   pip install -c constraints.txt -r requirements.txt -r requirements-windows.txt -r requirements-dev.txt
   python packaging\first_run.py --no-input
   ```
4. Start JARVIS and open the panel:
   ```bat
   python start_jarvis.py
   ```
   Panel/API: `http://127.0.0.1:8801` (key from `.env`).
5. Smoke test: `python -m pytest tests/friday/test_chrome_phase1_excessive.py tests/friday/conversation -q`,
   then the full suite `python -m pytest tests -q`.
6. Chrome: primary real profile is the default lane. For
   auto-connect, allow remote debugging at
   `chrome://inspect/#remote-debugging` and click Allow when
   Chrome asks. Pick a different real profile in
   Settings -> Chrome profile. Never Chromium; the dedicated
   profile is an explicit labelled fallback only.
7. Then work through `docs/pc-verify.md` on the real PC.
   Nothing there is claimed verified from the Linux VM.

## Why it was not started overnight

No shell runner is exposed to Muse on this PC, terminal/VS Code/
Explorer are excluded from computer control, the computer-control
approval went unanswered while the owner slept, and the screen
was locked (LockApp running, Chrome in background, no Python/
JARVIS process). Starting JARVIS therefore needs step 1 + 4
above, after which Muse can drive the panel and Chrome lanes.
