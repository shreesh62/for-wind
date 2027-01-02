"""Run71 holdouts: voice-pack catalogue/config, installer
declared files, runtime pack manifest/fingerprints, mic wav
roundtrip, frozen entrypoint probe, installer builder
artifact verification, long-running watcher/shim waits.

Unseen names/geometry; production code has no test logic.
Voice stays OFF: nothing here enables listening; the shim
below is a fake process, no microphone is opened.
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import struct
import sys
import time
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOUD = struct.pack("<8000h", *([9000, -9000] * 4000))


def _load_installer():
    spec = importlib.util.spec_from_file_location(
        "bi_run71", ROOT / "scripts/build_installer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dry_checks(tmp_path, monkeypatch, files):
    bi = _load_installer()
    for rel, body in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    manifest = bi.dry_run()
    return {c["check"]: c["ok"] for c in manifest["checks"]}, \
        manifest


def _nsi():
    return (ROOT / "packaging/installer.nsi").read_text(
        encoding="utf-8")


# ------------------------------------------------ voice catalogue

def test_catalogue_defaults_declared_and_dropped_voice_refused():
    from friday.voice.interfaces import (
        DEFAULT_VOICE, KokoroTTS, VOICE_BY_ID, VOICE_CATALOG,
        resolve_voice)
    ids = [v["id"] for v in VOICE_CATALOG]
    assert len(ids) == len(set(ids))
    assert set(DEFAULT_VOICE.values()) <= set(ids)
    for entry in VOICE_CATALOG:
        assert entry["family"] in ("en", "hi")
        assert (entry["lang"] == "hi") == \
            (entry["family"] == "hi")
        assert VOICE_BY_ID[entry["id"]] is entry
    # A dropped-engine voice id is not a catalogue setting:
    # it substitutes visibly to the normal default.
    out = resolve_voice("en", "piper-en-amy")
    assert out["id"] == DEFAULT_VOICE["en"]
    assert out["substituted"] is True
    assert out["requested"] == ""
    view = KokoroTTS(voice="piper-en-amy").settings_view()
    assert view["selected"] == ""
    assert view["voice"] == DEFAULT_VOICE["en"]


def test_voice_speed_zero_clamps_like_settings_and_preview():
    from friday.voice.interfaces import KokoroTTS
    assert KokoroTTS(speed=0).speed == 0.5
    assert KokoroTTS(speed=-3).speed == 0.5
    assert KokoroTTS(speed=float("nan")).speed == 0.95
    assert KokoroTTS(speed="fast").speed == 0.95
    assert KokoroTTS(speed=True).speed == 0.95


# --------------------------------------- runtime pack manifest

def test_manifest_matches_declared_runtime_packs():
    from friday.onboarding.models import (
        MANIFEST, _spec_error, default_download_specs,
        manifest_view)
    from friday.voice.tinyasr import PACKS
    assert all(_spec_error(m) == "" for m in MANIFEST)
    ids = [m.id for m in MANIFEST]
    assert len(ids) == len(set(ids))
    filenames = [m.filename for m in MANIFEST]
    assert len(filenames) == len(set(filenames))
    stt = {m.filename for m in MANIFEST if m.role == "stt_pack"}
    assert stt == {name + ".gz" for name in set(PACKS.values())}
    defaults = default_download_specs()
    assert all(m.role != "turn" for m in defaults)
    view = manifest_view()
    assert view["default_model_ids"] == [m.id for m in defaults]
    assert view["total_approx_bytes"] == sum(
        m.approx_bytes for m in defaults)
    assert view["unverified_hashes"] == []


def _spec(**over):
    from friday.onboarding.models import ModelSpec
    base = dict(
        id="extra_voice", role="tts",
        filename="extra-voice.onnx",
        url="https://example.com/releases/v9/extra-voice.onnx",
        licence="Apache-2.0", approx_bytes=100,
        exact_bytes=100, sha256="b" * 64,
        hash_verified=True, pinned=True,
        source="example releases", note="extra voice pack")
    base.update(over)
    return ModelSpec(**base)


@pytest.mark.parametrize("over", [
    {"id": "piper_amy"},
    {"filename": "piper-amy.onnx",
     "url": "https://example.com/releases/v9/piper-amy.onnx"},
    {"note": "piper voice pack"},
    {"source": "ｐｉｐｅｒ releases"},
    {"id": "edge_tts_voice"},
    {"id": "pvporcupine_wake", "role": "wake"},
    {"id": "whis" "per_stt", "role": "stt_pack",
     "filename": "extra.tzf.gz",
     "url": "https://example.com/releases/v9/extra.tzf.gz"},
])
def test_dropped_engine_pack_spec_refused(over):
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec(**over)) != ""


def test_declared_pack_spec_still_accepted():
    from friday.onboarding.models import _spec_error
    assert _spec_error(_spec()) == ""


# ------------------------------------------ pack fingerprints

def test_garbage_pack_gz_beside_unpacked_not_installed(tmp_path):
    from friday.voice.tinyasr import ensure_pack, tinyasr_status
    (tmp_path / "en-ru-uk.tzf").write_bytes(b"old unpacked")
    (tmp_path / "en-ru-uk.tzf.gz").write_bytes(b"not gzip at all")
    # Status must agree with ensure_pack: the garbage .gz
    # is the source of truth and both copies are refused,
    # so "installed" here would open the mic on a pack
    # that start-up then quarantines.
    assert tinyasr_status(tmp_path)["en-ru-uk.tzf"] == "missing"
    assert ensure_pack(tmp_path, "en-ru-uk.tzf") is None
    assert not (tmp_path / "en-ru-uk.tzf.gz").exists()
    assert not (tmp_path / "en-ru-uk.tzf").exists()


def test_unreadable_pack_gz_is_kept_not_discarded(
        tmp_path, monkeypatch):
    import friday.voice.tinyasr as tiny
    from friday.onboarding.models import MANIFEST
    pin = next(m for m in MANIFEST
               if m.filename == "hi-mr-ur.tzf.gz")
    gz = tmp_path / "hi-mr-ur.tzf.gz"
    gz.write_bytes(b"\x1f\x8b" + b"\0" * (pin.exact_bytes - 2))
    monkeypatch.setattr(tiny, "_sha256_file", lambda p: None)
    assert tiny.ensure_pack(tmp_path, "hi-mr-ur.tzf") is None
    assert gz.exists()  # unproven, not proven corrupt


# ------------------------------------------------ mic wav frames

def test_wav_frame_roundtrip_exact(tmp_path):
    from friday.voice.tinyasr import TinyAsrSTT
    seen = {}

    def runner(req):
        with wave.open(req["wav"], "rb") as wf:
            seen["channels"] = wf.getnchannels()
            seen["width"] = wf.getsampwidth()
            seen["rate"] = wf.getframerate()
            seen["frames"] = wf.readframes(wf.getnframes())
        return "open the panel"

    stt = TinyAsrSTT(tmp_path, runner=runner)
    # Odd trailing byte is half a sample: dropped, frames
    # round-trip byte-exact.
    assert stt.transcribe(LOUD + b"\x7f") == "open the panel"
    assert seen == {"channels": 1, "width": 2, "rate": 16000,
                    "frames": LOUD}


def test_oversized_and_silent_audio_never_reach_runner(tmp_path):
    from friday.voice.interfaces import (
        MAX_AUDIO_BYTES, VoiceDependencyError)
    from friday.voice.tinyasr import TinyAsrSTT
    calls = []
    stt = TinyAsrSTT(
        tmp_path, runner=lambda req: calls.append(req) or "x")
    with pytest.raises(VoiceDependencyError):
        stt.transcribe(b"\x01\x02" * (MAX_AUDIO_BYTES // 2 + 4))
    assert stt.transcribe(b"\x00\x00" * 8000) == ""
    assert calls == []


# ------------------------------------------- frozen entrypoint

def test_frozen_probe_skips_placeholder_for_nested(tmp_path):
    from friday.daemon.autostart import default_spec
    (tmp_path / "jarvis-daemon.exe").write_bytes(b"")
    nested = tmp_path / "jarvis-daemon"
    nested.mkdir()
    exe = nested / "jarvis-daemon.exe"
    exe.write_bytes(b"MZ" + b"\0" * 64)
    assert default_spec(tmp_path).command == str(exe)


def test_frozen_probe_placeholder_only_falls_back_to_python(
        tmp_path):
    from friday.daemon.autostart import default_spec
    (tmp_path / "jarvis-daemon.exe").write_bytes(b"")
    spec = default_spec(tmp_path, python=sys.executable)
    # Windows swaps python.exe for its pythonw.exe
    # sibling (no console at logon, run72); either is
    # the python fallback, never the placeholder exe.
    assert spec.command in (
        sys.executable,
        str(Path(sys.executable).with_name("pythonw.exe")))
    assert spec.arguments.startswith("-m friday.daemon")


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink")
def test_frozen_probe_symlink_is_not_the_daemon(tmp_path):
    from friday.daemon.autostart import default_spec
    elsewhere = tmp_path / "elsewhere.exe"
    elsewhere.write_bytes(b"MZ" + b"\0" * 64)
    (tmp_path / "jarvis-daemon.exe").symlink_to(elsewhere)
    spec = default_spec(tmp_path, python=sys.executable)
    assert spec.command == sys.executable


# ----------------------------------------- installer declared

def test_installer_embeds_exactly_declared_files(
        tmp_path, monkeypatch):
    checks, _ = _dry_checks(
        tmp_path, monkeypatch,
        {"packaging/installer.nsi": _nsi()})
    assert checks["installer-nsi:declared-files"] is True
    # README.md is a declared shipped input now.
    assert "exists:README.md" in checks


@pytest.mark.parametrize("mutate", [
    lambda s: s + '\n  File "..\\notes-secret.txt"\n',
    lambda s: s + '\n  ReserveFile "..\\extra.bin"\n',
    lambda s: s + '\n  File "..\\LICENSE"\n',
    lambda s: s.replace('  File "..\\README.md"\n', ""),
    lambda s: s.replace(
        'File /r "..\\dist\\jarvis-daemon\\*.*"',
        'File /r "..\\friday\\*.*"'),
    lambda s: s.replace(
        'File "..\\NOTICE.md"',
        'File /oname=NOTICE.md "..\\NOTICE.md"'),
])
def test_installer_undeclared_file_line_fails(
        tmp_path, monkeypatch, mutate):
    checks, _ = _dry_checks(
        tmp_path, monkeypatch,
        {"packaging/installer.nsi": mutate(_nsi())})
    assert checks["installer-nsi:declared-files"] is False


def test_commented_file_line_is_not_shipped(tmp_path, monkeypatch):
    checks, _ = _dry_checks(
        tmp_path, monkeypatch,
        {"packaging/installer.nsi":
         _nsi() + '\n  ; File "..\\notes-secret.txt"\n'})
    assert checks["installer-nsi:declared-files"] is True


# ------------------------------------------- installer builder

def _pe_bytes(size=1024):
    blob = bytearray(size)
    blob[0:2] = b"MZ"
    blob[0x3C:0x40] = (128).to_bytes(4, "little")
    blob[128:132] = b"PE\x00\x00"
    return bytes(blob)


def test_pe_probe_and_artifact_freshness(tmp_path):
    bi = _load_installer()
    setup = tmp_path / "Jarvis-Setup.exe"
    setup.write_bytes(b"not an installer" * 100)
    assert bi._is_pe_executable(setup) is False
    setup.write_bytes(_pe_bytes())
    assert bi._is_pe_executable(setup) is True
    before = bi._artifact_stat(setup)
    assert bi._artifact_fresh(setup, before) is False
    setup.write_bytes(_pe_bytes(2048))
    assert bi._artifact_fresh(setup, before) is True
    assert bi._resolve_tool("../makensis") is None
    assert bi._resolve_tool("-makensis") is None
    assert bi._resolve_tool("make nsis") is None


def _fake_build(tmp_path, monkeypatch, post_ok):
    bi = _load_installer()
    monkeypatch.setattr(bi, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    # CI Windows python is not a venv; real_build
    # refuses to pip-install into it (run72). Simulate
    # the build venv the fake build stands in for.
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "venv"))
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path))
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    manifests = iter([
        {"ok": True, "warnings": [], "checks": []},
        {"ok": post_ok, "warnings": [],
         "manifest_path": str(tmp_path / "m.json"),
         "checks": [{"check": "dist-no-runtime-or-secret-files",
                     "ok": post_ok}]},
    ])
    monkeypatch.setattr(bi, "dry_run",
                        lambda **kw: next(manifests))
    monkeypatch.setattr(bi, "_resolve_tool", lambda name: name)
    counter = {"n": 0}

    class FakePopen:
        def __init__(self, cmd, **kw):
            self.returncode = 0
            counter["n"] += 1
            for rel in ("dist/jarvis-daemon/jarvis-daemon.exe",
                        "shell/src-tauri/target/release/"
                        "Jarvis.exe",
                        "Jarvis-Setup.exe"):
                path = tmp_path / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(
                    _pe_bytes(1024 + counter["n"] * 16))

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(bi.subprocess, "Popen", FakePopen)
    return bi


def test_real_build_reverifies_what_it_built(
        tmp_path, monkeypatch):
    bi = _fake_build(tmp_path, monkeypatch, post_ok=False)
    result = bi.real_build()
    assert result["ok"] is False
    assert "post-build" in result["detail"]
    assert "dist-no-runtime-or-secret-files" in result["detail"]


def test_real_build_reports_setup_hash(tmp_path, monkeypatch):
    bi = _fake_build(tmp_path, monkeypatch, post_ok=True)
    result = bi.real_build()
    assert result["ok"] is True
    setup = (tmp_path / "Jarvis-Setup.exe").read_bytes()
    assert result["setup_sha256"] == \
        hashlib.sha256(setup).hexdigest()


# ------------------------------------- long-running watcher

def test_watcher_kill_waits_for_process_exit():
    from friday.bounded_subprocess import run_bounded
    started = time.monotonic()
    result = run_bounded(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        timeout_s=30,
        kill_fn=lambda: time.monotonic() - started > 0.3)
    assert result.killed is True
    assert result.returncode is not None
    assert result.elapsed_s < 10


def test_shim_stderr_flood_does_not_wedge_request(tmp_path):
    from friday.voice.tinyasr import TinyAsrSTT
    (tmp_path / "silero_vad.onnx").write_bytes(b"vad")
    (tmp_path / "en-ru-uk.tzf").write_bytes(b"pack-en")
    (tmp_path / "hi-mr-ur.tzf").write_bytes(b"pack-hi")
    # A shebang script cannot exec on Windows (run72);
    # there the shim is a .cmd wrapping the same python.
    body = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    sys.stderr.write('log line\\n' * 40000)\n"
        "    sys.stderr.flush()\n"
        "    print(json.dumps({'text': 'panel kholo'}),"
        " flush=True)\n")
    if os.name == "nt":
        script = tmp_path / "fake-shim.py"
        script.write_text(body, encoding="utf-8")
        shim = tmp_path / "fake-shim.cmd"
        shim.write_text(
            f'@"{sys.executable}" "{script}" %*\r\n',
            encoding="utf-8")
    else:
        shim = tmp_path / "fake-shim"
        shim.write_text(f"#!{sys.executable}\n" + body,
                        encoding="utf-8")
        shim.chmod(0o755)
    stt = TinyAsrSTT(tmp_path, shim=str(shim), timeout=15)
    proc = None
    try:
        assert stt.transcribe(LOUD) == "panel kholo"
        proc = stt._proc
        assert proc is not None and proc.poll() is None
    finally:
        stt.close()
    # Kill reaps: no zombie left for the session to collect.
    assert proc is not None and proc.poll() is not None
