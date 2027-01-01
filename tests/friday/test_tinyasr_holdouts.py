"""TinyASR holdouts (2027-01-01): routing, only-engine
semantics, pack decompression, shim protocol failures,
manifest pins, build wiring. Voice stays off; nothing here
enables it."""
import gzip
import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from friday.voice.interfaces import (
    VoiceDependencyError, build_voice_components)
from friday.voice.tinyasr import (
    TinyAsrSTT, ensure_pack, legacy_stt_engine_notice,
    tinyasr_language, tinyasr_status)

LOUD = struct.pack("<h", 8000) * 16000  # 1s loud PCM


@pytest.mark.parametrize("lang,want", [
    ("en", "en"), ("en-US", "en"), ("hi", "hi"), ("Hindi", "hi"),
    ("hi-IN", "hi"), ("mr", "mr"), ("Marathi", "mr"),
    ("hinglish", "hi"), ("hi-en", "hi"), ("auto", "hi"),
    ("", "en"), (None, "en"), (42, "en"), ("fr", "en"),
])
def test_language_routing(lang, want):
    assert tinyasr_language(lang) == want


@pytest.mark.parametrize("setting", [
    "auto", "legacy-engine", "garbage", 42, True, ["tinyasr"],
])
def test_legacy_engine_choice_refused_visibly(setting):
    notice = legacy_stt_engine_notice(setting)
    assert "only speech recognition engine" in notice
    assert "no fallback" in notice
    # Caller data is never echoed into the notice.
    assert str(setting) not in notice


@pytest.mark.parametrize("setting", ["", None, "tinyasr",
                                     " TinyASR "])
def test_only_engine_choice_accepted(setting):
    assert legacy_stt_engine_notice(setting) == ""


def test_pack_decompress_once_and_corrupt_removed(tmp_path):
    payload = b"tzf-bytes" * 100
    (tmp_path / "en-ru-uk.tzf.gz").write_bytes(
        gzip.compress(payload))
    pack = ensure_pack(tmp_path, "en-ru-uk.tzf")
    assert pack.read_bytes() == payload
    (tmp_path / "hi-mr-ur.tzf.gz").write_bytes(b"not gzip")
    assert ensure_pack(tmp_path, "hi-mr-ur.tzf") is None
    assert not (tmp_path / "hi-mr-ur.tzf.gz").exists()
    assert ensure_pack(tmp_path, "missing.tzf") is None


def test_status_missing_everything(tmp_path):
    status = tinyasr_status(tmp_path)
    assert status["ready"] is False
    assert status["shim"] == "missing"


def test_transcribe_runner_and_silence(tmp_path):
    seen = {}

    def runner(req):
        seen.update(req)
        return "  Chrome खोलो  "

    stt = TinyAsrSTT(tmp_path, shim="/bin/true", runner=runner)
    assert stt.transcribe(LOUD, language="hinglish") == "Chrome खोलो"
    assert seen["lang"] == "hi"
    assert stt.transcribe(b"\x00\x00" * 16000) == ""


def test_transcribe_rejects_bad_audio_and_runner(tmp_path):
    stt = TinyAsrSTT(tmp_path, shim="/bin/true",
                     runner=lambda req: None)
    with pytest.raises(VoiceDependencyError):
        stt.transcribe("not bytes")
    with pytest.raises(VoiceDependencyError):
        stt.transcribe(LOUD)
    with pytest.raises(VoiceDependencyError):
        stt.transcribe(LOUD * 40)


def test_missing_pack_is_named(tmp_path):
    (tmp_path / "silero_vad.onnx").write_bytes(b"x")
    stt = TinyAsrSTT(tmp_path, shim="/bin/true")
    with pytest.raises(VoiceDependencyError, match="en-ru-uk"):
        stt.command()


def _fake_models(tmp_path, *, tiny=True):
    for name in ("hey_jarvis.onnx", "silero_vad.onnx",
                 "kokoro-v1.0.onnx", "voices-v1.0.bin"):
        (tmp_path / name).write_bytes(b"x")
    if tiny:
        shim_dir = tmp_path / "tinyasr"
        shim_dir.mkdir()
        (shim_dir / "tinyasr-shim").write_bytes(b"x")
        (shim_dir / "tinyasr-shim").chmod(0o755)
        for name in ("en-ru-uk.tzf.gz", "hi-mr-ur.tzf.gz"):
            (tmp_path / name).write_bytes(gzip.compress(b"x"))
    return tmp_path


def _profile(engine=""):
    return SimpleNamespace(
        language="hinglish",
        settings={"voice.stt_engine": engine} if engine else {})


def test_build_wires_tinyasr(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_STT_ENGINE", raising=False)
    out = build_voice_components(
        _profile(), _fake_models(tmp_path),
        specs={"cpus": 8, "ram_gb": 16})
    assert out["stt_engine"] == "tinyasr"
    assert isinstance(out["components"]["stt"], TinyAsrSTT)
    assert out["stt_notice"] == ""
    assert out["ready"] is True


@pytest.mark.parametrize("legacy", ["auto", "legacy-engine"])
def test_build_legacy_engine_refused_not_swapped(
        tmp_path, monkeypatch, legacy):
    # Even with TinyASR fully installed, an unmigrated legacy
    # choice is refused visibly, never silently swapped.
    monkeypatch.delenv("JARVIS_STT_ENGINE", raising=False)
    out = build_voice_components(
        _profile(legacy), _fake_models(tmp_path),
        specs={"cpus": 8, "ram_gb": 16})
    assert out["components"]["stt"] is None
    assert out["stt_engine"] == "missing"
    assert out["stt_engine_wanted"] == "tinyasr"
    assert "only speech recognition engine" in out["stt_notice"]
    assert out["ready"] is False


def test_build_legacy_env_engine_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_STT_ENGINE", "auto")
    out = build_voice_components(
        _profile(), _fake_models(tmp_path),
        specs={"cpus": 8, "ram_gb": 16})
    assert out["components"]["stt"] is None
    assert "only speech recognition engine" in out["stt_notice"]


def test_build_missing_tinyasr_honest_no_fallback(
        tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_STT_ENGINE", raising=False)
    out = build_voice_components(
        _profile("tinyasr"), _fake_models(tmp_path, tiny=False),
        specs={"cpus": 8, "ram_gb": 16})
    assert out["components"]["stt"] is None
    assert out["stt_engine"] == "missing"
    assert out["files"]["stt"] == "missing"
    assert "not ready" in out["stt_notice"]
    assert "No fallback" in out["stt_notice"]
    assert out["ready"] is False


def test_manifest_pins():
    from friday.onboarding.models import (
        MANIFEST, _spec_error, default_download_specs)
    packs = {s.id: s for s in MANIFEST if s.role == "stt_pack"}
    assert set(packs) == {"tinyasr_en_ru_uk", "tinyasr_hi_mr_ur"}
    for spec in packs.values():
        assert spec.licence == "Apache-2.0"
        assert _spec_error(spec) == ""
        assert "688bb321" in spec.url
    defaults = {s.id for s in default_download_specs(
        language="hinglish")}
    assert set(packs) <= defaults
    # No second STT engine in the manifest, in any role.
    assert {s.role for s in MANIFEST} <= {
        "wake", "vad", "stt_pack", "tts", "turn"}
    assert all(s.role != "binary" for s in MANIFEST)


def test_registry_setting_only_tinyasr():
    from friday.profile.registry import core_registry
    reg = core_registry()
    assert reg.resolve({})["voice.stt_engine"] == "tinyasr"
    assert reg.resolve({"voice.stt_engine": "tinyasr"})[
        "voice.stt_engine"] == "tinyasr"
    schema = {s["key"]: s for s in reg.json_schema()["settings"]}
    assert schema["voice.stt_engine"]["choices"] == ["tinyasr"]
    assert schema["voice.stt_engine"]["default"] == "tinyasr"


@pytest.mark.parametrize("legacy", ["auto", "legacy-engine",
                                    "", 42])
def test_legacy_setting_migrates_with_visible_note(legacy):
    from friday.profile.registry import (
        core_registry, migrate_settings)
    migrated, notes = migrate_settings(
        {"voice.stt_engine": legacy})
    assert migrated["voice.stt_engine"] == "tinyasr"
    assert notes and "only speech recognition engine" in notes[0]
    assert "no fallback" in notes[0]
    # Resolve (profile load path) lands on the one engine.
    assert core_registry().resolve(
        {"voice.stt_engine": legacy})[
            "voice.stt_engine"] == "tinyasr"


def test_profile_load_carries_migration_note():
    from friday.profile.model import Profile
    profile = Profile.from_dict({
        "identity": {"user_name": "T"},
        "settings": {"voice.stt_engine": "auto"}})
    assert profile.settings["voice.stt_engine"] == "tinyasr"
    assert profile.settings_migration_notes
    assert "only speech recognition engine" in \
        profile.settings_migration_notes[0]
    # Notes are load-time only, never serialised back.
    assert "settings_migration_notes" not in profile.to_dict()
