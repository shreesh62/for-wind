"""Release/licence/security regressions (Stream D, other-release).

Apache-2.0 project licence, NOTICE completeness (dxcam /
windows-capture MIT verified from pinned wheels, opencv-python
transitive, GPL bundled warning), Windows + shell lockfiles,
installer dry-run honesty, signing/rotation docs. No secret
values anywhere in these assertions.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_project_licence_is_apache_2_0():
    licence = _read("LICENSE")
    assert "Apache License" in licence
    assert "Version 2.0, January 2004" in licence
    assert "END OF TERMS AND CONDITIONS" in licence
    assert "PLACEHOLDER" not in licence
    # Only shell/ survives as a JS/Rust frontend: root package.json,
    # desktop_tauri/ and mobile_dashboard/ were deleted as legacy
    # duplicates (stream B other-quarantine); shell/ is canonical.
    assert json.loads(_read("shell/package.json"))["license"] \
        == "Apache-2.0"
    assert 'license = "Apache-2.0"' in _read(
        "shell/src-tauri/Cargo.toml")
    # No source may remain in the retired frontends; on a real
    # PC, untracked node_modules/dist remnants of desktop_tauri
    # are build output, not a second frontend, and pass.
    from tests.friday.test_nonvoice_wiring_guard import (
        _retired_source_offenders)
    assert _retired_source_offenders(
        ROOT, ("package.json", "desktop_tauri",
               "mobile_dashboard")) == []


def test_notice_covers_verified_capture_licences():
    notice = _read("NOTICE.md")
    assert "dxcam" in notice and "windows-capture" in notice
    assert "verify from installed package metadata" not in notice
    # Both capture backends pull opencv-python transitively.
    assert "opencv-python" in notice
    # kokoro-onnx code is MIT; its model weights are Apache-2.0.
    assert "kokoro-onnx | MIT" in notice
    # GPL transitive components and the distribution warning.
    for pkg in ("mouseinfo", "phonemizer", "espeak"):
        assert pkg in notice.lower(), pkg
    assert "GPL" in notice and "bundled installer" in notice
    assert "reversible until" in notice


def test_windows_lock_resolves_capture_and_opencv():
    lock = _read("requirements-lock-windows.txt").lower()
    for pin in ("dxcam==0.0.5", "windows-capture==1.5.0",
                "opencv-python==", "pywin32==312",
                "winsdk==1.0.0b10", "pycaw==20240210"):
        assert pin in lock, pin
    pins = re.findall(r"^([a-z0-9_.\-]+)==", lock, re.M)
    assert len(pins) == len(set(pins)) >= 70


def test_shell_package_lock_committed_and_permissive():
    lock = json.loads(_read("shell/package-lock.json"))
    pkgs = {k: v for k, v in lock["packages"].items() if k}
    assert pkgs
    assert pkgs["node_modules/@tauri-apps/cli"]["version"] \
        .startswith("2.")
    assert pkgs["node_modules/@tauri-apps/api"]["version"] \
        .startswith("2.")
    for name, meta in pkgs.items():
        lic = meta.get("license", "")
        # Exact permissive set, not a substring that a licence
        # like "MIT-0 OR GPL-3.0" would also satisfy.
        assert lic in ("MIT", "Apache-2.0", "MIT OR Apache-2.0",
                       "Apache-2.0 OR MIT"), (name, lic)
    # shell/package.json pins must match the committed lock (the
    # desktop_tauri duplicate that had a nonexistent api pin was
    # deleted in stream B; shell/ is the only Tauri frontend).
    shell_pkg = json.loads(_read("shell/package.json"))
    deps = {**shell_pkg.get("dependencies", {}),
            **shell_pkg.get("devDependencies", {})}
    assert deps
    for name, pin in deps.items():
        locked = pkgs[f"node_modules/{name}"]["version"]
        # Caret pins: locked version must satisfy the range major.
        assert locked.split(".")[0] == \
            pin.lstrip("^~").split(".")[0], (name, pin, locked)


def test_installer_dry_run_ok_with_honest_warnings():
    from scripts.build_installer import dry_run
    manifest = dry_run()
    failed = [c["check"] for c in manifest["checks"]
              if not c["ok"]]
    assert failed == [], failed
    assert manifest["ok"] is True
    joined = " ".join(manifest["warnings"])
    # Not-ready items are warnings, never silent passes.
    assert "updater pubkey is a placeholder" in joined
    assert "Cargo.lock missing" in joined
    assert "GPL-3.0" in joined
    assert "unsigned" in joined


def test_signing_and_rotation_docs_are_exact_not_faked():
    signing = _read("docs/release-signing.md")
    assert "unsigned" in signing.lower()
    assert "tauri signer generate" in signing
    assert "TAURI_SIGNING_PRIVATE_KEY" in signing
    assert "signtool verify" in signing
    assert "SmartScreen" in signing
    security = _read("SECURITY.md")
    assert "REMOTE_API_KEY" in security
    assert "credentials.dat" in security
    assert "rotate" in security.lower()
    # No secret-shaped values in the docs themselves.
    for text in (signing, security):
        assert not re.search(r"nvapi-[A-Za-z0-9_\-]{10,}", text)
        assert not re.search(r"sk-(or-v1-)?[A-Za-z0-9_\-]{16,}",
                             text)
