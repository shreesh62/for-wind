"""Background voice-model download jobs for the panel.

The panel used to hold one HTTP request open for the whole
multi-gigabyte download: no progress, no cancel, and a browser
refresh lost all state. This manager runs the existing
``ModelDownloader`` on one daemon thread, keeps a pollable
snapshot (per-model bytes/percent, overall percent, rate, ETA),
supports cancel (the ``.part`` file stays, so retry resumes
where it stopped, even across a restart), and refuses a second
concurrent job instead of racing two writers on the same files.

Consent is per start: ``start(consent=False)`` records a
``needs_consent`` job and fetches nothing. Nothing here starts
voice; the panel's ``on_complete`` callback only rewires
components and follows the normal voice toggle/autostart policy.
"""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Callable, List, Optional

from .models import DownloadResult, ModelDownloader, ModelSpec
from friday.exc_note import exc_note

_DONE = ("installed", "already_present")
# Job status surfaces the first real failure kind so the UI can
# say "disk full" / "checksum failed" instead of a bare "error".
_FAILURES = ("needs_consent", "unverified_hash", "disk_full",
             "checksum_failed", "interrupted", "error")
_KNOWN = _DONE + _FAILURES + ("cancelled", "queued", "downloading",
                              "unknown")


def _bytes(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) \
            or value < 0:
        return 0
    return min(value, 100_000_000_000)


def _detail(value) -> str:
    if not isinstance(value, str):
        return ""
    try:
        from friday.daemon.logs import redact
        return redact(value)[:600]
    except Exception:  # noqa: BLE001
        return "[detail withheld]"


def _clock_value(clock) -> float:
    import math
    try:
        value = clock()
    except Exception:  # noqa: BLE001
        return time.time()
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        return time.time()
    try:
        value = float(value)
    except OverflowError:
        return time.time()
    return value if math.isfinite(value) else time.time()


class DownloadBusy(RuntimeError):
    """A download job is already running."""


class DownloadManager:
    def __init__(self, models_dir: Path, *,
                 downloader_factory: Optional[Callable] = None,
                 on_complete: Optional[Callable] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.dir = Path(models_dir)
        self._factory = downloader_factory or (
            lambda: ModelDownloader(self.dir))
        self._on_complete = on_complete
        self._clock = clock
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._job: Optional[dict] = None
        self._attempts = 0
        self._rate = 0.0          # bytes/sec, EMA
        self._rate_at = 0.0
        self._rate_bytes = 0

    # -- public -------------------------------------------------------
    def start(self, specs: List[ModelSpec], *, consent: bool,
              allow_unverified: bool = False) -> dict:
        """Start (or resume) downloading ``specs``. Returns the
        job snapshot immediately; poll ``snapshot()`` for progress.
        Raises DownloadBusy if a job is already running."""
        # Duplicate ids would leave twin entries, one forever
        # queued; an empty job must never report verified.
        if not isinstance(specs, (list, tuple)) or len(specs) > 100:
            raise ValueError("model selection malformed or too large")
        seen = set()
        clean = []
        for spec in specs:
            sid = getattr(spec, "id", None)
            if not isinstance(sid, str) or not sid or len(sid) > 200:
                raise ValueError("model spec id malformed")
            if sid not in seen:
                seen.add(sid)
                clean.append(spec)
        specs = clean
        if not specs:
            raise ValueError("no voice models were selected")
        consent = consent is True
        allow_unverified = allow_unverified is True
        with self._lock:
            if self._running_locked():
                raise DownloadBusy(
                    "a voice model download is already running")
            self._attempts += 1
            self._cancel = threading.Event()
            self._rate = 0.0
            self._rate_at = _clock_value(self._clock)
            self._rate_bytes = 0
            try:
                downloader = self._factory()
                entries = [self._entry(downloader, spec)
                           for spec in specs]
            except Exception as exc:
                # A downloader that cannot even be constructed
                # is a recorded failed job the panel can show
                # and retry, not an exception escaping start()
                # (which the route does not translate).
                detail = _detail(
                    f"model downloader could not start "
                    f"({exc_note(exc)}); nothing was fetched")
                self._job = {
                    "id": uuid.uuid4().hex[:12],
                    "status": "error",
                    "attempt": self._attempts,
                    "started_at": _clock_value(self._clock),
                    "finished_at": _clock_value(self._clock),
                    "detail": detail,
                    "models": [{
                        "id": spec.id, "role": spec.role,
                        "filename": spec.filename,
                        "status": "error", "detail": detail,
                        "path": "", "bytes_downloaded": 0,
                        "total_bytes": _bytes(spec.exact_bytes)
                        or _bytes(spec.approx_bytes),
                        "percent": None, "resumable": False}
                        for spec in specs],
                    "_checksum_verified": False,
                }
                return self._snapshot_locked()
            # Rate baseline includes bytes already on disk:
            # counting pre-installed models as freshly
            # downloaded fabricated a huge rate/ETA.
            self._rate_bytes = sum(
                _bytes(e.get("bytes_downloaded"))
                for e in entries)
            self._job = {
                "id": uuid.uuid4().hex[:12],
                "status": "running" if consent else "needs_consent",
                "attempt": self._attempts,
                "started_at": _clock_value(self._clock),
                "finished_at": None,
                "detail": "" if consent else
                "voice models download only after you tap "
                "Download; nothing was fetched",
                "models": entries,
                # Only a fully hash-pinned selection may claim
                # checksum verification when it finishes.
                "_checksum_verified": all(
                    getattr(s, "hash_verified", None) is True
                    and getattr(s, "sha256", None)
                    for s in specs),
            }
            if not consent:
                for entry in entries:
                    entry["status"] = "needs_consent"
                    entry["detail"] = self._job["detail"]
                self._job["finished_at"] = _clock_value(self._clock)
                return self._snapshot_locked()
            cancel = self._cancel
            self._thread = threading.Thread(
                target=self._run,
                args=(downloader, list(specs), allow_unverified,
                      cancel),
                name="jarvis-model-download", daemon=True)
            self._thread.start()
            return self._snapshot_locked()

    def cancel(self) -> dict:
        """Ask the running job to stop at the next chunk. The
        partial file is kept, so Retry resumes. No-op (returns
        the snapshot) when nothing is running."""
        with self._lock:
            if self._running_locked():
                self._cancel.set()
                if self._job["status"] == "running":
                    self._job["status"] = "cancelling"
                    self._job["detail"] = (
                        "cancelling; the partial download is "
                        "kept so you can resume")
            return self._snapshot_locked()

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot_locked()

    def wait(self, timeout: Optional[float] = None) -> dict:
        """Block until the current job finishes (tests/shutdown)."""
        if isinstance(timeout, bool):
            timeout = 0.0
        if timeout is not None:
            try:
                timeout = float(timeout)
            except (TypeError, ValueError, OverflowError):
                timeout = 0.0
            import math as _math
            if isinstance(timeout, bool) or not _math.isfinite(
                    timeout) or timeout < 0:
                timeout = 0.0
            else:
                timeout = min(timeout, 3600.0)
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self.snapshot()

    # -- internals ------------------------------------------------------
    def _running_locked(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _entry(self, downloader, spec: ModelSpec) -> dict:
        state_error = ""
        try:
            state = downloader.state(spec)
        except Exception as exc:
            # Unknown install state is not "missing/queued":
            # an installed model must not look re-downloadable
            # at 0% because its probe failed.
            state_error = type(exc).__name__
            state = {"status": "unknown", "partial_bytes": 0}
        if not isinstance(state, dict):
            state_error = "malformed_state"
            state = {"status": "unknown", "partial_bytes": 0}
        total = _bytes(spec.exact_bytes) or _bytes(spec.approx_bytes)
        done = total if state.get("status") == "installed" \
            else min(total, _bytes(state.get("partial_bytes"))) \
            if total else _bytes(state.get("partial_bytes"))
        def _text(value, limit=200):
            return value[:limit] if isinstance(value, str) else ""
        return {
            "id": _text(spec.id), "role": _text(spec.role),
            "filename": _text(spec.filename),
            # Corrupt/unknown install state is unknown, not
            # queued-at-0%: only known states map through.
            "status": ("unknown" if state_error or
                       state.get("status") not in (
                           "installed", "missing", "partial",
                           "corrupt", "quarantined")
                       else "installed" if state.get("status")
                       == "installed" else "queued"),
            "detail": (f"install state unknown "
                       f"({state_error})" if state_error
                       else ""), "path": "",
            "bytes_downloaded": done, "total_bytes": total,
            "percent": (None if state_error or not total or
                        state.get("status") not in (
                            "installed", "missing", "partial",
                            "corrupt", "quarantined") else
                        min(100.0, round(100.0 * done / total, 1))),
            "resumable": bool(done and done < total),
        }

    def _run(self, downloader, specs, allow_unverified, cancel):
        results = []
        try:
            for spec in specs:
                if cancel.is_set():
                    self._set_entry(spec.id, status="cancelled",
                                    detail="cancelled; partial "
                                           "file kept for resume")
                    results.append({"id": spec.id,
                                    "status": "cancelled"})
                    continue
                self._set_entry(spec.id, status="downloading")

                def progress(done, total, _id=spec.id):
                    self._progress(_id, done, total)

                try:
                    out = downloader.download(
                        spec, consent=True,
                        allow_unverified=allow_unverified,
                        progress=progress, cancel=cancel)
                except Exception as exc:   # never lose the job
                    out = DownloadResult(
                        "error",
                        f"download failed unexpectedly "
                        f"({exc_note(exc)}); "
                        "nothing installed for this model")
                status = getattr(out, "status", None)
                if status not in _KNOWN or status in (
                        "queued", "downloading", "unknown"):
                    # Unknown outcome is an error, never done.
                    status = "error"
                total = _bytes(spec.exact_bytes) or \
                    _bytes(spec.approx_bytes)
                done = total if status in _DONE else min(
                    total, _bytes(getattr(
                        out, "bytes_downloaded", 0))) if total \
                    else _bytes(getattr(out, "bytes_downloaded", 0))
                detail = _detail(getattr(out, "detail", ""))
                path = getattr(out, "path", "")
                path = path[:2000] if isinstance(path, str) else ""
                self._set_entry(
                    spec.id, status=status, detail=detail,
                    path=path, bytes_downloaded=done)
                results.append({"id": spec.id, "status": status,
                                "detail": detail,
                                "bytes_downloaded": done,
                                "path": path})
        finally:
            with self._lock:
                job = self._job
                if job is not None:
                    statuses = [m["status"] for m in job["models"]]
                    if cancel.is_set() and not all(
                            s in _DONE for s in statuses):
                        job["status"] = "cancelled"
                        job["detail"] = (
                            "download cancelled; partial files "
                            "are kept, tap Resume to continue "
                            "where it stopped")
                    elif all(s in _DONE for s in statuses):
                        job["status"] = "done"
                        job["detail"] = (
                            "voice models downloaded and "
                            "checksum-verified"
                            if job.get("_checksum_verified")
                            else "voice models downloaded")
                    elif cancel.is_set() or \
                            "cancelled" in statuses:
                        job["status"] = "cancelled"
                        job["detail"] = (
                            "download cancelled; partial files "
                            "are kept, tap Resume to continue "
                            "where it stopped")
                    else:
                        job["status"] = next(
                            (s for s in _FAILURES
                             if s in statuses), "error")
                        failed = [m for m in job["models"]
                                  if m["status"] not in _DONE]
                        job["detail"] = "; ".join(
                            f"{m['id']}: {m['detail'] or m['status']}"
                            for m in failed)[:600]
                    job["finished_at"] = _clock_value(self._clock)
        _job_id = self._job.get("id") if self._job else None
        if self._on_complete is not None and any(
                r["status"] in _DONE for r in results):
            try:
                self._on_complete(results)
            except Exception as exc:
                with self._lock:
                    if self._job is not None and \
                            self._job.get("id") == _job_id:
                        self._job["detail"] += (
                            f" (voice rewire failed: {exc_note(exc)})")

    def _set_entry(self, model_id: str, **fields) -> None:
        with self._lock:
            for entry in (self._job or {}).get("models", []):
                if entry["id"] == model_id:
                    if "bytes_downloaded" in fields:
                        fields["bytes_downloaded"] = _bytes(
                            fields["bytes_downloaded"])
                    if "detail" in fields:
                        fields["detail"] = _detail(fields["detail"])
                    entry.update(fields)
                    total = _bytes(entry.get("total_bytes"))
                    entry["total_bytes"] = total
                    entry["bytes_downloaded"] = min(
                        total, _bytes(entry.get("bytes_downloaded"))) \
                        if total else _bytes(
                            entry.get("bytes_downloaded"))
                    entry["percent"] = (
                        min(100.0, round(
                            100.0 * entry["bytes_downloaded"]
                            / total, 1)) if total else None)
                    entry["resumable"] = bool(
                        entry["bytes_downloaded"]
                        and entry["bytes_downloaded"] < total
                        and entry["status"] not in _DONE)
                    return

    def _progress(self, model_id: str, done: int, total) -> None:
        now = _clock_value(self._clock)
        with self._lock:
            for entry in (self._job or {}).get("models", []):
                if entry["id"] == model_id:
                    entry["bytes_downloaded"] = max(
                        _bytes(entry.get("bytes_downloaded")),
                        _bytes(done))
                    if _bytes(total):
                        entry["total_bytes"] = _bytes(total)
                    entry["total_bytes"] = _bytes(
                        entry.get("total_bytes"))
                    if entry["total_bytes"]:
                        entry["bytes_downloaded"] = min(
                            entry["bytes_downloaded"],
                            entry["total_bytes"])
                    entry["percent"] = min(100.0, round(
                        100.0 * entry["bytes_downloaded"]
                        / entry["total_bytes"], 1)) \
                        if entry["total_bytes"] else None
                    break
            overall = sum(_bytes(m.get("bytes_downloaded"))
                          for m in (self._job or {}).get(
                              "models", []))
            elapsed = now - self._rate_at
            import math
            if not math.isfinite(self._rate) or self._rate < 0:
                self._rate = 0.0
            if elapsed >= 0.25 and overall > self._rate_bytes:
                instant = (overall - self._rate_bytes) / elapsed
                self._rate = instant if not self._rate else \
                    0.6 * self._rate + 0.4 * instant
                self._rate_at = now
                self._rate_bytes = overall

    def _snapshot_locked(self) -> dict:
        job = self._job
        if job is None:
            return {"status": "idle", "id": "", "attempt": 0,
                    "models": [], "results": [],
                    "bytes_downloaded": 0, "total_bytes": 0,
                    "percent": 0.0, "bytes_per_second": 0,
                    "eta_seconds": None, "can_cancel": False,
                    "can_retry": False, "resumable": False,
                    "detail": "no download has run yet",
                    "started_at": None, "finished_at": None}
        models = [dict(m) for m in job["models"][:100]
                  if isinstance(m, dict)]
        for m in models:
            m["bytes_downloaded"] = _bytes(m.get("bytes_downloaded"))
            m["total_bytes"] = _bytes(m.get("total_bytes"))
            m["detail"] = _detail(m.get("detail", ""))
            if m.get("status") not in _KNOWN:
                m["status"] = "error"
            for _field, _limit in (("id", 200), ("role", 64),
                                   ("filename", 255),
                                   ("path", 2000)):
                m[_field] = m.get(_field)[:_limit] \
                    if isinstance(m.get(_field), str) else ""
            # Percent is recomputed from the byte counts,
            # never trusted from a corrupt entry: over-total
            # is unknown (not a fabricated 100%), and a
            # stored 100 beside 0 bytes is a contradiction.
            if m["total_bytes"] and \
                    m["bytes_downloaded"] > m["total_bytes"]:
                m["percent"] = None
                m["resumable"] = False
            elif m["total_bytes"]:
                m["percent"] = round(
                    100.0 * m["bytes_downloaded"]
                    / m["total_bytes"], 1)
                m["resumable"] = m.get("resumable") is True \
                    and m["bytes_downloaded"] < m["total_bytes"]
            else:
                m["percent"] = None
                m["resumable"] = False
        done = sum(m["bytes_downloaded"] for m in models)
        total = sum(m["total_bytes"] for m in models)
        running = self._running_locked()
        remaining = max(0, total - done)
        import math as _math
        try:
            _rate = float(self._rate)
        except (TypeError, ValueError, OverflowError):
            _rate = 0.0
        rate_ok = not isinstance(self._rate, bool) \
            and _math.isfinite(_rate) and 0 < _rate < 10 ** 12
        eta = (round(remaining / _rate)
               if running and rate_ok and remaining else None)
        _job_status = job.get("status") \
            if job.get("status") in _KNOWN + ("idle", "running",
            "cancelling", "done") else "error"
        if _job_status == "done" and (
                not models or any(
                    m["status"] not in _DONE for m in models)):
            # Done beside a failed model is a contradiction,
            # never a clean completion.
            _job_status = "error"
        def _ts(value):
            return value if isinstance(value, (int, float)) \
                and not isinstance(value, bool) \
                and value == value and abs(value) < 10 ** 12 \
                else None
        return {
            "id": job.get("id")[:64]
            if isinstance(job.get("id"), str) else "",
            "status": _job_status,
            "attempt": job.get("attempt")
            if isinstance(job.get("attempt"), int)
            and not isinstance(job.get("attempt"), bool)
            and 0 <= job.get("attempt") <= 1000000 else 0,
            "detail": _detail(job.get("detail", "")),
            "started_at": _ts(job.get("started_at")),
            "finished_at": _ts(job.get("finished_at")),
            "models": models,
            "results": [{"id": m["id"], "status": m["status"],
                         "detail": m["detail"],
                         "bytes_downloaded":
                             m["bytes_downloaded"],
                         "path": m["path"]} for m in models],
            "bytes_downloaded": done, "total_bytes": total,
            "percent": (round(100.0 * done / total, 1)
                        if total and done <= total else None),
            "bytes_per_second": int(_rate)
                       if running and rate_ok else 0,
            "eta_seconds": eta,
            "can_cancel": running,
            "can_retry": bool(
                not running and _job_status not in
                ("done", "idle")),
            "resumable": any(m["resumable"] for m in models),
        }
