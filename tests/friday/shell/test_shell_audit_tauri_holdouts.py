"""Audit 2026-12-23 stream B (Tauri shell) holdouts.

Unseen-variation checks for the validator blind spots closed in
friday/shell/validate.py: CSP parsing, real icon files, honest
Cargo.lock gate, strict minisign pubkey, capability windows /
panel-only permissions, version drift, frontend/CSP origin
agreement, sidecar resource wiring, strict-release gate, and
the frozen-sidecar Playwright refusal. No cargo in the VM, so
the Rust shell itself is statically checked only.
"""
import base64
import copy
import json
import shutil
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SHELL = ROOT / "shell"


def load_conf():
    return json.loads(
        (SHELL / "src-tauri/tauri.conf.json").read_text(
            encoding="utf-8"))


def real_pubkey(blob=b"Ed" + bytes(40)):
    text = ("untrusted comment: minisign public key "
            "0123456789ABCDEF\n"
            + base64.b64encode(blob).decode() + "\n")
    return base64.b64encode(text.encode()).decode()


def valid_conf():
    conf = load_conf()
    conf["plugins"]["updater"]["pubkey"] = real_pubkey()
    return conf


def test_generated_icons_are_real_and_named_sizes():
    from friday.shell.validate import _ico_sizes, _png_dimensions
    icons = SHELL / "src-tauri/icons"
    for name, size in (("32x32.png", 32), ("128x128.png", 128),
                       ("128x128@2x.png", 256), ("icon.png", 512)):
        data = (icons / name).read_bytes()
        assert _png_dimensions(data) == (size, size), name
        # Orb, not a blank/placeholder square: centre opaque,
        # corner transparent.
        assert len(data) > 500, name
    sizes = _ico_sizes((icons / "icon.ico").read_bytes())
    assert sizes is not None
    assert {16, 32, 48, 256} <= set(sizes)
    # Every icon the bundle declares exists (validator agrees:
    # no icon problems in the committed tree).
    from friday.shell import validate_shell_tree
    assert not [p for p in validate_shell_tree(SHELL)
                if "icon" in p]


def test_icon_generator_is_committed_and_matches_orb_colours():
    src = (SHELL / "tools/make_icon.py").read_text(
        encoding="utf-8")
    for hexcode in ("0xBC", "0x5B", "0x27"):  # orb.html stops
        assert hexcode in src
    assert "stand-in" in src  # no fake branding claim


def test_csp_blind_spots_rejected():
    from friday.shell import validate_tauri_config
    base_csp = valid_conf()["app"]["security"]["csp"]
    bad_csps = [
        base_csp.replace(
            "frame-src http://127.0.0.1:8801 "
            "http://localhost:8801", "frame-src *"),
        base_csp.replace("http://127.0.0.1:8801",
                         "https://evil.example", 1),
        base_csp + "; connect-src https://telemetry.example",
        base_csp.replace("script-src 'self'",
                         "script-src 'self' 'unsafe-inline'"),
        base_csp.replace("default-src 'self'", "default-src *"),
        base_csp.replace("frame-src", "frame-src-elem"),
    ]
    for csp in bad_csps:
        conf = valid_conf()
        conf["app"]["security"]["csp"] = csp
        assert validate_tauri_config(conf), csp
    assert validate_tauri_config(valid_conf()) == []


def test_pubkey_must_be_real_minisign_shape():
    from friday.shell import validate_tauri_config
    # Text containing the words but no real key blob (the old
    # validator accepted this).
    fake = base64.b64encode(
        b"untrusted comment: minisign public key ABC\nRWQtest\n"
    ).decode()
    for pubkey in (fake, real_pubkey(b"Ed" + bytes(10)),
                   real_pubkey(b"XX" + bytes(40)),
                   real_pubkey(b"Ed" + bytes(41))):
        conf = valid_conf()
        conf["plugins"]["updater"]["pubkey"] = pubkey
        assert validate_tauri_config(conf), pubkey


def test_updater_endpoint_and_bundle_blind_spots():
    from friday.shell import validate_tauri_config
    mutations = [
        lambda c: c["plugins"]["updater"].update(
            endpoints=["https://github.com/a/b/releases/latest/"
                       "download/manifest.json"]),
        lambda c: c["plugins"]["updater"].update(
            endpoints=["https://example.com/latest.json"]),
        lambda c: c["bundle"].update(icon=[]),
        lambda c: c["bundle"].update(icon=["icons/icon.png"]),
        lambda c: c["bundle"].pop("resources"),
        lambda c: c["bundle"].update(
            resources={"../../dist/other": "other"}),
        lambda c: c["bundle"]["windows"]["nsis"].update(
            installMode="perMachine"),
        lambda c: c["app"].update(withGlobalTauri=False),
        lambda c: c["app"]["windows"].append(
            dict(c["app"]["windows"][0])),
    ]
    for mutate in mutations:
        conf = valid_conf()
        mutate(conf)
        assert validate_tauri_config(conf), mutate


def test_capability_windows_and_panel_only_permissions():
    from friday.shell import validate_capabilities
    labels = {"orb", "panel"}
    bad = [
        {"x.json": {"identifier": "x", "windows": ["ghost"],
                    "permissions": ["core:event:allow-listen"]}},
        {"x.json": {"identifier": "x", "windows": ["orb"],
                    "permissions": ["updater:default"]}},
        {"x.json": {"identifier": "x", "windows": ["orb"],
                    "permissions": ["process:allow-restart"]}},
        {"x.json": {"identifier": "x",
                    "windows": ["orb", "panel"],
                    "permissions": ["autostart:allow-enable"]}},
        {"x.json": {"identifier": "x", "windows": ["panel"],
                    "permissions": ["core:default"]}},
        {"a.json": {"identifier": "dup", "windows": ["panel"],
                    "permissions": []},
         "b.json": {"identifier": "dup", "windows": ["orb"],
                    "permissions": []}},
    ]
    for caps in bad:
        assert validate_capabilities(caps, labels), caps
    good = {"p.json": {"identifier": "p", "windows": ["panel"],
                       "permissions": ["updater:default"]}}
    assert validate_capabilities(good, labels) == []


def _copy_shell(tmp_path):
    dst = tmp_path / "shell"
    shutil.copytree(SHELL, dst)
    return dst


def test_tree_catches_missing_icon_and_fake_cargo_lock(tmp_path):
    from friday.shell import validate_shell_tree
    shell = _copy_shell(tmp_path)
    (shell / "src-tauri/icons/icon.ico").unlink()
    problems = validate_shell_tree(shell)
    assert any("icon missing" in p for p in problems)
    # Hand-faked lockfile must not pass the gate.
    (shell / "src-tauri/Cargo.lock").write_text(
        '# fake\nversion = 4\n\n[[package]]\n'
        'name = "jarvis-shell"\nversion = "0.1.0"\n',
        encoding="utf-8")
    problems = validate_shell_tree(shell)
    assert any("does not look cargo-generated" in p
               for p in problems)
    assert not any("Cargo.lock missing" in p for p in problems)


def test_tree_catches_version_drift_and_frontend_port_drift(
        tmp_path):
    from friday.shell import validate_shell_tree
    shell = _copy_shell(tmp_path)
    pkg = json.loads((shell / "package.json").read_text(encoding="utf-8"))
    pkg["version"] = "9.9.9"
    (shell / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
    bridge = shell / "src/bridge.js"
    bridge.write_text(bridge.read_text(encoding="utf-8").replace(
        "127.0.0.1:8801", "127.0.0.1:9999"), encoding="utf-8")
    problems = validate_shell_tree(shell)
    assert any("version drift" in p for p in problems)
    assert any("9999" in p and "CSP" in p for p in problems)


def test_tree_catches_unwired_plugin_and_missing_window_url(
        tmp_path):
    from friday.shell import validate_shell_tree
    shell = _copy_shell(tmp_path)
    lib = shell / "src-tauri/src/lib.rs"
    lib.write_text(lib.read_text(encoding="utf-8").replace(
        "tauri_plugin_updater", "tauri_plugin_REMOVED"), encoding="utf-8")
    (shell / "src/orb.html").unlink()
    problems = validate_shell_tree(shell)
    assert any("lib.rs does not wire" in p for p in problems)
    assert any("orb.html" in p for p in problems)


def test_strict_release_gate_fails_on_owner_blockers():
    from scripts.build_installer import dry_run
    manifest = dry_run()
    assert manifest["ok"] is True
    joined = " ".join(manifest["warnings"])
    assert "updater pubkey is a placeholder" in joined
    assert "Cargo.lock missing" in joined
    # Playwright is bundled via collect_all (installer stream
    # decision), so no exclusion warning.
    assert "excludes Playwright" not in joined
    assert "icon.ico missing" not in joined  # icons now exist
    strict = dry_run(strict_release=True)
    assert strict["ok"] is False
    assert strict["strict_release"] is True


def test_frozen_sidecar_playwright_refusal_is_typed(monkeypatch):
    import asyncio
    import sys
    # Simulate a broken install: playwright missing.
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    from friday.actions.browser_controller import BrowserController
    controller = BrowserController()
    try:
        asyncio.run(controller._connect())
    except RuntimeError as exc:
        assert "playwright not installed" in str(exc)
        assert "unavailable" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected typed refusal")


def test_ico_header_parser_rejects_garbage():
    from friday.shell.validate import _ico_sizes, _png_dimensions
    assert _ico_sizes(b"not an ico at all") is None
    assert _ico_sizes(struct.pack("<HHH", 0, 1, 0)) is None
    assert _png_dimensions(b"\x89PNG truncated") is None
