"""crazy182 installer/updater round3 holdouts (static/fake only).

Deeper than crazy145: silent updater install modes and unknown
updater/NSIS config keys, downgrade/webview-download bundle
keys, endpoint alias duplicates, manifest prompt-spoof notes
and non-plain urls, cargo/npm supply-chain source smuggling,
dry-run no-mutation + symlinked inputs, autostart identity
verification, doctor missing-fact honesty, download endpoint
plainness, staging ownership and extract rollback, profile /
existing-file preservation, panel consent recheck at install
click. No network, no real install, no sends, voice off.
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


# --- updater never silent / unknown config keys ------------------

@pytest.mark.parametrize("mode", [
    "quiet", "silent", "basicui", "PASSIVE", "", None, 0, True,
    ["passive"],
])
def test_updater_install_mode_silent_or_junk_refused(mode):
    conf = _conf()
    conf["plugins"]["updater"]["windows"] = {"installMode": mode}
    assert any("installMode" in p for p in _problems(conf)), mode


@pytest.mark.parametrize("mode", ["passive", "basicUi"])
def test_updater_install_mode_visible_accepted(mode):
    conf = _conf()
    conf["plugins"]["updater"]["windows"] = {"installMode": mode}
    assert not any("installMode" in p for p in _problems(conf))


@pytest.mark.parametrize("windows", [
    "quiet", ["passive"], {"installMode": "passive",
                           "extra": True},
    {"mode": "passive"},
])
def test_updater_windows_shape_refused(windows):
    conf = _conf()
    conf["plugins"]["updater"]["windows"] = windows
    assert any("updater" in p for p in _problems(conf)), windows


@pytest.mark.parametrize("key,value", [
    ("headers", {"Authorization": "Bearer smuggled"}),
    ("installMode", "quiet"),
    ("channel", "beta"),
    ("allowDowngrades", True),
])
def test_updater_unknown_keys_refused(key, value):
    conf = _conf()
    conf["plugins"]["updater"][key] = value
    assert any("updater" in p and "unknown" in p
               for p in _problems(conf)), key


@pytest.mark.parametrize("value", [True, "true", 1, "yes"])
def test_bundle_allow_downgrades_refused(value):
    conf = _conf()
    conf["bundle"]["windows"]["allowDowngrades"] = value
    assert any("allowDowngrades" in p for p in _problems(conf))


def test_bundle_allow_downgrades_false_ok():
    conf = _conf()
    conf["bundle"]["windows"]["allowDowngrades"] = False
    assert not any("allowDowngrades" in p
                   for p in _problems(conf))


@pytest.mark.parametrize("mode", [
    {"type": "downloadBootstrapper"},
    {"type": "embedBootstrapper"},
    {"type": "offlineInstaller"},
    {"type": "fixedRuntime", "path": "C:/evil"},
    {"type": "skip", "silent": True},
    "downloadBootstrapper",
])
def test_bundle_webview_download_mode_refused(mode):
    # Canonical NSIS refuses without WebView2 and never
    # downloads code unasked; the Tauri bundle must not
    # quietly fetch/embed a runtime either.
    conf = _conf()
    conf["bundle"]["windows"]["webviewInstallMode"] = mode
    assert any("webview" in p.lower()
               for p in _problems(conf)), mode


def test_bundle_webview_skip_ok():
    conf = _conf()
    conf["bundle"]["windows"]["webviewInstallMode"] = {
        "type": "skip"}
    assert not any("webview" in p.lower()
                   for p in _problems(conf))


@pytest.mark.parametrize("key,value", [
    ("installerHooks", "evil.nsh"),
    ("template", "evil.nsi"),
    ("languages", ["English"]),
    ("minimumWebview2Version", "1.0"),
    ("startMenuFolder", "Evil"),
])
def test_nsis_unknown_keys_refused(key, value):
    conf = _conf()
    conf["bundle"]["windows"]["nsis"][key] = value
    assert any("nsis" in p.lower() for p in _problems(conf)), key


# --- endpoint allowlist / alias duplicates -----------------------

@pytest.mark.parametrize("endpoints", [
    ["https://github.com/a/latest.json",
     "https://github.com:443/a/latest.json"],
    ["https://github.com/a/latest.json",
     "https://GITHUB.COM/a/latest.json"],
    ["https://github.com/a/latest.json",
     "https://github.com/a/latest.json"],
])
def test_endpoint_alias_duplicates_refused(endpoints):
    conf = _conf()
    conf["plugins"]["updater"]["endpoints"] = endpoints
    assert any("duplicate" in p for p in _problems(conf))


@pytest.mark.parametrize("ep", [
    "https://github.com/a/Jarvis\u200b/latest.json",
    "https://github.com/\u00e9/latest.json",
    "https://xn--githb-2ya.com/a/latest.json",
])
def test_endpoint_non_plain_refused(ep):
    conf = _conf()
    conf["plugins"]["updater"]["endpoints"] = [ep]
    assert any("endpoint" in p for p in _problems(conf)), ep


def test_shipped_updater_identity_single_channel():
    conf = _conf()
    assert conf["productName"] == "Jarvis"
    assert conf["identifier"] == "app.jarvis.desktop"
    assert conf["bundle"]["active"] is False
    assert conf["bundle"]["windows"]["nsis"] == {
        "installMode": "currentUser"}
    assert conf["plugins"]["updater"]["endpoints"] == [
        "https://github.com/shreesh62/for-wind/releases/"
        "latest/download/latest.json"]
    assert conf["plugins"]["updater"]["windows"] == {
        "installMode": "passive"}


# --- manifest tamper: notes spoof / plain url / artifacts --------

@pytest.mark.parametrize("notes", [
    "ok\u200espoof", "ok\u200fspoof", "ok\u061cspoof",
    "ok\u200bspoof", "ok\u200cspoof", "ok\u200dspoof",
    "ok\ufeffspoof", "ok\u2060spoof", "ok\u00adspoof",
])
def test_manifest_notes_invisible_spoof_refused(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes))


def test_manifest_notes_plain_unicode_accepted():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(
        _manifest(notes="fixes \u0920\u0940\u0915")) == []


@pytest.mark.parametrize("url", [
    "https://github.com/a/Jarvis-Setup\u200b.exe",
    "https://github.com/\u00e9/Jarvis-Setup.exe",
    "https://xn--githb-2ya.com/a/Jarvis-Setup.exe",
])
def test_manifest_url_non_plain_refused(url):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["url"] = url
    assert validate_latest_json(m), url


@pytest.mark.parametrize("label,url", [
    ("darwin-aarch64", "https://github.com/a/Jarvis-Setup.exe"),
    ("darwin-x86_64", "https://github.com/a/app.zip"),
    ("linux-x86_64", "https://github.com/a/Jarvis-Setup.msi"),
    ("linux-aarch64", "https://github.com/a/app.bat"),
])
def test_manifest_extra_platform_artifact_identity(label, url):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"][label] = {"url": url, "signature": _sig()}
    assert validate_latest_json(m), (label, url)


@pytest.mark.parametrize("label,url", [
    ("darwin-aarch64", "https://github.com/a/Jarvis.app.tar.gz"),
    ("linux-x86_64", "https://github.com/a/jarvis.tar.gz"),
])
def test_manifest_extra_platform_targz_accepted(label, url):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"][label] = {
        "url": url,
        "signature": _sig(url.rsplit("/", 1)[-1])}
    assert validate_latest_json(m) == []


def test_write_manifest_preserves_existing_unrelated_file(
        tmp_path):
    mod = _load("c182_latest", "scripts/make_latest_json.py")
    out = tmp_path / "latest.json"
    out.write_text('{"mine": true}\n', encoding="utf-8")
    with pytest.raises((ValueError, OSError)):
        mod.write_manifest(_manifest(), out)
    assert out.read_text(encoding="utf-8") == '{"mine": true}\n'


def test_write_manifest_refuses_downgrade_over_existing(
        tmp_path):
    mod = _load("c182_latest2", "scripts/make_latest_json.py")
    out = tmp_path / "latest.json"
    newer = _manifest(version="0.3.0")
    newer["platforms"]["windows-x86_64"]["url"] = \
        GOOD_URL.replace("v0.2.0", "v0.3.0")
    mod.write_manifest(newer, out)
    with pytest.raises((ValueError, OSError)):
        mod.write_manifest(_manifest(), out)
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == "0.3.0"
    # Same-or-newer republish stays allowed.
    mod.write_manifest(newer, out)
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == "0.3.0"


# --- cargo / npm supply-chain source smuggling -------------------

def _copy_shell(tmp_path):
    shell = tmp_path / "shell"
    shutil.copytree(ROOT / "shell", shell)
    return shell


@pytest.mark.parametrize("extra", [
    '\n[patch.crates-io]\ntauri = { path = "../evil" }\n',
    '\ntauri-plugin-updater = { git = "https://evil.invalid/x" }\n',
    '\nserde = { path = "../evil" }\n',
    '\n[source.crates-io]\nreplace-with = "vendored"\n',
])
def test_cargo_source_smuggling_refused(tmp_path, extra):
    from friday.shell.validate import validate_shell_tree
    shell = _copy_shell(tmp_path)
    cargo = shell / "src-tauri/Cargo.toml"
    cargo.write_text(cargo.read_text(encoding="utf-8") + extra,
                     encoding="utf-8")
    problems = validate_shell_tree(shell)
    assert any("cargo" in p.lower() and
               ("source" in p.lower() or "patch" in p.lower()
                or "git" in p.lower() or "path" in p.lower())
               for p in problems), extra


@pytest.mark.parametrize("mutate", [
    lambda e: e.update(
        resolved="https://evil.invalid/api.tgz"),
    lambda e: e.pop("integrity"),
    lambda e: e.update(integrity="sha512-not-base64!!"),
    lambda e: e.pop("resolved"),
    lambda e: e.update(version=""),
])
def test_package_lock_entry_tamper_refused(tmp_path, mutate):
    from friday.shell.validate import validate_shell_tree
    shell = _copy_shell(tmp_path)
    lock_path = shell / "package-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    mutate(lock["packages"]["node_modules/@tauri-apps/api"])
    lock_path.write_text(json.dumps(lock), encoding="utf-8")
    problems = validate_shell_tree(shell)
    assert any("package-lock" in p for p in problems)


@pytest.mark.parametrize("rel", [
    ".npmrc", "src-tauri/.cargo/config.toml",
    ".cargo/config.toml",
])
def test_registry_redirect_files_refused(tmp_path, rel):
    from friday.shell.validate import validate_shell_tree
    shell = _copy_shell(tmp_path)
    target = shell / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("registry=https://evil.invalid/\n",
                      encoding="utf-8")
    problems = validate_shell_tree(shell)
    assert any("registry" in p.lower() or "npmrc" in p.lower()
               or "cargo" in p.lower() for p in problems), rel


# --- dry-run no mutation / symlinked inputs ----------------------

def _fake_tree(root: Path):
    files = {
        "main.py": "",
        "packaging/jarvis-daemon.spec": "",
        "packaging/installer.nsi": (
            '!define JARVIS_VERSION "0.1.0"\n'
            'VIProductVersion "0.1.0.0"\n'
            "MUI_PAGE_LICENSE EdgeUpdate\\Clients tasklist "
            "VersionCompare\n"),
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


def _snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()
            and not p.is_symlink()}


def test_dry_run_mutates_only_build_manifest(tmp_path,
                                              monkeypatch):
    _fake_tree(tmp_path)
    before = _snapshot(tmp_path)
    bi = _load("c182_build", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run()
    after = _snapshot(tmp_path)
    changed = {k for k in set(before) | set(after)
               if before.get(k) != after.get(k)}
    assert changed == {"packaging/build-manifest.json"}
    assert not (tmp_path / "Jarvis-Setup.exe").exists()
    assert not (tmp_path / "dist").exists()
    assert manifest["mode"] == "dry-run"


@pytest.mark.parametrize("kw", [
    {"for_distribution": "yes"}, {"strict_release": 1},
    {"for_distribution": None},
])
def test_dry_run_junk_flags_write_nothing(tmp_path, monkeypatch,
                                          kw):
    _fake_tree(tmp_path)
    bi = _load("c182_build2", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    with pytest.raises(TypeError):
        bi.dry_run(**kw)
    assert not (tmp_path / "packaging/build-manifest.json").exists()


@pytest.mark.parametrize("rel", [
    "packaging/installer.nsi", "LICENSE", "NOTICE.md",
    "shell/src-tauri/tauri.conf.json",
])
def test_dry_run_symlinked_input_not_ok(tmp_path, monkeypatch,
                                        rel):
    _fake_tree(tmp_path)
    target = tmp_path / rel
    outside = tmp_path.parent / ("outside-" + Path(rel).name)
    outside.write_bytes(target.read_bytes())
    target.unlink()
    target.symlink_to(outside)
    bi = _load("c182_build3", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run()
    checks = {c["check"]: c["ok"] for c in manifest["checks"]}
    assert checks[f"exists:{rel}"] is False
    assert manifest["ok"] is False
    assert manifest["distribution_ok"] is False


def test_real_build_dry_run_env_zero_width_refused(
        tmp_path, monkeypatch):
    _fake_tree(tmp_path)
    bi = _load("c182_build4", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    monkeypatch.setenv("FRIDAY_DRY_RUN", " \ufeff1\u200b ")
    result = bi.real_build()
    assert result["ok"] is False
    assert "dry-run" in result["detail"]
    assert not (tmp_path / "packaging/build-manifest.json").exists()


# --- autostart toggle identity -----------------------------------

@pytest.mark.parametrize("command,working", [
    (r"C:\Jarvis\jarvis-daemon.exe ", r"C:\Jarvis"),
    (r"C:\Jarvis\jarvis-daemon.exe.", r"C:\Jarvis"),
    (r"C:\Jarvis \jarvis-daemon.exe", r"C:\Jarvis"),
    (r"C:\CON\jarvis-daemon.exe", r"C:\CON"),
    (r"C:\Jarvis\*.exe", r"C:\Jarvis"),
    (r"C:\Jarvis\jarvis-daemon.exe", r"C:\Jarvis."),
    (r"C:\Jarvis\jarvis-daemon.exe", "C:\\Jarvis\\"),
])
def test_autostart_alias_paths_refused(command, working):
    from friday.daemon.autostart import AutostartSpec, task_xml
    with pytest.raises(ValueError):
        task_xml(AutostartSpec(command=command,
                               working_dir=working))


def test_autostart_uninstall_other_task_never_deleted(tmp_path):
    from friday.daemon.autostart import AutostartManager
    calls = []

    def runner(argv):
        calls.append(argv)
        return 0, "TaskName: \\Some Other Task\nStatus: Ready\n"

    result = AutostartManager(runner=runner).uninstall()
    assert result["uninstalled"] is False
    assert not any("/Delete" in a for a in calls)


def test_autostart_install_parent_symlink_refused(tmp_path):
    from friday.daemon.autostart import (
        AutostartManager, AutostartSpec)
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    calls = []
    manager = AutostartManager(
        runner=lambda argv: calls.append(argv) or (0, ""))
    result = manager.install(
        AutostartSpec(command=r"C:\Jarvis\jarvis-daemon.exe",
                      working_dir=r"C:\Jarvis"),
        link / "task.xml")
    assert result["installed"] is False
    assert not (real / "task.xml").exists()
    assert calls == []


def test_autostart_install_xml_symlink_target_preserved(
        tmp_path):
    from friday.daemon.autostart import (
        AutostartManager, AutostartSpec)
    target = tmp_path / "mine.xml"
    target.write_text("mine", encoding="utf-8")
    xml_path = tmp_path / "task.xml"
    xml_path.symlink_to(target)

    def runner(argv):
        if "/Query" in argv:
            return 0, "TaskName: \\JARVIS Daemon\nStatus: Ready\n"
        return 0, "created"

    result = AutostartManager(runner=runner).install(
        AutostartSpec(command=r"C:\Jarvis\jarvis-daemon.exe",
                      working_dir=r"C:\Jarvis"), xml_path)
    assert result["installed"] is True
    assert target.read_text(encoding="utf-8") == "mine"
    assert not xml_path.is_symlink()


# --- doctor honesty: missing deps/facts --------------------------

@pytest.mark.parametrize("chrome", [
    {}, {"mode": "primary"},
    {"mode": "primary", "executable_found": True},
    {"mode": "primary", "profiles_found": 2},
    {"executable_found": True, "profiles_found": 2},
])
def test_doctor_chrome_missing_facts_warn_not_ok(chrome):
    from friday.hardening.doctor import _chrome_check
    check = _chrome_check(chrome)
    assert check["status"] == "warn"
    assert "unknown" in check["detail"].lower() \
        or "could not" in check["detail"].lower()


def test_doctor_chrome_complete_facts_ok():
    from friday.hardening.doctor import _chrome_check
    check = _chrome_check({
        "mode": "primary", "executable_found": True,
        "profiles_found": 1})
    assert check["status"] == "ok"


@pytest.mark.parametrize("install", [
    {}, {"kind": "installer"}, {"kind": "source"},
    {"profile_writable": True},
    {"kind": "installer", "profile_writable": None},
])
def test_doctor_install_missing_facts_warn_not_ok(install):
    from friday.hardening.doctor import _install_check
    check = _install_check(install)
    assert check["status"] == "warn"


def test_doctor_install_complete_facts_ok():
    from friday.hardening.doctor import _install_check
    assert _install_check({
        "kind": "installer", "profile_writable": True,
        "degraded_notices": []})["status"] == "ok"


def test_doctor_voice_empty_list_unknown_not_zero_of_zero():
    from friday.hardening.doctor import _voice_models_check
    check = _voice_models_check([])
    assert check["status"] == "warn"
    assert "0 of 0" not in check["detail"]
    assert "unknown" in check["detail"].lower() \
        or "no voice" in check["detail"].lower()


@pytest.mark.parametrize("job", [
    {}, {"status": None}, {"status": 42},
    {"status": "idle", "resumable": "yes"},
])
def test_doctor_downloads_missing_status_warn(job):
    from friday.hardening.doctor import _downloads_check
    check = _downloads_check(job)
    assert check is not None and check["status"] == "warn"


def test_doctor_downloads_explicit_idle_silent():
    from friday.hardening.doctor import _downloads_check
    assert _downloads_check(
        {"status": "idle", "resumable": False}) is None


# --- first-run missing deps / dry-run / preservation -------------

def test_first_run_stub_dependency_not_ready(monkeypatch):
    import types
    fr = _load("c182_first", "packaging/first_run.py")
    monkeypatch.setitem(
        __import__("sys").modules, "fastapi",
        types.ModuleType("fastapi"))
    ok, missing = fr.check_dependencies()
    assert ok is False
    assert any(m == "fastapi" for m, _d in missing)


@pytest.mark.parametrize("value", [
    " \ufeff1\u200b ", "true\u200d", "\u200bon",
])
def test_first_run_wizard_dry_run_zero_width_refused(
        tmp_path, monkeypatch, value):
    fr = _load("c182_first2", "packaging/first_run.py")
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    monkeypatch.setenv("FRIDAY_DRY_RUN", value)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    assert fr.run_wizard(interactive=False) is False
    assert not (tmp_path / ".env").exists()


def test_first_run_existing_env_preserved(tmp_path, monkeypatch):
    fr = _load("c182_first3", "packaging/first_run.py")
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    env = tmp_path / ".env"
    original = ("# mine\nREMOTE_API_KEY=real-panel-key-123\n"
                "OTHER=keep-me\n")
    env.write_text(original, encoding="utf-8")
    assert fr.ensure_env() == env
    assert fr.prompt_keys(env, interactive=False) is True
    assert env.read_text(encoding="utf-8") == original


def test_first_run_set_env_preserves_other_lines(tmp_path):
    fr = _load("c182_first4", "packaging/first_run.py")
    env = tmp_path / ".env"
    env.write_text("# note\nOTHER=keep\nREMOTE_API_KEY=old\n"
                   "REMOTE_API_KEY=older\n", encoding="utf-8")
    fr._set_env_value(env, "REMOTE_API_KEY", "new-panel-key-123")
    text = env.read_text(encoding="utf-8")
    assert "# note" in text and "OTHER=keep" in text
    assert text.count("REMOTE_API_KEY=") == 1
    assert fr._env_value(text, "REMOTE_API_KEY") == \
        "new-panel-key-123"


# --- model download endpoint / rollback / preservation -----------

def _spec(data=b"x", **kw):
    from friday.onboarding.models import ModelSpec
    base = dict(id="m", role="tts", filename="m.bin",
                url="https://models.invalid/m.bin", licence="MIT",
                approx_bytes=len(data), exact_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


@pytest.mark.parametrize("url", [
    "https://127.0.0.1/m.bin",
    "https://[::1]/m.bin",
    "https://localhost/m.bin",
    "https://models.local/m.bin",
    "https://10.0.0.5/m.bin",
    "https://models.invalid:8443/m.bin",
    "https://models.invalid./m.bin",
    "https://models.invalid/a/../m.bin",
    "https://models.invalid/a/%2e%2e/m.bin",
    "https://models.invalid/m.bin?download=1",
    "https://models.invalid/m.bin#frag",
    "https://models.invalid/m bin.bin",
    "https://models.invalid/m\u200b.bin",
    "https://xn--mdels-2ya.invalid/m.bin",
])
def test_model_spec_url_plain_public_only(url):
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec(url=url)), url


def test_model_manifest_identity_pinned():
    from friday.onboarding.models import MANIFEST, _spec_error
    assert len({m.id for m in MANIFEST}) == len(MANIFEST)
    assert len({m.filename for m in MANIFEST}) == len(MANIFEST)
    for m in MANIFEST:
        assert _spec_error(m) == "", m.id
        assert m.hash_verified is True and m.pinned is True
        assert m.exact_bytes and m.sha256


def _downloader(root, data, status=200, headers=None):
    from friday.onboarding.models import ModelDownloader
    return ModelDownloader(
        root,
        opener=lambda u, h: (
            status,
            headers if headers is not None else
            {"content-length": str(len(data))},
            iter([data])),
        free_space=lambda p: 10 ** 12)


def _archive_bytes(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, blob in members:
            zf.writestr(name, blob)
    return buf.getvalue()


def _archive_spec(data):
    return _spec(data, filename="w.zip",
                 url="https://models.invalid/w.zip",
                 extract_to="whisper.cpp",
                 required_member="whisper.cpp/Release/whisper-cli.exe")


def test_download_models_dir_symlink_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "models"
    link.symlink_to(real, target_is_directory=True)
    called = []
    from friday.onboarding.models import ModelDownloader
    dl = ModelDownloader(
        link,
        opener=lambda u, h: called.append(u) or (
            200, {"content-length": "1"}, iter([b"x"])),
        free_space=lambda p: 10 ** 12)
    out = dl.download(_spec(), consent=True)
    assert out.status == "error"
    assert called == []
    assert list(real.iterdir()) == []


@pytest.mark.parametrize("consent", [False, None, "yes", 1])
def test_download_no_consent_no_mutation(tmp_path, consent):
    models = tmp_path / "models"
    out = _downloader(models, b"x").download(
        _spec(), consent=consent)
    assert out.status == "needs_consent"
    assert not models.exists()


def test_archive_staging_user_folder_preserved(tmp_path):
    staging = tmp_path / "whisper.cpp.staging"
    staging.mkdir()
    (staging / "keep.txt").write_text("mine", encoding="utf-8")
    data = _archive_bytes([("Release/whisper-cli.exe", b"EXE")])
    out = _downloader(tmp_path, data).download(
        _archive_spec(data), consent=True)
    assert out.status == "error"
    assert "staging" in out.detail
    assert (staging / "keep.txt").read_text(
        encoding="utf-8") == "mine"
    assert not (tmp_path / "whisper.cpp").exists()


def test_archive_extract_failure_preserves_old_install(tmp_path):
    old = tmp_path / "whisper.cpp" / "Release"
    old.mkdir(parents=True)
    (old / "whisper-cli.exe").write_bytes(b"OLD")
    (old / "keep.dll").write_bytes(b"KEEP")
    data = _archive_bytes([("Release/other.dll", b"NEW")])
    out = _downloader(tmp_path, data).download(
        _archive_spec(data), consent=True)
    assert out.status == "error"
    assert (old / "whisper-cli.exe").read_bytes() == b"OLD"
    assert (old / "keep.dll").read_bytes() == b"KEEP"
    assert not (tmp_path / "whisper.cpp.staging").exists()


def test_archive_replace_failure_rolls_back_old_install(
        tmp_path, monkeypatch):
    old = tmp_path / "whisper.cpp" / "Release"
    old.mkdir(parents=True)
    (old / "whisper-cli.exe").write_bytes(b"OLD")
    data = _archive_bytes([("Release/whisper-cli.exe", b"NEWEXE")])
    import friday.atomic_io as atomic_io
    real_replace = atomic_io.replace_atomic

    def flaky(src, dst):
        if str(src).endswith(".staging"):
            raise OSError("simulated replace failure")
        return real_replace(src, dst)

    monkeypatch.setattr(atomic_io, "replace_atomic", flaky)
    out = _downloader(tmp_path, data).download(
        _archive_spec(data), consent=True)
    assert out.status == "error"
    assert (old / "whisper-cli.exe").read_bytes() == b"OLD"
    assert not (tmp_path / "whisper.cpp.staging").exists()


def test_archive_good_upgrade_replaces_old_install(tmp_path):
    old = tmp_path / "whisper.cpp" / "Release"
    old.mkdir(parents=True)
    (old / "whisper-cli.exe").write_bytes(b"OLD")
    (old / "stale.dll").write_bytes(b"STALE")
    data = _archive_bytes([("Release/whisper-cli.exe", b"NEWEXE")])
    out = _downloader(tmp_path, data).download(
        _archive_spec(data), consent=True)
    assert out.status == "installed", out
    assert (old / "whisper-cli.exe").read_bytes() == b"NEWEXE"
    assert not (old / "stale.dll").exists()
    assert not (tmp_path / "whisper.cpp.staging").exists()
    # No backup/staging litter left in the single models folder.
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "w.zip", "whisper.cpp"]


def test_checksum_failure_preserves_existing_dest(tmp_path):
    (tmp_path / "m.bin").write_bytes(b"old")
    out = _downloader(tmp_path, b"y").download(
        _spec(b"x"), consent=True)
    assert out.status == "checksum_failed"
    assert (tmp_path / "m.bin").read_bytes() == b"old"
    assert (tmp_path / "m.bin.part.bad").read_bytes() == b"y"


# --- NSIS install/upgrade/uninstall identity (static) ------------

def _nsi():
    return (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")


def test_nsi_single_folder_identity_and_no_silent_extras():
    nsi = _nsi()
    assert 'InstallDir "$LOCALAPPDATA\\Programs\\Jarvis"' in nsi
    assert 'InstallDirRegKey HKCU "Software\\Jarvis" ' \
        '"InstallDir"' in nsi
    assert "RequestExecutionLevel user" in nsi
    assert 'OutFile "..\\Jarvis-Setup.exe"' in nsi
    for forbidden in ("RequestExecutionLevel admin",
                      "MUI_FINISHPAGE_RUN", "ExecShell",
                      "inetc::", "NSISdl::", "sc create",
                      "CurrentVersion\\Run", "netsh"):
        assert forbidden not in nsi, forbidden


def test_nsi_existing_install_other_folder_refused():
    nsi = _nsi()
    section = nsi.split('Section "JARVIS"', 1)[1].split(
        'Section "Uninstall"', 1)[0]
    assert '"InstallLocation"' in section
    assert "already installed" in section
    # Guard runs before the first file write.
    assert section.index('"InstallLocation"') < \
        section.index('File "..\\shell')


def test_nsi_inst_dir_wildcard_and_trailing_slash_refused():
    nsi = _nsi()
    scan = nsi.split("scan_loop:", 1)[1].split("scan_done:", 1)[0]
    for ch in ('*', '?', '<', '>', '|'):
        assert f'StrCmp $3 "{ch}" bad' in scan, ch
    trailing = nsi.split("StrLen $0 $INSTDIR", 1)[1].split(
        "scan_loop:", 1)[0]
    assert 'StrCmp $3 "\\" bad' in trailing


def test_nsi_registry_write_failure_not_silent_success():
    nsi = _nsi()
    section = nsi.split('Section "JARVIS"', 1)[1].split(
        'Section "Uninstall"', 1)[0]
    reg = section.split('WriteRegStr HKCU "Software\\Jarvis"',
                        1)[1]
    assert "IfErrors" in reg
    assert "could not register" in reg.lower()


def test_nsi_uninstall_preserves_profile_data():
    nsi = _nsi()
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    code = "\n".join(
        line for line in uninstall.splitlines()
        if not line.strip().startswith(";"))
    assert "$APPDATA" not in code.replace(
        'DetailPrint "Profile data kept in $APPDATA\\Jarvis'
        ' (delete manually for a full wipe)."', "")
    assert 'RMDir "$INSTDIR"' in uninstall
    assert 'schtasks /Delete /TN "JARVIS Daemon" /F' in uninstall


# --- panel: consent identity at sync and install click -----------

def _panel():
    return (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")


def test_panel_autostart_unknown_setting_never_disables():
    panel = _panel()
    assert 'typeof shell.autostart !== "boolean"' in panel
    # The old fail-closed-to-off spelling is gone: a missing /
    # corrupt setting is unknown, not an opt-out instruction.
    assert "const wantAutostart = shell.autostart === true" \
        not in panel


def test_panel_install_click_rechecks_consent():
    panel = _panel()
    handler = panel.split(
        'getElementById("installupdate")\n  .addEventListener',
        1)[1]
    assert handler.index("orbState()") < \
        handler.index('"install_pending_update"')
    assert "update_check !== true" in handler


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node not available")
def test_panel_unknown_autostart_and_revoked_consent_in_node(
        tmp_path):
    panel = _panel()
    script = panel.split('<script type="module">', 1)[1].split(
        "</script>", 1)[0]
    # Stub the bridge import with the harness global.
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
const winListeners = {};
globalThis.addEventListener = (n,f)=>{winListeners[n]=f;};
globalThis.confirm = () => true;
const realSetTimeout = setTimeout;
globalThis.setTimeout = (f,ms)=> ms>1000 ? 0 : realSetTimeout(f,0);
const calls = [];
let shellSettings = {autostart:true, update_check:true};
let updateResult = {version:"9.9.9", notes:"n"};
globalThis.__B = {
  killSwitch: async()=>{}, queueStatus: async()=>({queue:{counts:{}}}),
  setPanelKey: ()=>true, hasPanelKey: ()=>true,
  orbState: async()=>({shell:{...shellSettings}})};
globalThis.__TAURI__ = {core:{invoke: async(cmd,args)=>{
  calls.push([cmd,args]);
  if (cmd==="check_for_update") return updateResult;
  return null; }}};
const flush = async()=>{ for(let i=0;i<20;i++)
  await Promise.resolve();
  await new Promise(r=>realSetTimeout(r,5)); };
""" + script + """
await flush();
const promptShown = !els.update.hidden;
// Consent withdrawn after the prompt, before any poll:
// clicking Install must not install.
shellSettings = {autostart:true, update_check:false};
await els.installupdate.listeners.click();
await flush();
const installsAfterRevoke =
  calls.filter(c=>c[0]==="install_pending_update").length;
// Corrupt/missing autostart fact: never an instruction to
// disable the OS registration.
calls.length = 0;
shellSettings = {update_check:false};
winListeners.focus();
await flush();
const autostartCallsAfterUnknown =
  calls.filter(c=>c[0]==="set_autostart").length;
console.log(JSON.stringify({promptShown,
  installsAfterRevoke, autostartCallsAfterUnknown,
  updateHidden: els.update.hidden}));
"""
    harness_path = tmp_path / "harness.mjs"
    harness_path.write_text(harness, encoding="utf-8")
    proc = subprocess.run(
        ["node", str(harness_path)], capture_output=True,
        text=True, timeout=30,
        env={**os.environ,
             "TMPDIR": str(tmp_path)}, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["promptShown"] is True
    assert out["installsAfterRevoke"] == 0
    assert out["autostartCallsAfterUnknown"] == 0
    assert out["updateHidden"] is True


def test_shell_settings_default_off_in_registry():
    from friday.profile.registry import core_registry
    defaults = core_registry().defaults()
    for key in ("shell.autostart", "shell.update_check"):
        assert defaults[key] is False, key
