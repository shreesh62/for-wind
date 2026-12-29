"""crazy310 installer/updater round9 holdouts (static/fake only).

Beyond crazy293/276, probed red at base 5e5f51c4:
bundle.windows could omit
allowDowngrades/webviewInstallMode (Tauri defaults then
decide), notes announcing
snapshot/insider/testing/experimental/development or
hyphenated channel builds passed; supply scan silently
dropped homoglyph/unparseable requirement lines, the
forbidden check missed pv-porcupine spelling, restrictive
licence tails (educational-only, no-resale, proprietary
software, shareware, separate commercial licence) passed,
a pin named inside a string/comment counted, and tzdata
only had to agree with itself, not be the 2025.2 Windows
pin; doctor counted green Groq rows naming Groq only in
provider_id/slug/vendor/api_url/domain/origin/website/
title/brand or in a model's name/provider field or a
models dict key; autostart allowed
LOLBin launchers (wsl/bash/curl/schtasks/reg/net/sc/
wmic/certutil/bitsadmin/powershell_ise/wt) and a Task To
Run action merely containing jarvis-daemon.exe as a
substring/argument; a Rust recheck returning the same
version with different notes returned the NEW notes for
the prompt while keeping the OLD pending update, and the
panel silently truncated consent notes at 200 chars and
stripped bidi instead of refusing; NL naya-version/khud/
apne-aap/self/Devanagari/apdet/instaal/daal-do/lao/
badhao/rollback-kar/auto-start phrases fell through
unplanned; NSIS partial-upgrade aborts claimed nothing
was changed/registered without saying there is no
rollback and a rerun finishes it.
No network, no real install, voice off, T21 gated.
Owner blockers stay blockers: updater pubkey placeholder
(structure validated, no keypair invented), Cargo.lock
missing, NSIS static-only (no makensis/PC proof here).
"""
from __future__ import annotations

import base64
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GOOD_URL = ("https://github.com/shreesh62/for-wind/releases/"
            "download/v0.2.0/Jarvis-Setup.exe")
GOOD_EP = ("https://github.com/shreesh62/for-wind/releases/"
           "latest/download/latest.json")


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sig(file="Jarvis-Setup.exe", ts="1767225600"):
    blob = base64.b64encode(b"Ed" + b"\x00" * 8 + b"\x01" * 64)
    glob = base64.b64encode(b"\x02" * 64)
    text = ("untrusted comment: signature from tauri key\n"
            f"{blob.decode()}\n"
            f"trusted comment: timestamp:{ts}\tfile:{file}\n"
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


# --- shell identity: exact endpoint, explicit bundle modes ------

@pytest.mark.parametrize("ep", [
    "https://github.com/shreesh62/for-wind/releases/latest/"
    "download/latest.json/",
    "https://github.com/shreesh62/for-wind/releases/latest/"
    "download/Latest.json",
    "https://GitHub.com/shreesh62/for-wind/releases/latest/"
    "download/latest.json",
])
def test_endpoint_exact_shape_round9(ep):
    conf = _conf()
    conf["plugins"]["updater"]["endpoints"] = [ep]
    assert any("endpoint" in p for p in _hard(conf)), ep


@pytest.mark.parametrize("mutate", [
    lambda c: c["bundle"]["windows"].pop("allowDowngrades", None),
    lambda c: c["bundle"]["windows"].pop(
        "webviewInstallMode", None),
    lambda c: c["bundle"]["windows"].update(
        webviewInstallMode={"type": "downloadBootstrapper"}),
    lambda c: c["bundle"]["windows"].update(
        allowDowngrades=True),
])
def test_bundle_windows_explicit_modes_round9(mutate):
    conf = _conf()
    mutate(conf)
    assert _hard(conf), mutate


def test_shipped_conf_clean_round9():
    conf = _conf()
    assert conf["plugins"]["updater"]["endpoints"] == [GOOD_EP]
    assert conf["bundle"]["windows"]["allowDowngrades"] is False
    assert conf["bundle"]["windows"]["webviewInstallMode"] == {
        "type": "skip"}
    assert _hard(conf) == []


# --- manifest channel: latest alias, notes -----------------------

def test_manifest_latest_alias_refused_round9():
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["url"] = (
        "https://github.com/shreesh62/for-wind/releases/"
        "latest/download/Jarvis-Setup.exe")
    assert validate_latest_json(m)


def test_manifest_good_still_clean_round9():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest()) == []


@pytest.mark.parametrize("notes", [
    "snapshot build", "insider build", "testing channel",
    "experimental build", "development build",
    "beta-testing fixes", "pre-release fixes",
    "release-candidate fixes", "early-access build",
    "insider preview", "nightly snapshot",
    "beta version", "canary update", "preview version",
    "roll back to the old build",
    "return to the previous build",
    "restore the previous version",
    "installs an older build",
])
def test_manifest_notes_channel_round9(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes)), notes


@pytest.mark.parametrize("notes", [
    "fixes", "preview feature fixes", "canary detection fixes",
    "reverts a crash", "rolled back a bad change",
    "stable channel", "downgrade protection is on",
])
def test_manifest_notes_neighbours_round9(notes):
    from friday.shell.validate import validate_latest_json
    # Downgrade-protection wording was already refused in
    # round8 and stays refused; the rest are plain fixes.
    if "downgrade" in notes:
        assert validate_latest_json(_manifest(notes=notes))
    else:
        assert validate_latest_json(
            _manifest(notes=notes)) == [], notes


def test_generator_exact_url_still_round9():
    mlj = _load("mlj310", "scripts/make_latest_json.py")
    ok = mlj.build_manifest(version="0.2.0", url=GOOD_URL,
                            signature=_sig())
    assert ok["platforms"]["windows-x86_64"]["url"] == GOOD_URL
    with pytest.raises(ValueError):
        mlj.build_manifest(
            version="0.2.0",
            url=GOOD_URL.replace(
                "releases/download/v0.2.0", "blob/main"),
            signature=_sig())


# --- supply: unscanned lines, forbidden spelling, licence, pin --

@pytest.mark.parametrize("line", [
    "gr\u043eq==1.0\n", "!!!\n", "@groq\n",
    "pkg == \n", "\u0433roq==1.0\n",
])
def test_requirement_unscanned_line_round9(line):
    bi = _load("bi310", "scripts/build_installer.py")
    names = bi._requirement_names(line)
    assert "__unscanned_requirement_line__" in names \
        or "__unpinned_requirement__" in names, line


@pytest.mark.parametrize("line", [
    "requests==2.32.5\n", "# groq comment\n", "\n",
    "tzdata==2025.2; platform_system == \"Windows\"\n",
])
def test_requirement_good_neighbours_round9(line):
    bi = _load("bi310b", "scripts/build_installer.py")
    names = bi._requirement_names(line)
    assert "__unscanned_requirement_line__" not in names, line
    assert "__unpinned_requirement__" not in names, line


def _dry(tmp_path, monkeypatch, files, **kw):
    bi = _load("bi310c", "scripts/build_installer.py")
    (tmp_path / "packaging").mkdir(exist_ok=True)
    for rel, body in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run(**kw)
    return {c["check"]: c["ok"] for c in manifest["checks"]}


def test_dry_run_forbidden_spelling_round9(tmp_path, monkeypatch):
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": "pv-porcupine==1.0\n"
                            "edgetts==1.0\n"})
    assert checks.get(
        "forbidden-absent:requirements.txt:pvporcupine") is False
    assert checks.get(
        "forbidden-absent:requirements.txt:edge-tts") is False


@pytest.mark.parametrize("tail", [
    "Educational use only", "No resale", "May not be sold",
    "Proprietary software", "Confidential and proprietary",
    "Shareware", "Freeware", "For evaluation purposes only",
    "Internal distribution only",
    "Separate commercial licence available",
    "Contact us for commercial licensing",
    "Sublicensing prohibited", "No reverse engineering",
    "Source code may not be redistributed",
    "Licensed under the MIT license",
    "Dual licensed under GPL", "AGPL-3.0",
    "Not open source", "Closed source",
])
def test_licence_restrictive_tail_round9(tail):
    bi = _load("bi310d", "scripts/build_installer.py")
    assert bi._licence_problems(
        "Apache License\nVersion 2.0, January 2004\n" + tail), tail


def test_licence_shipped_clean_round9():
    bi = _load("bi310e", "scripts/build_installer.py")
    assert bi._licence_problems(
        (ROOT / "LICENSE").read_text(encoding="utf-8")) == []


def test_pin_present_anchored_round9():
    bi = _load("bi310f", "scripts/build_installer.py")
    assert not bi._pin_present(
        "x = 'tauri = { version = \"2\"'\n",
        'tauri = { version = "2"')
    assert not bi._pin_present(
        '// "@tauri-apps/cli": "^2.0.0"\n',
        '"@tauri-apps/cli": "^2.0.0"')
    assert bi._pin_present(
        'tauri = { version = "2", features = [] }\n',
        'tauri = { version = "2"')
    assert bi._pin_present(
        '    "@tauri-apps/cli": "^2.0.0",\n',
        '"@tauri-apps/cli": "^2.0.0"')


_TZ = 'tzdata==2025.2; platform_system == "Windows"\n'


@pytest.mark.parametrize("version", ["2024.1", "2025.1",
                                     "9999.1", "2025.2.1"])
def test_dry_run_tzdata_exact_version_round9(
        tmp_path, monkeypatch, version):
    row = (f'tzdata=={version}; '
           'platform_system == "Windows"\n')
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": row,
        "requirements-windows.txt": row,
        "constraints.txt": row})
    assert checks.get("tzdata-windows-pin") is False, version


def test_dry_run_tzdata_2025_2_ok_round9(tmp_path, monkeypatch):
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": _TZ,
        "requirements-windows.txt": _TZ,
        "constraints.txt": _TZ})
    assert checks.get("tzdata-windows-pin") is True
    for rel in ("requirements.txt", "requirements-windows.txt",
                "constraints.txt"):
        assert _TZ.strip() in (ROOT / rel).read_text(
            encoding="utf-8")


# --- doctor: Groq identity in every field ------------------------

def _row(**kw):
    row = {"id": "custom",
           "key": {"state": "green", "saved": True},
           "models": [{"id": "meta/llama:free",
                       "roles": ["executor"], "seed": False}]}
    row.update(kw)
    return row


@pytest.mark.parametrize("row", [
    _row(provider_id="groq"), _row(slug="groq"),
    _row(vendor="Groq"), _row(api_url="https://api.groq.com/v1"),
    _row(apiUrl="https://api.groq.com/v1"),
    _row(domain="groq.com"), _row(origin="https://groq.com"),
    _row(website="https://groq.com"), _row(title="Groq"),
    _row(brand="Groq"), _row(company="Groq"),
    _row(models=[{"id": "llama:free", "name": "groq llama",
                  "roles": ["executor"], "seed": False}]),
    _row(models=[{"id": "llama:free", "provider": "groq",
                  "roles": ["executor"], "seed": False}]),
    _row(models={"groq/llama:free": {"roles": ["executor"]}}),
])
def test_doctor_groq_identity_round9(row):
    from friday.hardening.doctor import _providers_check
    assert _providers_check([row])["status"] == "warn", row


def test_doctor_good_still_ok_round9():
    from friday.hardening.doctor import _providers_check
    assert _providers_check(
        [_row(id="openrouter")])["status"] == "ok"


# --- autostart identity ------------------------------------------

@pytest.mark.parametrize("kw", [
    {"command": r"C:\Windows\System32\wsl.exe",
     "arguments": "-e evil"},
    {"command": r"C:\Windows\System32\bash.exe"},
    {"command": r"C:\Windows\System32\curl.exe",
     "arguments": "https://evil.example/x"},
    {"command": r"C:\Windows\System32\schtasks.exe",
     "arguments": "/Create /TN evil"},
    {"command": r"C:\Windows\System32\reg.exe"},
    {"command": r"C:\Windows\System32\net.exe"},
    {"command": r"C:\Windows\System32\sc.exe"},
    {"command": r"C:\Windows\System32\wmic.exe"},
    {"command": r"C:\Windows\System32\certutil.exe"},
    {"command": r"C:\Windows\System32\bitsadmin.exe"},
    {"command": r"C:\Windows\System32\WindowsPowerShell"
                r"\v1.0\powershell_ise.exe"},
    {"command": "wt.exe"},
    {"command": "wsl"},
])
def test_autostart_identity_round9(kw):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    with pytest.raises(ValueError):
        _validate_spec(AutostartSpec(**kw))


@pytest.mark.parametrize("kw", [
    {"command": r"C:\Jarvis\jarvis-daemon.exe",
     "arguments": "run"},
    {"command": r"C:\Jarvis\pythonw.exe",
     "arguments": "-m friday.daemon run"},
    {"command": r"C:\Jarvis\daemon.exe"},
])
def test_autostart_good_still_ok_round9(kw):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    _validate_spec(AutostartSpec(**kw))


@pytest.mark.parametrize("action", [
    r"C:\evil\jarvis-daemon.exe.evil",
    r"C:\evil\notjarvis-daemon.exe",
    r"C:\evil\evil.exe jarvis-daemon.exe",
    r"C:\evil\evil.exe -m friday.daemon",
    r"evil.exe C:\Jarvis\jarvis-daemon.exe",
])
def test_autostart_action_exact_round9(action):
    from friday.daemon.autostart import _action_is_daemon
    assert _action_is_daemon(action) is False, action


@pytest.mark.parametrize("action", [
    r"C:\Jarvis\jarvis-daemon\jarvis-daemon.exe run",
    r'"C:\Jarvis\jarvis-daemon.exe" run',
    r"C:\Jarvis\pythonw.exe -m friday.daemon run",
    r"C:\Jarvis\JARVIS-DAEMON.EXE run",
])
def test_autostart_action_good_round9(action):
    from friday.daemon.autostart import _action_is_daemon
    assert _action_is_daemon(action) is True, action


def test_autostart_uninstall_substring_action_round9():
    from friday.daemon.autostart import AutostartManager
    calls = []

    def runner(argv):
        calls.append(argv)
        return 0, ("TaskName: \\JARVIS Daemon\nStatus: Ready\n"
                   "Task To Run: C:\\evil\\evil.exe "
                   "jarvis-daemon.exe\n")

    result = AutostartManager(runner=runner).uninstall()
    assert result["uninstalled"] is False
    assert not any("/Delete" in a for a in calls)


# --- consent bound: prompt notes are the pending update's --------

def test_rust_prompt_notes_bound_round9():
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    fn = lib.split("async fn check_for_update", 1)[1].split(
        "#[cfg(not(desktop))]", 1)[0]
    # Keeping the prompted pending update must also return
    # ITS notes, never the recheck's new notes for the old
    # pending install.
    assert "existing.body" in fn or "existing.version" in fn \
        and "info" in fn.split("keep_prompted", 1)[1]
    assert "notes: update.body" not in fn.split(
        "keep_prompted", 1)[0].split("Some(update)", 1)[1] \
        or "existing.body" in fn


def test_panel_notes_not_silently_truncated_round9():
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    # Consent notes are shown whole (bounded at the 10000
    # malformed cap) or refused for bidi/invisible text;
    # never silently cut to 200 chars or stripped clean.
    assert "plain(info.notes, 200)" not in panel
    assert "info.notes.length" in panel


# --- NSIS partial-upgrade wording (static only) ------------------

def test_nsi_partial_upgrade_wording_round9():
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    section = nsi.split('Section "JARVIS"', 1)[1].split(
        'Section "Uninstall"', 1)[0]
    # A failure after the shell/sidecar write is a partial
    # upgrade with no rollback: the abort must say so and
    # that rerunning finishes it, not imply nothing changed.
    assert "no rollback" in section.lower()
    assert "partial" in section.lower()
    assert "run this installer again" in section.lower()


# --- model spec Groq in extract fields ---------------------------

def test_model_spec_groq_extract_round9():
    from friday.onboarding.models import ModelSpec, _spec_error
    spec = ModelSpec(
        id="m", role="stt_binary", filename="m.zip",
        url="https://github.com/a/b/releases/download/v1/m.zip",
        licence="MIT", approx_bytes=100, exact_bytes=100,
        sha256="a" * 64, hash_verified=True, pinned=True,
        extract_to="groq-bin", required_member="groq-bin/m.exe")
    assert _spec_error(spec)


# --- NL install/update inert -------------------------------------

@pytest.mark.parametrize("text", [
    "naya version lao",
    "jarvis ka naya version daal do",
    "khud ko update kar",
    "apne aap ko update kar",
    "self update kar",
    "koi update hai kya",
    "jarvis ka version badhao",
    "purane version par le jao",
    "rollback kar do",
    "downgrade kar do",
    "जार्विस अपडेट कर",
    "जार्विस इन्स्टॉल कर",
    "jarvis apdet kar",
    "jarvis instaal kar",
    "computer chalu hote hi jarvis khulna chahiye",
    "har baar jarvis apne aap chalu ho",
    "jarvis phir se daal do",
    "latest jarvis daal do",
    "jarvis ka latest wala lao",
    "naya update aaya to batao",
    "auto start band kar",
    "jarvis auto start on kar",
])
def test_nl_install_update_round9(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is not None and plan.steps == [], (text, plan)
    assert plan.source == "none", (text, plan)


@pytest.mark.parametrize("text", [
    "chrome ka naya version install kar",
    "spotify update kar",
    "document update kar",
])
def test_nl_other_app_not_self_lane_round9(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is None or "panel/installer consent" \
        not in (plan.rationale or "")
