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

_DONE = ("installed", "already_present")
# Job status surfaces the first real failure kind so the UI can
# say "disk full" / "checksum failed" instead of a bare "error".
_FAILURES = ("needs_consent", "unverified_hash", "disk_full",
             "checksum_failed", "interrupted", "error")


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
        with self._lock:
            if self._running_locked():
                raise DownloadBusy(
                    "a voice model download is already running")
            self._attempts += 1
            self._cancel = threading.Event()
            self._rate = 0.0
            self._rate_at = self._clock()
            self._rate_bytes = 0
            downloader = self._factory()
            entries = [self._entry(downloader, spec)
                       for spec in specs]
            self._job = {
                "id": uuid.uuid4().hex[:12],
                "status": "running" if consent else "needs_consent",
                "attempt": self._attempts,
                "started_at": self._clock(),
                "finished_at": None,
                "detail": "" if consent else
                "voice models download only after you tap "
                "Download; nothing was fetched",
                "models": entries,
            }
            if not consent:
                for entry in entries:
                    entry["status"] = "needs_consent"
                    entry["detail"] = self._job["detail"]
                self._job["finished_at"] = self._clock()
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
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self.snapshot()

    # -- internals ------------------------------------------------------
    def _running_locked(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _entry(self, downloader, spec: ModelSpec) -> dict:
        try:
            state = downloader.state(spec)
        except Exception:
            state = {"status": "missing", "partial_bytes": 0}
        total = spec.exact_bytes or spec.approx_bytes
        done = total if state["status"] == "installed" \
            else int(state.get("partial_bytes") or 0)
        return {
            "id": spec.id, "role": spec.role,
            "filename": spec.filename,
            "status": "installed" if done == total and total
                      else "queued",
            "detail": "", "path": "",
            "bytes_downloaded": done, "total_bytes": total,
            "percent": round(100.0 * done / total, 1) if total
                       else 0.0,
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
                        f"({type(exc).__name__}: {exc}); "
                        "nothing installed for this model")
                done = (spec.exact_bytes or spec.approx_bytes) \
                    if out.status in _DONE else \
                    int(out.bytes_downloaded or 0)
                self._set_entry(
                    spec.id, status=out.status,
                    detail=out.detail or "", path=out.path or "",
                    bytes_downloaded=done)
                results.append({"id": spec.id,
                                "status": out.status,
                                "detail": out.detail or "",
                                "bytes_downloaded":
                                    out.bytes_downloaded or 0,
                                "path": out.path or ""})
        finally:
            with self._lock:
                job = self._job
                if job is not None:
                    statuses = [m["status"] for m in job["models"]]
                    if all(s in _DONE for s in statuses):
                        job["status"] = "done"
                        job["detail"] = (
                            "voice models downloaded and "
                            "checksum-verified")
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
                    job["finished_at"] = self._clock()
        if self._on_complete is not None and any(
                r["status"] in _DONE for r in results):
            try:
                self._on_complete(results)
            except Exception as exc:
                with self._lock:
                    if self._job is not None:
                        self._job["detail"] += (
                            f" (voice rewire failed: {exc})")

    def _set_entry(self, model_id: str, **fields) -> None:
        with self._lock:
            for entry in (self._job or {}).get("models", []):
                if entry["id"] == model_id:
                    entry.update(fields)
                    total = entry["total_bytes"]
                    entry["percent"] = (
                        round(100.0 * entry["bytes_downloaded"]
                              / total, 1) if total else 0.0)
                    entry["resumable"] = bool(
                        entry["bytes_downloaded"]
                        and entry["bytes_downloaded"] < total
                        and entry["status"] not in _DONE)
                    return

    def _progress(self, model_id: str, done: int, total) -> None:
        now = self._clock()
        with self._lock:
            for entry in (self._job or {}).get("models", []):
                if entry["id"] == model_id:
                    entry["bytes_downloaded"] = max(
                        entry["bytes_downloaded"], int(done or 0))
                    if total:
                        entry["total_bytes"] = int(total)
                    entry["percent"] = round(
                        100.0 * entry["bytes_downloaded"]
                        / entry["total_bytes"], 1) \
                        if entry["total_bytes"] else 0.0
                    break
            overall = sum(m["bytes_downloaded"]
                          for m in (self._job or {}).get(
                              "models", []))
            elapsed = now - self._rate_at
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
        models = [dict(m) for m in job["models"]]
        done = sum(m["bytes_downloaded"] for m in models)
        total = sum(m["total_bytes"] for m in models)
        running = self._running_locked()
        remaining = max(0, total - done)
        eta = (round(remaining / self._rate)
               if running and self._rate > 0 and remaining
               else None)
        return {
            "id": job["id"], "status": job["status"],
            "attempt": job["attempt"], "detail": job["detail"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
            "models": models,
            "results": [{"id": m["id"], "status": m["status"],
                         "detail": m["detail"],
                         "bytes_downloaded":
                             m["bytes_downloaded"],
                         "path": m["path"]} for m in models],
            "bytes_downloaded": done, "total_bytes": total,
            "percent": round(100.0 * done / total, 1) if total
                       else 0.0,
            "bytes_per_second": int(self._rate) if running else 0,
            "eta_seconds": eta,
            "can_cancel": running,
            "can_retry": bool(
                not running and job["status"] not in
                ("done", "idle")),
            "resumable": any(m["resumable"] for m in models),
        }
