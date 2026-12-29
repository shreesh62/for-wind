"""crazy328 installer/updater round10 holdouts (static/fake only).

Beyond crazy310/293, probed red at base 207d5151:
the dry run never checked the NSIS bundle identity lines
(RequestExecutionLevel admin, a renamed Name/OutFile/
InstallDir/OriginalFilename or non-Unicode script beside
the right version markers passed); manifest notes
announcing dogfood/internal/private/rc builds, a bare
beta/nightly/canary/alpha/preview, or a previous/older/
earlier/prior release/version/build passed the stable
channel; supply licence scan missed Greek homoglyphs and
restrictive tails (do-not-use-commercially, forbidden
redistribution/copying/distribution/sublicense/reverse-
engineering/decompilation, licence-fee/subscription/
purchase, not-for-resale, trial/demo-only), and a second
tzdata row spelled TZDATA or with extras beside the exact
2025.2 Windows pin was invisible to the tzdata check;
doctor counted green Groq rows naming Groq only in
publisher/owner/organization/provider_name/service/
platform/backend/gateway/source/developer/maker/channel,
nested meta/config identity, a models-dict value's
provider, or a model's slug/owner/served_by; autostart
allowed more LOLBin/browser/editor hosts (mmc/netsh/
regedit/eventvwr/openwith/makecab/expand/extrac32/
findstr/finger/fsutil/vssadmin/wbadmin/bcdedit/diskpart/
at/runas/mavinject/dfsvc/aspnet_compiler/jsc/vbc/tracker/
sqlps/msedge/chrome/firefox/notepad/calc) and a bare
python/py/pythonw logon task with no -m friday.daemon;
the panel kept a stale pendingUpdateVersion across
check-failure/consent-withdrawn/malformed branches and
its notes invisible-char refusal missed soft-hyphen/
combining-grapheme-joiner/arabic-letter-mark/mongolian-
vowel-separator/variation-selector/tag characters; NL
lagao/vadhav/apply/fetch/grab/installer-chalao/beta-
version/navin-update/windows-chalu-jarvis phrases fell
through unplanned (installer/setup chalao even planned
desktop steps); NSIS .env/memory aborts after the shell
write claimed "Nothing was changed", and the registry/
uninstall partial aborts never said partial/no-rollback.
No network, no real install, voice off, T21 gated.
Owner blockers stay blockers: updater pubkey placeholder
(structure validated, no keypair invented), Cargo.lock
missing, unsigned installer, GPL distribution gate, NSIS
static-only (no makensis/PC proof here).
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


def _dry(tmp_path, monkeypatch, files, **kw):
    bi = _load("bi328", "scripts/build_installer.py")
    (tmp_path / "packaging").mkdir(exist_ok=True)
    for rel, body in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run(**kw)
    return {c["check"]: c["ok"] for c in manifest["checks"]}


# --- bundle identity: NSIS identity lines in the dry run --------

def test_nsi_identity_shipped_ok_round10(tmp_path, monkeypatch):
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    checks = _dry(tmp_path, monkeypatch,
                  {"packaging/installer.nsi": nsi})
    assert checks.get("installer-nsi:identity") is True


@pytest.mark.parametrize("old,new", [
    ("RequestExecutionLevel user",
     "RequestExecutionLevel admin"),
    ("RequestExecutionLevel user",
     "RequestExecutionLevel highest"),
    ('Name "JARVIS"', 'Name "Jarvis Setup"'),
    ('OutFile "..\\Jarvis-Setup.exe"',
     'OutFile "..\\Setup.exe"'),
    ('InstallDir "$LOCALAPPDATA\\Programs\\Jarvis"',
     'InstallDir "$PROGRAMFILES\\Jarvis"'),
    ('InstallDirRegKey HKCU "Software\\Jarvis" "InstallDir"',
     'InstallDirRegKey HKLM "Software\\Jarvis" "InstallDir"'),
    ('VIAddVersionKey "OriginalFilename" "Jarvis-Setup.exe"',
     'VIAddVersionKey "OriginalFilename" "Setup.exe"'),
    ('VIAddVersionKey "ProductName" "JARVIS"',
     'VIAddVersionKey "ProductName" "Assistant"'),
    ("Unicode True", "Unicode False"),
])
def test_nsi_identity_mutation_round10(
        tmp_path, monkeypatch, old, new):
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    assert old in nsi
    checks = _dry(tmp_path, monkeypatch, {
        "packaging/installer.nsi": nsi.replace(old, new, 1)})
    assert checks.get("installer-nsi:identity") is False, new


def test_shipped_conf_identity_clean_round10():
    conf = json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))
    assert conf["plugins"]["updater"]["endpoints"] == [GOOD_EP]
    assert conf["bundle"]["windows"]["allowDowngrades"] is False
    assert conf["bundle"]["windows"]["webviewInstallMode"] == {
        "type": "skip"}


# --- manifest channel: notes -------------------------------------

@pytest.mark.parametrize("notes", [
    "dogfood build", "internal build", "private build",
    "rc build", "rc1 build", "internal release",
    "dogfood release", "private channel",
    "beta", "nightly", "canary", "alpha", "preview",
    "beta.", "nightly build 42",
    "previous release", "older release",
    "earlier version", "earlier build", "prior version",
    "prior release", "go back to the older release",
    "reinstall the previous release",
    "restore the older release",
    "fixes in this dogfood build",
])
def test_manifest_notes_channel_round10(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes)), notes


@pytest.mark.parametrize("notes", [
    "fixes", "stable release", "internal fixes",
    "private data fixes", "preview feature fixes",
    "fixes a beta crash", "canary detection fixes",
    "reverts a crash", "rolled back a bad change",
])
def test_manifest_notes_neighbours_round10(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(
        _manifest(notes=notes)) == [], notes


def test_manifest_good_still_clean_round10():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest()) == []


# --- supply: licence homoglyph/tails, tzdata exact ---------------

@pytest.mark.parametrize("tail", [
    "Pr\u03bfprietary software", "Sharew\u03b1re",
    "Do not use commercially",
    "Commercial use is forbidden",
    "Redistribution is forbidden", "No copying",
    "Copying prohibited", "You may not distribute",
    "May not sublicense", "Sublicense prohibited",
    "You may not reverse engineer",
    "Decompilation prohibited", "No decompilation",
    "Disassembly prohibited", "Licence fee required",
    "License fee required", "Subscription required",
    "You must purchase a licence", "Not for resale",
    "Resale prohibited", "Use is limited to evaluation",
    "Trial use only", "Demo version only",
    "Distribution is not permitted",
    "Commercial use is not permitted",
])
def test_licence_restrictive_tail_round10(tail):
    bi = _load("bi328b", "scripts/build_installer.py")
    assert bi._licence_problems(
        "Apache License\nVersion 2.0, January 2004\n" + tail), tail


def test_licence_shipped_clean_round10():
    bi = _load("bi328c", "scripts/build_installer.py")
    assert bi._licence_problems(
        (ROOT / "LICENSE").read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("line", [
    "gr\u03bfq==1.0\n", "gro\u0301q==1.0\n",
    "\u0433roq==1.0\n",
])
def test_requirement_homoglyph_unscanned_round10(line):
    bi = _load("bi328d", "scripts/build_installer.py")
    names = bi._requirement_names(line)
    assert "__unscanned_requirement_line__" in names \
        or "__unpinned_requirement__" in names, line


_TZ = 'tzdata==2025.2; platform_system == "Windows"\n'


@pytest.mark.parametrize("extra", [
    'TZDATA==2024.1; platform_system == "Windows"\n',
    'tzdata[extra]==2024.1; platform_system == "Windows"\n',
    'TzData==2025.2\n',
    'tzdata == 2024.1; platform_system == "Windows"\n',
])
def test_dry_run_tzdata_second_row_round10(
        tmp_path, monkeypatch, extra):
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": _TZ + extra,
        "requirements-windows.txt": _TZ,
        "constraints.txt": _TZ})
    assert checks.get("tzdata-windows-pin") is False, extra


def test_dry_run_tzdata_exact_ok_round10(tmp_path, monkeypatch):
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": _TZ,
        "requirements-windows.txt": _TZ,
        "constraints.txt": _TZ})
    assert checks.get("tzdata-windows-pin") is True


# --- doctor: Groq identity in every field ------------------------

def _row(**kw):
    row = {"id": "custom",
           "key": {"state": "green", "saved": True},
           "models": [{"id": "meta/llama:free",
                       "roles": ["executor"], "seed": False}]}
    row.update(kw)
    return row


@pytest.mark.parametrize("row", [
    _row(publisher="groq"), _row(owner="Groq"),
    _row(organization="groq"), _row(organisation="groq"),
    _row(provider_name="groq"), _row(service="groq"),
    _row(platform="groq"), _row(backend="groq"),
    _row(gateway="groq"), _row(source="groq"),
    _row(developer="groq"), _row(maker="groq"),
    _row(channel="groq"),
    _row(meta={"provider": "groq"}),
    _row(config={"base_url": "https://api.groq.com/v1"}),
    _row(models={"llama:free": {
        "provider": "groq", "roles": ["executor"]}}),
    _row(models=[{"id": "llama:free", "slug": "groq",
                  "roles": ["executor"], "seed": False}]),
    _row(models=[{"id": "llama:free", "owner": "groq",
                  "roles": ["executor"], "seed": False}]),
    _row(models=[{"id": "llama:free", "served_by": "groq",
                  "roles": ["executor"], "seed": False}]),
    _row(models=[{"id": "llama:free", "publisher": "groq",
                  "roles": ["executor"], "seed": False}]),
])
def test_doctor_groq_identity_round10(row):
    from friday.hardening.doctor import _providers_check
    assert _providers_check([row])["status"] == "warn", row


def test_doctor_good_still_ok_round10():
    from friday.hardening.doctor import _providers_check
    assert _providers_check(
        [_row(id="openrouter", publisher="Meta")])["status"] \
        == "ok"


# --- autostart LOLBin identity -----------------------------------

@pytest.mark.parametrize("cmd", [
    "mmc.exe", "netsh.exe", "regedit.exe", "eventvwr.exe",
    "openwith.exe", "makecab.exe", "expand.exe",
    "extrac32.exe", "findstr.exe", "finger.exe",
    "fsutil.exe", "vssadmin.exe", "wbadmin.exe",
    "bcdedit.exe", "diskpart.exe", "at.exe", "runas.exe",
    "mavinject.exe", "dfsvc.exe", "aspnet_compiler.exe",
    "jsc.exe", "vbc.exe", "tracker.exe", "sqlps.exe",
    "msedge.exe", "chrome.exe", "firefox.exe",
    "notepad.exe", "calc.exe", "mmc", "netsh",
])
def test_autostart_lolbin_identity_round10(cmd):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    with pytest.raises(ValueError):
        _validate_spec(AutostartSpec(
            command="C:\\Windows\\System32\\" + cmd,
            arguments="evil"))


@pytest.mark.parametrize("cmd", [
    "pythonw.exe", "python.exe", "py.exe", "python3.exe",
])
def test_autostart_bare_python_round10(cmd):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    with pytest.raises(ValueError):
        _validate_spec(AutostartSpec(
            command="C:\\Jarvis\\" + cmd))


@pytest.mark.parametrize("kw", [
    {"command": r"C:\Jarvis\jarvis-daemon.exe",
     "arguments": "run"},
    {"command": r"C:\Jarvis\pythonw.exe",
     "arguments": "-m friday.daemon run"},
    {"command": r"C:\Jarvis\daemon.exe"},
])
def test_autostart_good_still_ok_round10(kw):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    _validate_spec(AutostartSpec(**kw))


def test_autostart_action_bare_python_round10():
    from friday.daemon.autostart import _action_is_daemon
    assert _action_is_daemon(
        r"C:\Jarvis\pythonw.exe") is False
    assert _action_is_daemon(
        r"C:\Jarvis\pythonw.exe -m friday.daemon run") is True


# --- consent bound: panel pending cleared, invisible notes ------

def test_panel_pending_cleared_on_failure_round10():
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    # Check failure, consent withdrawn during check and
    # malformed info each clear the prompted version: a
    # stale pending version must not survive a branch that
    # hid the Install button.
    assert panel.count("pendingUpdateVersion = null") >= 7
    for marker in ("Update check failed:",
                   "malformed update info"):
        branch = panel.split(marker, 1)[0].rsplit(
            "pendingUpdateVersion = null", 1)
        assert len(branch) == 2, marker


def test_panel_notes_invisible_refused_round10():
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    for esc in ("\\u00ad", "\\u034f", "\\u061c", "\\u180e",
                "\\ufe00", "\\udb40"):
        assert esc in panel, esc


# --- NSIS wording -------------------------------------------------

def test_nsi_partial_wording_round10():
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    section = nsi.split('Section "JARVIS"', 1)[1].split(
        'Section "Uninstall"', 1)[0]
    # .env/memory aborts happen after Jarvis.exe was
    # written: they must not claim nothing was changed.
    for marker in (".env inside the daemon folder",
                   "memory data inside"):
        abort = section.split(marker, 1)[1].split("\n", 1)[0]
        assert "Nothing was changed" not in abort, marker
        assert "partial" in abort.lower(), marker
        assert "no rollback" in abort.lower(), marker
    # Registry registration abort is a partial upgrade too.
    reg = section.split("could not register itself", 1)[1] \
        .split("\n", 1)[0]
    assert "partial" in reg.lower()
    assert "no rollback" in reg.lower()
    # Downgrade refusal is before any write: say so.
    down = section.split("refusing to downgrade", 1)[1] \
        .split("\n", 1)[0]
    assert "nothing was changed" in down.lower()


def test_nsi_uninstall_partial_wording_round10():
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    section = nsi.split('Section "Uninstall"', 1)[1]
    for marker in ("could not be deleted",
                   "could not remove its registry"):
        abort = section.split(marker, 1)[1].split("\n", 1)[0]
        assert "partial" in abort.lower(), marker
        assert "no rollback" in abort.lower(), marker


# --- NL install/update inert -------------------------------------

@pytest.mark.parametrize("text", [
    "jarvis lagao",
    "jarvis ko dobara lagao",
    "jarvis fresh lagao",
    "beta version daal do",
    "nightly build lagao",
    "apply the update",
    "update laga do",
    "naya build lagao",
    "jarvis ka installer chalao",
    "installer chalao",
    "setup chalao",
    "jarvis cha version vadhav",
    "navin update aala ka sang",
    "windows chalu jhala ki jarvis pan chalu",
    "pc suru jhala ki jarvis ughad",
    "jarvis ko purane wale pe le ja",
    "version purana wala lagao",
    "fetch the newest jarvis",
    "grab the update",
])
def test_nl_install_update_round10(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is not None and plan.steps == [], (text, plan)
    assert plan.source == "none", (text, plan)


@pytest.mark.parametrize("text", [
    "chrome update kar",
    "spotify ka naya version lagao",
    "document update kar",
    "gaana lagao",
])
def test_nl_other_app_not_self_lane_round10(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is None or "panel/installer consent" \
        not in (plan.rationale or "")
