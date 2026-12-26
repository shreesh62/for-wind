"""crazy346 installer/updater round11 holdouts (static/fake only).

Beyond crazy328/310, probed red at base a4588da5:
the NSIS dry-run identity missed SetShellVarContext
all, renamed FileDescription/CompanyName/
LegalCopyright/FileVersion/ProductVersion, a dropped
MUI_ABORTWARNING, renamed DisplayName/Publisher
registry identity, a weaker compressor, a renamed
section or shortcut, a licence page pointing at the
README, a non-English MUI language, a renamed
uninstall section/uninstaller, or unquoted/wrong
UninstallString/InstallLocation registry identity; notes announcing closed/open/public
beta, a beta/nightly program, channel: beta, an
old/former/legacy version, revert/undo/uninstall the
update, go back a version, or debug/staging/qa/test/
trunk/ci/unreleased/prototype/demo/trial/limited/edge/
rolling builds, or a bare insider/snapshot/experimental/
testing/pre-release/release-
candidate/early-access passed the stable channel, as did
C1 controls and filler/blank/object-replacement/line-
separator characters in consent notes; supply licence
scan missed commercial-purposes/rent/lease/transfer/
modification/derivative/benchmarking/decompile-verb/
activation/paid/purchase/fee/royalty/per-seat/trial-
period/demo-mode/nagware/hosting tails and Armenian
homoglyphs, and a second tzdata row spelled with a
range/bare/direct-URL/BOM form beside the exact 2025.2
Windows pin was invisible to the tzdata check; doctor
counted green Groq rows naming Groq only in author/
maintainer/creator/operator/distributor/inference-
provider/powered-by/provided-by/owned-by/api-provider/
engine/x-provider/parent-company/legal-entity/licensor
keys, a list-valued provider, or a model's author;
autostart allowed more LOLBin/compiler/interpreter/
browser/editor/system hosts (esentutl/csc/node/deno/
ruby/java/dotnet/brave/chromium/code/mspaint/dwm/
sihost/userinit/winlogon/lsass/cmdkey/icacls/shutdown
and friends); the panel notes invisible-char refusal
missed C1/filler/blank chars, and a Rust check error
left a stale pending update stored beside the panel's
cleared prompt;
NL get/pull-newest, bring/keep up-to-date, fresh/bitha/
chadha/utaar, latest-pe-le-ja, beta-channel, update-
band/rok, sign-in/hamesha-chalu, installer-file-kholo,
Devanagari sanskaran/aavrutti/lagao-lava and Marathi
lava/parat-lava/juna-version phrases fell through
unplanned (update band and installer file kholo even
planned desktop steps); NSIS WebView2 and early
uninstall aborts never said nothing was changed/deleted.
No network, no real install, voice off, T21 gated.
Owner blockers stay blockers: updater pubkey placeholder
(structure validated, no keypair invented), Cargo.lock
missing, unsigned installer, GPL distribution gate, NSIS
static-only (no makensis/PC proof here).
"""
from __future__ import annotations

import base64
import copy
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
    bi = _load("bi346", "scripts/build_installer.py")
    (tmp_path / "packaging").mkdir(exist_ok=True)
    for rel, body in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run(**kw)
    return {c["check"]: c["ok"] for c in manifest["checks"]}


def _conf():
    return json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))


def _hard(conf):
    from friday.shell.validate import validate_tauri_config
    return [p for p in validate_tauri_config(conf)
            if "placeholder" not in p
            and "createUpdaterArtifacts" not in p]


# --- bundle identity: shipped conf, NSIS identity lines --------

def test_shipped_conf_identity_clean_round11():
    conf = _conf()
    assert conf["plugins"]["updater"]["endpoints"] == [GOOD_EP]
    assert conf["bundle"]["windows"]["allowDowngrades"] is False
    assert conf["bundle"]["windows"]["webviewInstallMode"] == {
        "type": "skip"}
    assert _hard(conf) == []


@pytest.mark.parametrize("old,new", [
    ("SetShellVarContext current",
     "SetShellVarContext all"),
    ('VIAddVersionKey "FileDescription" '
     '"JARVIS desktop assistant installer"',
     'VIAddVersionKey "FileDescription" "Setup"'),
    ('VIAddVersionKey "CompanyName" "JARVIS"',
     'VIAddVersionKey "CompanyName" "Evil Corp"'),
    ('VIAddVersionKey "LegalCopyright" '
     '"Apache-2.0 (see LICENSE)"',
     'VIAddVersionKey "LegalCopyright" "Proprietary"'),
    ('VIAddVersionKey "FileVersion" "${JARVIS_VERSION}"',
     'VIAddVersionKey "FileVersion" "9.9.9"'),
    ('VIAddVersionKey "ProductVersion" "${JARVIS_VERSION}"',
     'VIAddVersionKey "ProductVersion" "9.9.9"'),
    ("!define MUI_ABORTWARNING",
     ";!define MUI_ABORTWARNING"),
    ('"DisplayName" "JARVIS"', '"DisplayName" "Evil"'),
    ('"Publisher" "JARVIS"', '"Publisher" "Evil Corp"'),
    ("SetCompressor /SOLID lzma", "SetCompressor zlib"),
    ('Section "JARVIS" SecMain', 'Section "Evil" SecMain'),
    ('CreateShortcut "$SMPROGRAMS\\JARVIS.lnk" '
     '"$INSTDIR\\Jarvis.exe"',
     'CreateShortcut "$SMPROGRAMS\\Evil.lnk" '
     '"$INSTDIR\\Jarvis.exe"'),
    ('!insertmacro MUI_PAGE_LICENSE "..\\LICENSE"',
     '!insertmacro MUI_PAGE_LICENSE "..\\README.md"'),
    ('!insertmacro MUI_LANGUAGE "English"',
     '!insertmacro MUI_LANGUAGE "German"'),
    ('Section "Uninstall"', 'Section "Remove"'),
    ('WriteUninstaller "$INSTDIR\\uninstall.exe"',
     'WriteUninstaller "$INSTDIR\\remove.exe"'),
    ("\"UninstallString\" '\"$INSTDIR\\uninstall.exe\"'",
     "\"UninstallString\" '$INSTDIR\\uninstall.exe'"),
    ('"InstallLocation" "$INSTDIR"',
     '"InstallLocation" "$APPDATA\\Jarvis"'),
])
def test_nsi_identity_mutation_round11(
        tmp_path, monkeypatch, old, new):
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    assert old in nsi
    checks = _dry(tmp_path, monkeypatch, {
        "packaging/installer.nsi": nsi.replace(old, new, 1)})
    assert checks.get("installer-nsi:identity") is False, new


# --- manifest channel: notes, invisible -------------------------

@pytest.mark.parametrize("notes", [
    "closed beta", "open beta",
    "beta program", "nightly program", "channel: beta",
    "old version", "old build", "legacy version",
    "revert the update", "undo the update",
    "uninstall the update", "go back a version",
    "debug build", "staging build", "qa build",
    "test build", "unreleased build", "prototype build",
    "demo build", "trial build", "limited release",
    "edge channel", "rolling release", "insider",
    "snapshot", "experimental", "testing",
    "pre-release", "release candidate", "early access",
])
def test_manifest_notes_channel_round11(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes)), notes


@pytest.mark.parametrize("notes", [
    "fixes", "stable release", "internal fixes",
    "old crash fixes", "legacy support fixes",
    "test fixes", "debug fixes", "beta crash fixes",
])
def test_manifest_notes_neighbours_round11(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(
        _manifest(notes=notes)) == [], notes


@pytest.mark.parametrize("cp", [
    0x0080, 0x0085, 0x009f, 0x115f, 0x1160, 0x17b4,
    0x2800, 0x3164, 0xffa0, 0xfffc, 0x2028, 0x2029,
])
def test_manifest_notes_invisible_round11(cp):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(
        _manifest(notes="fixes" + chr(cp) + "now")), hex(cp)


def test_manifest_good_still_clean_round11():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest()) == []


# --- supply: licence tails/homoglyph, tzdata exact --------------

@pytest.mark.parametrize("tail", [
    "Commercial purposes prohibited",
    "May not be used commercially", "Do not sell",
    "May not rent", "May not lease",
    "Transfer prohibited", "No modification",
    "Derivative works prohibited",
    "You may not create derivative works",
    "Benchmarking prohibited",
    "You may not decompile", "You may not disassemble",
    "Activation required", "License key required",
    "Paid licence", "Purchase required",
    "Royalties payable", "Per-seat licence",
    "Time-limited licence", "30-day trial",
    "Trial period", "Demo mode", "Nagware",
    "Hosting prohibited",
    "Pr\u0585prietary software", "Sharew\u0561re",
])
def test_licence_restrictive_tail_round11(tail):
    bi = _load("bi346b", "scripts/build_installer.py")
    assert bi._licence_problems(
        "Apache License\nVersion 2.0, January 2004\n" + tail), tail


def test_licence_shipped_clean_round11():
    bi = _load("bi346c", "scripts/build_installer.py")
    assert bi._licence_problems(
        (ROOT / "LICENSE").read_text(encoding="utf-8")) == []


_TZ = 'tzdata==2025.2; platform_system == "Windows"\n'


@pytest.mark.parametrize("extra", [
    "tzdata~=2024.1\n", "tzdata>=2024.1\n", "tzdata\n",
    "tzdata<2026\n", "tzdata!=2025.2\n",
    "tzdata @ https://example.com/tzdata-2024.1.whl\n",
    "\ufefftzdata==2024.1; platform_system == \"Windows\"\n",
])
def test_dry_run_tzdata_second_row_round11(
        tmp_path, monkeypatch, extra):
    checks = _dry(tmp_path, monkeypatch, {
        "requirements.txt": _TZ + extra,
        "requirements-windows.txt": _TZ,
        "constraints.txt": _TZ})
    assert checks.get("tzdata-windows-pin") is False, extra


def test_dry_run_tzdata_exact_ok_round11(tmp_path, monkeypatch):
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
    _row(author="groq"), _row(maintainer="Groq"),
    _row(creator="groq"), _row(operator="groq"),
    _row(distributor="groq"), _row(reseller="groq"),
    _row(inference_provider="groq"),
    _row(llm_provider="groq"), _row(model_host="groq"),
    _row(powered_by="groq"), _row(provided_by="groq"),
    _row(owned_by="groq"), _row(created_by="groq"),
    _row(api_provider="groq"), _row(engine="groq"),
    _row(x_provider="groq"),
    _row(parent_company="Groq"), _row(legal_entity="Groq"),
    _row(licensor="groq"), _row(copyright_holder="Groq"),
    _row(provider=["groq"]),
    _row(models=[{"id": "llama:free", "author": "groq",
                  "roles": ["executor"], "seed": False}]),
])
def test_doctor_groq_identity_round11(row):
    from friday.hardening.doctor import _providers_check
    assert _providers_check([row])["status"] == "warn", row


def test_doctor_good_still_ok_round11():
    from friday.hardening.doctor import _providers_check
    assert _providers_check(
        [_row(id="openrouter", author="Meta",
              detail="groq mentioned in notes")])["status"] \
        == "ok"


# --- autostart LOLBin/host identity ------------------------------

@pytest.mark.parametrize("cmd", [
    "esentutl.exe", "microsoft.workflow.compiler.exe",
    "csc.exe", "ilasm.exe", "ngen.exe",
    "node.exe", "deno.exe",
    "ruby.exe", "php.exe", "java.exe",
    "javaw.exe", "dotnet.exe", "pypy.exe",
    "brave.exe", "chromium.exe",
    "iexplore.exe", "code.exe",
    "mspaint.exe", "dwm.exe", "sihost.exe",
    "userinit.exe", "winlogon.exe",
    "lsass.exe", "cmdkey.exe",
    "icacls.exe",
    "robocopy.exe", "shutdown.exe", "taskkill.exe",
    "node", "csc",
])
def test_autostart_host_identity_round11(cmd):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    with pytest.raises(ValueError):
        _validate_spec(AutostartSpec(
            command="C:\\Windows\\System32\\" + cmd,
            arguments="evil"))


@pytest.mark.parametrize("kw", [
    {"command": r"C:\Jarvis\jarvis-daemon.exe",
     "arguments": "run"},
    {"command": r"C:\Jarvis\pythonw.exe",
     "arguments": "-m friday.daemon run"},
    {"command": r"C:\Jarvis\daemon.exe"},
])
def test_autostart_good_still_ok_round11(kw):
    from friday.daemon.autostart import (
        AutostartSpec, _validate_spec)
    _validate_spec(AutostartSpec(**kw))


# --- consent bound: panel branches, invisible, Rust pending ---

def test_panel_pending_cleared_branches_round11():
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    # Every branch that hides the Install button clears
    # the prompted version (pinned neighbour, round10).
    assert panel.count("pendingUpdateVersion = null") >= 8


def test_panel_notes_invisible_refused_round11():
    panel = (ROOT / "shell/src/panel.html").read_text(
        encoding="utf-8")
    for esc in ("\\u0080", "\\u009f", "\\u115f", "\\u1160",
                "\\u17b4", "\\u2800", "\\u3164", "\\uffa0",
                "\\ufffc", "\\u2028", "\\u2029"):
        assert esc in panel, esc


def test_rust_check_error_clears_pending_round11():
    lib = (ROOT / "shell/src-tauri/src/lib.rs").read_text(
        encoding="utf-8")
    fn = lib.split("async fn check_for_update", 1)[1].split(
        "#[cfg(not(desktop))]", 1)[0]
    # A failed recheck clears the stored pending update
    # like the up-to-date branch: the panel cleared its
    # prompt, so no stale pending install survives it.
    assert "check_error" in fn
    err = fn.split("check_error", 1)[1]
    assert "*guard = None" in err.split("Err(", 1)[0]


# --- NSIS wording -------------------------------------------------

def test_nsi_early_abort_wording_round11():
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    # WebView2 refusal is before any write: say so.
    web = nsi.split("WebView2 Runtime is not installed", 1)[1] \
        .split("\n", 1)[0]
    assert "nothing was changed" in web.lower()
    # Early uninstall refusals delete nothing: say so, and
    # never claim a partial uninstall for them.
    section = nsi.split('Section "Uninstall"', 1)[1]
    for marker in ("uninstaller not found",
                   "No JARVIS program files",
                   "does not match $INSTDIR",
                   "another program's task"):
        abort = section.split(marker, 1)[1].split("\n", 1)[0]
        assert "nothing was deleted" in abort.lower(), marker
        assert "partial" not in abort.lower(), marker


# --- NL install/update inert -------------------------------------

@pytest.mark.parametrize("text", [
    "get the newest jarvis",
    "pull the latest jarvis",
    "bring jarvis up to date",
    "bring yourself up to date",
    "jarvis ko fresh kar do",
    "fresh install kar do",
    "jarvis dobara bitha do",
    "jarvis ko naye version pe le ja",
    "jarvis ko latest pe le ja",
    "switch jarvis to beta",
    "beta channel pe daal do",
    "update band kar do",
    "updates rok do",
    "jarvis ke updates band kar",
    "pc on karte hi jarvis aaye",
    "jarvis hamesha chalu rahe",
    "jarvis chadha do",
    "jarvis utaar do",
    "installer file kholo",
    "जार्विस नया संस्करण लगाओ",
    "जार्विस फिर से लगाओ",
    "नया अपडेट लगाओ",
    "अपडेट लगाओ",
    "कंप्यूटर चालू होते ही जार्विस खुले",
    "हर बार जार्विस चालू हो",
    "जार्विस अपने आप चालू हो",
    "jarvis navin version lava",
    "jarvis parat lava",
    "navin update lava",
    "update lava",
    "sanganak chalu zala ki jarvis ughde",
    "jarvis aapoaap chalu ho",
    "jarvis juna version lava",
    "जार्विस नवीन आवृत्ती लावा",
    "जार्विस परत लावा",
    "नवीन अपडेट लावा",
    "अपडेट लावा",
    "संगणक चालू झाला की जार्विस उघडे",
    "प्रत्येक वेळी जार्विस चालू हो",
])
def test_nl_install_update_round11(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is not None and plan.steps == [], (text, plan)
    assert plan.source == "none", (text, plan)


@pytest.mark.parametrize("text", [
    "chrome ko fresh kar do",
    "spotify beta channel pe daal do",
    "document ko latest pe le ja",
    "gaana chadha do",
    "photo update kar",
    "chrome update band kar",
    "windows update band kar",
])
def test_nl_other_app_not_self_lane_round11(text):
    from friday.brain.planner import GoalPlanner
    plan = GoalPlanner().heuristic_plan(text)
    assert plan is None or "panel/installer consent" \
        not in (plan.rationale or "")
