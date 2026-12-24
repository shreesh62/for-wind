# PyInstaller spec for the JARVIS daemon sidecar (slice 7).
# Entry is the daemon CLI: no-arg/`run` serves panel+loops
# (shell + autostart), status/install-autostart also work frozen.
# Build on Windows:  pyinstaller packaging/jarvis-daemon.spec
# --onedir layout (plan v3): fast startup, easy sidecar updates,
# NSIS installs the whole folder per-user, no admin.
# PyInstaller is GPL-2.0-or-later with a bootloader exception that
# permits distributing frozen apps under any licence.
import os

from PyInstaller.utils.hooks import collect_all

_pw_datas, _pw_binaries, _pw_hidden = collect_all("playwright")

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(ROOT, "friday", "daemon", "__main__.py")],
    pathex=[ROOT],
    binaries=_pw_binaries,
    datas=[
        (os.path.join(ROOT, "friday", "ui", "panel.html"),
         os.path.join("friday", "ui")),
    ] + _pw_datas,
    hiddenimports=[
        "friday.repair", "friday.cloudqueue", "friday.onboarding",
        "friday.router", "friday.windows",
        "friday.brain", "friday.human", "friday.profile",
        "friday.voice", "friday.conversation", "friday.daemon",
        "friday.terminal", "friday.abilities",
    ] + _pw_hidden,
    hookspath=[],
    runtime_hooks=[],
    # Heavy/optional stacks stay out of the sidecar; voice models
    # and local LLMs are downloaded on consent into the profile,
    # never bundled. Playwright the *library* IS bundled via
    # collect_all below (driver included): it attaches over CDP
    # to the user's real Chrome. Its bundled Chromium is never
    # downloaded or shipped (no `playwright install` step).
    # If the import still fails frozen, call sites refuse with
    # a typed unavailable error. Verify size/AV on Windows.
    # Test/evidence harnesses are documented `python -m`
    # entrypoints in the source tree only; never ship them in
    # the frozen sidecar (audit-dead 2026-12-23). Same for
    # friday.shell.validate: build-only (scripts/build_installer
    # dry-run gate), no production module imports it, so it must
    # not ship in the sidecar either (audit-dead9).
    excludes=["torch", "tensorflow",
              "friday.motor.harness", "friday.overlay.harness",
              "friday.shell", "friday.shell.validate"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,          # --onedir
    name="jarvis-daemon",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                      # UPX trips antivirus heuristics
    console=False,                  # tray/orb app, no console window
    disable_windowed_traceback=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="jarvis-daemon",
)
