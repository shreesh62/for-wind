"""Tauri shell + updater config validation (slice 7).

The shell is a scaffold until built on Windows with the Rust
toolchain; this validator is the gate that runs everywhere: orb
always-on-top, panel window, least-privilege capabilities, updater
endpoint HTTPS + signed artifacts, no broad fs/shell permissions,
CSP present. A bad updater signature config must fail here, not on
a user's machine.
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Dict, List

_FORBIDDEN_PERMISSIONS = (
    "fs:", "shell:", "http:", "os:", "path:", "clipboard-manager:",
    "global-shortcut:allow-register-all",
)
_PLACEHOLDER_PUBKEY = "REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY"


def validate_tauri_config(conf: dict) -> List[str]:
    problems: List[str] = []
    app = conf.get("app", {})
    windows = {w.get("label"): w for w in app.get("windows", [])}
    orb = windows.get("orb")
    if orb is None:
        problems.append("missing orb window")
    else:
        if not orb.get("alwaysOnTop"):
            problems.append("orb must be alwaysOnTop")
        if orb.get("decorations") is not False:
            problems.append("orb must be undecorated")
        if not orb.get("transparent"):
            problems.append("orb must be transparent")
        if orb.get("skipTaskbar") is not True:
            problems.append("orb should skip the taskbar")
    panel = windows.get("panel")
    if panel is None:
        problems.append("missing panel window")
    elif panel.get("visible") is not False:
        problems.append("panel starts hidden (created on demand)")
    csp = (app.get("security") or {}).get("csp")
    if not csp:
        problems.append("CSP must be set (not null)")
    elif "unsafe-eval" in str(csp):
        problems.append("CSP must not allow unsafe-eval")
    bundle = conf.get("bundle", {})
    if bundle.get("createUpdaterArtifacts") is not True:
        problems.append("bundle.createUpdaterArtifacts must be true "
                        "so releases carry signed update artifacts")
    targets = bundle.get("targets") or []
    if targets != "all" and "nsis" not in targets:
        problems.append("bundle targets must include nsis (Windows)")
    updater = (conf.get("plugins") or {}).get("updater") or {}
    endpoints = updater.get("endpoints") or []
    if not endpoints:
        problems.append("updater endpoint missing")
    for ep in endpoints:
        if not str(ep).startswith("https://"):
            problems.append(f"updater endpoint must be https: {ep}")
    pubkey = updater.get("pubkey") or ""
    if not pubkey:
        problems.append("updater pubkey missing: unsigned updates "
                        "must never ship")
    elif pubkey == _PLACEHOLDER_PUBKEY:
        problems.append("updater pubkey is still the placeholder: "
                        "run `tauri signer generate` and paste the "
                        "public key before release")
    else:
        # Tauri pubkey is base64 of a minisign public key file
        try:
            decoded = base64.b64decode(pubkey, validate=True)
            if b"minisign public key" not in decoded:
                problems.append("updater pubkey does not decode to a "
                                "minisign public key")
        except Exception:
            problems.append("updater pubkey is not valid base64")
    if conf.get("identifier", "").count(".") < 2:
        problems.append("identifier should be reverse-DNS")
    return problems


def validate_capabilities(caps: Dict[str, dict]) -> List[str]:
    problems: List[str] = []
    for name, cap in caps.items():
        for perm in cap.get("permissions", []):
            p = perm if isinstance(perm, str) else perm.get(
                "identifier", "")
            if any(p.startswith(f) for f in _FORBIDDEN_PERMISSIONS):
                problems.append(
                    f"{name}: forbidden broad permission {p} "
                    "(least privilege: daemon does fs/shell work)")
            if p.endswith(":default") and p.split(":")[0] in (
                    "fs", "shell", "http"):
                problems.append(f"{name}: broad default permission {p}")
        if not cap.get("windows"):
            problems.append(f"{name}: capability has no windows")
    return problems


def validate_latest_json(manifest: dict) -> List[str]:
    """GitHub Releases latest.json shape for the Tauri updater."""
    problems: List[str] = []
    version = manifest.get("version", "")
    if not re.match(r"^\d+\.\d+\.\d+", str(version)):
        problems.append("latest.json version must be semver")
    platforms = manifest.get("platforms") or {}
    win = platforms.get("windows-x86_64")
    if not win:
        problems.append("latest.json missing windows-x86_64 platform")
    else:
        if not str(win.get("url", "")).startswith("https://"):
            problems.append("windows update url must be https")
        sig = win.get("signature", "")
        if not sig:
            problems.append("windows update signature missing: "
                            "updater will (correctly) refuse it")
        else:
            try:
                decoded = base64.b64decode(sig, validate=True)
                if b"minisign signature" not in decoded and \
                        b"trusted comment" not in decoded:
                    problems.append(
                        "signature does not decode to a minisign "
                        "signature")
            except Exception:
                problems.append("signature is not valid base64")
    return problems


def validate_shell_tree(root: Path) -> List[str]:
    """Validate the committed scaffold on disk."""
    root = Path(root)
    problems: List[str] = []
    conf_path = root / "src-tauri" / "tauri.conf.json"
    if not conf_path.is_file():
        return ["src-tauri/tauri.conf.json missing"]
    try:
        conf = json.loads(conf_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return [f"tauri.conf.json is not valid JSON: {exc}"]
    problems += validate_tauri_config(conf)
    caps: Dict[str, dict] = {}
    cap_dir = root / "src-tauri" / "capabilities"
    if cap_dir.is_dir():
        for f in sorted(cap_dir.glob("*.json")):
            try:
                caps[f.name] = json.loads(
                    f.read_text(encoding="utf-8"))
            except ValueError as exc:
                problems.append(f"{f.name}: invalid JSON: {exc}")
    if not caps:
        problems.append("no capability files")
    problems += validate_capabilities(caps)
    cargo = root / "src-tauri" / "Cargo.toml"
    if cargo.is_file():
        text = cargo.read_text(encoding="utf-8")
        for dep in ("tauri", "tauri-plugin-autostart",
                    "tauri-plugin-updater", "tauri-plugin-process"):
            if dep not in text:
                problems.append(f"Cargo.toml missing {dep}")
        if 'tauri = { version = "2"' not in text and \
                'version = "2' not in text:
            problems.append("tauri must be pinned to major version 2")
    else:
        problems.append("src-tauri/Cargo.toml missing")
    return problems
