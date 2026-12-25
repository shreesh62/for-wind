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
import urllib.parse
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, List, Optional
from friday.exc_note import exc_note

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
        # Re-typed vs mutation; a secret-shaped URL (token in
        # query/userinfo) never serialises back out.
        def _text(value, limit=2000):
            return value[:limit] if isinstance(value, str) else ""
        def _bytes(value):
            return value if isinstance(value, int) \
                and not isinstance(value, bool) \
                and 0 < value <= 100_000_000_000 else None
        url = _text(self.url)
        from friday.secrets_text import contains_secret
        if contains_secret(url):
            url = "[redacted]"
        sha = self.sha256 if isinstance(self.sha256, str) \
            and len(self.sha256) == 64 and all(
                c in "0123456789abcdefABCDEF"
                for c in self.sha256) else None
        return {"id": _text(self.id, 200),
                "role": _text(self.role, 64),
                "filename": _text(self.filename, 255),
                "url": url,
                "licence": _text(self.licence, 200),
                "approx_bytes": _bytes(self.approx_bytes),
                "exact_bytes": _bytes(self.exact_bytes),
                "sha256": sha,
                "hash_verified": self.hash_verified is True,
                "pinned": self.pinned is True,
                "source": _text(self.source, 500),
                "note": _text(self.note, 1000),
                "extract_to": _text(self.extract_to, 500),
                "required_member": _text(
                    self.required_member, 500),
                "tier": _text(self.tier, 64)}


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
                                  if m.hash_verified is not True]}


class DownloadError(RuntimeError):
    pass


@dataclass
class DownloadResult:
    status: str
    detail: str = ""
    path: str = ""
    bytes_downloaded: int = 0


def _default_opener(url: str, headers: Dict[str, str]):
    """Pinned streaming download opener.

    Resolve+validate+pin on every hop (a manifest host that
    rebinds to LAN/metadata is refused before connecting),
    https only with downgrade redirects refused, credential
    headers stripped cross-host. The body streams in chunks
    under a hard cap; the caller's per-spec cap and sha256
    remain the install gate. Returns (status, headers, chunks)
    with the connection held open until chunks are exhausted
    or abandoned."""
    from friday.safety.web_fetch import FetchError, pinned_stream
    if not isinstance(url, str) or not url.startswith("https://"):
        raise DownloadError("model download url must be https")
    stream = pinned_stream(
        "GET", url, headers=dict(headers or {}), timeout=60,
        max_bytes=4_000_000_000, chunk_bytes=_CHUNK)
    try:
        resp = stream.__enter__()
    except FetchError as exc:
        raise DownloadError(exc_note(exc)) from exc
    if not resp.final_url.startswith("https://"):
        stream.__exit__()
        raise DownloadError("refusing https downgrade redirect")

    def _chunks():
        try:
            yield from resp.chunks
        except FetchError as exc:
            # Mid-stream failure is an interrupted download
            # (partial kept for resume), never a complete file.
            raise OSError(exc_note(exc)) from exc
        finally:
            stream.__exit__()

    return resp.status, dict(resp.headers), _chunks()


def _spec_error(spec) -> str:
    """Corrupt spec = error, never a path escape or fake install."""
    for field_name in ("id", "role", "filename", "url", "licence"):
        value = getattr(spec, field_name, None)
        if not isinstance(value, str) or not value.strip() \
                or len(value) > 2000 or any(
                    ord(c) < 0x20 for c in value):
            return f"model spec {field_name} malformed"
    if not spec.url.startswith("https://"):
        return "model spec url must be https"
    _parsed = urllib.parse.urlparse(spec.url)
    if not _parsed.hostname or _parsed.username \
            or _parsed.password:
        return "model spec url must name a host, no userinfo"
    _query_keys = {k.lower() for k, _v in
                   urllib.parse.parse_qsl(_parsed.query)}
    if _query_keys & {"token", "key", "api_key", "signature",
                      "sig", "password", "secret", "auth"}:
        return "model spec url carries a credential query"
    extract_to = getattr(spec, "extract_to", "")
    required = getattr(spec, "required_member", "")
    for rel in (spec.filename, extract_to, required):
        if rel:
            if not isinstance(rel, str):
                return "model spec path malformed"
            parts = PurePosixPath(rel.replace("\\", "/"))
            if parts.is_absolute() or ".." in parts.parts or \
                    "." in parts.parts or not parts.parts or \
                    ":" in parts.parts[0]:
                return "unsafe model path in spec"
            for _part in parts.parts:
                # Windows reserved names / trailing dot-space
                # alias to a different file than the spec names.
                if _part != _part.strip() or _part.endswith(".") \
                        or _part.split(".")[0].upper() in (
                            "CON", "PRN", "AUX", "NUL",
                            *(f"COM{i}" for i in range(1, 10)),
                            *(f"LPT{i}" for i in range(1, 10))):
                    return "unsafe model path in spec"
    if len(PurePosixPath(
            spec.filename.replace("\\", "/")).parts) != 1:
        return "model spec filename must be one component"
    if required:
        if not extract_to:
            return "required member needs an extract destination"
        req = PurePosixPath(required.replace("\\", "/"))
        dest = PurePosixPath(extract_to.replace("\\", "/"))
        if req.parts[:len(dest.parts)] != dest.parts or \
                len(req.parts) <= len(dest.parts):
            return "required member outside extract destination"
    for value in (getattr(spec, "approx_bytes", None),
                  getattr(spec, "exact_bytes", None)):
        if value is not None and (isinstance(value, bool)
                or not isinstance(value, int) or value <= 0
                or value > 100_000_000_000):
            return "model spec size malformed"
    if getattr(spec, "approx_bytes", None) is None and \
            getattr(spec, "exact_bytes", None) is None:
        return "model spec size missing"
    sha = getattr(spec, "sha256", None)
    if sha is not None and (not isinstance(sha, str)
            or len(sha) != 64 or any(
                c not in "0123456789abcdefABCDEF" for c in sha)):
        return "model spec sha256 malformed"
    return ""


class ModelDownloader:
    """opener(url, headers) -> (status, headers, byte-iterator)."""

    def __init__(self, models_dir: Path, *,
                 opener: Callable = _default_opener,
                 free_space: Optional[Callable[[Path], int]] = None,
                 max_bytes: int = 2_000_000_000) -> None:
        self.dir = Path(models_dir)
        self.opener = opener
        if isinstance(max_bytes, bool) or not isinstance(
                max_bytes, int) or max_bytes <= 0:
            max_bytes = 2_000_000_000
        max_bytes = min(max_bytes, 100_000_000_000)
        self.free_space = free_space or (
            lambda p: shutil.disk_usage(
                p if p.exists() else p.parent).free)
        self.max_bytes = max_bytes

    # -- verification -------------------------------------------------
    def _file_ok(self, spec: ModelSpec, path: Path) -> bool:
        # A symlinked dest/part is not an install, however
        # perfect the target bytes: state() already calls it
        # corrupt, and installed() must agree or a link to a
        # file outside the models folder reads as verified.
        if path.is_symlink() or not path.is_file():
            return False
        size = path.stat().st_size
        if spec.exact_bytes is not None:
            if size != spec.exact_bytes:
                return False
        elif size < int(spec.approx_bytes * 0.9):
            return False
        if spec.sha256:
            # A pinned hash with a corrupt verified flag
            # ("false"/1) is not verified: same-size corrupt
            # files must not report installed under verify.
            if spec.hash_verified is not True:
                return False
            return self._sha_file(path) == spec.sha256.lower()
        return size > 0

    def installed(self, spec: ModelSpec) -> bool:
        """True only for a verified-complete install; a corrupt or
        truncated file reports False so download repairs it."""
        if _spec_error(spec):
            return False
        dest = self.dir / spec.filename
        if dest.is_symlink():
            return False
        if spec.required_member:
            member = self.dir / spec.required_member
            return (not member.is_symlink()
                    and member.is_file()
                    and member.stat().st_size > 0
                    and self._file_ok(spec, dest))
        return self._file_ok(spec, dest)

    def partial_bytes(self, spec: ModelSpec) -> int:
        """Bytes already on disk that a resume can continue from."""
        if _spec_error(spec):
            return 0
        dest = self.dir / spec.filename
        part = dest.with_name(dest.name + ".part")
        try:
            size = part.stat().st_size if part.is_file() \
                and not part.is_symlink() else 0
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
        if _spec_error(spec):
            return {"id": getattr(spec, "id", ""),
                    "status": "unknown", "installed": False,
                    "bytes_present": 0, "partial_bytes": 0,
                    "total_bytes": 0, "percent": None,
                    "resumable": False, "quarantined": False,
                    "member_missing": False,
                    "hash_verified": False}
        verify = verify is True
        dest = self.dir / spec.filename
        total = spec.exact_bytes or spec.approx_bytes
        partial = self.partial_bytes(spec)
        quarantined = dest.with_name(
            dest.name + ".part.bad").is_file()
        present = dest.stat().st_size if dest.is_file() else 0
        _member = self.dir / spec.required_member \
            if spec.required_member else None
        member_missing = bool(
            _member is not None and (
                _member.is_symlink() or not (
                    _member.is_file()
                    and _member.stat().st_size > 0)))
        if dest.is_symlink() or dest.exists():
            # A zero-byte or symlinked dest is corrupt state,
            # not "missing" (which reads as never attempted).
            size_ok = not dest.is_symlink() and (
                present == spec.exact_bytes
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
            "percent": (min(100.0, round(100.0 * done / total, 1))
                        if total else None),
            "resumable": bool(partial and status != "installed"),
            "quarantined": quarantined,
            "member_missing": member_missing,
            "hash_verified": bool(
                verify and status == "installed"
                and spec.hash_verified is True and spec.sha256),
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
        from friday.atomic_io import replace_atomic
        replace_atomic(part, bad)
        return bad

    def _clean_leftovers(self, dest: Path) -> None:
        for suffix in (".part", ".part.bad"):
            (dest.with_name(dest.name + suffix)).unlink(
                missing_ok=True)

    # -- archive ------------------------------------------------------
    def _extract_archive(self, spec: ModelSpec,
                         archive: Path) -> DownloadResult:
        if _spec_error(spec):
            return DownloadResult("error", _spec_error(spec))
        dest_root = self.dir / spec.extract_to
        staging = self.dir / (spec.extract_to + ".staging")
        try:
            with zipfile.ZipFile(archive) as zf:
                infos = zf.infolist()
                if len(infos) > 10000 or sum(
                        max(0, i.file_size) for i in infos) \
                        > self.max_bytes:
                    return DownloadResult(
                        "error", "archive expands past size cap; "
                        "not extracted")
                _seen_names = set()
                for info in infos:
                    name = info.filename.replace("\\", "/")
                    # Windows filesystems are case-insensitive:
                    # Release/x.exe and RELEASE/X.EXE are the
                    # same file there, and the second member
                    # would silently overwrite the first.
                    if name.casefold() in _seen_names:
                        return DownloadResult(
                            "error", "archive has duplicate "
                            "members; not extracted")
                    _seen_names.add(name.casefold())
                    _member_parts = name.rstrip("/").split("/")
                    for _part in _member_parts:
                        # Reserved device names, ADS colons,
                        # trailing dot/space aliasing and
                        # empty/dot segments extract to a
                        # different file than the member
                        # names on Windows (CON.exe, x.exe:ads,
                        # Release./evil).
                        if not _part or _part in (".", "..") \
                                or ":" in _part \
                                or _part != _part.strip() \
                                or _part.endswith(".") \
                                or _part.split(".")[0].upper() in (
                                    "CON", "PRN", "AUX", "NUL",
                                    *(f"COM{i}"
                                      for i in range(1, 10)),
                                    *(f"LPT{i}"
                                      for i in range(1, 10))):
                            return DownloadResult(
                                "error", "archive member "
                                f"{info.filename!r} is not a "
                                "safe Windows path; not "
                                "extracted")
                    _ftype = (info.external_attr >> 16) & 0o170000
                    if _ftype not in (0, 0o100000, 0o040000):
                        return DownloadResult(
                            "error", "archive contains a "
                            "non-regular member; not extracted")
                    parts = PurePosixPath(name).parts
                    if name.startswith("/") or ".." in parts \
                            or (parts and ":" in parts[0]):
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
        except (zipfile.BadZipFile, OSError, RuntimeError,
                NotImplementedError) as exc:
            # Encrypted/unsupported-compression members raise
            # RuntimeError/NotImplementedError, not BadZipFile.
            shutil.rmtree(staging, ignore_errors=True)
            return DownloadResult(
                "error", f"archive extract failed: {exc_note(exc)}")
        required = staging / Path(
            spec.required_member).relative_to(spec.extract_to) \
            if spec.required_member else None
        if required is not None and not (
                required.is_file() and required.stat().st_size > 0):
            shutil.rmtree(staging, ignore_errors=True)
            return DownloadResult(
                "error", "archive missing/empty required member "
                f"{spec.required_member}; not installed")
        try:
            if dest_root.is_symlink() or \
                    (dest_root.exists()
                     and not dest_root.is_dir()):
                # A file/symlink where the extract dir belongs
                # is corrupt state: rmtree crashed (or would
                # follow the link) instead of an honest error.
                shutil.rmtree(staging, ignore_errors=True)
                return DownloadResult(
                    "error", "extract destination exists and "
                    "is not a directory; not installed")
            if dest_root.exists():
                shutil.rmtree(dest_root)
            from friday.atomic_io import replace_atomic
            replace_atomic(staging, dest_root)
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            return DownloadResult(
                "error", f"archive install failed: "
                f"{exc_note(exc)}")
        return DownloadResult(
            "installed", path=str(self.dir / spec.required_member)
            if spec.required_member else str(dest_root))

    def _finish(self, spec: ModelSpec, part: Path, dest: Path,
                downloaded: int) -> DownloadResult:
        try:
            file_ok = self._file_ok(spec, part)
        except OSError as exc:
            return DownloadResult(
                "error",
                f"downloaded file could not be verified: "
                f"{exc_note(exc)}; not installed",
                bytes_downloaded=downloaded)
        if not file_ok:
            try:
                bad = self._quarantine(part)
                where = f"quarantined at {bad.name}, "
            except OSError:
                where = ""
            return DownloadResult(
                "checksum_failed",
                "downloaded file does not match pinned size/"
                f"checksum; {where}not "
                "installed. Retry the download.",
                bytes_downloaded=downloaded)
        from friday.atomic_io import replace_atomic
        try:
            replace_atomic(part, dest)
        except OSError as exc:
            return DownloadResult(
                "error",
                f"downloaded file could not be installed: "
                f"{exc_note(exc)}; partial kept for retry",
                bytes_downloaded=downloaded)
        try:
            self._clean_leftovers(dest)
        except OSError:
            pass  # installed; a leftover .part is not a failure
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
        try:
            is_set = getattr(cancel, "is_set", None)
            result = is_set() if callable(is_set) else cancel()
        except Exception:  # noqa: BLE001
            return True  # unknown cancel state fails closed
        # Only exact False means "keep going"; "false"/0/None
        # are corrupt and must not keep downloading.
        return result is not False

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
        if consent is not True:
            return DownloadResult(
                "needs_consent",
                "voice models download only after you tap Download "
                "in onboarding; nothing was fetched")
        if _spec_error(spec):
            return DownloadResult("error", _spec_error(spec))
        if not spec.url.startswith("https://"):
            return DownloadResult("error", "model URL must be https")
        if spec.sha256 and spec.hash_verified is not True:
            return DownloadResult(
                "unverified_hash",
                "manifest hash is not verified; refusing to trust it")
        if spec.hash_verified is not True \
                and allow_unverified is not True:
            return DownloadResult(
                "unverified_hash",
                f"{spec.id}: no verified checksum pinned yet; "
                "onboarding must warn and ask before downloading")
        if spec.exact_bytes is not None and \
                spec.exact_bytes > self.max_bytes:
            return DownloadResult(
                "error",
                "model is larger than the download size cap; "
                "not installed")
        dest = self.dir / spec.filename
        _part = dest.with_name(dest.name + ".part")
        for _path, _what in ((dest, "model file"),
                             (_part, "partial download")):
            if _path.exists() and not _path.is_file() \
                    and not _path.is_symlink():
                # A folder where the file belongs can never
                # be repaired by downloading over it (the
                # finish replace crashes / retries forever);
                # say so before fetching a byte, and never
                # delete the user's folder to make room.
                return DownloadResult(
                    "error",
                    f"{_what} path {_path.name} is a folder, "
                    "not a file; rename that folder, then "
                    "retry the download")
        if dest.is_symlink() or _part.is_symlink():
            # Appending through a symlinked .part writes
            # downloaded bytes outside the models folder.
            return DownloadResult(
                "error", "model path is a symlink; refusing "
                "to download through it")
        if self.installed(spec):
            try:
                self._clean_leftovers(dest)
            except OSError:
                pass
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
        except Exception as exc:  # noqa: BLE001
            return DownloadResult("error", f"disk check failed: {exc_note(exc)}")
        if isinstance(free, bool) or not isinstance(free, int) \
                or free < 0:
            return DownloadResult(
                "error", "disk check returned malformed free space")
        remaining = max(0, (spec.exact_bytes or spec.approx_bytes)
                        - existing)
        needed = int(remaining * 1.2) + 50_000_000
        if free < needed:
            return DownloadResult(
                "disk_full",
                f"need ~{needed // 1_000_000}MB free, have "
                f"{free // 1_000_000}MB; free space or pick the "
                "smaller STT tier")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return DownloadResult(
                "error",
                f"models folder could not be created: "
                f"{exc_note(exc)}; not installed",
                bytes_downloaded=existing)
        headers = {"Range": f"bytes={existing}-"} if existing else {}
        try:
            status, resp_headers, stream = self.opener(spec.url,
                                                       headers)
        except DownloadError as exc:
            return DownloadResult("error", exc_note(exc))
        except OSError as exc:     # offline / DNS / timeout
            return DownloadResult(
                "interrupted",
                f"download interrupted ({exc_note(exc)}); partial file kept "
                "for resume", bytes_downloaded=existing)
        except Exception as exc:   # TLS / protocol errors
            return DownloadResult(
                "interrupted",
                f"download interrupted ({exc_note(exc)}); "
                "partial file kept for resume",
                bytes_downloaded=existing)
        if isinstance(status, bool) or not isinstance(status, int):
            return DownloadResult(
                "error", "download opener returned malformed status",
                bytes_downloaded=existing)
        if resp_headers is None:
            resp_headers = {}
        if not isinstance(resp_headers, dict):
            return DownloadResult(
                "error", "download opener returned malformed headers",
                bytes_downloaded=existing)
        resp_headers = {str(k).lower()[:200]: v
                        for k, v in list(resp_headers.items())[:100]}
        if isinstance(stream, (str, bytes)) or stream is None:
            return DownloadResult(
                "error", "download opener returned malformed stream",
                bytes_downloaded=existing)
        if status == 416:
            # Range unsatisfiable: complete part finishes above, so
            # this part is stale/over-long. Drop and restart once.
            part.unlink(missing_ok=True)
            if _retried is True:
                return DownloadResult(
                    "error", "server returned 416 twice; not installed")
            return self.download(spec, consent=consent,
                                 allow_unverified=allow_unverified,
                                 progress=progress, cancel=cancel,
                                 _retried=True)
        if status not in (200, 206):
            # 429/408 are transient like 5xx: retryable
            # interrupted (partial kept), never a hard error
            # that reads as a broken manifest. Retry-After is
            # surfaced, bounded, for the UI/backoff.
            kind = "interrupted" if status >= 500 \
                or status in (408, 429) else "error"
            detail = f"download failed: HTTP {status}; " \
                "nothing installed"
            if status == 429:
                retry = str(resp_headers.get(
                    "retry-after", "")).strip()[:32]
                detail = ("download rate limited: HTTP 429"
                          + (f"; retry after {retry}" if retry
                             else "")
                          + "; partial file kept for resume")
            return DownloadResult(
                kind, detail, bytes_downloaded=existing)
        if existing and status == 200:
            existing = 0           # Range ignored: restart safely
        if status == 206 and not existing:
            return DownloadResult(
                "error", "unexpected 206 without resume offset; "
                "not installed", bytes_downloaded=existing)
        if status == 206 and existing:
            crange = str(resp_headers.get("content-range", ""))
            # Missing Content-Range is tolerated only because
            # exact size + sha256 verify the assembled file in
            # _finish; a present-but-wrong range is rejected.
            if crange and not crange.startswith(
                    f"bytes {existing}-"):
                part.unlink(missing_ok=True)
                if _retried is True:
                    return DownloadResult(
                        "error", "bad Content-Range; not installed")
                return self.download(
                    spec, consent=consent,
                    allow_unverified=allow_unverified,
                    progress=progress, cancel=cancel, _retried=True)
        expected_total = spec.exact_bytes
        cap_hint = self._cap(spec)
        clen = resp_headers.get("content-length")
        if clen is not None:
            parsed = None
            if isinstance(clen, int) and not isinstance(clen, bool):
                parsed = clen
            elif isinstance(clen, str) \
                    and len(clen.strip()) <= 20 \
                    and clen.strip().isascii() \
                    and clen.strip().isdigit():
                parsed = int(clen.strip())
            if parsed is None or parsed < 0 or parsed > cap_hint:
                return DownloadResult(
                    "error", "malformed Content-Length; "
                    "not installed", bytes_downloaded=existing)
            expected_total = existing + parsed \
                if status == 206 else parsed
            if spec.exact_bytes is not None and \
                    expected_total != spec.exact_bytes:
                return DownloadResult(
                    "interrupted",
                    "truncated download (server declared "
                    f"{expected_total} of {spec.exact_bytes} "
                    "bytes); partial kept for resume",
                    bytes_downloaded=existing)
        cap = self._cap(spec)
        downloaded = existing
        empty_chunks = 0
        try:
            with part.open("ab" if existing else "wb") as fh:
                for chunk in stream:
                    if not chunk:
                        # An endless empty-chunk stream must
                        # honour cancel and terminate: it made
                        # no progress, checked no cancel, and
                        # hung the download job forever.
                        empty_chunks += 1
                        if self._cancelled(cancel):
                            return DownloadResult(
                                "cancelled",
                                "download cancelled; partial "
                                "file kept, resume continues "
                                "from here",
                                bytes_downloaded=downloaded)
                        if empty_chunks > 1000:
                            return DownloadResult(
                                "interrupted",
                                "download stream made no "
                                "progress (empty chunks); "
                                "partial kept for resume",
                                bytes_downloaded=downloaded)
                        continue
                    empty_chunks = 0
                    if not isinstance(chunk, (bytes, bytearray)):
                        raise TypeError(
                            "download stream yielded non-bytes")
                    if len(chunk) > 64 * 1024 * 1024:
                        raise TypeError(
                            "download chunk exceeds bound")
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
                f"download interrupted ({exc_note(exc)}); resume will "
                "continue from the partial file",
                bytes_downloaded=downloaded)
        except Exception as exc:   # IncompleteRead, TLS, reset...
            return DownloadResult(
                "interrupted",
                f"download interrupted ({exc_note(exc)}); "
                "resume will continue from the partial file",
                bytes_downloaded=downloaded)
        if expected_total is not None and downloaded < expected_total:
            return DownloadResult(
                "interrupted",
                f"truncated download ({downloaded}/"
                f"{expected_total} bytes); partial kept for resume",
                bytes_downloaded=downloaded)
        if downloaded == 0:
            return DownloadResult(
                "interrupted", "empty download; nothing installed")
        if spec.exact_bytes is not None and \
                downloaded < spec.exact_bytes:
            return DownloadResult(
                "interrupted",
                f"truncated download ({downloaded}/"
                f"{spec.exact_bytes} bytes); partial kept "
                "for resume", bytes_downloaded=downloaded)
        return self._finish(spec, part, dest, downloaded)

    @staticmethod
    def _sha_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(_CHUNK), b""):
                h.update(chunk)
        return h.hexdigest()
