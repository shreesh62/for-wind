"""Installer build: end-to-end dry run + real Windows build.

Dry run validates every input the real build needs (entrypoint,
PyInstaller spec, NSIS script, Tauri config/pins, lockfiles,
requirements forbidden deps, real-licence gate) and writes a
build manifest. Things that are honestly not ready yet (updater
signing key, Cargo.lock, icon, Authenticode signing, GPL
components inside the bundled sidecar) are reported as warnings,
never as passes. Real mode invokes PyInstaller/Tauri/NSIS on
Windows. See docs/release-signing.md.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = ("groq", "pvporcupine", "edge-tts", "piper")
REQUIRED_PINS = {
    "requirements.txt": ("playwright==1.66", "pywin32==312",
                         "uiautomation==2.0.29", "comtypes==1.5",
                         "livekit-wakeword==2.1.2",
                         "kokoro-onnx==0.6.1"),
    # shell/ is the Tauri shell packaging/installer.nsi actually
    # packages (shell/src-tauri/target/release/Jarvis.exe). The
    # legacy duplicate shell was deleted in the quarantine
    # cleanup so the dry run cannot prove the wrong tree.
    "shell/src-tauri/Cargo.toml": ('tauri = { version = "2"',),
    "shell/package.json": ('"@tauri-apps/cli": "^2.0.0"',),
}
# GPL-3.0-or-later transitive components inside the resolved
# runtime set (see NOTICE.md). Bundling them in the PyInstaller
# sidecar is a GPL distribution event; the dry run must say so
# until they are removed/replaced or the bundle is offered
# under GPL-3.0 terms.
GPL_BUNDLED = ("mouseinfo", "phonemizer", "espeakng-loader")


def _read(rel: str) -> str:
    path = ROOT / rel
    return (path.read_text(encoding="utf-8", errors="ignore")
            if path.is_file() else "")


def dry_run() -> dict:
    checks = []
    warnings = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok),
                       "detail": detail})

    for rel in ("main.py", "packaging/jarvis-daemon.spec",
                "packaging/installer.nsi",
                "shell/src-tauri/tauri.conf.json",
                "shell/src-tauri/Cargo.toml",
                "shell/package.json",
                "shell/package-lock.json",
                "requirements-lock-windows.txt",
                "requirements-lock-linux.txt",
                "docs/release-signing.md", "SECURITY.md",
                "friday/ui/panel.html", "LICENSE", "NOTICE.md"):
        check(f"exists:{rel}", (ROOT / rel).is_file())
    for rel, pins in REQUIRED_PINS.items():
        text = _read(rel)
        for pin in pins:
            check(f"pin:{rel}:{pin}", pin in text)
    for rel in ("requirements.txt", "requirements-312.txt",
                "requirements-windows.txt",
                "requirements-dev.txt",
                "requirements-abilities.txt",
                "constraints.txt"):
        text = _read(rel).lower()
        for bad in FORBIDDEN:
            check(f"forbidden-absent:{rel}:{bad}", bad not in text)
    # Tauri shell config gate (friday.shell.validate): orb/panel
    # windows, least-privilege capabilities, CSP, signed updater.
    # The placeholder updater pubkey is an owner release action,
    # surfaced as a warning like the licence; every other shell
    # problem fails the dry run.
    shell_warnings = []
    try:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from friday.shell.validate import validate_shell_tree
        problems = validate_shell_tree(ROOT / "shell")
    except Exception as exc:  # validator itself broken = fail
        problems = [f"shell validator error: {exc}"]
    hard = [p for p in problems if "placeholder" not in p]
    shell_warnings = [p for p in problems if "placeholder" in p]
    check("shell-config-valid", not hard,
          "; ".join(hard) if hard else
          "shell tree valid" + (" except placeholder updater "
                                 "pubkey (owner release action)"
                                 if shell_warnings else ""))
    licence = (ROOT / "LICENSE").read_text(encoding="utf-8")
    placeholder = "PLACEHOLDER" in licence
    # Hard gate: a placeholder licence grants nothing, so the dry
    # run FAILS (exit 1) until a real licence is present.
    check("licence-not-placeholder", not placeholder,
          "OWNER DECISION: choose a licence before release"
          if placeholder else "real licence present")
    check("licence-apache-2.0",
          "Apache License" in licence
          and "Version 2.0, January 2004" in licence,
          "LICENSE is Apache-2.0 (reversible until master/release)"
          if "Apache License" in licence else "not Apache-2.0")
    # Windows lock must actually resolve the Windows capture
    # backends and their opencv-python transitive dependency.
    win_lock = _read("requirements-lock-windows.txt").lower()
    for pkg in ("dxcam==0.0.5", "windows-capture==1.5.0",
                "opencv-python==", "pywin32==312"):
        check(f"windows-lock:{pkg}", pkg in win_lock)
    notice = _read("NOTICE.md")
    for marker in ("dxcam", "windows-capture", "opencv-python",
                   "mouseinfo", "phonemizer"):
        check(f"notice-covers:{marker}", marker in notice)
    # Honest not-ready warnings (not passes, not hard failures
    # for an unsigned owner/friends build).
    conf = _read("shell/src-tauri/tauri.conf.json")
    if "REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY" in conf:
        warnings.append(
            "Tauri updater pubkey is a placeholder: generate the "
            "updater keypair before enabling auto-update "
            "(docs/release-signing.md step 2)")
    if "OWNER/REPO" in conf:
        warnings.append(
            "Tauri updater endpoint still says OWNER/REPO")
    if not (ROOT / "shell/src-tauri/Cargo.lock").is_file():
        warnings.append(
            "shell/src-tauri/Cargo.lock missing: run "
            "`cargo generate-lockfile` on a machine with Cargo "
            "and commit it")
    if not (ROOT / "shell/src-tauri/icons/icon.ico").is_file():
        warnings.append(
            "shell/src-tauri/icons/icon.ico missing: run "
            "`npm run tauri icon <logo.png>` before first build")
    gpl_present = [p for p in GPL_BUNDLED if p in win_lock]
    if gpl_present:
        warnings.append(
            "GPL-3.0-or-later components in the bundled sidecar "
            f"({', '.join(gpl_present)}): bundled distribution "
            "must meet GPL-3.0 terms or remove/replace them; "
            "see NOTICE.md distribution warning")
    warnings.append(
        "Installer is unsigned: SmartScreen will warn; publish "
        "the SHA-256 and document More info -> Run anyway "
        "(docs/release-signing.md step 3)")
    if placeholder:
        warnings.append(
            "LICENSE is a placeholder: owner decision required "
            "before release")
    manifest = {"mode": "dry-run", "checks": checks,
                "ok": all(c["ok"] for c in checks),
                "warnings": warnings + shell_warnings,
                "steps_real_build": [
                    "pip install -c constraints.txt "
                    "-r requirements-lock-windows.txt",
                    "pyinstaller packaging/jarvis-daemon.spec",
                    "npm --prefix shell ci",
                    "npm --prefix shell run tauri build",
                    "makensis packaging/installer.nsi",
                    "Get-FileHash Jarvis-Setup.exe "
                    "-Algorithm SHA256"]}
    out = ROOT / "packaging" / "build-manifest.json"
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    manifest["manifest_path"] = str(out)
    return manifest


def real_build() -> dict:
    if sys.platform != "win32":
        return {"ok": False,
                "detail": "real installer build needs Windows; "
                          "use --dry-run here"}
    manifest = dry_run()
    if not manifest["ok"]:
        return manifest
    for cmd in (["pyinstaller", "packaging/jarvis-daemon.spec"],
                ["npm", "--prefix", "shell", "ci"],
                ["npm", "--prefix", "shell", "run",
                 "tauri", "build"],
                ["makensis", "packaging/installer.nsi"]):
        proc = subprocess.run(cmd, cwd=ROOT)
        if proc.returncode != 0:
            return {"ok": False, "failed": cmd}
    return {"ok": True, "mode": "real",
            "warnings": manifest["warnings"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = dry_run() if args.dry_run else real_build()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
