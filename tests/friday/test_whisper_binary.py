"""whisper-cli binary: pinned manifest, safe extract, resolution."""
import hashlib, io, zipfile
from pathlib import Path
from friday.onboarding import MANIFEST, ModelDownloader, ModelSpec
from friday.voice.interfaces import (build_voice_components,
                                     resolve_whisper_binary)

def make_zip(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()

ZIP = make_zip({"Release/whisper-cli.exe": b"MZ-fake",
                "Release/ggml.dll": b"dll"})
SHA = hashlib.sha256(ZIP).hexdigest()

def spec(**kw):
    base = dict(id="whisper_cpp_binary", role="stt_binary",
                filename="whisper-bin-x64.zip",
                url="https://example.invalid/whisper-bin-x64.zip",
                licence="MIT", approx_bytes=len(ZIP), sha256=SHA,
                hash_verified=True, pinned=True,
                extract_to="whisper.cpp",
                required_member="whisper.cpp/Release/whisper-cli.exe")
    base.update(kw); return ModelSpec(**base)

def opener(data):
    return lambda u, h: (200, {}, [data])

def test_manifest_binary_pinned_verified():
    m = [x for x in MANIFEST if x.id == "whisper_cpp_binary"][0]
    assert m.hash_verified and m.pinned and m.sha256
    assert m.url.startswith("https://github.com/ggml-org/whisper.cpp/")
    assert "b5907" in m.url and m.licence == "MIT"
    assert m.required_member.endswith("whisper-cli.exe")

def test_download_extracts_and_installed(tmp_path):
    dl = ModelDownloader(tmp_path, opener=opener(ZIP))
    assert not dl.installed(spec())
    out = dl.download(spec(), consent=True)
    assert out.status == "installed"
    assert (tmp_path/"whisper.cpp/Release/whisper-cli.exe").exists()
    assert (tmp_path/"whisper.cpp/Release/ggml.dll").exists()
    assert dl.installed(spec())
    assert dl.download(spec(), consent=True).status == "already_present"

def test_no_consent_no_binary(tmp_path):
    dl = ModelDownloader(tmp_path, opener=opener(ZIP))
    assert dl.download(spec(), consent=False).status == "needs_consent"
    assert not (tmp_path/"whisper.cpp").exists()

def test_corrupt_zip_checksum_quarantined(tmp_path):
    dl = ModelDownloader(tmp_path, opener=opener(b"corrupt"))
    assert dl.download(spec(), consent=True).status == "checksum_failed"
    assert not (tmp_path/"whisper.cpp").exists()

def test_traversal_member_refused(tmp_path):
    evil = make_zip({"../evil.exe": b"x",
                     "Release/whisper-cli.exe": b"MZ"})
    s = spec(sha256=hashlib.sha256(evil).hexdigest(),
             approx_bytes=len(evil))
    dl = ModelDownloader(tmp_path, opener=opener(evil))
    out = dl.download(s, consent=True)
    assert out.status == "error"
    assert not (tmp_path.parent/"evil.exe").exists()
    assert not (tmp_path/"whisper.cpp").exists()

def test_missing_required_member_refused(tmp_path):
    z = make_zip({"Release/other.exe": b"x"})
    s = spec(sha256=hashlib.sha256(z).hexdigest(), approx_bytes=len(z))
    dl = ModelDownloader(tmp_path, opener=opener(z))
    assert dl.download(s, consent=True).status == "error"
    assert not dl.installed(s)

def test_archive_present_member_missing_extracts_offline(tmp_path):
    (tmp_path/"whisper-bin-x64.zip").write_bytes(ZIP)
    def boom(u, h): raise AssertionError("network used")
    dl = ModelDownloader(tmp_path, opener=boom)
    assert dl.download(spec(), consent=True).status == "installed"
    assert dl.installed(spec())

def test_resolve_and_voice_ready_requires_binary(tmp_path):
    for f in ["hey_jarvis.onnx","silero_vad.onnx",
              "ggml-large-v3-turbo.bin","kokoro-v1.0.onnx",
              "voices-v1.0.bin"]:
        (tmp_path/f).write_bytes(b"x")
    built = build_voice_components(object(), tmp_path)
    # PATH may or may not have whisper-cli in CI; downloaded must win
    exe = tmp_path/"whisper.cpp/Release/whisper-cli.exe"
    exe.parent.mkdir(parents=True); exe.write_bytes(b"MZ")
    assert resolve_whisper_binary(tmp_path) == str(exe)
    built = build_voice_components(object(), tmp_path)
    assert built["files"]["stt_binary"] == "installed"
    assert built["ready"] is True
    assert built["components"]["stt"].binary == str(exe)
