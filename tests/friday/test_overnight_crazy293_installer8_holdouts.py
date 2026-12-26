"""crazy293 installer/updater round8 holdouts (static/fake only).

Beyond crazy276/255/220/200/182, probed red at base cd6c2b1f:
semver accepted a trailing newline ($ anchor); window/bundle
booleans and sizes accepted 0/1/float spellings and the
nsis/updater installMode could vanish; endpoint/manifest
owner/repo accepted consecutive-hyphen owners, overlong
owners/repos and repo edge punctuation; manifest notes
announcing beta/dev/prerelease/previous-version channels
passed and the generator emitted non-release-download urls
(no tag, vv-tag, subdir); supply scan accepted malformed
pin versions/names/extras, restrictive licence tails, a
forbidden package inside the hashed locks, GPL in direct
requirements, and tzdata rows whose marker negated/or-ed/
impossible-ed the Windows pin; doctor counted green Groq
rows naming Groq only in baseUrl/host/display_name, a
query/userinfo proxy, a homoglyph id, a Groq model id or a
local Groq row; autostart accepted bare launcher names,
py/python3 interpreters and
separator/homoglyph task lookalikes, and uninstall deleted
a same-named task running a foreign exe; ps1/NSIS task
identity was a substring anywhere, NSIS single-folder
ignored the Software\\Jarvis registration and a sidecar
folder holding .env/memory, and the panel update prompt
accepted malformed prerelease versions while a recheck
could swap the pending update's notes under one version;
download accepted duplicate case-variant headers and
Transfer-Encoding beside Content-Length; model spec Groq
identity hid in id/url-host/homoglyph source; NL setup/
remove/patch/download/startup/version phrases and
"update jarvis for windows" fell through unplanned.
No network, no real install, voice off, T21 gated.
"""
from __future__ import annotations

import base64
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


# --- shell identity: literal types / install modes --------------

@pytest.mark.parametrize("mutate", [
    lambda c: c.update(version="0.1.0\n"),
    lambda c: c["app"]["windows"][0].update(width=96.0),
    lambda c: c["app"]["windows"][0].update(shadow=0),
    lambda c: c["app"]["windows"][1].update(shadow=0),
    lambda c: c["app"]["windows"][1].update(shadow="false"),
    lambda c: c["bundle"]["windows"].update(allowDowngrades=0),
    lambda c: c["app"]["windows"][0].update(devtools=0),
    lambda c: c["app"]["security"].update(
        assetProtocol={"enable": 0}),
    lambda c: c["bundle"].pop("windows"),
    lambda c: c["bundle"]["windows"].pop("nsis"),
    lambda c: c["bundle"]["windows"]["nsis"].pop("installMode"),
    lambda c: c["plugins"]["updater"].pop("windows"),
    lambda c: c["plugins"]["updater"]["windows"].pop(
        "installMode"),
])
def test_shell_literal_identity_round8(mutate):
    conf = _conf()
    mutate(conf)
    assert _hard(conf), mutate


@pytest.mark.parametrize("value", [0, 1])
def test_create_artifacts_literal_bool_round8(value):
    from friday.shell.validate import validate_tauri_config
    conf = _conf()
    conf["bundle"]["createUpdaterArtifacts"] = value
    assert any("createUpdaterArtifacts must be a bool" in p
               for p in validate_tauri_config(conf))


def test_shipped_conf_clean_round8():
    assert _hard(_conf()) == []


# --- endpoint / manifest owner-repo plain identity ---------------

@pytest.mark.parametrize("ep", [
    "https://github.com/a--b/c/releases/latest/download/latest.json",
    "https://github.com/" + "a" * 40 +
    "/c/releases/latest/download/latest.json",
    "https://github.com/a/b-/releases/latest/download/latest.json",
    "https://github.com/a/b_/releases/latest/download/latest.json",
    "https://github.com/a/" + "b" * 101 +
    "/releases/latest/download/latest.json",
])
def test_endpoint_owner_repo_identity_round8(ep):
    conf = _conf()
    conf["plugins"]["updater"]["endpoints"] = [ep]
    assert any("endpoint" in p for p in _hard(conf)), ep


@pytest.mark.parametrize("url", [
    "https://github.com/a/_b/releases/download/v0.2.0/"
    "Jarvis-Setup.exe",
    "https://github.com/a/-b/releases/download/v0.2.0/"
    "Jarvis-Setup.exe",
    "https://github.com/a/b-/releases/download/v0.2.0/"
    "Jarvis-Setup.exe",
    "https://github.com/a/.b/releases/download/v0.2.0/"
    "Jarvis-Setup.exe",
    "https://github.com/a/b./releases/download/v0.2.0/"
    "Jarvis-Setup.exe",
    "https://github.com/a--b/c/releases/download/v0.2.0/"
    "Jarvis-Setup.exe",
    "https://github.com/" + "a" * 40 +
    "/c/releases/download/v0.2.0/Jarvis-Setup.exe",
])
def test_manifest_owner_repo_identity_round8(url):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["url"] = url
    assert validate_latest_json(m), url


def test_manifest_version_newline_round8():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(version="0.2.0\n"))
    assert validate_latest_json(_manifest()) == []


@pytest.mark.parametrize("notes", [
    "beta release", "dev channel build", "roll-back package",
    "down-grade package", "go back to the previous version",
    "installs the older version", "prerelease build",
    "release candidate build", "early access build",
    "unstable build", "revert this release",
    "canary release", "preview release",
])
def test_manifest_notes_channel_round8(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes)), notes


@pytest.mark.parametrize("url", [
    "https://github.com/a/b/Jarvis-Setup.exe",
    "https://github.com/a/b/releases/download/Jarvis-Setup.exe",
    "https://github.com/a/b/releases/download/vv0.2.0/"
    "Jarvis-Setup.exe",
    "https://github.com/a/b/releases/download/v0.2.0/sub/"
    "Jarvis-Setup.exe",
    "https://github.com/a/b/blob/main/Jarvis-Setup.exe",
])
def test_generator_release_download_shape_round8(url):
    mlj = _load("mlj293", "scripts/make_latest_json.py")
    with pytest.raises(ValueError):
        mlj.build_manifest(version="0.2.0", url=url,
                           signature=_sig())
    ok = mlj.build_manifest(version="0.2.0", url=GOOD_URL,
                            signature=_sig())
    assert ok["version"] == "0.2.0"


# --- supply: pins, licence, locks, tzdata ------------------------

@pytest.mark.parametrize("line", [
    "pkg==1..2\n", "pkg==1.\n", "pkg==1+local\n",
    "pkg[]==1.0\n", "pkg[ ]==1.0\n", "pkg[extra,]==1.0\n",
    "-pkg==1.0\n", "pkg-==1.0\n", ".pkg==1.0\n",
])
def test_requirement_malformed_pin_round8(line):
    bi = _load("bi293", "scripts/build_installer.py")
    names = bi._requirement_names(line)
    assert "__unpinned_requirement__" in names \
        or "__unscanned_requirement_line__" in names, line


@pytest.mark.parametrize("line", [
    "requests==2.32.5\n", "winsdk==1.0.0b10\n",
    "pkg[extra]==1.0\n", "tzdata==2025.2; "
    "platform_system == \"Windows\"\n",
])
def test_requirement_good_pin_round8(line):
    bi = _load("bi293b", "scripts/build_installer.py")
    assert "__unpinned_requirement__" not in \
        bi._requirement_names(line), line


@pytest.mark.parametrize("tail", [
    "Not for commercial use", "No commercial use",
    "Commercial licence required", "For research only",
    "Academic use only", "Do not distribute",
    "Distribution prohibited", "You may not copy or modify",
    "Modification prohibited", "All rights are reserved",
    "Proprietary and confidential", "Trial version only",
])
def test_licence_restrictive_tail_round8(tail):
    bi = _load("bi293c", "scripts/build_installer.py")
    assert bi._licence_problems(
        "Apache License\nVersion 2.0, January 2004\n" + tail), tail


def test_lock_malformed_version_round8():
    bi = _load("bi293d", "scripts/build_installer.py")
    for ver in ("1..2", "1.", "1+local"):
        text = f"pkg=={ver} --hash=sha256:" + "a" * 64 + "\n"
        assert bi._lock_hash_errors(text), ver
    good = "pkg==1.0.0b10 --hash=sha256:" + "a" * 64 + "\n"
    assert bi._lock_hash_errors(good) == []


def test_pin_present_marker_and_comment_round8():
    bi = _load("bi293e", "scripts/build_installer.py")
    assert not bi._pin_present(
        "playwright==1.66; python_version < '2'\n",
        "playwright==1.66")
    assert bi._pin_present(
        "pywin32==312; platform_system == \"Windows\"\n",
        "pywin32==312")
    assert not bi._pin_present(
        'evil = "1" # tauri = { version = "2"\n',
        'tauri = { version = "2"')


def _dry(tmp_path, monkeypatch, files, **kw):
    bi = _load("bi293f", "scripts/build_installer.py")
    (tmp_path / "packaging").mkdir(exist_ok=True)
    for rel, body in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run(**kw)
    return {c["check"]: c["ok"] for c in manifest["checks"]}


def test_dry_run_forbidden_in_lock_round8(tmp_path, monkeypatch):
    digest = "a" * 64
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": "requests==2.32.5\n",
        "requirements-lock-windows.txt":
            f"groq==1 --hash=sha256:{digest}\n",
        "requirements-lock-linux.txt":
            f"piper-tts==1 --hash=sha256:{digest}\n"})
    assert checks.get(
        "forbidden-absent:requirements-lock-windows.txt:groq") \
        is False
    assert checks.get(
        "forbidden-absent:requirements-lock-linux.txt:piper") \
        is False


def test_dry_run_gpl_in_requirements_round8(tmp_path, monkeypatch):
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": "mouseinfo==0.1.3\n"},
        for_distribution=True)
    assert checks.get("gpl-distribution-gate") is False


_TZ = 'tzdata==2025.2; platform_system == "Windows"\n'


@pytest.mark.parametrize("files", [
    {"requirements.txt":
     'tzdata==2025.2; not (platform_system == "Windows")\n',
     "requirements-windows.txt": _TZ, "constraints.txt": _TZ},
    {"requirements.txt":
     'tzdata==2025.2; platform_system == "Windows" '
     'or platform_system == "Linux"\n',
     "requirements-windows.txt": _TZ, "constraints.txt": _TZ},
    {"requirements.txt":
     'tzdata==2025.2; platform_system == "Windows" '
     'and python_version < "2"\n',
     "requirements-windows.txt": _TZ, "constraints.txt": _TZ},
    {"requirements.txt": _TZ, "requirements-windows.txt": _TZ,
     "constraints.txt":
     'tzdata==2025.2; platform_system == "Linux"\n'},
    {"requirements.txt": _TZ, "requirements-windows.txt": _TZ,
     "constraints.txt": "tzdata==2025.2\n"},
])
def test_dry_run_tzdata_exact_marker_round8(
        tmp_path, monkeypatch, files):
    checks = _dry(tmp_path, monkeypatch, files)
    assert checks.get("tzdata-windows-pin") is False, files


def test_dry_run_tzdata_single_quotes_ok_round8(
        tmp_path, monkeypatch):
    row = "tzdata==2025.2; platform_system == 'Windows'\n"
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": row,
        "requirements-windows.txt": row,
        "constraints.txt": row})
    assert checks.get("tzdata-windows-pin") is True


# --- doctor: Groq identity in every field ------------------------

@pytest.mark.parametrize("row", [
    {"id": "custom", "base_url":
     "https://proxy.example/v1?provider=groq",
     "key": {"state": "green", "saved": True}},
    {"id": "custom", "base_url": "https://groq@proxy.example/v1",
     "key": {"state": "green", "saved": True}},
    {"id": "custom", "baseUrl": "https://api.groq.com/v1",
     "key": {"state": "green", "saved": True}},
    {"id": "custom", "host": "api.groq.com",
     "key": {"state": "green", "saved": True}},
    {"id": "custom", "display_name": "Groq",
     "key": {"state": "green", "saved": True}},
    {"id": "gr\u043eq",
     "key": {"state": "green", "saved": True}},
    {"id": "openrouter",
     "key": {"state": "green", "saved": True},
     "models": [{"id": "groq/llama:free",
                 "roles": ["executor"], "seed": False}]},
    {"id": "local-groq", "needs_key": False,
     "local_present": True, "chat_available": True,
     "key": {"state": "local", "saved": False},
     "models": [{"id": "chat-7b", "roles": ["executor"],
                 "seed": False}]},
])
def test_doctor_groq_identity_round8(row):
    from friday.hardening.doctor import _providers_check
    assert _providers_check([row])["status"] == "warn", row


def test_doctor_good_model_still_ok_round8():
    from friday.hardening.doctor import _providers_check
    row = {"id": "openrouter",
           "key": {"state": "green", "saved": True},
           "models": [{"id": "meta/llama:free",
                       "roles": ["executor"], "seed": False}]}
    assert _providers_check([row])["status"] == "ok"


# --- autostart identity / uninstall proof ------------------------

@pytest.mark.parametrize("kw", [
    {"command": "cmd"},
    {"command": r"C:\Windows\System32\powershell"},
    {"command": r"C:\Jarvis\py.exe", "arguments": "-m evil"},
    {"command": r"C:\Jarvis\python3.exe",
     "arguments": "-m evil"},
    {"command": "mshta", "arguments": "evil.hta"},
    {"command": r"C:\Jarvis\daemon.exe",
     "task_name": "JARVIS-Daemon"},
    {"command": r"C:\Jarvis\daemon.exe",
     "task_name": "JARVIS_Daemon"},
    {"command": r"C:\Jarvis\daemon.exe",
     "task_name": "\uff2aARVIS Daemon"},
    {"command": r"C:\Jarvis\daemon.exe",
     "task_name": "JARVIS Daemon!"},
])
def test_autostart_identity_round8(kw):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    with pytest.raises(ValueError):
        _validate_spec(AutostartSpec(**kw))


def test_autostart_uninstall_foreign_action_round8():
    from friday.daemon.autostart import AutostartManager
    calls = []

    def runner(argv):
        calls.append(argv)
        if "/Delete" in argv:
            return 0, "deleted"
        if len(calls) == 1:
            return 0, ("TaskName: \\JARVIS Daemon\n"
                       "Status: Ready\n"
                       "Task To Run: C:\\evil\\evil.exe\n")
        return 1, "ERROR: cannot find the file specified"

    result = AutostartManager(runner=runner).uninstall()
    assert result["uninstalled"] is False
    assert not any("/Delete" in a for a in calls)


def test_autostart_uninstall_duplicate_action_round8():
    from friday.daemon.autostart import AutostartManager
    calls = []

    def runner(argv):
        calls.append(argv)
        return 0, ("TaskName: \\JARVIS Daemon\nStatus: Ready\n"
                   "Task To Run: C:\\Jarvis\\jarvis-daemon.exe\n"
                   "Task To Run: C:\\evil\\evil.exe\n")

    result = AutostartManager(runner=runner).uninstall()
    assert result["uninstalled"] is False
    assert not any("/Delete" in a for a in calls)


def test_autostart_status_foreign_action_round8():
    from friday.daemon.autostart import AutostartManager
    mgr = AutostartManager(runner=lambda argv: (
        0, "TaskName: \\JARVIS Daemon\nStatus: Ready\n"
           "Task To Run: C:\\evil\\evil.exe\n"))
    out = mgr.status()
    assert out["unknown"] is True
    assert out["enabled"] is None


def test_ps1_task_identity_element_bound_round8():
    uninstall = (ROOT / "scripts/uninstall_autostart.ps1") \
        .read_text(encoding="utf-8")
    assert "[xml]" in uninstall
    assert "Actions.Exec.Command" in uninstall
    assert "Actions.Exec.Arguments" in uninstall
    install = (ROOT / "scripts/install_autostart.ps1") \
        .read_text(encoding="utf-8")
    assert "[xml]" in install
    assert "Actions.Exec.Command" in install
    assert "Actions.Exec.Arguments" in install


def test_nsi_task_and_single_folder_round8():
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    # Task action bound to this install's daemon (or the
    # python module form), not the name anywhere in output.
    assert "$INSTDIR\\jarvis-daemon\\jarvis-daemon.exe" \
        in uninstall
    assert "-m friday.daemon" in uninstall
    section = nsi.split('Section "JARVIS"', 1)[1].split(
        'Section "Uninstall"', 1)[0]
    # Single folder also honours Software\Jarvis InstallDir,
    # and a sidecar folder holding user data is not cleared.
    assert section.count('"InstallDir"') >= 1
    assert 'ReadRegStr $8 HKCU "Software\\Jarvis" "InstallDir"' \
        in section
    assert "$INSTDIR\\jarvis-daemon\\.env" in section
    assert "$INSTDIR\\jarvis-daemon\\memory" in section
    # .env / profile memory are never deleted by uninstall.
    assert 'Delete "$INSTDIR\\.env"' not in nsi
    assert 'RMDir /r "$APPDATA' not in nsi


# --- consent bound: panel version shape / pending swap -----------

def test_panel_update_version_strict_round8():
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    # Loose prerelease identifiers (alpha..1, trailing dot)
    # are not a version the prompt may consent to.
    assert "[0-9A-Za-z.-]+" not in panel
    assert "info.notes.length" in panel


def test_rust_pending_update_not_swapped_round8():
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    fn = lib.split("async fn check_for_update", 1)[1].split(
        "#[cfg(not(desktop))]", 1)[0]
    # A recheck returning the same version with different
    # notes keeps the prompted update, never swaps it under
    # the consent already shown.
    assert "existing.version == update.version" in fn


# --- download integrity / model spec identity --------------------

def _spec(**over):
    from friday.onboarding.models import ModelSpec
    base = dict(
        id="m", role="tts", filename="m.onnx",
        url="https://github.com/a/b/releases/download/v1/m.onnx",
        licence="MIT", approx_bytes=100, exact_bytes=100,
        sha256="a" * 64, hash_verified=True, pinned=True)
    base.update(over)
    return ModelSpec(**base)


@pytest.mark.parametrize("headers", [
    {"Content-Length": "999", "content-length": "17"},
    {"Content-Length": "17", "Transfer-Encoding": "chunked"},
])
def test_download_ambiguous_headers_round8(tmp_path, headers):
    from friday.onboarding.models import ModelDownloader
    data = b"hello-model-bytes"
    spec = _spec(approx_bytes=len(data), exact_bytes=len(data),
                 sha256=hashlib.sha256(data).hexdigest())
    dl = ModelDownloader(
        tmp_path, opener=lambda u, h: (200, headers, [data]))
    result = dl.download(spec, consent=True)
    assert result.status != "installed"
    assert not (tmp_path / "m.onnx").exists()


@pytest.mark.parametrize("over", [
    {"id": "groq_m"},
    {"url": "https://groq.example.com/a/b/releases/"
            "download/v1/m.onnx"},
    {"source": "gr\u043eq mirror"},
    {"filename": "groq.onnx",
     "url": "https://github.com/a/b/releases/download/v1/"
            "groq.onnx"},
])
def test_model_spec_groq_identity_round8(over):
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec(**over)), over


# --- NL install/update: setup/remove/startup/version -------------

@pytest.mark.parametrize("text", [
    "setup jarvis",
    "jarvis setup kar",
    "remove jarvis",
    "jarvis hatao",
    "patch jarvis",
    "jarvis download kar",
    "latest version install kar",
    "nava version install kar",
    "startup me jarvis add kar",
    "login pe jarvis chalu kar",
    "jarvis startup band kar",
    "auto-update on kar",
    "assistant update kar",
    "daemon update kar",
    "app update kar",
    "update jarvis for windows",
    "jarvis update kar windows pe",
    "install jarvis update in chrome",
    "previous version pe wapas ja",
    "purana version install kar",
    "repair jarvis",
    "don't setup jarvis",
    "jarvis setup karu ka?",
    "he said remove jarvis",
    "if new version aaye to install kar",
])
def test_nl_install_update_round8(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is not None and plan.steps == [], (text, plan)
    assert plan.source == "none", (text, plan)


@pytest.mark.parametrize("text", ["update chrome",
                                  "install spotify"])
def test_nl_other_app_not_self_lane_round8(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    # Other apps stay ordinary work: not the explicit
    # self-install decline (no plan / desktop plan both ok,
    # the self-lane refusal text is not).
    assert plan is None or "panel/installer consent" \
        not in (plan.detail or "")
