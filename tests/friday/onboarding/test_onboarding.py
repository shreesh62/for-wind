"""Slice 7 voice-model onboarding downloads."""
import hashlib

from friday.onboarding import (MANIFEST, ModelDownloader, ModelSpec,
                               manifest_view)

DATA = b"model-bytes-" * 1000
SHA = hashlib.sha256(DATA).hexdigest()


def spec(**kw):
    base = dict(id="test_model", role="wake", filename="m.onnx",
                url="https://example.invalid/m.onnx",
                licence="MIT", approx_bytes=len(DATA),
                sha256=SHA, hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


def opener_ok(url, headers):
    return 200, {}, [DATA[:5000], DATA[5000:]]


def test_manifest_licences_and_honest_unverified_hashes():
    view = manifest_view()
    assert {m["id"] for m in view["models"]} == {
        "hey_jarvis", "silero_vad", "whisper_cpp_large_v3_turbo",
        "whisper_cpp_base_q5_1", "whisper_cpp_small_q5_1",
        "whisper_cpp_large_v3_turbo_q5_0",
        "kokoro_voices", "kokoro_82m", "whisper_cpp_binary",
        "smart_turn_v3_2"}
    # download-all ships only the auto STT tier, never full model
    assert "whisper_cpp_large_v3_turbo" not in view["default_model_ids"]
    # Smart Turn is optional explicit-id only, never default
    assert "smart_turn_v3_2" not in view["default_model_ids"]
    assert sum(1 for i in view["default_model_ids"]
               if i.startswith("whisper_cpp_")
               and i != "whisper_cpp_binary") == 1
    licences = {m["id"]: m["licence"] for m in view["models"]}
    assert "Apache-2.0" in licences["hey_jarvis"]
    assert "MIT" in licences["silero_vad"]
    assert "MIT" in licences["whisper_cpp_large_v3_turbo"]
    assert "Apache-2.0" in licences["kokoro_82m"]
    # honesty: no invented hashes
    for m in MANIFEST:
        assert m.url.startswith("https://")
        if not m.hash_verified:
            assert m.sha256 is None
    assert view["unverified_hashes"] == []  # all pinned+verified


def test_no_consent_no_download(tmp_path):
    called = []
    dl = ModelDownloader(tmp_path, opener=lambda u, h: called.append(u))
    out = dl.download(spec(), consent=False)
    assert out.status == "needs_consent" and called == []


def test_unverified_hash_refused_without_explicit_allow(tmp_path):
    dl = ModelDownloader(tmp_path, opener=opener_ok)
    out = dl.download(spec(sha256=None, hash_verified=False),
                      consent=True)
    assert out.status == "unverified_hash"
    out2 = dl.download(spec(sha256=None, hash_verified=False),
                       consent=True, allow_unverified=True)
    assert out2.status == "installed"


def test_best_case_install_and_already_present(tmp_path):
    dl = ModelDownloader(tmp_path, opener=opener_ok)
    out = dl.download(spec(), consent=True)
    assert out.status == "installed"
    assert (tmp_path / "m.onnx").read_bytes() == DATA
    assert dl.download(spec(), consent=True).status == \
        "already_present"


def test_corrupt_checksum_quarantined_not_installed(tmp_path):
    dl = ModelDownloader(
        tmp_path,
        opener=lambda u, h: (200, {}, [b"x" * len(DATA)]))
    out = dl.download(spec(), consent=True)
    assert out.status == "checksum_failed"
    assert not (tmp_path / "m.onnx").exists()
    assert (tmp_path / "m.onnx.part.bad").exists()


def test_interrupted_then_resume_with_range(tmp_path):
    def flaky(url, headers):
        def gen():
            yield DATA[:4000]
            raise OSError("connection dropped")
        return 200, {}, gen()
    dl = ModelDownloader(tmp_path, opener=flaky)
    out = dl.download(spec(), consent=True)
    assert out.status == "interrupted"
    assert (tmp_path / "m.onnx.part").stat().st_size == 4000
    seen_headers = {}

    def resume(url, headers):
        seen_headers.update(headers)
        assert headers.get("Range") == "bytes=4000-"
        return 206, {}, [DATA[4000:]]
    dl2 = ModelDownloader(tmp_path, opener=resume)
    out2 = dl2.download(spec(), consent=True)
    assert out2.status == "installed"
    assert (tmp_path / "m.onnx").read_bytes() == DATA


def test_server_ignores_range_restarts_safely(tmp_path):
    (tmp_path / "m.onnx.part").write_bytes(DATA[:4000])
    dl = ModelDownloader(tmp_path, opener=opener_ok)  # 200, full body
    out = dl.download(spec(), consent=True)
    assert out.status == "installed"
    assert (tmp_path / "m.onnx").read_bytes() == DATA


def test_disk_full_and_size_cap(tmp_path):
    dl = ModelDownloader(tmp_path, opener=opener_ok,
                         free_space=lambda p: 1024)
    assert dl.download(spec(), consent=True).status == "disk_full"
    dl2 = ModelDownloader(tmp_path, opener=opener_ok, max_bytes=100)
    assert dl2.download(spec(), consent=True).status == "error"
    assert not (tmp_path / "m.onnx").exists()


def test_unsafe_filename_and_http_url_refused(tmp_path):
    dl = ModelDownloader(tmp_path, opener=opener_ok)
    assert dl.download(spec(filename="../evil.onnx"),
                       consent=True).status == "error"
    assert dl.download(spec(url="http://example.invalid/m.onnx"),
                       consent=True).status == "error"
