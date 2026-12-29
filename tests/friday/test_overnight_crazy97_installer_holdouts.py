"""crazy97 installer/updater/setup holdouts (fakes/tmp only).

Unseen shapes around: strict semver + latest.json honesty,
first-run corrupt .env, doctor missing-profile, download
dest/part being folders, archive Windows member shapes,
download-job factory failure, installer build drift guards,
NSIS install-dir guards, autostart relative paths, fresh
profile defaults. No network, no real installer, no sends.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sig(global_len=64, order="normal", extra=False,
         file="Jarvis-Setup.exe"):
    blob = base64.b64encode(b"Ed" + b"\x00" * 8 + b"\x01" * 64).decode()
    glob = base64.b64encode(b"\x02" * global_len).decode()
    if order == "normal":
        text = (f"untrusted comment: signature from tauri secret key\n"
                f"{blob}\ntrusted comment: timestamp:1\tfile:{file}\n"
                f"{glob}\n")
    elif order == "no-global":
        text = (f"untrusted comment: signature from tauri secret key\n"
                f"{blob}\ntrusted comment: timestamp:1\n")
    elif order == "swapped":
        text = (f"trusted comment: timestamp:1\n{blob}\n"
                f"untrusted comment: x\n{glob}\n")
    if extra:
        text += "untrusted comment: smuggled\n"
    return base64.b64encode(text.encode()).decode()


GOOD_URL = ("https://github.com/shreesh62/for-wind/releases/"
            "download/v0.2.0/Jarvis-Setup.exe")


def _manifest(**over):
    m = {"version": "0.2.0", "notes": "fixes",
         "pub_date": "2026-01-01T00:00:00Z",
         "platforms": {"windows-x86_64": {
             "url": GOOD_URL, "signature": _sig()}}}
    m.update(over)
    return m


# --- updater manifest: strict semver -----------------------------

@pytest.mark.parametrize("version", [
    "01.2.3", "1.02.3", "1.2.03", "1.2.3-alpha..1", "1.2.3-.",
    "1.2.3-alpha.01", "1.2.3-.1", "99999999999.0.0",
    "1.2.3-" + "a" * 200,
])
def test_latest_version_must_be_strict_semver(version):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(version=version)), version
    mod = _load("c97_latest", "scripts/make_latest_json.py")
    with pytest.raises(ValueError):
        mod.build_manifest(version=version, url=GOOD_URL,
                           signature=_sig())


@pytest.mark.parametrize("version", [
    "0.0.0", "0.2.0", "1.2.3-alpha.1", "1.2.3-alpha.0",
    "1.2.3+build.5", "1.2.3-rc.1+build.01",
])
def test_latest_version_valid_semver_accepted(version):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(version=version)) == []


def test_tauri_conf_version_leading_zero_flagged():
    from friday.shell.validate import validate_tauri_config
    conf = json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))
    conf["version"] = "01.2.3"
    assert any("semver" in p for p in validate_tauri_config(conf))


# --- updater manifest: url / platforms / metadata ----------------

@pytest.mark.parametrize("url", [
    GOOD_URL + "?token=abc123",
    GOOD_URL + "?download=1",
    GOOD_URL + "#fragment",
    GOOD_URL + " ",
    " " + GOOD_URL,
    "https://github.com/a/../Jarvis-Setup.exe",
    "https://github.com/a/%2e%2e/Jarvis-Setup.exe",
    "https://github.com./a/Jarvis-Setup.exe",
    "https://github.com/a/Jarvis Setup.exe",
    "https://github.com/a\\Jarvis-Setup.exe",
])
def test_latest_url_shapes_refused(url):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["url"] = url
    assert validate_latest_json(m), url


def test_latest_extra_platform_validated_too():
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["linux-x86_64"] = {
        "url": "http://evil.invalid/x.tar.gz", "signature": ""}
    assert validate_latest_json(m)
    m["platforms"]["linux-x86_64"] = {
        "url": "https://github.com/a/b/x.tar.gz",
        "signature": _sig(file="x.tar.gz")}
    assert validate_latest_json(m) == []


@pytest.mark.parametrize("over", [
    {"pub_date": "not-a-date"},
    {"pub_date": "2026-01-01T00:00:00"},          # naive
    {"pub_date": "2999-01-01T00:00:00Z"},          # future
    {"pub_date": 42},
    {"notes": 123},
    {"notes": "x" * 20000},
])
def test_latest_metadata_honesty(over):
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest(**over)), over


def test_make_latest_notes_and_pubdate_refused_not_silenced():
    mod = _load("c97_latest2", "scripts/make_latest_json.py")
    for kw in ({"notes": 123}, {"notes": "x" * 20000},
               {"pub_date": "2999-01-01T00:00:00Z"}):
        with pytest.raises(ValueError):
            mod.build_manifest(version="0.2.0", url=GOOD_URL,
                               signature=_sig(), **kw)


@pytest.mark.parametrize("sig", [
    _sig(order="no-global"),
    _sig(order="swapped"),
    _sig(extra=True),
    _sig(global_len=32),
])
def test_latest_signature_structure(sig):
    from friday.shell.validate import validate_latest_json
    m = _manifest()
    m["platforms"]["windows-x86_64"]["signature"] = sig
    assert validate_latest_json(m)


def test_latest_signature_good_shape_ok():
    from friday.shell.validate import validate_latest_json
    assert validate_latest_json(_manifest()) == []


# --- first-run setup ---------------------------------------------

def _first_run(tmp_path, monkeypatch):
    fr = _load("c97_first_run", "packaging/first_run.py")
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    return fr


def test_first_run_corrupt_env_not_traceback(tmp_path, monkeypatch):
    fr = _first_run(tmp_path, monkeypatch)
    env = tmp_path / ".env"
    env.write_bytes(b"REMOTE_API_KEY=\xff\xfe\x00binary")
    before = env.read_bytes()
    assert fr.prompt_keys(env, interactive=False) is False
    assert env.read_bytes() == before      # preserved, not rotated


def test_first_run_corrupt_template_honest_error(tmp_path,
                                                 monkeypatch):
    fr = _first_run(tmp_path, monkeypatch)
    (tmp_path / ".env.example").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(OSError):
        fr.ensure_env()
    assert not (tmp_path / ".env").exists()


def test_first_run_wizard_corrupt_env_returns_false(tmp_path,
                                                    monkeypatch):
    fr = _first_run(tmp_path, monkeypatch)
    (tmp_path / ".env").write_bytes(b"\xff\xfe")
    monkeypatch.setattr(fr, "check_dependencies",
                        lambda: (True, []))
    monkeypatch.setattr(fr, "check_optional", lambda: {})
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    assert fr.run_wizard(interactive=False) is False


def test_first_run_connectivity_openrouter_and_corrupt(
        tmp_path, monkeypatch):
    fr = _first_run(tmp_path, monkeypatch)
    (tmp_path / ".env").write_text(
        "OPENROUTER_API_KEY=sk-or-" + "v1-abcdefghijklmnop123456\n",
        encoding="utf-8")
    conn = fr.test_connectivity()
    assert conn["any_provider"] is True
    assert conn["openrouter_configured"] is True
    assert conn["nvidia_configured"] is False
    (tmp_path / ".env").write_bytes(b"\xff\xfe")
    assert fr.test_connectivity()["any_provider"] is False


@pytest.mark.parametrize("version,bits,ok", [
    ((3, 10, 0), 64, False),
    ((3, 11, 0), 64, True),
    ((3, 12, 0), 64, True),
    ((3, 12, 0), 32, False),
    ((3, 14, 0), 64, True),
    ((3, 14, 0), 32, False),
])
def test_first_run_python_supported(version, bits, ok):
    fr = _load("c97_first_run2", "packaging/first_run.py")
    supported, detail = fr._python_supported(version, bits)
    assert supported is ok
    assert detail


def test_first_run_preserves_existing_env_and_lines(
        tmp_path, monkeypatch):
    fr = _first_run(tmp_path, monkeypatch)
    env = tmp_path / ".env"
    original = ("# my notes\nCUSTOM=keep-me\n"
                "REMOTE_API_KEY=placeholder\nOTHER=1\n")
    env.write_text(original, encoding="utf-8")
    assert fr.ensure_env() == env
    assert env.read_text(encoding="utf-8") == original
    assert fr.prompt_keys(env, interactive=False) is True
    text = env.read_text(encoding="utf-8")
    assert "# my notes" in text and "CUSTOM=keep-me" in text
    assert "OTHER=1" in text
    assert "REMOTE_API_KEY=placeholder" not in text


# --- doctor -------------------------------------------------------

def test_doctor_missing_profile_dir_is_not_fail(tmp_path):
    from friday.hardening.doctor import _profile_facts, doctor_report
    missing = tmp_path / "no-such-profile"
    facts = _profile_facts(missing)
    report = doctor_report(
        install=facts["install"],
        audit_path=missing / "repair" / "repair-audit.jsonl")
    install = [c for c in report["checks"]
               if c["name"] == "install"][0]
    assert install["status"] != "fail"
    assert "does not exist" in install["detail"]


def test_doctor_profile_path_is_file_fails(tmp_path):
    from friday.hardening.doctor import _profile_facts, doctor_report
    f = tmp_path / "profile"
    f.write_text("not a folder", encoding="utf-8")
    facts = _profile_facts(f)
    report = doctor_report(install=facts["install"])
    install = [c for c in report["checks"]
               if c["name"] == "install"][0]
    assert install["status"] == "fail"


def test_doctor_counts_exact_and_secret_free():
    from friday.hardening.doctor import doctor_report
    secret = "sk-or-" + "v1-abcdefghijklmnop1234567890"
    report = doctor_report(
        install={"kind": "source",
                 "degraded_notices": [f"key was {secret}"],
                 "profile_writable": True})
    counts = report["counts"]
    assert sum(counts.values()) == len(report["checks"])
    for status in ("ok", "warn", "fail"):
        assert counts[status] == sum(
            1 for c in report["checks"] if c["status"] == status)
    assert secret not in json.dumps(report)


def test_doctor_cli_missing_profile_exit_zero(tmp_path, capsys):
    from friday.hardening.doctor import main
    code = main(["--profile", str(tmp_path / "missing"), "--json"])
    out = json.loads(capsys.readouterr().out)
    assert code == (1 if out["status"] == "fail" else 0)
    assert out["status"] != "fail"


# --- model download lane ------------------------------------------

def _spec(data, **kw):
    from friday.onboarding.models import ModelSpec
    base = dict(id="m", role="tts", filename="m.bin",
                url="https://models.invalid/m.bin", licence="MIT",
                approx_bytes=len(data), exact_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


def _downloader(root, data, calls=None):
    from friday.onboarding.models import ModelDownloader

    def opener(url, headers):
        if calls is not None:
            calls.append(url)
        return 200, {"content-length": str(len(data))}, iter([data])

    return ModelDownloader(root, opener=opener,
                           free_space=lambda p: 10 ** 12)


def test_download_dest_is_folder_error_no_fetch(tmp_path):
    data = b"hello world"
    (tmp_path / "m.bin").mkdir()
    calls = []
    out = _downloader(tmp_path, data, calls).download(
        _spec(data), consent=True)
    assert out.status == "error"
    assert "folder" in out.detail
    assert calls == []


def test_download_part_is_folder_error_no_crash(tmp_path):
    data = b"hello world"
    (tmp_path / "m.bin.part").mkdir()
    calls = []
    out = _downloader(tmp_path, data, calls).download(
        _spec(data), consent=True)
    assert out.status == "error"
    assert calls == []
    assert (tmp_path / "m.bin.part").is_dir()   # not deleted


def _archive_run(root, members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, blob in members:
            zf.writestr(name, blob)
    data = buf.getvalue()
    spec = _spec(data, filename="w.zip",
                 url="https://models.invalid/w.zip",
                 extract_to="whisper.cpp",
                 required_member="whisper.cpp/Release/whisper-cli.exe")
    out = _downloader(root, data).download(spec, consent=True)
    return out


@pytest.mark.parametrize("members", [
    [("Release/whisper-cli.exe", b"EXE1"),
     ("RELEASE/WHISPER-CLI.EXE", b"EXE2")],          # case duplicate
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/CON.exe", b"X")],                     # reserved name
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/whisper-cli.exe:ads", b"X")],         # NTFS ADS
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release./evil.exe", b"X")],                   # trailing dot
    [("Release/whisper-cli.exe", b"EXE"),
     ("./Release/evil.exe", b"X")],                  # dot segment
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release//evil.exe", b"X")],                   # empty segment
    [("Release/whisper-cli.exe", b"EXE"),
     ("Release/evil.exe ", b"X")],                   # trailing space
    [("Release/whisper-cli.exe", b"EXE"),
     ("../evil.exe", b"X")],                         # zip-slip
])
def test_archive_windows_member_shapes_refused(tmp_path, members):
    out = _archive_run(tmp_path, members)
    assert out.status == "error", out
    assert not (tmp_path / "whisper.cpp").exists()
    assert not (tmp_path / "whisper.cpp.staging").exists()
    assert not (tmp_path.parent / "evil.exe").exists()


def test_archive_good_installs_and_staging_cleaned(tmp_path):
    out = _archive_run(tmp_path, [
        ("Release/whisper-cli.exe", b"EXE"),
        ("Release/whisper.dll", b"DLL")])
    assert out.status == "installed"
    assert (tmp_path / "whisper.cpp/Release/whisper-cli.exe"
            ).read_bytes() == b"EXE"
    assert not (tmp_path / "whisper.cpp.staging").exists()


def test_download_consent_and_hash_pins(tmp_path):
    data = b"hello world"
    calls = []
    dl = _downloader(tmp_path, data, calls)
    assert dl.download(_spec(data), consent=1).status == \
        "needs_consent"
    assert calls == []
    bad = _spec(data, sha256="0" * 64)
    assert dl.download(bad, consent=True).status == \
        "checksum_failed"
    assert not (tmp_path / "m.bin").exists()


def test_download_job_factory_failure_recorded(tmp_path):
    from friday.onboarding.jobs import DownloadManager

    def factory():
        raise RuntimeError("factory boom")

    mgr = DownloadManager(tmp_path, downloader_factory=factory)
    snap = mgr.start([_spec(b"x")], consent=True)
    assert snap["status"] == "error"
    assert snap["can_retry"] is True
    assert mgr.snapshot()["status"] == "error"


# --- installer build dry-run ---------------------------------------

def _fake_tree(root: Path, vi_version="0.1.0.0"):
    files = {
        "main.py": "",
        "packaging/jarvis-daemon.spec": "",
        "packaging/installer.nsi": (
            '!define JARVIS_VERSION "0.1.0"\n'
            f'VIProductVersion "{vi_version}"\n'
            "MUI_PAGE_LICENSE EdgeUpdate\\Clients tasklist "
            "VersionCompare\n"),
        "shell/src-tauri/tauri.conf.json": json.dumps({
            "version": "0.1.0",
            "bundle": {"active": False,
                       "createUpdaterArtifacts": False},
            "plugins": {"updater": {
                "pubkey": "REPLACE_WITH_TAURI_SIGNER_PUBLIC_KEY"}}}),
        "shell/src-tauri/Cargo.toml":
            'tauri = { version = "2" }\n',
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


def _dry_run(root, monkeypatch):
    bi = _load("c97_build_installer", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", root)
    return bi, bi.dry_run()


def test_build_dry_run_vi_version_drift(tmp_path, monkeypatch):
    _fake_tree(tmp_path, vi_version="0.0.9.0")
    _bi, manifest = _dry_run(tmp_path, monkeypatch)
    checks = {c["check"]: c["ok"] for c in manifest["checks"]}
    assert checks["installer-vi-version"] is False
    assert manifest["ok"] is False


def test_build_dry_run_vi_version_match_and_counts(
        tmp_path, monkeypatch):
    _fake_tree(tmp_path, vi_version="0.1.0.0")
    _bi, manifest = _dry_run(tmp_path, monkeypatch)
    checks = {c["check"]: c["ok"] for c in manifest["checks"]}
    assert checks["installer-vi-version"] is True
    assert checks["installer-version-matches-shell"] is True
    # Counts exact: ok is all-checks, distribution never ok
    # while honest warnings (unsigned etc.) remain.
    assert manifest["ok"] == all(c["ok"]
                                  for c in manifest["checks"])
    assert manifest["distribution_ok"] is False
    assert manifest["warnings"]


def test_build_dry_run_manifest_symlinked_dir_refused(
        tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    _fake_tree(real)
    tree = tmp_path / "tree"
    tree.mkdir()
    # Mirror the tree but packaging/ is a symlink elsewhere.
    import shutil
    for child in real.iterdir():
        if child.name == "packaging":
            continue
        if child.is_dir():
            shutil.copytree(child, tree / child.name)
        else:
            shutil.copy2(child, tree / child.name)
    (tree / "packaging").symlink_to(real / "packaging",
                                     target_is_directory=True)
    bi = _load("c97_build_installer2", "scripts/build_installer.py")
    monkeypatch.setattr(bi, "ROOT", tree)
    with pytest.raises(OSError):
        bi.dry_run()
    assert not (real / "packaging/build-manifest.json").exists()


# --- NSIS static guards ---------------------------------------------

def _nsi():
    return (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")


def test_nsi_instdir_windows_path_shapes():
    nsi = _nsi()
    # Drive-relative (C:Jarvis) and forward-slash roots refused:
    # third character must be a backslash.
    assert 'StrCpy $2 $INSTDIR 1 2' in nsi
    assert 'StrCmp $2 "\\" drive_ok bad' in nsi
    # Scan loop rejects /, dot segments, extra colons (ADS),
    # trailing dot/space aliasing.
    for marker in ("scan_loop", 'StrCmp $3 "/" bad',
                   'StrCmp $3 ":" bad'):
        assert marker in nsi, marker
    # Trailing-slash forms of profile/localappdata roots.
    assert 'StrCmp $INSTDIR "$PROFILE\\" bad' in nsi
    assert 'StrCmp $INSTDIR "$LOCALAPPDATA\\" bad' in nsi


def test_nsi_uninstall_never_deletes_user_data():
    nsi = _nsi()
    uninstall = nsi.split('Section "Uninstall"', 1)[1]
    assert 'RMDir /r "$INSTDIR"' not in uninstall
    assert "RMDir /r \"$APPDATA" not in uninstall
    assert 'Delete "$APPDATA' not in uninstall
    assert 'RMDir /r "$INSTDIR\\jarvis-daemon"' in uninstall


def test_nsi_upgrade_clears_stale_sidecar():
    nsi = _nsi()
    install = nsi.split('Section "JARVIS"', 1)[1].split(
        'Section "Uninstall"', 1)[0]
    # Stale sidecar files from an older version must not ride
    # beside the new daemon; only our own proven sidecar dir.
    assert 'IfFileExists "$INSTDIR\\jarvis-daemon\\' \
           'jarvis-daemon.exe"' in install
    assert install.index('RMDir /r "$INSTDIR\\jarvis-daemon"') < \
        install.index('File /r "..\\dist\\jarvis-daemon\\*.*"')


def test_installer_version_agrees_everywhere():
    import re
    nsi = _nsi()
    define = re.search(r'!define JARVIS_VERSION "([^"]+)"',
                       nsi).group(1)
    vi = re.search(r'VIProductVersion "([^"]+)"', nsi).group(1)
    conf = json.loads((ROOT / "shell/src-tauri/tauri.conf.json")
                      .read_text(encoding="utf-8"))
    cargo = (ROOT / "shell/src-tauri/Cargo.toml").read_text(
        encoding="utf-8")
    cargo_version = re.search(r'(?m)^version\s*=\s*"([^"]+)"',
                              cargo).group(1)
    assert define == conf["version"] == cargo_version
    assert vi == define + ".0"


# --- autostart + profile defaults -----------------------------------

def test_autostart_default_spec_relative_paths_absolute(
        tmp_path, monkeypatch):
    from friday.daemon.autostart import default_spec
    monkeypatch.chdir(tmp_path)
    (tmp_path / "root").mkdir()
    spec = default_spec(Path("root"),
                        profile_dir=Path("profiles/me"))
    assert Path(spec.working_dir).is_absolute()
    assert str(tmp_path / "profiles" / "me") in spec.arguments


def test_fresh_profile_defaults_safe_no_owner():
    from friday.profile.model import AutonomyLevel, Profile
    profile = Profile()
    assert profile.user_name == ""
    assert profile.is_enabled("voice_listening") is False
    assert profile.level("voice_listening") == AutonomyLevel.OFF
    assert profile.level("shopping_payments") == AutonomyLevel.ASK
    for preset in ("cautious", "balanced", "limitless"):
        profile.apply_preset(preset)
        assert profile.is_enabled("voice_listening") is False
        assert profile.level("shopping_payments") == \
            AutonomyLevel.ASK
