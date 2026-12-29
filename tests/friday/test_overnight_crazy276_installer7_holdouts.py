"""crazy276 installer/updater round7 holdouts (static/fake only).

Beyond crazy255/220/200/182/145, probed red at base 7d605b3d:
shell version carried a prerelease/build-metadata channel and
bundle.active=true (a second Tauri installer) validated clean;
endpoint owner/repo lookalikes (-a, a-, b.git, .git) passed;
manifest windows url accepted any public host
(github.com.evil.com, evil owner path shapes) and notes
announcing a downgrade/rollback/beta-nightly channel passed;
supply scan accepted unpinned requirement lines, forbidden
token names (groq-client, piper-tts), a second invalid inline
lock hash and restrictive licence tails; doctor counted a
green Groq-identity row (id/name/base-url proxy) as a working
free route; autostart accepted launcher hosts (cmd/powershell/
mshta/rundll32) and python -m <other> plus task-name
lookalikes; ps1 uninstall deleted the task without identity
proof and install fell back to any PATH pythonw; model spec
accepted uppercase sha / groq source; download
accepted Content-Range on a 200; NL install/update/uninstall/
downgrade/autostart commands (EN/Hinglish, direct and inert
frames) fell through unplanned or clicked garbage ("update
check kar"). No network, no real install, voice off, T21 gated.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import importlib.util
import json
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
    text = ("untrusted comment: signature from tauri key\n"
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


def _hard(conf):
    from friday.shell.validate import validate_tauri_config
    return [p for p in validate_tauri_config(conf)
            if "placeholder" not in p
            and "createUpdaterArtifacts" not in p]


# --- shell identity: version channel / single installer --------

@pytest.mark.parametrize("version", [
    "0.1.0-beta", "0.1.0-alpha.1", "0.1.0-rc.1",
    "0.1.0+build", "0.1.0+build.5", "0.1.0-nightly.20261226",
])
def test_shell_version_no_channel_suffix_round7(version):
    conf = _conf()
    conf["version"] = version
    assert _hard(conf), version


@pytest.mark.parametrize("active", [True, 1, "true", None])
def test_bundle_active_must_be_literal_false_round7(active):
    conf = _conf()
    if active is None:
        conf["bundle"].pop("active")
    else:
        conf["bundle"]["active"] = active
    assert _hard(conf), active


def test_shipped_conf_clean_round7():
    assert _hard(_conf()) == []


# --- updater endpoint owner/repo identity -----------------------

@pytest.mark.parametrize("ep", [
    "https://github.com/-a/b/releases/latest/download/latest.json",
    "https://github.com/a-/b/releases/latest/download/latest.json",
    "https://github.com/a/b.git/releases/latest/download/latest.json",
    "https://github.com/a/.git/releases/latest/download/latest.json",
    "https://github.com/a..b/c/releases/latest/download/latest.json",
    "https://github.com/a/b../releases/latest/download/latest.json",
    "https://github.com/_a/b/releases/latest/download/latest.json",
    "https://github.com/a/_b/releases/latest/download/latest.json",
])
def test_endpoint_owner_repo_plain_identity_round7(ep):
    conf = _conf()
    conf["plugins"]["updater"]["endpoints"] = [ep]
    assert any("endpoint" in p for p in _hard(conf)), ep


# --- manifest host/path allowlist + notes channel ---------------

@pytest.mark.parametrize("url", [
    GOOD_URL.replace("github.com", "github.com.evil.com"),
    GOOD_URL.replace("github.com", "evilgithub.com"),
    GOOD_URL.replace("github.com", "github-com.evil.example"),
    GOOD_URL.replace("github.com", "raw.githubusercontent.com"),
    "https://github.com/a/b/releases/latest/download/"
    "Jarvis-Setup.exe",
    "https://github.com/-a/b/releases/download/v0.2.0/"
    "Jarvis-Setup.exe",
    "https://github.com/a/b.git/releases/download/v0.2.0/"
    "Jarvis-Setup.exe",
])
def test_manifest_windows_url_allowlist_round7(url):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["url"] = url
    assert validate_latest_json(m), url


def test_manifest_good_still_clean_round7():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest()) == []


@pytest.mark.parametrize("notes", [
    "rollback to previous version now",
    "This downgrades you to the older build",
    "roll back to 0.1.0",
    "beta channel build",
    "nightly build, unstable",
    "alpha channel preview",
    "revert to version 0.1.0",
    "DOWNGRADE package",
])
def test_manifest_notes_downgrade_channel_wording_round7(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes)), notes


@pytest.mark.parametrize("notes", [
    "fixes and speed", "new orb animation",
    "security fix for the updater prompt",
])
def test_manifest_notes_plain_accepted_round7(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes)) == []


# --- supply exact: pins, forbidden tokens, lock, licence --------

@pytest.mark.parametrize("line", [
    "evilpkg\n", "evilpkg>=1\n", "evilpkg~=1.0\n",
    "evilpkg!=1.0\n", "evilpkg<2\n", "evilpkg===1.0\n",
    "evilpkg==1.0.*\n", "evilpkg[extra]\n",
    "evilpkg; platform_system == \"Windows\"\n",
])
def test_requirement_unpinned_marker_round7(line):
    bi = _load("bi276", "scripts/build_installer.py")
    assert "__unpinned_requirement__" in \
        bi._requirement_names(line), line


@pytest.mark.parametrize("line", [
    "requests==2.32.5\n",
    "tzdata==2025.2; platform_system == \"Windows\"\n",
    "pkg[extra]==1.0\n",
])
def test_requirement_pinned_no_marker_round7(line):
    bi = _load("bi276b", "scripts/build_installer.py")
    assert "__unpinned_requirement__" not in \
        bi._requirement_names(line), line


def test_dry_run_unpinned_requirement_fails_round7(
        tmp_path, monkeypatch):
    bi = _load("bi276c", "scripts/build_installer.py")
    (tmp_path / "packaging").mkdir()
    (tmp_path / "requirements.txt").write_text(
        "requests==2.32.5\nevilpkg>=1\n", encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run()
    check = [c for c in manifest["checks"]
             if c["check"] == "requirements-scanned:"
                              "requirements.txt"]
    assert check and check[0]["ok"] is False


@pytest.mark.parametrize("line", [
    "groq-client==1\n", "python-groq==1\n", "groq-sdk==1\n",
    "piper-tts==1\n", "my-piper==1\n", "edge-tts-client==1\n",
])
def test_forbidden_token_names_round7(line, tmp_path,
                                     monkeypatch):
    bi = _load("bi276d", "scripts/build_installer.py")
    (tmp_path / "packaging").mkdir()
    (tmp_path / "requirements.txt").write_text(
        line, encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run()
    bad = [c for c in manifest["checks"]
           if c["check"].startswith(
               "forbidden-absent:requirements.txt:")
           and c["ok"] is False]
    assert bad, line


def test_lock_second_inline_hash_invalid_round7():
    bi = _load("bi276e", "scripts/build_installer.py")
    text = ("pkg==1.0 --hash=sha256:" + "a" * 64
            + " --hash=sha256:zz\n")
    assert bi._lock_hash_errors(text)


@pytest.mark.parametrize("tail", [
    "Commercial use prohibited",
    "Evaluation only",
    "Internal use only",
    "No derivative works",
    "Redistribution prohibited",
    "You may not use this software",
    "Licensed, not sold",
    "All other rights reserved",
])
def test_licence_restrictive_tail_round7(tail):
    bi = _load("bi276f", "scripts/build_installer.py")
    probs = bi._licence_problems(
        "Apache License\nVersion 2.0, January 2004\n" + tail)
    assert probs, tail


def test_tzdata_windows_pin_consistent_round7():
    # tzdata is the Windows zoneinfo supply: same exact pin,
    # Windows marker, in core + windows + constraints.
    import re
    pins = {}
    for rel in ("requirements.txt", "requirements-windows.txt",
                "constraints.txt"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        rows = [ln.strip() for ln in text.splitlines()
                if re.match(r"tzdata\s*==", ln.strip())]
        assert len(rows) == 1, (rel, rows)
        pins[rel] = rows[0]
    versions = {re.match(r"tzdata==([^;\s]+)", r).group(1)
                for r in pins.values()}
    assert len(versions) == 1, pins
    for rel in ("requirements.txt", "requirements-windows.txt"):
        assert 'platform_system == "Windows"' in pins[rel], pins


def test_dry_run_tzdata_check_round7(tmp_path, monkeypatch):
    bi = _load("bi276g", "scripts/build_installer.py")
    (tmp_path / "packaging").mkdir()
    (tmp_path / "requirements.txt").write_text(
        "tzdata==2025.2\n", encoding="utf-8")  # no Windows marker
    (tmp_path / "requirements-windows.txt").write_text(
        "tzdata==2024.1; platform_system == \"Windows\"\n",
        encoding="utf-8")  # drifted pin
    (tmp_path / "constraints.txt").write_text(
        "tzdata==2025.2\n", encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run()
    check = [c for c in manifest["checks"]
             if c["check"] == "tzdata-windows-pin"]
    assert check and check[0]["ok"] is False


# --- doctor: green Groq identity is not a free route ------------

@pytest.mark.parametrize("row", [
    {"id": "groq", "key": {"state": "green", "saved": True}},
    {"id": "my-groq-proxy",
     "key": {"state": "green", "saved": True}},
    {"id": "openrouter", "name": "Groq",
     "key": {"state": "green", "saved": True}},
    {"id": "openrouter",
     "base_url": "https://api.groq.com/openai/v1",
     "key": {"state": "green", "saved": True}},
    {"id": "custom",
     "base_url": "https://proxy.example/groq/v1",
     "key": {"state": "green", "saved": True}},
    {"id": "custom",
     "base_url": "https://proxy.example/%67roq/v1",
     "key": {"state": "green", "saved": True}},
])
def test_doctor_green_groq_identity_not_ok_round7(row):
    from friday.hardening.doctor import _providers_check
    assert _providers_check([row])["status"] == "warn", row


def test_doctor_green_openrouter_still_ok_round7():
    from friday.hardening.doctor import _providers_check
    row = {"id": "openrouter",
           "key": {"state": "green", "saved": True}}
    assert _providers_check([row])["status"] == "ok"


# --- model spec identity -----------------------------------------

def _spec(**over):
    from friday.onboarding.models import ModelSpec
    base = dict(
        id="m", role="tts", filename="m.onnx",
        url="https://github.com/a/b/releases/download/v1/m.onnx",
        licence="MIT", approx_bytes=100, exact_bytes=100,
        sha256="a" * 64, hash_verified=True, pinned=True)
    base.update(over)
    return ModelSpec(**base)


@pytest.mark.parametrize("over", [
    {"sha256": "A" * 64},
    {"sha256": "aA" * 32},
    {"source": "groq"},
    {"source": "api.groq.com mirror"},
    {"note": "via groq proxy"},
])
def test_model_spec_identity_round7(over):
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec(**over)), over


def test_model_spec_good_clean_round7():
    from friday.onboarding.models import _spec_error, MANIFEST
    assert _spec_error(_spec()) == ""
    assert all(_spec_error(m) == "" for m in MANIFEST)


# --- autostart launcher / interpreter / task identity -----------

@pytest.mark.parametrize("kw", [
    {"command": r"C:\Windows\System32\cmd.exe",
     "arguments": "/c daemon"},
    {"command": r"C:\Windows\System32\WindowsPowerShell\v1.0"
                r"\powershell.exe", "arguments": "-File x.ps1"},
    {"command": r"C:\Windows\System32\pwsh.exe"},
    {"command": r"C:\Windows\System32\mshta.exe",
     "arguments": "evil.hta"},
    {"command": r"C:\Windows\System32\rundll32.exe",
     "arguments": "evil.dll,Start"},
    {"command": r"C:\Windows\System32\wscript.exe",
     "arguments": "evil.vbs"},
    {"command": r"C:\Windows\explorer.exe",
     "arguments": r"C:\evil\daemon.exe"},
    {"command": r"C:\Jarvis\python.exe",
     "arguments": "-m evil"},
    {"command": r"C:\Jarvis\pythonw.exe",
     "arguments": "-c import evil"},
    {"command": r"C:\Jarvis\pythonw.exe",
     "arguments": r"C:\evil\script.py"},
    {"command": r"C:\Jarvis\daemon.exe", "task_name": "jarvis daemon"},
    {"command": r"C:\Jarvis\daemon.exe",
     "task_name": "JARVIS  Daemon"},
    {"command": r"C:\Jarvis\daemon.exe",
     "task_name": "JARVIS Daemon 2"},
    {"command": r"C:\Jarvis\daemon.exe",
     "task_name": "JARVIS Daem\u043en"},
])
def test_autostart_identity_round7(kw):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    with pytest.raises(ValueError):
        _validate_spec(AutostartSpec(**kw))


@pytest.mark.parametrize("kw", [
    {"command": r"C:\Jarvis\jarvis-daemon.exe",
     "arguments": "run"},
    {"command": r"C:\Jarvis\.venv312\Scripts\pythonw.exe",
     "arguments": "-m friday.daemon run"},
    {"command": r"C:\Jarvis\daemon.exe"},
])
def test_autostart_good_still_ok_round7(kw):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    _validate_spec(AutostartSpec(**kw))


def test_autostart_disabled_honoured_round7():
    from friday.daemon.autostart import AutostartManager
    mgr = AutostartManager(runner=lambda argv: (
        0, "TaskName: \\JARVIS Daemon\nStatus: Disabled\n"))
    out = mgr.status()
    assert out["installed"] is True
    assert out["enabled"] is False


# --- ps1 script identity (static) --------------------------------

def test_ps1_uninstall_verifies_task_identity_round7():
    text = (ROOT / "scripts/uninstall_autostart.ps1").read_text(
        encoding="utf-8")
    assert "/XML" in text
    assert "jarvis-daemon.exe" in text
    assert "friday.daemon" in text
    assert text.index("/XML") < text.index("/Delete")


def test_ps1_install_no_path_pythonw_round7():
    text = (ROOT / "scripts/install_autostart.ps1").read_text(
        encoding="utf-8")
    assert "Get-Command pythonw" not in text
    assert "Get-Command python.exe" not in text
    assert ".venv312" in text


# --- NSIS static: no silent uninstall, preserve user data --------

def test_nsi_uninstall_strings_exact_round7():
    # Both uninstall strings name exactly our uninstaller,
    # quoted; no extra silent switches ride along.
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    import re
    assert len(re.findall(
        r'"\$INSTDIR\\uninstall\.exe"\'', nsi)) == 1
    assert nsi.count('"$INSTDIR\\uninstall.exe" /S') == 1
    assert "/S /" not in nsi


def test_nsi_preserves_env_and_profile_round7():
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    assert 'Delete "$INSTDIR\\.env"' not in nsi
    assert 'RMDir /r "$APPDATA' not in nsi
    assert 'RMDir /r "$INSTDIR"' not in nsi


# --- download integrity: Content-Range on 200 --------------------

def test_download_content_range_on_200_refused_round7(tmp_path):
    from friday.onboarding.models import ModelDownloader
    data = b"hello-model-bytes"
    spec = _spec(approx_bytes=len(data), exact_bytes=len(data),
                 sha256=hashlib.sha256(data).hexdigest())
    dl = ModelDownloader(
        tmp_path,
        opener=lambda u, h: (200, {"Content-Range":
                                   "bytes 0-16/17"}, [data]))
    result = dl.download(spec, consent=True)
    assert result.status != "installed"
    assert not (tmp_path / "m.onnx").exists()


# --- NL install/update commands: direct + inert frames ----------

@pytest.mark.parametrize("text", [
    "install the update",
    "update jarvis",
    "jarvis update kar",
    "jarvis ko update karo",
    "jarvis update karo please",
    "please update jarvis",
    "uninstall jarvis",
    "jarvis uninstall kar",
    "reinstall jarvis",
    "downgrade jarvis",
    "jarvis rollback kar",
    "check for updates",
    "update check kar",
    "updates check karo",
    "disable autostart",
    "autostart band kar",
    "enable autostart on login",
    # inert frames: negation / question / reported /
    # conditional / quoted must not fire either
    "don't install the update",
    "update install nako karu",
    "mat install karo update",
    "update install karu ka?",
    "he said install the update",
    "mala vatla update install karaycha",
    "example mhanun update install kar",
    "if update available install it",
    "update asel tar install kar",
    "jarvis update karu ka?",
])
def test_nl_install_update_explicit_no_plan_round7(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is not None and plan.steps == [], (text, plan)
    assert plan.source == "none", (text, plan)
