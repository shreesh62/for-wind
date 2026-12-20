"""Installer build: end-to-end dry run + real Windows build.

Dry run validates every input the real build needs (entrypoint,
PyInstaller spec, NSIS script, Tauri config/pins, requirements
forbidden deps, licence placeholder gate) and writes a build
manifest. Real mode invokes PyInstaller/Tauri/NSIS on Windows.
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
    # packages (shell/src-tauri/target/release/Jarvis.exe);
    # desktop_tauri/ is the legacy duplicate. Validating/building
    # desktop_tauri while NSIS ships shell/ meant the dry run
    # proved the wrong tree (Stream A setup audit).
    "shell/src-tauri/Cargo.toml": ('tauri = { version = "2"',),
    "shell/package.json": ('"@tauri-apps/cli": "^2.0.0"',),
}


def dry_run() -> dict:
    checks = []
    def check(name, ok, detail=""):
        checks.append({"check": name, "ok": bool(ok),
                       "detail": detail})
    for rel in ("main.py", "packaging/jarvis-daemon.spec",
                "packaging/installer.nsi",
                "shell/src-tauri/tauri.conf.json",
                "shell/src-tauri/Cargo.toml",
                "shell/package.json",
                "friday/ui/panel.html", "LICENSE", "NOTICE.md"):
        check(f"exists:{rel}", (ROOT / rel).is_file())
    for rel, pins in REQUIRED_PINS.items():
        text = (ROOT / rel).read_text(encoding="utf-8",
                                      errors="ignore")
        for pin in pins:
            check(f"pin:{rel}:{pin}", pin in text)
    for rel in ("requirements.txt", "requirements-312.txt",
                "requirements-windows.txt",
                "requirements-dev.txt",
                "requirements-abilities.txt",
                "constraints.txt"):
        text = (ROOT / rel).read_text(encoding="utf-8",
                                      errors="ignore").lower()
        for bad in FORBIDDEN:
            check(f"forbidden-absent:{rel}:{bad}", bad not in text)
    licence = (ROOT / "LICENSE").read_text(encoding="utf-8")
    placeholder = "PLACEHOLDER" in licence
    # Hard gate: a placeholder licence grants nothing, so the dry
    # run FAILS (exit 1) until the owner picks a real licence.
    # No licence is invented here.
    check("licence-not-placeholder", not placeholder,
          "OWNER DECISION: choose a licence before release"
          if placeholder else "real licence present")
    manifest = {"mode": "dry-run", "checks": checks,
                "ok": all(c["ok"] for c in checks),
                "warnings": (["LICENSE is a placeholder: owner "
                              "decision required before release"]
                             if placeholder else []),
                "steps_real_build": [
                    "pyinstaller packaging/jarvis-daemon.spec",
                    "npm --prefix shell run tauri build",
                    "makensis packaging/installer.nsi"]}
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
                ["npm", "--prefix", "shell", "run",
                 "tauri", "build"],
                ["makensis", "packaging/installer.nsi"]):
        proc = subprocess.run(cmd, cwd=ROOT)
        if proc.returncode != 0:
            return {"ok": False, "failed": cmd}
    return {"ok": True, "mode": "real"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = dry_run() if args.dry_run else real_build()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
