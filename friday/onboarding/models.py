"""Voice model download-onboarding.

One voice path: LiveKit hey_jarvis wake, Silero VAD, whisper.cpp
STT auto-tier, Kokoro-onnx TTS, optional Smart Turn. Models
download once, only with explicit user consent, into the
profile/shared Models folder.

Every manifest entry is pinned to an immutable URL (release tag,
commit, or HF revision -- never latest/master/main) with an exact
byte size and a sha256 verified by a real download on
2026-12-20. The downloader refuses https downgrades, caps each
download per-spec, validates Content-Length/exact length,
recovers from HTTP 416, quarantines checksum failures (cleaned
on later success), and reports a corrupt/truncated file as NOT
installed so re-download repairs it.
"""
from __future__ import annotations

import errno
import hashlib
import shutil
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, List, Optional

_CHUNK = 256 * 1024
_HF_REV = "5359861c739e955e79d9a303bcbc70fb988958b1"
_SILERO_COMMIT = "63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01"


@dataclass(frozen=True)
class ModelSpec:
    id: str
    role: str
    filename: str
    url: str
    licence: str
    approx_bytes: int
    sha256: Optional[str] = None
    hash_verified: bool = False
    pinned: bool = False
    source: str = ""
    note: str = ""
    extract_to: str = ""
    required_member: str = ""
    tier: str = ""
    exact_bytes: Optional[int] = None

    def to_dict(self) -> dict:
        return {"id": self.id, "role": self.role,
                "filename": self.filename, "url": self.url,
                "licence": self.licence,
                "approx_bytes": self.approx_bytes,
                "exact_bytes": self.exact_bytes,
                "sha256": self.sha256,
                "hash_verified": self.hash_verified,
                "pinned": self.pinned, "source": self.source,
                "note": self.note, "extract_to": self.extract_to,
                "required_member": self.required_member,
                "tier": self.tier}


def _spec(**kw) -> ModelSpec:
    kw.setdefault("hash_verified", True)
    kw.setdefault("pinned", True)
    kw["approx_bytes"] = kw["exact_bytes"]
    return ModelSpec(**kw)


MANIFEST: List[ModelSpec] = [
    _spec(id="hey_jarvis", role="wake", filename="hey_jarvis.onnx",
          url="https://github.com/livekit/livekit-wakeword/"
              "releases/download/v2.2.0/hey_jarvis.onnx",
          licence="Apache-2.0", exact_bytes=7406177,
          sha256="8b554c50809888ac14f67fa21acc3bd85e58f5678ee4f2be5d0041f9a2e62843",
          source="github.com/livekit/livekit-wakeword v2.2.0",
          note="sha256+size verified by real download 2026-12-20"),
    _spec(id="silero_vad", role="vad", filename="silero_vad.onnx",
          url="https://raw.githubusercontent.com/snakers4/"
              f"silero-vad/{_SILERO_COMMIT}/src/silero_vad/data/"
              "silero_vad.onnx",
          licence="MIT", exact_bytes=2204103,
          sha256="f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
          source="github.com/snakers4/silero-vad v6.3 commit",
          note="sha256+size verified by real download 2026-12-20"),
    _spec(id="whisper_cpp_base_q5_1", role="stt",
          filename="ggml-base-q5_1.bin",
          url="https://huggingface.co/ggerganov/whisper.cpp/"
              f"resolve/{_HF_REV}/ggml-base-q5_1.bin",
          licence="MIT", exact_bytes=59707625,
          sha256="422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898", tier="base-q5_1",
          source="huggingface.co/ggerganov/whisper.cpp pinned rev",
          note="fastest CPU tier; verified 2026-12-20"),
    _spec(id="whisper_cpp_small_q5_1", role="stt",
          filename="ggml-small-q5_1.bin",
          url="https://huggingface.co/ggerganov/whisper.cpp/"
              f"resolve/{_HF_REV}/ggml-small-q5_1.bin",
          licence="MIT", exact_bytes=190085487,
          sha256="ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb", tier="small-q5_1",
          source="huggingface.co/ggerganov/whisper.cpp pinned rev",
          note="fast CPU tier; verified 2026-12-20"),
    _spec(id="whisper_cpp_large_v3_turbo_q5_0", role="stt",
          filename="ggml-large-v3-turbo-q5_0.bin",
          url="https://huggingface.co/ggerganov/whisper.cpp/"
              f"resolve/{_HF_REV}/ggml-large-v3-turbo-q5_0.bin",
          licence="MIT", exact_bytes=574041195,
          sha256="394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2", tier="large-v3-turbo-q5_0",
          source="huggingface.co/ggerganov/whisper.cpp pinned rev",
          note="balanced quantized tier; verified 2026-12-20"),
    _spec(id="whisper_cpp_large_v3_turbo", role="stt",
          filename="ggml-large-v3-turbo.bin",
          url="https://huggingface.co/ggerganov/whisper.cpp/"
              f"resolve/{_HF_REV}/ggml-large-v3-turbo.bin",
          licence="MIT", exact_bytes=1624555275,
          sha256="1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69", tier="large-v3-turbo",
          source="huggingface.co/ggerganov/whisper.cpp pinned rev",
          note="full quality, explicit choice only; never "
               "auto-downloaded; verified 2026-12-20"),
    _spec(id="whisper_cpp_binary", role="stt_binary",
          filename="whisper-bin-x64.zip",
          url="https://github.com/ggml-org/whisper.cpp/releases/"
              "download/b5907/whisper-bin-x64.zip",
          licence="MIT", exact_bytes=9168428,
          sha256="ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b",
          source="github.com/ggml-org/whisper.cpp release b5907",
          note="Windows x64 CPU binary; verified 2026-12-20",
          extract_to="whisper.cpp",
          required_member="whisper.cpp/Release/whisper-cli.exe"),
    _spec(id="kokoro_82m", role="tts", filename="kokoro-v1.0.onnx",
          url="https://github.com/thewh1teagle/kokoro-onnx/"
              "releases/download/model-files-v1.0/kokoro-v1.0.onnx",
          licence="Apache-2.0", exact_bytes=325532387,
          sha256="7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
          source="github.com/thewh1teagle/kokoro-onnx "
                 "model-files-v1.0",
          note="verified 2026-12-20"),
    _spec(id="kokoro_voices", role="tts", filename="voices-v1.0.bin",
          url="https://github.com/thewh1teagle/kokoro-onnx/"
              "releases/download/model-files-v1.0/voices-v1.0.bin",
          licence="Apache-2.0", exact_bytes=28214398,
          sha256="bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
          source="github.com/thewh1teagle/kokoro-onnx "
                 "model-files-v1.0",
          note="verified 2026-12-20"),
    _spec(id="smart_turn_v3_2", role="turn",
          filename="smart-turn-v3.2-cpu.onnx",
          url="https://huggingface.co/pipecat-ai/smart-turn-v3/"
              "resolve/f766f81d3cfdf7737ac64aad813d91bbfd56bf93/"
              "smart-turn-v3.2-cpu.onnx",
          licence="BSD-2-Clause", exact_bytes=8679182,
          sha256="2bb026316b14a660486a75b1733cd3fbab8c2fd0314dc9af7be49f8cca967e4f",
          source="huggingface.co/pipecat-ai/smart-turn-v3 pinned rev",
          note="OPTIONAL end-of-turn; explicit id only, never "
               "default; verified 2026-12-20"),
]


def default_download_specs(specs=None, language: str = "") -> List[ModelSpec]:
    from friday.voice.interfaces import choose_stt_tier
    tier = choose_stt_tier(specs, language=language)["tier"]
    return [m for m in MANIFEST
            if m.role != "turn"
            and (m.role != "stt" or m.tier == tier)]


def manifest_view(specs=None, language: str = "") -> dict:
    defaults = default_download_specs(specs, language=language)
    return {"models": [m.to_dict() for m in MANIFEST],
            "default_model_ids": [m.id for m in defaults],
            "total_approx_bytes": sum(m.approx_bytes
                                      for m in defaults),
            "unverified_hashes": [m.id for m in MANIFEST
                                  if not m.hash_verified]}


class DownloadError(RuntimeError):
    pass


@dataclass
class DownloadResult:
    status: str
    detail: str = ""
    path: str = ""
    bytes_downloaded: int = 0


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse https -> http downgrade redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old = urllib.parse.urlparse(req.full_url)
        new = urllib.parse.urlparse(newurl)
        if old.scheme == "https" and new.scheme != "https":
            raise DownloadError(
                f"refusing https downgrade redirect to {newurl}")
        return super().redirect_request(req, fp, code, msg,
                                        headers, newurl)


def _default_opener(url: str, headers: Dict[str, str]):
    req = urllib.request.Request(url, headers=headers)
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
    try:
        resp = opener.open(req, timeout=60)
    except urllib.error.HTTPError as exc:
        # Surface status (404/416/...) to the caller instead of
        # raising, so resume recovery can act on it.
        return exc.code, dict(exc.headers or {}), []
    if not resp.geturl().startswith("https://"):
        resp.close()
        raise DownloadError("refusing https downgrade redirect")

    def _chunks():
        # Fixed-size reads, never line iteration: progress and
        # cancel are checked per chunk, and a binary model with
        # no newline for megabytes must not arrive as one blob.
        try:
            while True:
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                yield chunk
        finally:
            resp.close()

    return resp.status, dict(resp.headers), _chunks()


class ModelDownloader:
    """opener(url, headers) -> (status, headers, byte-iterator)."""

    def __init__(self, models_dir: Path, *,
                 opener: Callable = _default_opener,
                 free_space: Optional[Callable[[Path], int]] = None,
                 max_bytes: int = 2_000_000_000) -> None:
        self.dir = Path(models_dir)
        self.opener = opener
        self.free_space = free_space or (
            lambda p: shutil.disk_usage(
                p if p.exists() else p.parent).free)
        self.max_bytes = max_bytes

    # -- verification -------------------------------------------------
    def _file_ok(self, spec: ModelSpec, path: Path) -> bool:
        if not path.is_file():
            return False
        size = path.stat().st_size
        if spec.exact_bytes is not None:
            if size != spec.exact_bytes:
                return False
        elif size < int(spec.approx_bytes * 0.9):
            return False
        if spec.sha256 and spec.hash_verified:
            return self._sha_file(path) == spec.sha256
        return size > 0

    def installed(self, spec: ModelSpec) -> bool:
        """True only for a verified-complete install; a corrupt or
        truncated file reports False so download repairs it."""
        dest = self.dir / spec.filename
        if spec.required_member:
            member = self.dir / spec.required_member
            return (member.is_file() and member.stat().st_size > 0
                    and self._file_ok(spec, dest))
        return self._file_ok(spec, dest)

    def partial_bytes(self, spec: ModelSpec) -> int:
        """Bytes already on disk that a resume can continue from."""
        dest = self.dir / spec.filename
        part = dest.with_name(dest.name + ".part")
        try:
            size = part.stat().st_size if part.is_file() else 0
        except OSError:
            return 0
        if spec.exact_bytes is not None and size > spec.exact_bytes:
            return 0        # over-long part can never resume
        return size

    def state(self, spec: ModelSpec, *, verify: bool = False) -> dict:
        """Cheap on-disk state for panel polling / doctor.

        ``verify=False`` stats only (no hashing a 1.6 GB file on
        every poll): a right-sized file reports ``installed`` with
        ``hash_verified=False``. ``verify=True`` hashes, so a
        same-size corrupt file reports ``corrupt``. A wrong-size
        file is corrupt either way; a ``.part`` is ``partial`` and
        resumable; a quarantined ``.part.bad`` is reported, never
        silently treated as installed.
        """
        dest = self.dir / spec.filename
        total = spec.exact_bytes or spec.approx_bytes
        partial = self.partial_bytes(spec)
        quarantined = dest.with_name(
            dest.name + ".part.bad").is_file()
        present = dest.stat().st_size if dest.is_file() else 0
        member_missing = bool(
            spec.required_member
            and not (self.dir / spec.required_member).is_file())
        if present:
            size_ok = (present == spec.exact_bytes
                       if spec.exact_bytes is not None
                       else present >= int(spec.approx_bytes * 0.9))
            if not size_ok:
                status = "corrupt"
            elif verify and not self.installed(spec):
                status = "corrupt"
            elif member_missing and not verify:
                # Archive present, extracted member gone: a local
                # re-extract repairs it, no network needed.
                status = "corrupt"
            else:
                status = "installed"
        elif partial:
            status = "partial"
        elif quarantined:
            status = "quarantined"
        else:
            status = "missing"
        done = total if status == "installed" else partial
        return {
            "id": spec.id, "status": status,
            "installed": status == "installed",
            "bytes_present": present, "partial_bytes": partial,
            "total_bytes": total,
            "percent": (round(100.0 * done / total, 1)
                        if total else 0.0),
            "resumable": bool(partial and status != "installed"),
            "quarantined": quarantined,
            "member_missing": member_missing,
            "hash_verified": bool(verify
                                  and status == "installed"),
        }

    def _cap(self, spec: ModelSpec) -> int:
        if spec.exact_bytes is not None:
            per_spec = int(spec.exact_bytes * 1.02) + 4096
        else:
            per_spec = int(spec.approx_bytes * 1.5) + 1_000_000
        return min(self.max_bytes, per_spec)

    def _quarantine(self, part: Path) -> Path:
        bad = part.with_name(part.name + ".bad")
        bad.unlink(missing_ok=True)   # keep only latest quarantine
        part.replace(bad)
        return bad

    def _clean_leftovers(self, dest: Path) -> None:
        for suffix in (".part", ".part.bad"):
            (dest.with_name(dest.name + suffix)).unlink(
                missing_ok=True)

    # -- archive ------------------------------------------------------
    def _extract_archive(self, spec: ModelSpec,
                         archive: Path) -> DownloadResult:
        dest_root = self.dir / spec.extract_to
        staging = self.dir / (spec.extract_to + ".staging")
        try:
            with zipfile.ZipFile(archive) as zf:
                infos = zf.infolist()
                if sum(i.file_size for i in infos) > self.max_bytes:
                    return DownloadResult(
                        "error", "archive expands past size cap; "
                        "not extracted")
                for info in infos:
                    name = info.filename.replace("\\", "/")
                    parts = PurePosixPath(name).parts
                    if name.startswith("/") or ".." in parts:
                        return DownloadResult(
                            "error", f"unsafe archive member "
                            f"{info.filename!r}; not extracted")
                    if ((info.external_attr >> 16) & 0o170000) \
                            == 0o120000:
                        return DownloadResult(
                            "error", "archive contains a symlink; "
                            "not extracted")
                if staging.exists():
                    shutil.rmtree(staging)
                staging.mkdir(parents=True)
                zf.extractall(staging)
        except (zipfile.BadZipFile, OSError) as exc:
            shutil.rmtree(staging, ignore_errors=True)
            return DownloadResult(
                "error", f"archive extract failed: {exc}")
        required = staging / Path(
            spec.required_member).relative_to(spec.extract_to) \
            if spec.required_member else None
        if required is not None and not (
                required.is_file() and required.stat().st_size > 0):
            shutil.rmtree(staging, ignore_errors=True)
            return DownloadResult(
                "error", "archive missing/empty required member "
                f"{spec.required_member}; not installed")
        if dest_root.exists():
            shutil.rmtree(dest_root)
        staging.replace(dest_root)
        return DownloadResult(
            "installed", path=str(self.dir / spec.required_member)
            if spec.required_member else str(dest_root))

    def _finish(self, spec: ModelSpec, part: Path, dest: Path,
                downloaded: int) -> DownloadResult:
        if not self._file_ok(spec, part):
            bad = self._quarantine(part)
            return DownloadResult(
                "checksum_failed",
                "downloaded file does not match pinned size/"
                f"checksum; quarantined at {bad.name}, not "
                "installed. Retry the download.",
                bytes_downloaded=downloaded)
        part.replace(dest)
        self._clean_leftovers(dest)
        if spec.extract_to:
            out = self._extract_archive(spec, dest)
            out.bytes_downloaded = downloaded
            return out
        return DownloadResult("installed", path=str(dest),
                              bytes_downloaded=downloaded)

    # -- download -----------------------------------------------------
    @staticmethod
    def _cancelled(cancel) -> bool:
        if cancel is None:
            return False
        is_set = getattr(cancel, "is_set", None)
        return bool(is_set() if callable(is_set) else cancel())

    @staticmethod
    def _report(progress, downloaded: int, total) -> None:
        if progress is None:
            return
        try:
            progress(downloaded, total)
        except Exception:
            pass        # a broken progress sink never kills bytes

    def download(self, spec: ModelSpec, *, consent: bool,
                 allow_unverified: bool = False,
                 progress: Optional[Callable] = None,
                 cancel=None,
                 _retried: bool = False) -> DownloadResult:
        """Download one model.

        ``progress(downloaded, total_bytes)`` fires with the
        resumed byte count first, then per chunk. ``cancel`` is a
        threading.Event (or callable returning bool) checked
        before the request and per chunk; cancelling keeps the
        ``.part`` file so the next attempt resumes instead of
        restarting. A chunk already being read from the network
        finishes first (bounded by the socket timeout).
        """
        if not consent:
            return DownloadResult(
                "needs_consent",
                "voice models download only after you tap Download "
                "in onboarding; nothing was fetched")
        rel = PurePosixPath(spec.filename)
        if rel.is_absolute() or ".." in rel.parts:
            return DownloadResult("error", "unsafe model filename")
        if not spec.url.startswith("https://"):
            return DownloadResult("error", "model URL must be https")
        if spec.sha256 and not spec.hash_verified:
            return DownloadResult(
                "unverified_hash",
                "manifest hash is not verified; refusing to trust it")
        if not spec.hash_verified and not allow_unverified:
            return DownloadResult(
                "unverified_hash",
                f"{spec.id}: no verified checksum pinned yet; "
                "onboarding must warn and ask before downloading")
        dest = self.dir / spec.filename
        if self.installed(spec):
            self._clean_leftovers(dest)
            return DownloadResult("already_present", path=str(dest))
        # Valid archive on disk but member missing/corrupt: extract
        # locally, no network.
        if spec.extract_to and self._file_ok(spec, dest):
            return self._extract_archive(spec, dest)
        # Complete .part from a crashed run: finish without network.
        part = dest.with_name(dest.name + ".part")
        if part.is_file() and self._file_ok(spec, part):
            return self._finish(spec, part, dest,
                                part.stat().st_size)
        existing = part.stat().st_size if part.exists() else 0
        if spec.exact_bytes is not None and existing > spec.exact_bytes:
            part.unlink()          # over-long part can never resume
            existing = 0
        total = spec.exact_bytes or spec.approx_bytes
        self._report(progress, existing, total)
        if self._cancelled(cancel):
            return DownloadResult(
                "cancelled",
                "download cancelled before it started; "
                "partial file kept for resume"
                if existing else "download cancelled",
                bytes_downloaded=existing)
        try:
            free = self.free_space(self.dir)
        except OSError as exc:
            return DownloadResult("error", f"disk check failed: {exc}")
        remaining = max(0, (spec.exact_bytes or spec.approx_bytes)
                        - existing)
        needed = int(remaining * 1.2) + 50_000_000
        if free < needed:
            return DownloadResult(
                "disk_full",
                f"need ~{needed // 1_000_000}MB free, have "
                f"{free // 1_000_000}MB; free space or pick the "
                "smaller STT tier")
        dest.parent.mkdir(parents=True, exist_ok=True)
        headers = {"Range": f"bytes={existing}-"} if existing else {}
        try:
            status, resp_headers, stream = self.opener(spec.url,
                                                       headers)
        except DownloadError as exc:
            return DownloadResult("error", str(exc))
        except OSError as exc:     # offline / DNS / timeout
            return DownloadResult(
                "interrupted",
                f"download interrupted ({exc}); partial file kept "
                "for resume", bytes_downloaded=existing)
        except Exception as exc:   # TLS / protocol errors
            return DownloadResult(
                "interrupted",
                f"download interrupted ({type(exc).__name__}: "
                f"{exc}); partial file kept for resume",
                bytes_downloaded=existing)
        resp_headers = {str(k).lower(): v
                        for k, v in (resp_headers or {}).items()}
        if status == 416:
            # Range unsatisfiable: complete part finishes above, so
            # this part is stale/over-long. Drop and restart once.
            part.unlink(missing_ok=True)
            if _retried:
                return DownloadResult(
                    "error", "server returned 416 twice; not installed")
            return self.download(spec, consent=consent,
                                 allow_unverified=allow_unverified,
                                 progress=progress, cancel=cancel,
                                 _retried=True)
        if status not in (200, 206):
            kind = "interrupted" if status >= 500 else "error"
            return DownloadResult(
                kind, f"download failed: HTTP {status}; "
                "nothing installed", bytes_downloaded=existing)
        if existing and status == 200:
            existing = 0           # Range ignored: restart safely
        if status == 206 and existing:
            crange = str(resp_headers.get("content-range", ""))
            if crange and not crange.startswith(f"bytes {existing}-"):
                part.unlink(missing_ok=True)
                if _retried:
                    return DownloadResult(
                        "error", "bad Content-Range; not installed")
                return self.download(
                    spec, consent=consent,
                    allow_unverified=allow_unverified,
                    progress=progress, cancel=cancel, _retried=True)
        expected_total = spec.exact_bytes
        clen = resp_headers.get("content-length")
        if clen is not None:
            try:
                expected_total = existing + int(clen) \
                    if status == 206 else int(clen)
            except (TypeError, ValueError):
                pass
        cap = self._cap(spec)
        downloaded = existing
        try:
            with part.open("ab" if existing else "wb") as fh:
                for chunk in stream:
                    if not chunk:
                        continue
                    if self._cancelled(cancel):
                        return DownloadResult(
                            "cancelled",
                            "download cancelled; partial file "
                            "kept, resume continues from here",
                            bytes_downloaded=downloaded)
                    downloaded += len(chunk)
                    if downloaded > cap:
                        fh.close()
                        self._quarantine(part)
                        return DownloadResult(
                            "error",
                            f"download exceeded per-spec size cap "
                            f"({cap} bytes); aborted and quarantined",
                            bytes_downloaded=downloaded)
                    fh.write(chunk)
                    self._report(progress, downloaded,
                                 expected_total or total)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                return DownloadResult(
                    "disk_full",
                    "disk full during download; free space and "
                    "retry (partial kept for resume)",
                    bytes_downloaded=downloaded)
            return DownloadResult(
                "interrupted",
                f"download interrupted ({exc}); resume will "
                "continue from the partial file",
                bytes_downloaded=downloaded)
        except Exception as exc:   # IncompleteRead, TLS, reset...
            return DownloadResult(
                "interrupted",
                f"download interrupted ({type(exc).__name__}: "
                f"{exc}); resume will continue from the "
                "partial file", bytes_downloaded=downloaded)
        if expected_total is not None and downloaded < expected_total:
            return DownloadResult(
                "interrupted",
                f"truncated download ({downloaded}/"
                f"{expected_total} bytes); partial kept for resume",
                bytes_downloaded=downloaded)
        if downloaded == 0:
            return DownloadResult(
                "interrupted", "empty download; nothing installed")
        return self._finish(spec, part, dest, downloaded)

    @staticmethod
    def _sha_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(_CHUNK), b""):
                h.update(chunk)
        return h.hexdigest()
