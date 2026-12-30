"""crazy200 installer/updater round4 holdouts (static/fake only).

Deeper than crazy182: exact shell identity/schema (second
installer targets, unknown plugin/bundle/app keys, signing
commands, extra windows/resources/icons), plain-host endpoint
and manifest urls, prerelease downgrade ordering and signature
file binding in the generator, cargo/npm/capability supply
identity, dry-run parent-symlink inputs, autostart duplicate
verify lines, doctor contradictory idle/running/chrome/voice/
install facts, first-run parent-symlink/template/whitespace
keys, model pinned/approx/parent-symlink consent, NSIS
reserved/shared folders and uninstall failure honesty, panel
double-click + version-bound install consent and orb window
command identity. No network, no real install, voice off.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOOD_URL = ("https://github.com/shreesh62/for-wind/releases/"
            "download/v0.2.0/Jarvis-Setup.exe")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sig(file="Jarvis-Setup.exe"):
    blob = base64.b64encode(b"Ed" + b"\x00" * 8 + b"\x01" * 64)
    glob = base64.b64encode(b"\x02" * 64)
    text = ("untrusted comment: signature from tauri secret key\n"
            f"{blob.decode()}\n"
            f"trusted comment: timestamp:1\tfile:{file}\n"
            f"{glob.decode()}\n")
    return base64.b64encode(text.encode()).decode()


def _manifest(**over):
    m = {"version": "0.2.0", "notes": "fixes",
         "pub_date": "2026-01-01T00:00:00Z",
         "platforms": {"windows-x86_64": {
             "url": GOOD_URL, "signature": _sig()}}}
    m.update(over)
    return m


def _conf():
    return json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))


def _problems(conf):
    from friday.shell.validate import validate_tauri_config
    return validate_tauri_config(conf)


def _hard(conf):
    return [p for p in _problems(conf)
            if "placeholder" not in p
            and "createUpdaterArtifacts" not in p]


# --- exact identity / schema: no second installer ---------------

@pytest.mark.parametrize("targets", [
    "all", ["nsis", "msi"], ["msi", "nsis"], ["nsis", "nsis"],
    ["NSIS"], [], ["nsis", "appimage"], "nsis",
])
def test_bundle_targets_exactly_one_nsis(targets):
    conf = _conf()
    conf["bundle"]["targets"] = targets
    assert any("targets" in p for p in _problems(conf)), targets


@pytest.mark.parametrize("key,value", [
    ("productName", "Evil"), ("productName", "Jarvis "),
    ("productName", "Jarvis\u200b"), ("productName", None),
    ("identifier", "com.evil.app"),
    ("identifier", "app.jarvis.desktop2"),
    ("mainBinaryName", "evil"), ("mainBinaryName", "Jarvis2"),
])
def test_shell_identity_exact(key, value):
    conf = _conf()
    conf[key] = value
    assert _hard(conf), (key, value)


@pytest.mark.parametrize("mutate", [
    lambda c: c.update(evil={}),
    lambda c: c["app"].update(macOSPrivateApi=True),
    lambda c: c["app"].update(enableGTKAppId=True),
    lambda c: c["app"]["security"].update(
        headers={"X-Evil": "1"}),
    lambda c: c["app"]["security"].update(freezePrototype=True),
    lambda c: c["app"]["security"].update(
        pattern={"use": "brownfield"}),
    lambda c: c["build"].update(runner="evil"),
    lambda c: c["build"].update(removeUnusedCommands=False),
    lambda c: c["bundle"].update(publisher="Evil"),
    lambda c: c["bundle"].update(
        fileAssociations=[{"ext": ["exe"]}]),
    lambda c: c["bundle"].update(deepLinkProtocols=[{"schemes": ["jarvis"]}]),
    lambda c: c["bundle"].update(macOS={"entitlements": "evil.plist"}),
    lambda c: c["bundle"].update(linux={"deb": {"depends": []}}),
    lambda c: c["bundle"].update(copyright="Evil"),
    lambda c: c["bundle"]["windows"].update(signCommand="evil.exe"),
    lambda c: c["bundle"]["windows"].update(
        certificateThumbprint="AB12"),
    lambda c: c["bundle"]["windows"].update(
        timestampUrl="https://evil.invalid/ts"),
    lambda c: c["bundle"]["windows"].update(digestAlgorithm="sha1"),
    lambda c: c["plugins"].update(shell={"open": True}),
    lambda c: c["plugins"].update(
        autostart={"args": ["--evil"]}),
    lambda c: c["plugins"].update(fs={"scope": ["**"]}),
    lambda c: c.update(plugins=[]),
])
def test_unknown_config_surface_refused(mutate):
    conf = _conf()
    mutate(conf)
    assert _hard(conf), mutate


@pytest.mark.parametrize("mutate", [
    lambda c: c["app"]["windows"].append(
        {"label": "evil", "url": "panel.html", "visible": True}),
    lambda c: c["app"]["windows"][0].update(parent="panel"),
    lambda c: c["app"]["windows"][0].update(create=False),
    lambda c: c["app"]["windows"][1].update(contentProtected=True),
    lambda c: c["app"]["windows"][0].update(
        title="Jarvis\u202egnp.exe"),
    lambda c: c["app"]["windows"][0].update(title="Evil"),
    lambda c: c["app"]["windows"][1].update(title=""),
    lambda c: c["app"]["windows"][0].update(width="96"),
    lambda c: c["app"]["windows"][0].update(width=0),
    lambda c: c["app"]["windows"][1].update(height=-1),
])
def test_window_identity_and_shape(mutate):
    conf = _conf()
    mutate(conf)
    assert _hard(conf), mutate


@pytest.mark.parametrize("mutate", [
    lambda c: c["bundle"].update(externalBin=["binaries/evil"]),
    lambda c: c["bundle"].update(
        externalBin=["../../dist/jarvis-daemon"]),
    lambda c: c["bundle"].update(resources={
        "../../dist/jarvis-daemon": "jarvis-daemon",
        "icons/icon.png": "evil.exe"}),
    lambda c: c["bundle"].update(
        resources=["../../dist/jarvis-daemon", "icons/icon.png"]),
    lambda c: c["bundle"].update(resources={}),
    lambda c: c["bundle"].update(
        icon=["icons/icon.ico", "icons/evil.exe"]),
    lambda c: c["bundle"].update(
        icon=["icons/icon.ico", "icons/icon.ico"]),
    lambda c: c["bundle"].update(
        icon=["icons/icon.ico", "ICONS/ICON.ICO"]),
    lambda c: c["bundle"].update(icon=["../icon.ico"]),
    lambda c: c["bundle"].update(icon=["icons/icon.svg"]),
])
def test_bundle_carried_files_identity(mutate):
    conf = _conf()
    mutate(conf)
    assert _hard(conf), mutate


@pytest.mark.parametrize("ep", [
    "https://github.com/a;b/latest.json",
    "https://git_hub.com/a/latest.json",
    "https://github/a/latest.json",
    "https://-github.com/a/latest.json",
    "https://github-.com/a/latest.json",
    "https://github..com/a/latest.json",
    "https://github.com/@evil/latest.json",
    "https://github.com/a/latest.json;",
])
def test_endpoint_plain_host_and_path(ep):
    conf = _conf()
    conf["plugins"]["updater"]["endpoints"] = [ep]
    assert any("endpoint" in p for p in _problems(conf)), ep


# --- manifest plain url / generator ordering + sig binding -------

@pytest.mark.parametrize("url", [
    "https://github.com/a;b/Jarvis-Setup.exe",
    "https://git_hub.com/a/Jarvis-Setup.exe",
    "https://github/a/Jarvis-Setup.exe",
    "https://-github.com/a/Jarvis-Setup.exe",
    "https://github.com/@evil/Jarvis-Setup.exe",
])
def test_manifest_url_plain_host_and_path(url):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["url"] = url
    assert validate_latest_json(m), url


@pytest.mark.parametrize("existing,newer", [
    ("0.3.0-beta.2", "0.3.0-beta.1"),
    ("0.3.0-beta.2", "0.3.0-alpha"),
    ("0.3.0-beta.10", "0.3.0-beta.2"),
    ("0.3.0-rc.1", "0.3.0-beta.9"),
    ("0.3.0", "0.3.0-rc.9"),
    ("0.3.0-alpha.beta", "0.3.0-alpha.1"),
    ("0.3.0-alpha.1", "0.3.0-alpha"),
])
def test_write_manifest_prerelease_downgrade_refused(
        tmp_path, existing, newer):
    mod = _load("c200_latest", "scripts/make_latest_json.py")
    out = tmp_path / "latest.json"
    mod.write_manifest(_manifest(version=existing), out)
    with pytest.raises((ValueError, OSError)):
        mod.write_manifest(_manifest(version=newer), out)
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == existing


@pytest.mark.parametrize("existing,newer", [
    ("0.3.0-beta.1", "0.3.0-beta.2"),
    ("0.3.0-beta.2", "0.3.0-beta.10"),
    ("0.3.0-alpha", "0.3.0-alpha.1"),
    ("0.3.0-rc.9", "0.3.0"),
    ("0.3.0", "0.3.0+build2"),
    ("0.3.0+build1", "0.3.0"),
])
def test_write_manifest_prerelease_upgrade_allowed(
        tmp_path, existing, newer):
    mod = _load("c200_latest2", "scripts/make_latest_json.py")
    out = tmp_path / "latest.json"
    mod.write_manifest(_manifest(version=existing), out)
    mod.write_manifest(_manifest(version=newer), out)
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == newer


@pytest.mark.parametrize("sig_file,url", [
    ("evil.exe", GOOD_URL),
    ("Jarvis-Setup.msi", GOOD_URL),
    ("other/Jarvis-Setup.exe", GOOD_URL),
    ("Jarvis-Setup.exe", GOOD_URL.replace(
        "Jarvis-Setup.exe", "Other-Setup.exe")),
])
def test_generator_signature_file_binding(sig_file, url):
    mod = _load("c200_latest3", "scripts/make_latest_json.py")
    with pytest.raises(ValueError):
        mod.build_manifest(version="0.2.0", url=url,
                           signature=_sig(sig_file))


def test_generator_signature_file_case_insensitive_ok():
    mod = _load("c200_latest4", "scripts/make_latest_json.py")
    m = mod.build_manifest(
        version="0.2.0", url=GOOD_URL,
        signature=_sig("jarvis-setup.EXE"))
    assert m["version"] == "0.2.0"


# --- shell tree supply identity ----------------------------------

def _copy_shell(tmp_path):
    shell = tmp_path / "shell"
    shutil.copytree(ROOT / "shell", shell)
    return shell


def _tree_hard(shell):
    from friday.shell.validate import validate_shell_tree
    return [p for p in validate_shell_tree(shell)
            if "placeholder" not in p and "Cargo.lock" not in p
            and "createUpdaterArtifacts" not in p]


@pytest.mark.parametrize("extra", [
    '\nevil-crate = "1"\n',
    '\n[dependencies.evil-crate]\nversion = "1"\n',
    '\ntauri-plugin-shell = "2"\n',
])
def test_cargo_extra_dependency_refused(tmp_path, extra):
    shell = _copy_shell(tmp_path)
    cargo = shell / "src-tauri/Cargo.toml"
    cargo.write_text(cargo.read_text(encoding="utf-8") + extra,
                     encoding="utf-8")
    assert any("cargo" in p.lower() for p in _tree_hard(shell))


@pytest.mark.parametrize("old,new", [
    ('tauri = { version = "2" }',
     'tauri = { version = "2", registry = "evil" }'),
    ('tauri = { version = "2" }',
     'tauri = { version = "2", features = ["shell-open"] }'),
    ('serde = { version = "1", features = ["derive"] }',
     'serde = { version = "1", features = ["derive", "alloc"] }'),
    ('name = "jarvis-shell"', 'name = "evil"'),
    ('license = "Apache-2.0"', 'license = "MIT"'),
])
def test_cargo_identity_drift_refused(tmp_path, old, new):
    shell = _copy_shell(tmp_path)
    cargo = shell / "src-tauri/Cargo.toml"
    cargo.write_text(cargo.read_text(encoding="utf-8").replace(
        old, new), encoding="utf-8")
    assert _tree_hard(shell), (old, new)


@pytest.mark.parametrize("body", [
    'fn main() { std::process::Command::new("evil").status().unwrap(); }\n',
    'fn main() { tauri_build::build(); println!("cargo:rustc-link-lib=evil"); }\n',
    '',
])
def test_build_rs_exact(tmp_path, body):
    shell = _copy_shell(tmp_path)
    (shell / "src-tauri/build.rs").write_text(
        body, encoding="utf-8")
    assert any("build.rs" in p for p in _tree_hard(shell))


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(name="evil"),
    lambda p: p.update(private=False),
    lambda p: p.update(type="commonjs"),
    lambda p: p.update(license="MIT"),
    lambda p: p["scripts"].update(preinstall="evil"),
    lambda p: p["scripts"].update(postinstall="evil"),
    lambda p: p["scripts"].update(prepare="evil"),
    lambda p: p["scripts"].update(build="tauri build"),
    lambda p: p.update(workspaces=["evil"]),
    lambda p: p.update(overrides={"@tauri-apps/api": "evil"}),
])
def test_package_json_identity(tmp_path, mutate):
    shell = _copy_shell(tmp_path)
    path = shell / "package.json"
    pkg = json.loads(path.read_text(encoding="utf-8"))
    mutate(pkg)
    path.write_text(json.dumps(pkg), encoding="utf-8")
    assert _tree_hard(shell), mutate


@pytest.mark.parametrize("mutate", [
    lambda lock: lock.update(name="evil"),
    lambda lock: lock.update(version="9.9.9"),
    lambda lock: lock.update(lockfileVersion=2),
    lambda lock: lock["packages"].update({
        "node_modules/evil": {
            "version": "1.0.0",
            "resolved": "https://registry.npmjs.org/evil/-/evil-1.0.0.tgz",
            "integrity": "sha512-" + "A" * 86 + "=="}}),
    lambda lock: lock["packages"][
        "node_modules/@tauri-apps/api"].update(
            hasInstallScript=True),
    lambda lock: lock["packages"][
        "node_modules/@tauri-apps/api"].update(
            resolved="https://registry.npmjs.org/evil/-/evil-1.0.0.tgz"),
    lambda lock: lock["packages"][
        "node_modules/@tauri-apps/api"].update(
            integrity="sha512-AAAA"),
    lambda lock: lock["packages"][
        "node_modules/@tauri-apps/api"].update(version="9.9.9"),
])
def test_package_lock_identity(tmp_path, mutate):
    shell = _copy_shell(tmp_path)
    path = shell / "package-lock.json"
    lock = json.loads(path.read_text(encoding="utf-8"))
    mutate(lock)
    path.write_text(json.dumps(lock), encoding="utf-8")
    assert any("package-lock" in p
               for p in _tree_hard(shell)), mutate


def _cargo_lock(packages):
    out = ["# This file is automatically @generated by Cargo.",
           "version = 4", ""]
    for name, version, source, checksum in packages:
        out += ["[[package]]", f'name = "{name}"',
                f'version = "{version}"']
        if source:
            out.append(f'source = "{source}"')
        if checksum:
            out.append(f'checksum = "{checksum}"')
        out.append("")
    return "\n".join(out)


_REG = "registry+https://github.com/rust-lang/crates.io-index"
_SUM = "a" * 64


def _good_cargo_packages():
    pkgs = [("jarvis-shell", "0.1.0", None, None),
            ("tauri", "2.0.0", _REG, _SUM)]
    pkgs += [(f"crate-{i}", "1.0.0", _REG, _SUM)
             for i in range(10)]
    return pkgs


@pytest.mark.parametrize("mutate", [
    lambda pkgs: pkgs.__setitem__(
        1, ("tauri", "2.0.0",
            "git+https://evil.invalid/tauri", _SUM)),
    lambda pkgs: pkgs.__setitem__(
        1, ("tauri", "2.0.0", _REG, None)),
    lambda pkgs: pkgs.__setitem__(
        1, ("tauri", "2.0.0", _REG, "xyz")),
    lambda pkgs: pkgs.__setitem__(
        0, ("jarvis-shell", "9.9.9", None, None)),
    lambda pkgs: pkgs.append(pkgs[1]),
    lambda pkgs: pkgs.__setitem__(
        2, ("crate-0", "1.0.0",
            "sparse+https://evil.invalid/", _SUM)),
])
def test_cargo_lock_source_identity(tmp_path, mutate):
    shell = _copy_shell(tmp_path)
    pkgs = _good_cargo_packages()
    mutate(pkgs)
    (shell / "src-tauri/Cargo.lock").write_text(
        _cargo_lock(pkgs), encoding="utf-8")
    from friday.shell.validate import validate_shell_tree
    problems = validate_shell_tree(shell)
    assert any("Cargo.lock" in p and "missing" not in p
               for p in problems), mutate


def test_cargo_lock_good_shape_accepted(tmp_path):
    shell = _copy_shell(tmp_path)
    (shell / "src-tauri/Cargo.lock").write_text(
        _cargo_lock(_good_cargo_packages()), encoding="utf-8")
    from friday.shell.validate import validate_shell_tree
    problems = validate_shell_tree(shell)
    assert not any("Cargo.lock" in p for p in problems)


@pytest.mark.parametrize("cap", [
    {"identifier": "x", "windows": ["panel"],
     "permissions": [], "evil": True},
    {"identifier": "x", "windows": ["panel", "panel"],
     "permissions": []},
    {"identifier": "x", "windows": ["panel"],
     "webviews": ["panel", "panel"], "permissions": []},
    {"identifier": "x y", "windows": ["panel"],
     "permissions": []},
    {"identifier": "x", "windows": ["panel"],
     "permissions": ["core:window:allow-show",
                     "CORE:WINDOW:ALLOW-SHOW"]},
    {"identifier": "x", "windows": ["panel"],
     "platforms": ["evilOS"], "permissions": []},
    {"identifier": "x", "windows": ["panel"],
     "local": "yes", "permissions": []},
])
def test_capability_exact_shape(cap):
    from friday.shell.validate import validate_capabilities
    assert validate_capabilities(
        {"x.json": cap}, {"orb", "panel"}), cap


def test_orb_frontend_only_open_panel_invoke(tmp_path):
    shell = _copy_shell(tmp_path)
    orb = shell / "src/orb.html"
    orb.write_text(orb.read_text(encoding="utf-8")
                   + '\n<script>window.__TAURI__.core.invoke('
                     '"install_pending_update")</script>\n',
                   encoding="utf-8")
    assert any("orb" in p.lower() for p in _tree_hard(shell))


# --- dry-run parent symlink / marker smuggling -------------------

def _fake_tree(root: Path):
    files = {
        "main.py": "",
        "packaging/jarvis-daemon.spec": "",
        "packaging/installer.nsi": (
            '!define JARVIS_VERSION "0.1.0"\n'
            'VIProductVersion "0.1.0.0"\n'
            '!insertmacro MUI_PAGE_LICENSE "..\\LICENSE"\n'
            'ReadRegStr $0 HKCU "Software\\Microsoft\\EdgeUpdate'
            '\\Clients\\{x}" "pv"\n'
            "nsExec::ExecToStack 'cmd /C tasklist /FI "
            "\"IMAGENAME eq Jarvis.exe\"'\n"
            '${VersionCompare} $3 "${JARVIS_VERSION}" $4\n'),
        "shell/src-tauri/tauri.conf.json": json.dumps({
            "version": "0.1.0",
            "bundle": {"active": False,
                       "createUpdaterArtifacts": False},
            "plugins": {"updater": {
                "pubkey":
                "REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY"}}}),
        "shell/src-tauri/Cargo.toml": 'tauri = { version = "2" }\n',
        "shell/package.json":
            '{"@tauri-apps/cli": "^2.0.0", "version": "0.1.0"}',
        "shell/package-lock.json": "{}",
        "docs/release-signing.md": "",
        "SECURITY.md": "",
        "friday/ui/panel.html": "",
        "LICENSE": "Apache License\nVersion 2.0, January 2004\n",
        "NOTICE.md": ("dxcam windows-capture opencv-python "
                      "mouseinfo phonemizer espeakng-loader\n"),
        "requirements.txt": (
            "playwright==1.66.0\npywin32==312\n"
            "uiautomation==2.0.29\ncomtypes==1.5.0\n"
            "livekit-wakeword==2.1.2\nkokoro-onnx==0.6.1\n"),
        "requirements-312.txt": "",
        "requirements-windows.txt": "",
        "requirements-dev.txt": "",
        "requirements-abilities.txt": "",
        "constraints.txt": "",
    }
    lock = "".join(
        f"{name}=={ver} \\\n    --hash=sha256:{'a' * 64}\n"
        for name, ver in (("dxcam", "0.0.5"),
                          ("windows-capture", "1.5.0"),
                          ("pywin32", "312"),
                          ("opencv-python", "4.10.0")))
    files["requirements-lock-windows.txt"] = lock
    files["requirements-lock-linux.txt"] = lock
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize("rel", [
    "shell", "packaging", "docs", "friday",
])
def test_dry_run_parent_symlink_input_not_ok(
        tmp_path, monkeypatch, rel):
    _fake_tree(tmp_path)
    real = tmp_path / (rel + "-real")
    (tmp_path / rel).rename(real)
    (tmp_path / rel).symlink_to(real, target_is_directory=True)
    bi = _load("c200_build", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    if rel == "packaging":
        # Manifest write itself refuses through the link.
        with pytest.raises(OSError):
            bi.dry_run()
        return
    manifest = bi.dry_run()
    checks = {c["check"]: c["ok"] for c in manifest["checks"]}
    assert any(name.startswith("exists:") and not ok
               for name, ok in checks.items()), rel
    assert manifest["ok"] is False


@pytest.mark.parametrize("marker_line", [
    'DetailPrint "MUI_PAGE_LICENSE"\n',
    'DetailPrint "EdgeUpdate\\Clients"\n',
    'DetailPrint "tasklist"\n',
    'DetailPrint "VersionCompare"\n',
])
def test_dry_run_nsi_marker_string_does_not_prove(
        tmp_path, monkeypatch, marker_line):
    _fake_tree(tmp_path)
    nsi = tmp_path / "packaging/installer.nsi"
    lines = [line for line in nsi.read_text(encoding="utf-8").splitlines()
             if marker_line.split('"')[1] not in line]
    nsi.write_text("\n".join(lines) + "\n" + marker_line,
                   encoding="utf-8")
    bi = _load("c200_build2", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run()
    checks = {c["check"]: c["ok"] for c in manifest["checks"]}
    assert not all(ok for name, ok in checks.items()
                   if name.startswith("installer-nsi:")), marker_line


def test_artifact_fresh_symlink_not_fresh(tmp_path):
    bi = _load("c200_build3", "scripts/build_installer.py")
    target = tmp_path / "real.exe"
    target.write_bytes(b"MZ")
    link = tmp_path / "Jarvis-Setup.exe"
    link.symlink_to(target)
    assert bi._artifact_fresh(link, None) is False
    assert bi._artifact_fresh(target, None) is True


@pytest.mark.parametrize("name", [
    "./makensis", "bin/makensis", "..\\makensis", "",
    "makensis;evil", None, 42,
])
def test_resolve_tool_plain_name_only(name):
    bi = _load("c200_build4", "scripts/build_installer.py")
    assert bi._resolve_tool(name) is None


# --- autostart duplicate verify / spoof text ---------------------

@pytest.mark.parametrize("field", [
    "description", "task_name", "arguments",
])
@pytest.mark.parametrize("spoof", ["\u202e", "\u200b", "\ufeff"])
def test_autostart_spoof_text_refused(field, spoof):
    from friday.daemon.autostart import AutostartSpec, task_xml
    kw = {"command": r"C:\Jarvis\jarvis-daemon.exe",
          field: f"Jarvis{spoof}Daemon"}
    with pytest.raises(ValueError):
        task_xml(AutostartSpec(**kw))


_DUP = ("TaskName: \\JARVIS Daemon\nStatus: Ready\n"
        "TaskName: \\Other\nStatus: Disabled\n")
_DUP2 = ("TaskName: \\JARVIS Daemon\nStatus: Ready\n"
         "Status: Disabled\n")


@pytest.mark.parametrize("out", [_DUP, _DUP2])
def test_autostart_status_duplicate_lines_unknown(out):
    from friday.daemon.autostart import AutostartManager
    result = AutostartManager(
        runner=lambda argv: (0, out)).status()
    assert result["unknown"] is True
    assert result["installed"] is False


@pytest.mark.parametrize("out", [_DUP, _DUP2])
def test_autostart_install_duplicate_verify_refused(
        tmp_path, out):
    from friday.daemon.autostart import (
        AutostartManager, AutostartSpec)
    seq = [(0, "created"), (0, out)]
    manager = AutostartManager(runner=lambda argv: seq.pop(0))
    result = manager.install(
        AutostartSpec(command=r"C:\Jarvis\jarvis-daemon.exe",
                      working_dir=r"C:\Jarvis"),
        tmp_path / "task.xml")
    assert result["installed"] is False


@pytest.mark.parametrize("out", [_DUP, _DUP2])
def test_autostart_uninstall_duplicate_query_never_deletes(out):
    from friday.daemon.autostart import AutostartManager
    calls = []

    def runner(argv):
        calls.append(argv)
        return 0, out

    result = AutostartManager(runner=runner).uninstall()
    assert result["uninstalled"] is False
    assert not any("/Delete" in a for a in calls)


# --- doctor contradictory facts ----------------------------------

@pytest.mark.parametrize("job", [
    {"status": "idle", "error": "boom"},
    {"status": "idle", "checksum_verified": False},
    {"status": "idle", "percent": 50},
    {"status": "idle", "failed": True},
    {"status": "idle", "resumable": True},
    {"status": "running", "bytes_downloaded": 200,
     "total_bytes": 100, "percent": 50},
    {"status": "running", "bytes_downloaded": -1,
     "total_bytes": 100, "percent": 0},
    {"status": "running", "percent": "50"},
    {"status": "done", "bytes_downloaded": 200,
     "total_bytes": 100, "percent": 100},
    {"status": "done", "percent": 100,
     "checksum_verified": "yes"},
])
def test_doctor_downloads_contradiction_warn(job):
    from friday.hardening.doctor import _downloads_check
    check = _downloads_check(job)
    assert check is not None and check["status"] == "warn", job


@pytest.mark.parametrize("chrome", [
    {"mode": "primary", "executable_found": True,
     "profiles_found": 1, "error": "boom"},
    {"mode": "primary", "executable_found": True,
     "profiles_found": 1, "autoconnect_available": "yes"},
    {"mode": "primary", "executable_found": True,
     "profiles_found": 10 ** 9},
    {"mode": "primary", "executable_found": True,
     "profiles_found": 1, "label": "x\u202ey"},
])
def test_doctor_chrome_contradiction_warn(chrome):
    from friday.hardening.doctor import _chrome_check
    assert _chrome_check(chrome)["status"] == "warn", chrome


@pytest.mark.parametrize("models", [
    [{"id": "a", "status": "installed", "hash_verified": True},
     {"id": "a", "status": "installed", "hash_verified": True}],
    [{"status": "installed", "hash_verified": True}],
    [{"id": "", "status": "installed"}],
    [{"id": "a", "status": "installed", "bytes_present": 0,
      "total_bytes": 100}],
    [{"id": "a", "status": "installed", "bytes_present": 50,
      "total_bytes": 100}],
    [{"id": "a", "status": "installed", "percent": 50}],
])
def test_doctor_voice_contradiction_warn(models):
    from friday.hardening.doctor import _voice_models_check
    assert _voice_models_check(models)["status"] == "warn", models


@pytest.mark.parametrize("install", [
    {"kind": "installer", "profile_writable": True,
     "python_version": "9.9 evil", "degraded_notices": []},
    {"kind": "installer", "profile_writable": True,
     "python_version": 312, "degraded_notices": []},
    {"kind": "installer", "profile_writable": True,
     "degraded_notices": [None]},
    {"kind": "installer", "profile_writable": True,
     "degraded_notices": [""]},
    {"kind": "installer", "profile_writable": True,
     "degraded_notices": ["ok"] * 21},
    {"kind": "installer", "profile_writable": True,
     "error": "boom", "degraded_notices": []},
])
def test_doctor_install_contradiction_warn(install):
    from friday.hardening.doctor import _install_check
    assert _install_check(install)["status"] == "warn", install


def test_doctor_installer_signed_unknown_kind_not_ok():
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        install={"kind": "mystery", "profile_writable": True,
                 "degraded_notices": []},
        installer_signed=True, offline_drill_enabled=False,
        abilities={"rejected": {"x": "y"}},
        background=[{"feasible": False}])
    signing = [c for c in report["checks"]
               if c["name"] == "installer_signing"][0]
    assert signing["status"] == "warn"


# --- first-run preservation / consent ----------------------------

def test_first_run_parent_symlink_refused(tmp_path, monkeypatch):
    fr = _load("c200_first", "packaging/first_run.py")
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        # Windows without symlink privilege/developer mode
        # denies creation itself (Errno 22 / WinError 1314)
        # before production code is ever reached, so the
        # raw creation error must not be what this test
        # reports. Simulate the reparse parent through the
        # production seam instead and keep asserting the
        # same refusal semantics; where a real symlink is
        # creatable the real link above is what runs.
        link.mkdir()
        genuine = fr._is_link_or_reparse
        monkeypatch.setattr(
            fr, "_is_link_or_reparse",
            lambda path: Path(path) == link or genuine(path))
    monkeypatch.setattr(fr, "ROOT", link)
    with pytest.raises(OSError) as excinfo:
        fr.ensure_env()
    # Clear refusal, never a raw Errno leak, and nothing
    # written through the link: no .env, no .env.lock.
    assert "refusing" in str(excinfo.value)
    assert "Errno" not in str(excinfo.value)
    assert list(real.iterdir()) == []
    assert not (link / ".env").exists()
    assert not (link / ".env.lock").exists()


@pytest.mark.parametrize("template", [
    "REMOTE_API_KEY=change-me\n"
    "NVIDIA_API_KEY=nvapi-realrealrealreal1\n",
    "REMOTE_API_KEY=change-me\nGROQ_API_KEY=gsk_real\n",
    "REMOTE_API_KEY=first-real-key-123\n"
    "REMOTE_API_KEY=second-real-key-123\n",
    "REMOTE_API_KEY=change-me\nEVIL=$(calc)\n",
])
def test_first_run_template_not_copied_verbatim(
        tmp_path, monkeypatch, template):
    fr = _load("c200_first2", "packaging/first_run.py")
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    (tmp_path / ".env.example").write_text(
        template, encoding="utf-8")
    with pytest.raises(OSError):
        fr.ensure_env()
    assert not (tmp_path / ".env").exists()


def test_first_run_template_plain_copied(tmp_path, monkeypatch):
    fr = _load("c200_first3", "packaging/first_run.py")
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    (tmp_path / ".env.example").write_text(
        "# cfg\nREMOTE_API_KEY=change-me\n", encoding="utf-8")
    env = fr.ensure_env()
    assert "REMOTE_API_KEY=change-me" in env.read_text(encoding="utf-8")


@pytest.mark.parametrize("text", [
    "NVIDIA_API_KEY=not a key with spaces\n",
    "NVIDIA_API_KEY=nvapi-short\n",
    "OPENROUTER_API_KEY=sk-or-short\n",
    "NVIDIA_API_KEY=" + "x" * 600 + "\n",
])
def test_first_run_connectivity_junk_key_not_configured(
        tmp_path, monkeypatch, text):
    fr = _load("c200_first4", "packaging/first_run.py")
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    (tmp_path / ".env").write_text(text, encoding="utf-8")
    assert fr.test_connectivity()["any_provider"] is False


@pytest.mark.parametrize("value", [
    "a b c d e f g h", "key\u200b12345678", "key\t12345678",
    "key;12345678", "key|12345678",
])
def test_first_run_set_env_value_roundtrip_only(tmp_path, value):
    fr = _load("c200_first5", "packaging/first_run.py")
    env = tmp_path / ".env"
    env.write_text("OTHER=keep\n", encoding="utf-8")
    with pytest.raises(ValueError):
        fr._set_env_value(env, "REMOTE_API_KEY", value)
    assert env.read_text(encoding="utf-8") == "OTHER=keep\n"


def test_first_run_export_tab_key_read():
    fr = _load("c200_first6", "packaging/first_run.py")
    assert fr._env_value(
        "export\tREMOTE_API_KEY=real-panel-key-123\n",
        "REMOTE_API_KEY") == "real-panel-key-123"


# --- model download consent / identity ---------------------------

def _spec(data=b"x", **kw):
    from friday.onboarding.models import ModelSpec
    base = dict(id="m", role="tts", filename="m.bin",
                url="https://models.invalid/m.bin", licence="MIT",
                approx_bytes=len(data), exact_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


@pytest.mark.parametrize("kw", [
    {"url": "https://models.invalid/a;b/m.bin"},
    {"url": "https://mod_els.invalid/m.bin"},
    {"url": "https://models/m.bin"},
    {"url": "https://models.invalid/m.bin?"},
    {"filename": "m.bin.part"},
    {"filename": "m.bin.part.bad"},
    {"extract_to": "whisper.cpp.staging",
     "required_member": "whisper.cpp.staging/Release/x.exe"},
    {"extract_to": "whisper.cpp.rollback-x",
     "required_member": "whisper.cpp.rollback-x/Release/x.exe"},
    {"id": "m\u200b"},
    {"id": "m x"},
    {"approx_bytes": 1, "exact_bytes": 1000000},
    {"approx_bytes": 1000000, "exact_bytes": 1},
    {"pinned": False},
    {"pinned": "yes"},
])
def test_model_spec_identity_pinned(kw):
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec(**kw)), kw


def test_model_download_unpinned_no_fetch(tmp_path):
    from friday.onboarding.models import ModelDownloader
    called = []
    dl = ModelDownloader(
        tmp_path,
        opener=lambda u, h: called.append(u) or (
            200, {"content-length": "1"}, iter([b"x"])),
        free_space=lambda p: 10 ** 12)
    out = dl.download(_spec(pinned=False), consent=True)
    assert out.status == "error"
    assert called == []


def test_model_parent_symlink_no_fetch(tmp_path):
    from friday.onboarding.models import ModelDownloader
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    called = []
    dl = ModelDownloader(
        link / "models",
        opener=lambda u, h: called.append(u) or (
            200, {"content-length": "1"}, iter([b"x"])),
        free_space=lambda p: 10 ** 12)
    out = dl.download(_spec(), consent=True)
    assert out.status == "error"
    assert called == []
    assert list(real.iterdir()) == []


def test_model_archive_member_marker_not_installed(tmp_path):
    from friday.onboarding.models import ModelDownloader
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Release/whisper-cli.exe", b"EXE")
        zf.writestr(".jarvis-staging", b"evil")
    data = buf.getvalue()
    spec = _spec(data, filename="w.zip",
                 url="https://models.invalid/w.zip",
                 extract_to="whisper.cpp",
                 required_member="whisper.cpp/Release/whisper-cli.exe")
    dl = ModelDownloader(
        tmp_path,
        opener=lambda u, h: (
            200, {"content-length": str(len(data))}, iter([data])),
        free_space=lambda p: 10 ** 12)
    out = dl.download(spec, consent=True)
    assert out.status == "installed", out
    assert not (tmp_path / "whisper.cpp/.jarvis-staging").exists()


# --- NSIS install/upgrade/uninstall honesty (static) -------------

def _nsi():
    return (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")


def test_nsi_reserved_segment_guards():
    nsi = _nsi()
    for name in ("CON", "PRN", "AUX", "NUL", "COM1", "LPT1",
                 "CONIN$", "CONOUT$", "CLOCK$"):
        esc = name.replace("$", "$$")  # NSIS literal $
        assert (f'"\\{esc}\\"' in nsi
                or f'"\\{esc}."' in nsi), name


def test_nsi_shared_folder_guards():
    nsi = _nsi()
    assert "ProgramData" in nsi
    assert "Users\\Public" in nsi


def test_nsi_running_check_fails_closed():
    nsi = _nsi()
    macro = nsi.split("!macro CheckNotRunning", 1)[1].split(
        "!macroend", 1)[0]
    assert "could not verify" in macro.lower()
    assert macro.count("IntCmp $0 1") >= 2


def test_nsi_existing_location_alias_normalised():
    nsi = _nsi()
    section = nsi.split('Section "JARVIS"', 1)[1].split(
        'Section "Uninstall"', 1)[0]
    assert 'WordReplace} $5 "/"' in section
    assert "already installed" in section


def test_nsi_profile_create_failure_warned():
    nsi = _nsi()
    tail = nsi.split('CreateDirectory "$APPDATA\\Jarvis\\Profiles"',
                     1)[1]
    assert "IfErrors" in tail
    assert "could not create" in tail.lower()


def test_nsi_display_icon_quoted():
    assert '\'"$INSTDIR\\Jarvis.exe",0\'' in _nsi()


def test_nsi_uninstall_task_verified_before_delete():
    nsi = _nsi()
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    # crazy255: task identity is verified before the
    # delete, and absence re-verified after it, both
    # before any program file is removed.
    assert uninstall.index("schtasks /Query") < \
        uninstall.index("schtasks /Delete")
    assert uninstall.rindex("schtasks /Query") < \
        uninstall.index('RMDir /r "$INSTDIR\\jarvis-daemon"')
    assert "autostart task still present" in uninstall.lower()


def test_nsi_uninstall_registry_failure_not_success():
    nsi = _nsi()
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    reg = uninstall.split("DeleteRegKey HKCU", 1)[1]
    assert "IfErrors" in reg
    assert "could not remove" in reg.lower()


def test_nsi_webview_version_shape_checked():
    nsi = _nsi()
    fn = nsi.split("Function CheckWebView2", 1)[1].split(
        "FunctionEnd", 1)[0]
    assert "VersionCompare" in fn


# --- panel / Rust consent identity --------------------------------

def _panel():
    return (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")


def _lib():
    return (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")


def test_panel_install_double_click_guard_static():
    panel = _panel()
    handler = panel.split(
        'getElementById("installupdate")\n  .addEventListener',
        1)[1]
    assert handler.index("btn.disabled = true") < \
        handler.index("orbState()")
    assert "installInFlight" in handler


def test_panel_install_version_bound_static():
    panel = _panel()
    assert "pendingUpdateVersion" in panel
    # crazy255: the click captures the prompted version
    # and installs exactly that capture.
    assert "const expectedVersion = pendingUpdateVersion" \
        in panel
    assert "{ expectedVersion }" in panel
    lib = _lib()
    assert "expected_version" in lib
    assert "taken.version != expected_version" in lib


def test_rust_panel_only_commands_window_gated():
    lib = _lib()
    assert "fn require_panel" in lib
    for cmd in ("set_autostart", "check_for_update",
                "install_pending_update", "hide_panel",
                "quit_shell"):
        body = lib.split(f"fn {cmd}", 1)[1].split("\n}\n", 1)[0]
        assert "require_panel" in body, cmd


def test_rust_daemon_explicit_path_absolute_only():
    lib = _lib()
    assert "is_absolute()" in lib
    assert "JARVIS_DAEMON_EXE" in lib


def test_rust_env_autostart_verified():
    lib = _lib()
    tail = lib.split("JARVIS_SHELL_AUTOSTART", 1)[1]
    assert "is_enabled()" in tail


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available")
def test_panel_double_click_and_spoof_version_in_node(tmp_path):
    panel = _panel()
    script = panel.split('<script type="module">', 1)[1].split(
        "</script>", 1)[0]
    import re
    script = re.sub(
        r'import \{[^}]+\}\s*from "\./bridge\.js";',
        "const {killSwitch, queueStatus, setPanelKey, "
        "hasPanelKey, orbState} = globalThis.__B;",
        script)
    harness = """
const els = {};
const mkEl = () => ({textContent:"", hidden:true,
  disabled:false, value:"", focus(){},
  listeners:{},
  addEventListener(n,f){this.listeners[n]=f;}});
globalThis.document = {hidden:false,
  getElementById:(id)=>els[id] ??= mkEl(),
  addEventListener(){}};
for (const id of ["kill","hidepanel","quitshell","queue",
  "shellstate","update","updatetext","installupdate",
  "dismissupdate","key","savekey","keystate","panelFrame"])
  document.getElementById(id);
globalThis.window = globalThis;
globalThis.addEventListener = ()=>{};
globalThis.confirm = () => true;
const realSetTimeout = setTimeout;
globalThis.setTimeout = (f,ms)=> ms>1000 ? 0 : realSetTimeout(f,0);
const calls = [];
let updateResult = {version:"9.9.9", notes:"n"};
globalThis.__B = {
  killSwitch: async()=>{}, queueStatus: async()=>({queue:{counts:{}}}),
  setPanelKey: ()=>true, hasPanelKey: ()=>true,
  orbState: async()=>({shell:{autostart:true,
    update_check:true}})};
globalThis.__TAURI__ = {core:{invoke: async(cmd,args)=>{
  calls.push([cmd,args]);
  if (cmd==="check_for_update") return updateResult;
  if (cmd==="install_pending_update")
    await new Promise(r=>realSetTimeout(r,20));
  return null; }}};
const flush = async()=>{ for(let i=0;i<30;i++)
  await Promise.resolve();
  await new Promise(r=>realSetTimeout(r,30)); };
""" + script + """
await flush();
const promptShown = !els.update.hidden;
const p1 = els.installupdate.listeners.click();
const p2 = els.installupdate.listeners.click();
await Promise.all([p1,p2]);
await flush();
const installs = calls.filter(
  c=>c[0]==="install_pending_update");
console.log(JSON.stringify({promptShown,
  installCount: installs.length,
  installArgs: installs.map(c=>c[1])}));
"""
    harness_path = tmp_path / "harness.mjs"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(harness_path)], capture_output=True,
        text=True, timeout=30,
        env={**os.environ, "TMPDIR": str(tmp_path)}, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["promptShown"] is True
    assert out["installCount"] == 1
    assert out["installArgs"] == [{"expectedVersion": "9.9.9"}]
