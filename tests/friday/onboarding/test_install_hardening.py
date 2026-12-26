"""Stream A hard tests: pinned manifest + downloader failure modes."""
import errno
import hashlib
import io
import zipfile
from pathlib import Path

from friday.onboarding import MANIFEST, ModelDownloader, ModelSpec
from friday.onboarding.models import DownloadError, _default_opener

DATA = b"model-bytes-" * 1000
SHA = hashlib.sha256(DATA).hexdigest()


def spec(**kw):
    base = dict(id="t", role="wake", filename="m.onnx",
                url="https://example.invalid/m.onnx", licence="MIT",
                approx_bytes=len(DATA), exact_bytes=len(DATA),
                sha256=SHA, hash_verified=True, pinned=True)
    base.update(kw)
    return ModelSpec(**base)


def ok(url, headers):
    return 200, {"Content-Length": str(len(DATA))}, [DATA]


def test_manifest_all_pinned_immutable_verified():
    for m in MANIFEST:
        assert m.pinned and m.hash_verified, m.id
        assert m.sha256 and len(m.sha256) == 64, m.id
        assert m.exact_bytes and m.exact_bytes > 0, m.id
        assert "latest" not in m.url and "/master" not in m.url, m.url
        assert "resolve/main" not in m.url, m.url
        assert m.url.startswith("https://")


def test_corrupt_installed_not_installed_and_repaired(tmp_path):
    (tmp_path / "m.onnx").write_bytes(b"x")
    dl = ModelDownloader(tmp_path, opener=ok)
    assert dl.installed(spec()) is False
    assert dl.download(spec(), consent=True).status == "installed"
    assert (tmp_path / "m.onnx").read_bytes() == DATA
    assert dl.installed(spec()) is True


def test_truncated_clean_stream_not_installed(tmp_path):
    dl = ModelDownloader(
        tmp_path,
        opener=lambda u, h: (200, {"Content-Length": str(len(DATA))},
                             [DATA[:10]]))
    out = dl.download(spec(), consent=True)
    assert out.status == "interrupted"
    assert not (tmp_path / "m.onnx").exists()
    assert (tmp_path / "m.onnx.part").stat().st_size == 10


def test_per_spec_cap_blocks_oversize(tmp_path):
    big = DATA * 3
    dl = ModelDownloader(tmp_path,
                         opener=lambda u, h: (200, {}, [big]))
    out = dl.download(spec(), consent=True)
    assert out.status == "error" and "cap" in out.detail
    assert not (tmp_path / "m.onnx").exists()


def test_416_overlong_part_restarts_fresh(tmp_path):
    (tmp_path / "m.onnx.part").write_bytes(DATA[:100])
    calls = []

    def opener(url, headers):
        calls.append(headers.get("Range"))
        if headers.get("Range"):
            return 416, {}, []
        return ok(url, headers)

    dl = ModelDownloader(tmp_path, opener=opener)
    assert dl.download(spec(), consent=True).status == "installed"
    assert calls[0] is not None and calls[1] is None
    assert (tmp_path / "m.onnx").read_bytes() == DATA


def test_416_complete_part_installs_without_refetch(tmp_path):
    (tmp_path / "m.onnx.part").write_bytes(DATA)
    dl = ModelDownloader(tmp_path,
                         opener=lambda u, h: (416, {}, []))
    assert dl.download(spec(), consent=True).status == "installed"


def test_http_error_status_not_installed(tmp_path):
    dl = ModelDownloader(tmp_path,
                         opener=lambda u, h: (404, {}, [b"nope"]))
    out = dl.download(spec(), consent=True)
    assert out.status == "error"
    assert not (tmp_path / "m.onnx").exists()


def test_offline_interrupted_keeps_part(tmp_path):
    (tmp_path / "m.onnx.part").write_bytes(DATA[:100])

    def offline(url, headers):
        raise OSError("Name or service not known")

    dl = ModelDownloader(tmp_path, opener=offline)
    out = dl.download(spec(), consent=True)
    assert out.status == "interrupted"
    assert (tmp_path / "m.onnx.part").stat().st_size == 100


def test_disk_full_during_write(tmp_path, monkeypatch):
    real_open = Path.open

    def boom(self, mode="r", *a, **kw):
        fh = real_open(self, mode, *a, **kw)
        if "w" in mode or "a" in mode:
            class Wrap:
                def __enter__(self_):
                    return self_

                def __exit__(self_, *e):
                    fh.close()

                def write(self_, chunk):
                    raise OSError(errno.ENOSPC, "No space left")
            return Wrap()
        return fh

    monkeypatch.setattr(Path, "open", boom)
    dl = ModelDownloader(tmp_path, opener=ok)
    assert dl.download(spec(), consent=True).status == "disk_full"


def test_quarantine_cleaned_on_success(tmp_path):
    bad = tmp_path / "m.onnx.part.bad"
    bad.write_bytes(b"old corrupt")
    dl = ModelDownloader(tmp_path, opener=ok)
    assert dl.download(spec(), consent=True).status == "installed"
    assert not bad.exists()


def test_spaced_path_and_consent(tmp_path):
    spaced = tmp_path / "models with spaces"
    called = []
    dl = ModelDownloader(spaced,
                         opener=lambda u, h: called.append(u) or ok(u, h))
    assert dl.download(spec(), consent=False).status == \
        "needs_consent"
    assert called == []
    assert dl.download(spec(), consent=True).status == "installed"
    assert (spaced / "m.onnx").read_bytes() == DATA


def test_https_downgrade_redirect_refused(monkeypatch):
    # observer41: pinned_stream lane.  An http start URL is
    # refused before any fetch; a redirect landing on http
    # is refused and the stream closed.
    import friday.safety.web_fetch as wf

    calls = []
    closed = []

    class Ctx:
        def __enter__(self):
            return type("R", (), {
                "status": 200, "headers": {},
                "chunks": iter([b"x"]),
                "final_url": "http://example.invalid/m.onnx"})()

        def __exit__(self, *exc):
            closed.append(True)
            return False

    def fake_stream(method, url, **kw):
        calls.append((method, url, kw))
        return Ctx()

    monkeypatch.setattr(wf, "pinned_stream", fake_stream)
    try:
        _default_opener("http://example.invalid/m.onnx", {})
        raise AssertionError("http start was allowed")
    except DownloadError as exc:
        assert "must be https" in str(exc)
    assert calls == []
    try:
        _default_opener("https://example.invalid/m.onnx", {})
        raise AssertionError("downgrade was allowed")
    except DownloadError as exc:
        assert str(exc) == "refusing https downgrade redirect"
    assert closed == [True]
    assert calls[0][0] == "GET"


def test_archive_corrupt_member_repaired(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("Release/tool.exe", b"EXE-BYTES")
    blob = buf.getvalue()
    s = spec(filename="bin.zip",
                 url="https://example.invalid/bin.zip",
                 approx_bytes=len(blob),
             exact_bytes=len(blob),
             sha256=hashlib.sha256(blob).hexdigest(),
             extract_to="tool", required_member="tool/Release/tool.exe")
    (tmp_path / "bin.zip").write_bytes(blob)
    member = tmp_path / "tool" / "Release" / "tool.exe"
    member.parent.mkdir(parents=True)
    member.write_bytes(b"")  # corrupt/empty member
    dl = ModelDownloader(tmp_path, opener=ok)
    assert dl.installed(s) is False
    out = dl.download(s, consent=True)
    assert out.status == "installed"
    assert member.read_bytes() == b"EXE-BYTES"
    assert dl.installed(s) is True
