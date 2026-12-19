# PyInstaller spec for the JARVIS daemon sidecar (slice 7).
# Build on Windows:  pyinstaller packaging/jarvis-daemon.spec
# --onedir layout (plan v3): fast startup, easy sidecar updates,
# NSIS installs the whole folder per-user, no admin.
# PyInstaller is GPL-2.0-or-later with a bootloader exception that
# permits distributing frozen apps under any licence.
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(ROOT, "friday", "api", "server.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[
        (os.path.join(ROOT, "friday", "ui", "panel.html"),
         os.path.join("friday", "ui")),
    ],
    hiddenimports=[
        "friday.repair", "friday.cloudqueue", "friday.onboarding",
        "friday.shell", "friday.router", "friday.windows",
        "friday.brain", "friday.human", "friday.profile",
        "friday.voice", "friday.conversation", "friday.daemon",
        "friday.terminal", "friday.abilities",
    ],
    hookspath=[],
    runtime_hooks=[],
    # Heavy/optional stacks stay out of the sidecar; voice models
    # and local LLMs are downloaded on consent into the profile,
    # never bundled. Windows bindings install from
    # requirements-windows.txt on the PC.
    excludes=["torch", "tensorflow", "playwright"],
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
    disable_windowed_traceback=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="jarvis-daemon",
)
