# JARVIS packaging

There is exactly ONE canonical installer:
`packaging/installer.nsi`. It bundles the Tauri shell
(`shell/`) and the PyInstaller daemon sidecar
(`packaging/jarvis-daemon.spec`) into a per-user NSIS
installer. The Tauri bundle is disabled
(`bundle.active=false` in `shell/src-tauri/tauri.conf.json`)
because a shell-only Tauri NSIS package would install an app
with no daemon. Re-enable it only when it bundles the
sidecar and uninstall hooks, and retire `installer.nsi` at
that point instead of shipping two installers.

Source installs use `python packaging/first_run.py
--no-input` then `python start_jarvis.py` (see
`docs/QUICKSTART.md`). No Groq anywhere. Provider keys are
pasted in the panel and stored in the OS keychain, never in
`.env`; `.env.example` lists only keys the code reads.

## Layout (per-user, no admin)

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

Uninstall removes the program files, the Start Menu
shortcut, the `JARVIS Daemon` logon task (only that exact
task), and its own registry values. It never deletes
`%APPDATA%\Jarvis`: profiles, memory and models survive
until the user deletes them manually. The recursive delete
is guarded so a tampered/mistyped install directory cannot
turn uninstall into deleting an unrelated folder.

Daemon autostart is a Task Scheduler logon task in the
interactive session, never a Windows service
(`scripts/install_autostart.ps1` /
`scripts/uninstall_autostart.ps1`, or
`python -m friday.daemon install-autostart`). Both scripts
XML-escape paths and fail honestly when `schtasks` fails.

## Build (Windows)

```powershell
python scripts/build_installer.py --dry-run
pip install --require-hashes -r requirements-lock-windows.txt
pyinstaller packaging/jarvis-daemon.spec
npm --prefix shell ci
npm --prefix shell run tauri build -- --no-bundle
makensis packaging/installer.nsi
Get-FileHash .\Jarvis-Setup.exe -Algorithm SHA256
```

- The sidecar entry is the daemon CLI: no-arg/`run` serves
  panel + loops (shell spawn and autostart), and
  `status`/`install-autostart` work in the frozen exe too.
- Playwright the library is bundled (it attaches over CDP
  to the user's real Chrome); bundled Chromium is never
  downloaded or shipped. Voice models and local LLMs are
  consent downloads into the profile, never bundled.
- Lockfiles carry sha256 hashes for the target platform;
  install them with `--require-hashes`.
- Before publishing any installer, run
  `python scripts/build_installer.py --dry-run
  --for-distribution`. It fails while GPL-3.0-or-later
  components (mouseinfo/phonemizer/eSpeak NG) are inside
  the bundled sidecar: distribution must meet GPL-3.0
  terms or those components must be removed/replaced.
  See the distribution warning in `NOTICE.md`: the project
  code is Apache-2.0, but a bundled installer containing
  those GPL components is not purely Apache-2.0.
- Unsigned installers trigger SmartScreen; document
  More info -> Run anyway for early builds, never disable
  SmartScreen globally. Signing sequence, updater key and
  remaining release blockers: `docs/release-signing.md`.
