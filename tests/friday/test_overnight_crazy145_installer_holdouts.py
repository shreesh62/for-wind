"""crazy145 installer/updater round2 holdouts (fakes/tmp only).

Unseen shapes: exact latest.json schema/platform labels,
installer-artifact + release-tag url honesty, sig trusted
comment, endpoint aliasing/channel exactness, dry-run
comment/alias smuggling (GPL PEP503, NSIS comments, NOTICE
substrings, plugin comments), autostart cwd-dependent paths,
archive NFC/reserved/long members, staging shape, resume
Content-Range exactness, doctor wrong-shape profile facts,
NSIS segment aliasing. No network, no real install, no sends.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import importlib.util
import io
import json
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


def _sig(trusted="timestamp:1\tfile:Jarvis-Setup.exe",
         untrusted="signature from tauri secret key"):
    blob = base64.b64encode(b"Ed" + b"\x00" * 8 + b"\x01" * 64)
    glob = base64.b64encode(b"\x02" * 64)
    text = (f"untrusted comment: {untrusted}\n"
            f"{blob.decode()}\ntrusted comment: {trusted}\n"
            f"{glob.decode()}\n")
    return base64.b64encode(text.encode()).decode()


def _manifest(**over):
    m = {"version": "0.2.0", "notes": "fixes",
         "pub_date": "2026-01-01T00:00:00Z",
         "platforms": {"windows-x86_64": {
             "url": GOOD_URL, "signature": _sig()}}}
    m.update(over)
    return m


def _with_url(url):
    m = _manifest()
    m["platforms"]["windows-x86_64"]["url"] = url
    return m


# --- manifest exact schema / platforms ---------------------------

@pytest.mark.parametrize("over", [
    {"channel": "beta"},
    {"signature": "smuggled"},
    {"downgrade": True},
])
def test_manifest_unknown_top_fields_refused(over):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(**over)), over


def test_manifest_unknown_platform_field_refused():
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["mirror"] = GOOD_URL
    assert validate_latest_json(m)


@pytest.mark.parametrize("label", [
    "windows-x86_64 ", "Windows-x86_64", "win64",
    "windows-x86_64-beta", "freebsd-x86_64",
])
def test_manifest_unknown_platform_label_refused(label):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"][label] = {"url": GOOD_URL,
                             "signature": _sig()}
    assert validate_latest_json(m), label


def test_manifest_known_extra_platform_accepted():
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-aarch64"] = {
        "url": GOOD_URL, "signature": _sig()}
    assert validate_latest_json(m) == []


# --- manifest url honesty ----------------------------------------

@pytest.mark.parametrize("url", [
    GOOD_URL.replace("Jarvis-Setup.exe", "Jarvis-Setup.zip"),
    GOOD_URL.replace("Jarvis-Setup.exe", "setup.bat"),
    GOOD_URL.replace("Jarvis-Setup.exe", ""),
    GOOD_URL.replace("Jarvis-Setup.exe", "Jarvis-Setup.exe/"),
    "https://github.com:8443/a/Jarvis-Setup.exe",
    "https://github.com//a/Jarvis-Setup.exe",
    "https://github.com/a/%2f/Jarvis-Setup.exe",
    "https://github.com/a/Jarvis%2dSetup.exe",
    "https://github.com/a/Jarvis-Setup.exe%00",
])
def test_manifest_url_shapes_refused(url):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_with_url(url)), url


@pytest.mark.parametrize("url", [
    GOOD_URL,
    "https://github.com:443/a/Jarvis-Setup.exe",
    "https://github.com/a/b/Jarvis-Setup.EXE",
])
def test_manifest_url_plain_accepted(url):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_with_url(url)) == [], url


# --- manifest notes / pub_date / signature comments --------------

@pytest.mark.parametrize("notes", [
    "ok\x00bad", "bidi\u202eevil", "\x1b[31mred", "a\x7fb",
])
def test_manifest_notes_control_refused(notes):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(notes=notes))


def test_manifest_notes_newlines_accepted():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(
        _manifest(notes="line one\nline two")) == []


@pytest.mark.parametrize("pub", [
    "0001-01-01T00:00:00Z", "2019-12-31T00:00:00Z",
    "2026-01-01 00:00:00Z",
])
def test_manifest_pub_date_ancient_or_spaced_refused(pub):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(pub_date=pub)), pub


@pytest.mark.parametrize("sig", [
    _sig(trusted=""),
    _sig(trusted="timestamp:soon"),
    _sig(trusted="timestamp:99999999999\tfile:x.exe"),
    _sig(untrusted=""),
])
def test_manifest_sig_comment_shape_refused(sig):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["signature"] = sig
    assert validate_latest_json(m)


def test_manifest_tag_mismatch_validator_tolerant():
    # Signed version field is authoritative for the updater
    # compare; only the generator refuses mismatched tags.
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(
        _with_url(GOOD_URL.replace("v0.2.0", "v0.1.0"))) == []


def test_make_latest_downgrade_tag_url_refused():
    mod = _load("c145_latest", "scripts/make_latest_json.py")
    with pytest.raises(ValueError):
        mod.build_manifest(
            version="0.2.0",
            url=GOOD_URL.replace("v0.2.0", "v0.1.0"),
            signature=_sig())


def test_write_manifest_invalid_and_parent_symlink(tmp_path):
    mod = _load("c145_latest2", "scripts/make_latest_json.py")
    with pytest.raises(ValueError):
        mod.write_manifest({"bogus": 1}, tmp_path / "latest.json")
    assert not (tmp_path / "latest.json").exists()
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    with pytest.raises(OSError):
        mod.write_manifest(_manifest(), link / "latest.json")
    assert not (real / "latest.json").exists()
    out = mod.write_manifest(_manifest(), tmp_path / "ok.json")
    assert json.loads(out.read_text(encoding="utf-8"))["version"] == "0.2.0"


# --- updater endpoint channel exactness --------------------------

def _conf_with_endpoint(ep):
    conf = json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))
    conf = copy.deepcopy(conf)
    conf["plugins"]["updater"]["endpoints"] = [ep]
    return conf


@pytest.mark.parametrize("ep", [
    "https://github.com./a/latest.json",
    "https://github.com/a/../latest.json",
    "https://github.com/a/%2e%2e/latest.json",
    "https://github.com/a//latest.json",
    "https://github.com:8443/a/latest.json",
    "https://github.com/a/latest.json?channel=beta",
])
def test_endpoint_aliasing_refused(ep):
    from friday.shell.validate import validate_tauri_config
    problems = validate_tauri_config(_conf_with_endpoint(ep))
    assert any("endpoint" in p for p in problems), ep


def test_endpoint_duplicate_refused_and_plain_ok():
    from friday.shell.validate import validate_tauri_config
    conf = _conf_with_endpoint(
        "https://github.com/a/b/releases/latest/download/"
        "latest.json")
    assert not any("endpoint" in p
                   for p in validate_tauri_config(conf))
    conf["plugins"]["updater"]["endpoints"] *= 2
    assert any("duplicate" in p
               for p in validate_tauri_config(conf))


# --- build dry-run comment/alias smuggling -----------------------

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


def _dry(root, monkeypatch, **kw):
    bi = _load("c145_build", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", root)
    manifest = bi.dry_run(**kw)
    return {c["check"]: c["ok"] for c in manifest["checks"]}, \
        manifest


def test_dry_run_gpl_pep503_alias_gated(tmp_path, monkeypatch):
    _fake_tree(tmp_path)
    lock = tmp_path / "requirements-lock-windows.txt"
    lock.write_text(lock.read_text(encoding="utf-8") + (
        f"mouse_info==0.1.3 \\\n    --hash=sha256:{'b' * 64}\n"),
        encoding="utf-8")
    checks, manifest = _dry(tmp_path, monkeypatch,
                            for_distribution=True)
    assert checks["gpl-distribution-gate"] is False
    assert manifest["distribution_ok"] is False


def test_dry_run_nsi_comment_markers_do_not_prove(
        tmp_path, monkeypatch):
    _fake_tree(tmp_path)
    nsi = tmp_path / "packaging/installer.nsi"
    nsi.write_text(
        '; !define JARVIS_VERSION "0.1.0"\n'
        '; VIProductVersion "0.1.0.0"\n'
        "; MUI_PAGE_LICENSE EdgeUpdate\\Clients tasklist "
        "VersionCompare\n", encoding="utf-8")
    checks, _m = _dry(tmp_path, monkeypatch)
    assert checks["installer-version-matches-shell"] is False
    assert checks["installer-vi-version"] is False
    assert checks["installer-nsi:MUI_PAGE_LICENSE"] is False


def test_dry_run_nsi_duplicate_version_define_refused(
        tmp_path, monkeypatch):
    _fake_tree(tmp_path)
    nsi = tmp_path / "packaging/installer.nsi"
    nsi.write_text(nsi.read_text(encoding="utf-8")
                   + '!define JARVIS_VERSION "9.9.9"\n',
                   encoding="utf-8")
    checks, _m = _dry(tmp_path, monkeypatch)
    assert checks["installer-version-matches-shell"] is False


def test_dry_run_notice_substring_does_not_cover(
        tmp_path, monkeypatch):
    _fake_tree(tmp_path)
    (tmp_path / "NOTICE.md").write_text(
        "notdxcamx windows-capture opencv-python mouseinfo "
        "phonemizer espeakng-loader\n", encoding="utf-8")
    checks, _m = _dry(tmp_path, monkeypatch)
    assert checks["notice-covers:dxcam"] is False
    assert checks["notice-covers:mouseinfo"] is True


def test_dry_run_plugin_comment_is_not_parity(
        tmp_path, monkeypatch):
    _fake_tree(tmp_path)
    cargo = tmp_path / "shell/src-tauri/Cargo.toml"
    cargo.write_text(
        'tauri = { version = "2" }\n'
        "# tauri-plugin-updater planned\n", encoding="utf-8")
    pkg = tmp_path / "shell/package.json"
    pkg.write_text(json.dumps({
        "@tauri-apps/cli": "^2.0.0", "version": "0.1.0",
        "dependencies": {"@tauri-apps/plugin-updater": "^2"}}),
        encoding="utf-8")
    checks, _m = _dry(tmp_path, monkeypatch)
    assert checks["plugin-parity:tauri-plugin-updater"] is False


# --- autostart absolute paths ------------------------------------

@pytest.mark.parametrize("command,working", [
    (r"subdir\jarvis-daemon.exe", r"C:\Jarvis"),
    (r".\jarvis-daemon.exe", r"C:\Jarvis"),
    (r"C:jarvis-daemon.exe", r"C:\Jarvis"),
    (r"C:\Jarvis\jarvis-daemon.exe", "relative"),
    (r"C:\Jarvis\jarvis-daemon.exe", r"C:Jarvis"),
    (r"C:\Jarvis\jarvis-daemon.exe", r"..\Jarvis"),
])
def test_autostart_cwd_dependent_paths_refused(command, working):
    from friday.daemon.autostart import AutostartSpec, task_xml
    with pytest.raises(ValueError):
        task_xml(AutostartSpec(command=command,
                               working_dir=working))


@pytest.mark.parametrize("command,working", [
    (r"C:\Jarvis\jarvis-daemon.exe", r"C:\Jarvis"),
    (r"\\server\share\jarvis-daemon.exe", r"\\server\share"),
    ("pythonw.exe", r"C:\Jarvis"),
])
def test_autostart_absolute_paths_accepted(command, working):
    from friday.daemon.autostart import AutostartSpec, task_xml
    # Bare pythonw with no daemon module is refused
    # (crazy328); the path shape is what this neighbour
    # pins, so the python form carries its daemon args.
    arguments = ("-m friday.daemon run"
                 if command == "pythonw.exe" else "")
    assert "<Exec>" in task_xml(AutostartSpec(
        command=command, arguments=arguments,
        working_dir=working))


def test_autostart_frozen_folder_is_not_daemon(tmp_path):
    from friday.daemon.autostart import default_spec
    (tmp_path / "jarvis-daemon.exe").mkdir()
    spec = default_spec(tmp_path)
    assert spec.command != str(tmp_path / "jarvis-daemon.exe")
    assert "-m friday.daemon" in spec.arguments


# --- first-run strict facts --------------------------------------

@pytest.mark.parametrize("version,bits", [
    (("3", "12"), 64), ((3, 12), True), ((3, 12), "64"),
    ((True, 12), 64),
])
def test_first_run_python_corrupt_facts_refused(version, bits):
    fr = _load("c145_first", "packaging/first_run.py")
    supported, detail = fr._python_supported(version, bits)
    assert supported is False and detail


@pytest.mark.parametrize("raw", ["08801", "008801"])
def test_first_run_port_leading_zero_refused(raw):
    fr = _load("c145_first2", "packaging/first_run.py")
    with pytest.raises(ValueError):
        fr._parse_port(raw)
    assert fr._parse_port("8801") == 8801


# --- model download / archive ------------------------------------

def _spec(data, **kw):
    from friday.onboarding.models import ModelSpec
    base = dict(id="m", role="tts", filename="m.bin",
                url="https://models.invalid/m.bin", licence="MIT",
                approx_bytes=len(data), exact_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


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


def _archive(root, members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, blob in members:
            zf.writestr(name, blob)
    data = buf.getvalue()
    spec = _spec(data, filename="w.zip",
                 url="https://models.invalid/w.zip",
                 extract_to="whisper.cpp",
                 required_member="whisper.cpp/Release/whisper-cli.exe")
    return _downloader(root, data).download(spec, consent=True)


@pytest.mark.parametrize("members", [
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/caf\u00e9.dll", b"1"),
     ("Release/cafe\u0301.dll", b"2")],          # NFC/NFD dup
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/" + "a" * 300 + ".dll", b"1")],   # long component
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/com0.txt", b"1")],
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/lpt0.txt", b"1")],
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/CONIN$.txt", b"1")],
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/com\u00b9.txt", b"1")],           # superscript
])
def test_archive_alias_members_refused(tmp_path, members):
    out = _archive(tmp_path, members)
    assert out.status == "error", out
    assert not (tmp_path / "whisper.cpp").exists()


@pytest.mark.parametrize("kind", ["file", "link"])
def test_archive_staging_wrong_shape_refused(tmp_path, kind):
    staging = tmp_path / "whisper.cpp.staging"
    if kind == "file":
        staging.write_text("mine", encoding="utf-8")
    else:
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("k", encoding="utf-8")
        staging.symlink_to(outside, target_is_directory=True)
    out = _archive(tmp_path,
                   [("Release/whisper-cli.exe", b"EXE")])
    assert out.status == "error"
    assert "staging" in out.detail
    if kind == "file":
        assert staging.read_text(encoding="utf-8") == "mine"
    else:
        assert (tmp_path / "outside/keep.txt").exists()


@pytest.mark.parametrize("crange", [
    "bytes 5-10/999", "bytes 5-999/11", "bytes 4-10/11",
    "bytes 5-10", "items 5-10/11",
])
def test_download_resume_content_range_exact(tmp_path, crange):
    data = b"hello world"
    (tmp_path / "m.bin.part").write_bytes(b"hello")
    out = _downloader(
        tmp_path, b" world", status=206,
        headers={"content-length": "6",
                 "content-range": crange}).download(
                     _spec(data), consent=True)
    # First attempt refuses the lying range and restarts;
    # the restart sees the same fake 206 with no offset.
    assert out.status == "error", out
    assert not (tmp_path / "m.bin").exists()


def test_download_resume_good_range_installs(tmp_path):
    data = b"hello world"
    (tmp_path / "m.bin.part").write_bytes(b"hello")
    out = _downloader(
        tmp_path, b" world", status=206,
        headers={"content-length": "6",
                 "content-range": "bytes 5-10/11"}).download(
                     _spec(data), consent=True)
    assert out.status == "installed"
    assert (tmp_path / "m.bin").read_bytes() == data


@pytest.mark.parametrize("kw", [
    {"filename": "com0.bin"},
    {"filename": "a" * 300 + ".bin"},
    {"extract_to": "CONIN$",
     "required_member": "CONIN$/x.exe"},
])
def test_spec_reserved_and_long_paths_refused(kw):
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec(b"x", **kw))


# --- doctor wrong-shape profile facts ----------------------------

def test_doctor_profile_toml_folder_degraded(tmp_path):
    from friday.hardening.doctor import _profile_facts
    (tmp_path / "profile.toml").mkdir()
    facts = _profile_facts(tmp_path)
    assert facts["install"]["degraded_notices"]
    assert "toggles" not in facts


def test_doctor_profile_toml_symlink_degraded(tmp_path):
    from friday.hardening.doctor import _profile_facts
    outside = tmp_path.parent / "outside.toml"
    outside.write_text("[profile]\n", encoding="utf-8")
    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "profile.toml").symlink_to(outside)
    facts = _profile_facts(profile)
    assert facts["install"]["degraded_notices"]
    assert "toggles" not in facts


def test_doctor_models_file_degraded(tmp_path):
    from friday.hardening.doctor import _profile_facts
    (tmp_path / "models").write_text("not a folder",
                                     encoding="utf-8")
    facts = _profile_facts(tmp_path)
    assert any("models" in n
               for n in facts["install"]["degraded_notices"])
    assert "voice_models" not in facts


def test_doctor_installer_unsigned_warns_not_ok():
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        install={"kind": "installer", "profile_writable": True},
        installer_signed=False)
    signing = [c for c in report["checks"]
               if c["name"] == "installer_signing"][0]
    assert signing["status"] == "warn"
    assert "SmartScreen" in signing["detail"]


# --- NSIS segment aliasing + uninstall preservation --------------

def test_nsi_segment_aliasing_scan():
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    # Separator-after-dot/space and doubled separator are
    # refused in the scan loop (static: makensis is PC proof).
    assert "scan_dot:" in nsi
    scan = nsi.split("scan_loop:", 1)[1].split("scan_done:", 1)[0]
    assert 'StrCmp $4 "." bad' in scan
    assert 'StrCmp $4 " " bad' in scan
    assert 'StrCmp $4 "\\" bad' in scan


def test_nsi_uninstall_preserves_profile_and_user_files():
    nsi = (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    assert 'RMDir "$INSTDIR"' in uninstall     # non-recursive
    assert "DeleteRegKey HKCU \"Software\\Jarvis\"" \
        not in uninstall.replace("/ifempty", "")
    assert "Profile data kept" in uninstall
