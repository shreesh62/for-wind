# JARVIS packaging

> Legacy FRIDAY zip build below is superseded by the Slice 7
> daemon sidecar + NSIS layout at the end of this file. The
> canonical entrypoint is `python start_jarvis.py` after
> `python packaging/first_run.py --no-input` (see
> `docs/QUICKSTART.md`). No Groq anywhere.

Builds a distributable FRIDAY backend executable so friends can run it
without installing Python.

Per ADR-017, this packages the **backend platform only** (API + cognitive
engine). The UI is a separate future deliverable.

## Build

```powershell
pip install pyinstaller
pyinstaller packaging/friday_backend.spec
```

Output: `dist/friday-backend/friday-backend.exe`

## What Gets Bundled
- FRIDAY API server (FastAPI + uvicorn)
- Full cognitive platform (perception, planning, memory, verification)
- Model router (free NVIDIA/OpenRouter `:free` providers)
- All Python dependencies

## What Does NOT Get Bundled (intentional)
- The real `.env` (only `.env.example` template)
- Heavy ML libs (torch, tensorflow, sentence-transformers) — excluded
- Tesseract binary (OCR) — system dependency, optional
- UI (deferred per ADR-017)

## First-Run Setup for Friends

1. Run `friday-backend.exe`
2. On first launch, it creates a `.env` from the template (or prompts)
3. User adds their `NVIDIA_API_KEY` and sets `REMOTE_API_KEY`
4. API serves at `http://127.0.0.1:8801`
5. Docs at `http://127.0.0.1:8801/docs`

## Configuration Wizard

`packaging/first_run.py` provides an interactive setup that:
- Validates Python deps (when run from source)
- Creates `.env` from template
- Prompts for required API keys
- Reports provider-key next steps (keys via panel keychain)
- Verifies the server starts

## Distribution

Zip `dist/friday-backend/` and share. Recipients extract and run the .exe.
No Python install needed. For a true installer (NSIS/MSI), that comes with
the desktop app phase (deferred).

## Notes
- Build requires the same OS/arch as the target (Windows x64)
- First build is slow (~minutes); subsequent builds faster
- UPX compression reduces size (~50-100MB final)

## Slice 7: daemon sidecar + NSIS layout (supersedes zip sharing)

`packaging/jarvis-daemon.spec` is the product sidecar spec
(--onedir, UPX off, no console, voice models excluded and
downloaded on consent). Per-user layout, no admin:

```text
%LOCALAPPDATA%\Programs\Jarvis\
  Jarvis.exe            Tauri shell (orb + panel, shell/)
  jarvis-daemon\        PyInstaller --onedir sidecar
  uninstall.exe         NSIS (keeps data by default)
%APPDATA%\Jarvis\
  Profiles\<name>\      profile, memory, queue, repair snapshots
  Models\               voice models (consent download)
  Cache\                disposable
```

Secrets: Windows Credential Manager only. Build order: PyInstaller
sidecar, copy beside shell, `npm run tauri build` (NSIS currentUser
+ signed updater artifacts), publish installer + .sig + latest.json
to GitHub Releases. Daemon autostart via Task Scheduler logon task
in the interactive session, never a Windows service. Unsigned
installers trigger SmartScreen; document More info -> Run anyway
for early builds, never disable SmartScreen globally. Current
status is unsigned with a placeholder updater pubkey; the exact
signing sequence is `docs/release-signing.md`, and the GPL
bundled-components warning is in `NOTICE.md`.
