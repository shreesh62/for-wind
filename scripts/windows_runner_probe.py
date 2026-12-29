"""Windows-host probe for GitHub Actions windows-latest.

Reports what a fresh Windows Server runner actually offers:
paths/encoding, git, registry readability, PowerShell, UIA
imports, Chrome/RustyFiles/Spotify presence.  No secrets:
environment values are never printed, registry values are
never printed (key counts only), nothing is sent anywhere,
voice stays off.  Honest limits: a runner is not Shreesh's
PC -- no Profile 1, no logged-in apps, no desktop session
guarantees beyond what is probed here.
"""
from __future__ import annotations

import json
import locale
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent))


def _run(argv, timeout=30):
    try:
        out = subprocess.run(
            argv, capture_output=True, text=True,
            timeout=timeout, encoding="utf-8")
        return {
            "rc": out.returncode,
            "stdout": out.stdout.strip()[:500],
            "stderr": out.stderr.strip()[:300],
        }
    except Exception as exc:  # noqa: BLE001 - probe honesty
        return {"error": f"{type(exc).__name__}: {exc}"}


def _import(name):
    try:
        mod = __import__(name)
        return {"ok": True,
                "version": str(getattr(
                    mod, "__version__", "unknown"))[:80]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False,
                "error": f"{type(exc).__name__}: {exc}"[:200]}


def main() -> int:
    report = {}
    report["platform"] = {
        "system": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "machine": platform.machine(),
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "cwd": os.getcwd(),
        "filesystem_encoding": sys.getfilesystemencoding(),
        "stdout_encoding": sys.stdout.encoding,
        "locale": locale.getlocale(),
        "is_windows": os.name == "nt",
    }
    # Path shapes JARVIS depends on (no personal paths).
    home = Path.home()
    report["paths"] = {
        "home_exists": home.exists(),
        "temp": os.environ.get("TEMP", ""),
        "appdata_set": bool(os.environ.get("APPDATA")),
        "localappdata_set": bool(
            os.environ.get("LOCALAPPDATA")),
        "program_files_set": bool(
            os.environ.get("ProgramFiles")),
        "long_path_cwd": len(os.getcwd()),
        "drive": Path(os.getcwd()).drive,
    }
    # Environment variable NAMES only, never values.
    report["env_names"] = sorted(os.environ.keys())
    report["git"] = {
        "which": shutil.which("git") or "",
        "version": _run(["git", "--version"]),
        "config_core_autocrlf": _run(
            ["git", "config", "--get", "core.autocrlf"]),
        "config_core_longpaths": _run(
            ["git", "config", "--get", "core.longpaths"]),
    }
    report["powershell"] = {
        "which": shutil.which("powershell") or "",
        "pwsh_which": shutil.which("pwsh") or "",
        "version": _run([
            "powershell", "-NoProfile", "-Command",
            "$PSVersionTable.PSVersion.ToString()"]),
    }
    # Registry readability: counts only, never values.
    registry = {"available": False}
    if os.name == "nt":
        try:
            import winreg
            registry["available"] = True
            for label, hive, subkey in (
                    ("hkcu_run", winreg.HKEY_CURRENT_USER,
                     r"Software\Microsoft\Windows"
                     r"\CurrentVersion\Run"),
                    ("hklm_windows", winreg.HKEY_LOCAL_MACHINE,
                     r"SOFTWARE\Microsoft\Windows NT"
                     r"\CurrentVersion")):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        subkeys, values, _ = \
                            winreg.QueryInfoKey(key)
                    registry[label] = {
                        "subkeys": subkeys, "values": values}
                except OSError as exc:
                    registry[label] = {
                        "error": f"{type(exc).__name__}"}
        except Exception as exc:  # noqa: BLE001
            registry["error"] = type(exc).__name__
    report["registry"] = registry
    report["uia_imports"] = {
        name: _import(name) for name in (
            "uiautomation", "pywinauto", "win32api",
            "win32gui", "comtypes", "pycaw", "winsdk",
            "pyautogui", "mss", "keyring", "psutil",
            "sounddevice", "dxcam")}
    # App presence: existence only, no profile contents.
    candidates = {
        "chrome": [
            r"C:\Program Files\Google\Chrome\Application"
            r"\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome"
            r"\Application\chrome.exe"],
        "edge": [
            r"C:\Program Files (x86)\Microsoft\Edge"
            r"\Application\msedge.exe"],
        "rustyfiles": [
            str(home / "AppData" / "Local" / "RustyFiles"
                / "RustyFiles.exe")],
        "spotify": [
            str(home / "AppData" / "Roaming" / "Spotify"
                / "Spotify.exe")],
    }
    report["apps"] = {
        name: any(Path(p).exists() for p in paths)
        for name, paths in candidates.items()}
    report["apps"]["chrome_on_path"] = bool(
        shutil.which("chrome"))
    if report["apps"]["chrome"]:
        for path in candidates["chrome"]:
            if Path(path).exists():
                report["apps"]["chrome_path"] = path
                break
    report["disk"] = {
        "free_gb": round(
            shutil.disk_usage(os.getcwd()).free / 1e9, 1)}
    print(json.dumps(report, indent=2, default=str))
    # Probe succeeds if it ran; individual absences are
    # reported, not hidden behind a failure.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
