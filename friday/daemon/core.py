"""JARVIS background daemon: always there, never in the way.

Owns the background loops the panel used to improvise in the API
lifespan: scheduler (incl. file watchers), heartbeat, lifecycle
poll, memory consolidation and control-file polling -- each
supervised (crash restart + circuit breaker), each governed by
pause/kill, heavy maintenance deferred by idle/battery budgets.

Status is a file + API, not a guess: heartbeat.json is written
atomically (pid, state, orb, tasks, approvals, next job, loop
health) for the tray/orb/CLI. Voice/chat pause/kill/resume and
the CLI control file converge on the same methods.

Ownership rules (daemon24 audit): only a daemon that actually
started writes heartbeat.json or consumes queued
control commands. A
second instance that failed to acquire the lock (or merely
constructed a JarvisDaemon) must never overwrite the owner's
heartbeat, eat its pending control command, stop its voice
loop, or release its lock. A stop that leaves loop threads
alive is "stop_failed", keeps the lock, and says so -- it is
never reported as a clean stop beside still-running loops.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from friday.daemon.lock import SingleInstanceLock
from friday.daemon.logs import (
    close_daemon_logging, redact, setup_daemon_logging)
from friday.daemon.supervisor import LoopSupervisor, RestartPolicy
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

_CONTROL_ACTIONS = ("pause", "resume", "kill", "reset_kill",
                    "stop", "status")
_CONTROL_MAX_BYTES = 65_536
# Control commands queue as unique files under control.d/:
# the old single control.json slot meant two commands issued
# inside one 2s poll window (concurrent CLI processes, a
# script doing kill+pause) overwrote each other -- both
# writers reported success, one command silently never ran
# (prod5-a). The legacy slot is still honoured on read so an
# older CLI/tray build keeps working against a newer daemon.
_CONTROL_QUEUE_DIR = "control.d"
_CONTROL_TICK_MAX = 64
_HEARTBEAT_MAX_BYTES = 1_048_576
# Distinct from True (added) / False (duplicate): notification
# delivery failed and the caller may retry on a later tick.
_NOTIFY_FAILED = object()


def _explicit_failure(result: Any) -> bool:
    """Canonical verdict (memory.interfaces): boolean flags,
    compound/hyphen statuses, corrupt verdict values,
    counts/codes and nested results beside success are
    failure; running/paused heartbeat states stay clean."""
    from friday.memory.interfaces import explicit_failure_payload
    return explicit_failure_payload(result)

def _atomic_write_json(path: Path, data: dict) -> None:
    # Wrong-type heartbeat/control file or state folder
    # (prod20-a): every heartbeat write failed against
    # the blocker, so a live daemon read as dead/stale
    # forever. Quarantine-preserve the blocker exactly
    # once, then write; a link to a regular file keeps
    # the atomic writer's refusal.
    from friday.atomic_io import (
        ensure_state_dir,
        recover_linked_or_wrong_type_state_file,
        write_text_atomic)
    ensure_state_dir(Path(path).parent)
    # Linked heartbeat/control file (prod30-a): the
    # atomic writer refused the alias forever, so a
    # live daemon read as dead/stale; quarantine the
    # link aside (target untouched) and write ours.
    recover_linked_or_wrong_type_state_file(path)
    write_text_atomic(path, json.dumps(data, indent=2))


def write_control_request(state_dir: Path, action: str, *,
                          source: str = "cli",
                          ts: Optional[float] = None) -> Path:
    """Queue one control command for the daemon owning
    ``state_dir``; returns the queued file path.

    Every command gets its own timestamp-prefixed file, so
    concurrent writers can never overwrite an unclaimed
    command (the single-slot control.json lost exactly that
    race). Ordering is by the embedded timestamp, then name.
    """
    if action not in _CONTROL_ACTIONS:
        raise ValueError(f"unknown daemon action {action!r}")
    stamp = _finite_float(ts) if ts is not None else None
    if stamp is None or stamp <= 0:
        stamp = time.time()
    queue = Path(state_dir) / _CONTROL_QUEUE_DIR
    if not queue.is_symlink():
        # Wrong-type queue folder (prod31-a): a file/
        # FIFO/hardlinked placeholder standing where
        # control.d belongs raised raw FileExists and
        # the command was lost forever. Quarantine-
        # preserve the blocker exactly once. A symlink
        # keeps the refusal below: it would redirect
        # kill/pause commands outside the profile.
        from friday.atomic_io import ensure_state_dir
        ensure_state_dir(queue)
    if queue.is_symlink():
        # A planted symlink would redirect kill/pause commands
        # outside the profile daemon dir; refuse, never follow.
        raise OSError("control queue path is a symlink; "
                      "refusing to follow it")
    # Bounded sharing-violation retry (run51): concurrent
    # CLI writers plus the daemon's claim rename on Windows
    # can surface PermissionError (winerror 32/33, errno 13)
    # at mkdir/replace while another process momentarily
    # holds the queue dir or a sibling file. The command
    # file only appears at the atomic replace, so retrying
    # cannot queue a duplicate; a real permission failure
    # still raises after the bounded window.
    import errno as _errno
    delay = 0.02
    for attempt in range(5):
        try:
            queue.mkdir(parents=True, exist_ok=True)
            if queue.is_symlink() or not queue.is_dir():
                raise OSError(
                    "control queue path is not a directory")
            cid = uuid.uuid4().hex
            path = queue / \
                f"{int(stamp * 1000):013d}-{cid}.json"
            _atomic_write_json(path, {
                "action": action,
                "source": _safe_text(source, cap=80) or "cli",
                "ts": stamp, "id": cid})
            return path
        except OSError as exc:
            sharing = getattr(exc, "winerror", None) in (
                32, 33) or exc.errno in (
                _errno.EACCES, _errno.EBUSY)
            if not sharing or attempt == 4:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.2)


def _finite_float(value: Any) -> Optional[float]:
    # Strict: a numeric string is corrupt state, not a number
    # (control timestamps, counts, intervals).
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _strict_bool(value: Any) -> Optional[bool]:
    """True/False only; "false"/1/0/None are unknown, never a flag."""
    return value if isinstance(value, bool) else None


def _count_value(value: Any) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int) \
            or value < 0 or value > 10 ** 9:
        return None
    return value


# Bounded hash-keyed memo for _safe_text (run50-fix-a):
# status() safe-values the whole loop/tick/event structure
# on every status question and heartbeat, and every dict
# key and short label ("state", "running", provider ids)
# paid the full redaction battery each time (~52 redact
# calls per status command).  The transform is a pure
# function of (text, cap); hash-keying retains no raw
# input, and the cache clears whole at the bound.
_SAFE_TEXT_CACHE: Dict[tuple, str] = {}
_SAFE_TEXT_CACHE_LOCK = threading.Lock()
_SAFE_TEXT_CACHE_MAX = 4096


def _safe_text(value: Any, cap: int = 300) -> str:
    """Bounded, redacted text for status/heartbeat/logs.

    Exception messages, job goals and event sources can carry
    secrets and unbounded payloads; none of that may reach
    heartbeat.json, the status API, or the log file verbatim.
    """
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < 0:
        cap = 300
    cap = min(cap, 10000)
    try:
        text = value if isinstance(value, str) else str(value)
        text = text[:200000]
    except Exception:  # noqa: BLE001
        text = f"<{type(value).__name__}>"
    _cache_key = None
    if len(text) <= 2000:
        import hashlib
        _cache_key = (cap, hashlib.sha256(
            text.encode("utf-8", "surrogatepass")).digest())
        with _SAFE_TEXT_CACHE_LOCK:
            _hit = _SAFE_TEXT_CACHE.get(_cache_key)
        if _hit is not None:
            return _hit
    text = redact(text)
    if len(text) > cap:
        text = text[:cap] + " [truncated]"
    if _cache_key is not None:
        with _SAFE_TEXT_CACHE_LOCK:
            if len(_SAFE_TEXT_CACHE) >= _SAFE_TEXT_CACHE_MAX:
                _SAFE_TEXT_CACHE.clear()
            _SAFE_TEXT_CACHE[_cache_key] = text
    return text


def _safe_value(value: Any, depth: int = 0) -> Any:
    """Bounded JSON-safe copy: finite numbers, capped strings
    (redacted), capped containers, no arbitrary objects.

    Maintenance sub-results come from many subsystems; one
    non-serialisable or huge value must not break every
    heartbeat write or bloat the orb poll forever.
    """
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        # A huge int (10**5000) would bloat/crash JSON heartbeat.
        return max(-(10 ** 18), min(10 ** 18, value))
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _safe_text(value, cap=500)
    if depth >= 4:
        return f"<{type(value).__name__}>"
    if isinstance(value, (list, tuple)):
        from itertools import islice
        items = list(islice(value, 21))
        if len(items) > 20:
            out = [_safe_value(item, depth + 1)
                   for item in items[:19]]
            out.append("[truncated]")
            return out
        return [_safe_value(item, depth + 1) for item in items]
    if isinstance(value, dict):
        from itertools import islice
        pairs = list(islice(value.items(), 31))
        out = {}
        for key, item in pairs[:29 if len(pairs) > 30 else 30]:
            safe_key = _safe_text(key, cap=80)
            if safe_key in out:
                # Distinct keys colliding after redaction/
                # truncation must not silently overwrite.
                suffix = 2
                while f"{safe_key}#{suffix}" in out:
                    suffix += 1
                safe_key = f"{safe_key}#{suffix}"
            # A value under a secret-labelled key is secret
            # whatever shape it has; judge the original key
            # with the canonical label test (totp/jwt/card/
            # security-answer/...; author stays readable).
            from friday.memory.interfaces import is_secret_key_name
            if is_secret_key_name(key):
                out[safe_key] = "[redacted]"
            else:
                out[safe_key] = _safe_value(item, depth + 1)
        if len(pairs) > 30:
            out["_truncated"] = True
        return out
    return f"<{type(value).__name__}>"


class JarvisDaemon:
    def __init__(self, panel: Any, *, state_dir: Optional[Path] = None,
                 scheduler_interval_s: float = 30.0,
                 heartbeat_interval_s: float = 15.0,
                 watcher_interval_s: float = 10.0,
                 maintenance_interval_s: float = 600.0,
                 control_interval_s: float = 2.0,
                 presence_probe: Optional[Callable[[], Any]] = None,
                 clock: Callable[[], float] = time.time) -> None:
        if panel is None:
            raise ValueError("panel is required")
        if not callable(clock):
            raise ValueError("clock must be callable")
        if presence_probe is not None and not callable(
                presence_probe):
            raise ValueError("presence_probe must be callable")
        self.panel = panel
        self.state_dir = Path(state_dir or
                              Path(panel.profile_dir) / "daemon")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.presence_probe = presence_probe
        self.paused = _strict_bool(getattr(panel, "paused", False))
        self.started_at: Optional[float] = None
        self.lock = SingleInstanceLock(self.state_dir / "daemon.lock")
        self.events: list = []
        self.errors: list = []
        self.maintenance_state: Dict[str, dict] = {}
        self._state_lock = threading.RLock()
        self._lifecycle_lock = threading.RLock()
        self._tick_errors: Dict[str, dict] = {}
        self._log_error = ""
        try:
            self.logger = setup_daemon_logging(
                self.state_dir / "logs")
            _log_recovery = getattr(
                self.logger, "_jarvis_log_recovery", "")
            if _log_recovery:
                self._log_error = _safe_text(_log_recovery)
                self._note_error(
                    "daemon log recovery",
                    OSError(_log_recovery))
        except Exception as exc:  # noqa: BLE001
            # An unwritable log dir must not brick the panel /
            # daemon: run with the module logger, surface the
            # failure in status, keep every other loop alive.
            self.logger = logger
            self._log_error = _safe_text(
                f"{type(exc).__name__}: {exc}")
            self._note_error("daemon logging setup", exc)
        self._stop = threading.Event()
        self._started = False
        self._ever_started = False
        self._stopped_clean = False
        self._stop_failed = False
        self._heartbeat_owned = False
        self._stop_requested = False
        self._stopper_started = False
        policy = RestartPolicy(initial_backoff_s=2.0,
                               max_backoff_s=120.0, max_restarts=5,
                               window_s=600.0)
        self.supervisor = LoopSupervisor(
            clock=clock, on_event=self._on_loop_event)
        # Due work must not wait a full interval after boot:
        # scheduler/watchers/heartbeat/control tick at once
        # even on a delayed start. Maintenance is heavy and
        # idle-governed, but a full 600s first delay also
        # stranded memory sync; 60s lets boot settle first.
        self.supervisor.add("scheduler", self._scheduler_tick,
                            scheduler_interval_s, policy=policy,
                            first_delay_s=0.0)
        self.supervisor.add("watchers", self._watcher_tick,
                            watcher_interval_s, policy=policy,
                            first_delay_s=0.0)
        self.supervisor.add("heartbeat", self._heartbeat_tick,
                            heartbeat_interval_s, policy=policy,
                            first_delay_s=0.0)
        self.supervisor.add("maintenance", self._maintenance_tick,
                            maintenance_interval_s, policy=policy,
                            first_delay_s=min(
                                60.0,
                                _finite_float(
                                    maintenance_interval_s)
                                or 60.0))
        self.supervisor.add("control", self._control_tick,
                            control_interval_s, policy=policy,
                            first_delay_s=0.0)
        # Do not steal panel.daemon from a live daemon: a second
        # JarvisDaemon constructed for the same panel (lock
        # probe, maintenance helper) must not make the panel
        # report the non-running instance's status.
        existing = getattr(panel, "daemon", None)
        if existing is None or existing is self or not (
                getattr(existing, "running", False) is True
                or getattr(existing, "_started", False) is True):
            panel.daemon = self
        self._control_seen = 0.0
        self._control_seen_id = ""
        self._control_seen_ids: list = []
        # Baseline (read-only) to any pre-existing control file
        # so a direct tick cannot replay a pre-boot command --
        # but do NOT delete it here: this process may be a
        # second instance and the file may be the running
        # owner's pending command. start() consumes it once
        # this daemon actually owns the loops.
        self._baseline_control(delete=False)

    # -- small helpers ------------------------------------------------------
    def _now(self) -> float:
        value = _finite_float(self.clock()) \
            if callable(getattr(self, "clock", None)) else None
        return value if value is not None else time.time()

    def _note_error(self, what: str, exc: BaseException) -> str:
        """Record a swallowed failure; never silent, never raises.

        The stored note is redacted + capped (it reaches
        heartbeat.json and the status API), and an identical
        note repeated inside a minute is counted instead of
        re-logged, so one persistently failing tick cannot
        churn the log rotation or evict all other errors.
        """
        try:
            note = _safe_text(
                f"{what} failed: {type(exc).__name__}: {exc}",
                cap=500)
        except Exception:  # noqa: BLE001
            note = f"{what} failed: {type(exc).__name__}"
        try:
            now = self._now()
            with self._state_lock:
                last = self.errors[-1] if self.errors else None
                last_ts = _finite_float(last.get("ts")) \
                    if isinstance(last, dict) else None
                last_count = _count_value(last.get("count")) \
                    if isinstance(last, dict) else None
                if isinstance(last, dict) and \
                        last.get("error") == note and \
                        last_ts is not None and \
                        0 <= now - last_ts < 60.0:
                    # Future/corrupt ts or count must not make
                    # an immortal dedupe bucket or crash here.
                    last["count"] = (last_count or 1) + 1
                    last["ts"] = now
                    return note
                if isinstance(last, dict) and (
                        last_count is None
                        and "count" in last):
                    last["count"] = 1  # repair corrupt count
                self.errors.append({"error": note, "ts": now})
                del self.errors[:-50]
            try:
                self.logger.warning(redact(note))
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001 - errors list still stands
            try:
                self.errors.append({"error": note, "ts": 0.0})
                del self.errors[:-50]
            except Exception:  # noqa: BLE001
                pass
        return note

    def _tick_error(self, name: str, exc: BaseException) -> None:
        note = self._note_error(f"{name} tick", exc)
        if not hasattr(self, "_tick_errors"):
            self._tick_errors = {}
        if not hasattr(self, "_state_lock"):
            self._state_lock = threading.RLock()
        with self._state_lock:
            entry = self._tick_errors.get(name)
            if not isinstance(entry, dict):
                entry = {"count": 0}
            entry.update({"error": note, "ts": self._now(),
                          "count": (_count_value(
                              entry.get("count")) or 0) + 1})
            self._tick_errors[name] = entry

    def _tick_ok(self, name: str) -> None:
        if not hasattr(self, "_tick_errors"):
            return
        with self._state_lock:
            self._tick_errors.pop(name, None)

    # -- lifecycle ---------------------------------------------------------
    def start(self, *, acquire_lock: bool = False,
              first_tick_delay: bool = True) -> dict:
        if acquire_lock is not True and acquire_lock is not False:
            # Unknown lock intent must not start unlocked while
            # the caller believes it holds the single-instance
            # lock.
            raise ValueError("acquire_lock must be a bool")
        with self._lifecycle_lock:
            if self._started is True and self.running:
                return self.status()  # idempotent: keep uptime
            acquired_here = False
            if acquire_lock is True and not self.lock.held:
                self.lock.acquire()   # raises AlreadyRunning
                acquired_here = True
            # We own the loops now: a control file left from
            # before this start must not replay.
            self._baseline_control(delete=True)
            self.started_at = self._now()
            self._stop.clear()
            self._stop_requested = False
            self._stopper_started = False
            self._stopped_clean = False
            self._stop_failed = False
            self._started = True
            self._ever_started = True
            self._heartbeat_owned = True
            try:
                self.supervisor.start(
                    first_tick_delay=first_tick_delay is True)
            except Exception as exc:
                # Partial start: do not leave some loops running
                # beside a raised start, a held lock, and a
                # heartbeat claiming ownership.
                self._note_error("supervisor start", exc)
                try:
                    self.supervisor.stop(timeout=2.0)
                except Exception as stop_exc:  # noqa: BLE001
                    self._note_error("supervisor start cleanup",
                                     stop_exc)
                self._started = False
                self._heartbeat_owned = False
                self._stop.set()
                if acquired_here:
                    self.lock.release()
                raise
            try:
                self.supervisor.reset_tripped()
            except Exception as exc:  # noqa: BLE001
                self._note_error("reset tripped loops", exc)
            self._heartbeat_tick()
            self._log("daemon started pid=%s lock=%s",
                      os.getpid(), self.lock.held)
            return self.status()

    def stop(self, timeout_s: float = 5.0) -> dict:
        with self._lifecycle_lock:
            if self._started is not True and not self.running:
                # Never started (e.g. lifespan finally after
                # AlreadyRunning): no heartbeat overwrite, no
                # voice stop, no lock release -- none of those
                # are ours to touch.
                return self.status()
            if self._stopped_clean is True and not self.running:
                return self.status()  # idempotent, no clobber
            timeout = _finite_float(timeout_s)
            timeout = 5.0 if timeout is None else max(
                0.0, min(60.0, timeout))
            self._stop.set()
            try:
                self.supervisor.stop(timeout=timeout)
            except Exception as exc:  # noqa: BLE001
                self._note_error("supervisor stop", exc)
            self._stop_voice_bounded()
            if self.running:
                # Loop threads survived the stop budget. Say
                # so, keep the lock (a second daemon beside
                # hung loops would double-fire jobs), and keep
                # heartbeat ownership so the truth stays fresh.
                self._stop_failed = True
                self._write_heartbeat(state="stop_failed")
                self._log("daemon stop_failed: loops still alive")
                return self.status()
            self._stop_failed = False
            self._stopped_clean = True
            self._started = False
            self._write_heartbeat(state="stopped")
            self._heartbeat_owned = False
            try:
                if self.lock.release() is False:
                    self._note_error(
                        "lock release",
                        RuntimeError(getattr(
                            self.lock, "last_error", "")
                            or "release reported failure"))
            except Exception as exc:  # noqa: BLE001
                self._note_error("lock release", exc)
            self._log("daemon stopped")
            close_daemon_logging()
            return self.status()

    def _stop_voice_bounded(self, timeout_s: float = 2.0) -> None:
        """Voice stop must never hang kill/stop. Voice is never
        started here -- this only stops a loop someone else
        started, and only within a bounded wait."""
        voice_loop = getattr(self.panel, "voice_loop", None)
        stop = getattr(voice_loop, "stop", None)
        if not callable(stop):
            return
        failure: list = []

        def _run():
            try:
                stop()
            except Exception as exc:  # noqa: BLE001
                failure.append(exc)
        thread = threading.Thread(
            target=_run, name="jarvis-voice-stop", daemon=True)
        thread.start()
        bounded = _finite_float(timeout_s)
        bounded = 2.0 if bounded is None else max(0.0, min(30.0, bounded))
        thread.join(timeout=bounded)
        if thread.is_alive():
            self._note_error(
                "voice loop stop",
                TimeoutError(
                    f"still stopping after {bounded}s"))
        elif failure:
            self._note_error("voice loop stop", failure[0])

    def run_forever(self) -> int:
        """Standalone daemon main: lock, loops, wait, clean exit.

        Exit codes are honest: 0 only for a requested/clean
        stop, 1 when start fails, every loop dies, or stop
        cannot verify the loops are gone. SIGTERM/SIGINT set
        the stop flag so the finally-block cleanup (heartbeat
        stopped, lock released) actually runs.
        """
        import signal
        previous = {}
        if threading.current_thread() is threading.main_thread():
            def _on_signal(_signum, _frame):
                self._stop_requested = True
                self._stop.set()
            for name in ("SIGTERM", "SIGINT"):
                signum = getattr(signal, name, None)
                if signum is None:
                    continue
                try:
                    previous[signum] = signal.signal(
                        signum, _on_signal)
                except (ValueError, OSError) as exc:
                    self._note_error(f"signal {name}", exc)
        exit_code = 0
        try:
            try:
                self.start(acquire_lock=True,
                           first_tick_delay=False)
            except Exception as exc:  # noqa: BLE001
                self._note_error("daemon start", exc)
                return 1
            try:
                # Backoff, not fixed poll: stop is event-driven
                # (wait returns at once when set), so the only
                # thing this interval bounds is all-loops-dead
                # detection -- 0.5s at first, doubling to a 5s
                # cap instead of waking twice a second forever.
                _wait_s = 0.5
                while not self._stop.wait(_wait_s):
                    _wait_s = min(5.0, _wait_s * 2)
                    if self._control_requested_stop():
                        break
                    if not self.running:
                        # Every loop tripped/died: a zombie
                        # process holding the lock forever is
                        # not a running daemon.
                        self._note_error(
                            "daemon loops",
                            RuntimeError(
                                "all supervised loops exited"))
                        exit_code = 1
                        break
            except KeyboardInterrupt:
                pass
            finally:
                status = self.stop()
                if status.get("state") == "stop_failed":
                    exit_code = 1
            return exit_code
        finally:
            for signum, handler in previous.items():
                try:
                    signal.signal(signum, handler)
                except (ValueError, OSError):
                    pass

    @property
    def running(self) -> bool:
        try:
            return self.supervisor.running is True
        except Exception as exc:  # noqa: BLE001
            # Unknown loop state is recorded, never silently
            # read as a clean stopped daemon.
            self._note_error("supervisor running", exc)
            return False

    # -- control (voice/chat/CLI/API converge here) -------------------------
    def _panel_paused(self) -> Optional[bool]:
        try:
            return _strict_bool(self.panel.paused)
        except Exception:  # noqa: BLE001
            return None

    def _pause_diverged(self) -> bool:
        """Daemon and panel pause flags disagree (or either is
        corrupt): neither lane's claim is the whole truth."""
        daemon_paused = _strict_bool(getattr(self, "paused", None))
        panel_paused = self._panel_paused()
        return daemon_paused is None or panel_paused is None \
            or daemon_paused is not panel_paused

    def pause(self, *, source: str = "api") -> dict:
        self.paused = True
        try:
            self.panel.paused = True
        except Exception as exc:  # noqa: BLE001
            self._note_error("panel pause flag", exc)
        # Verify, like kill/reset: a panel flag that refused
        # the write means foreground work is NOT paused, so
        # the event/status must not claim a clean pause.
        diverged = self._panel_paused() is not True
        if diverged:
            self._note_error(
                "panel pause flag",
                RuntimeError("panel pause flag did not land"))
        self._event("pause_failed" if diverged else "paused",
                    source)
        self._heartbeat_tick()
        return self.status()

    def resume(self, *, source: str = "api") -> dict:
        with self._lifecycle_lock:
            if self._kill_tripped() is not False:
                # Resume is not a kill reset: clearing the
                # pause under a tripped/unknown kill meant a
                # later reset-kill silently resumed work the
                # user had paused before killing. The pause
                # stands until reset-kill, then resume.
                self._note_error(
                    "resume while killed",
                    RuntimeError(
                        "kill switch tripped or unknown; "
                        "reset it before resuming"))
                self._event("resume_failed", source)
                self._heartbeat_tick()
                return self.status()
            if self._stop_failed is True and self.running:
                # Hung loops are not a resumable daemon.
                self._event("resume_failed", source)
                self._heartbeat_tick()
                return self.status()
            if not self.running and self._ever_started is True:
                # Resume-after-stop must actually restart loops
                # or say so.
                try:
                    self.start(acquire_lock=not self.lock.held,
                               first_tick_delay=False)
                except Exception as exc:  # noqa: BLE001
                    self._note_error("resume restart", exc)
                    self._event("resume_failed", source)
                    self._heartbeat_tick()
                    return self.status()
            self.paused = False
            try:
                self.panel.paused = False
            except Exception as exc:  # noqa: BLE001
                self._note_error("panel pause flag", exc)
            diverged = self._panel_paused() is not False
            if diverged:
                self._note_error(
                    "panel pause flag",
                    RuntimeError(
                        "panel resume flag did not land"))
            try:
                self.supervisor.reset_tripped()
            except Exception as exc:  # noqa: BLE001
                self._note_error("reset tripped loops", exc)
            if not diverged:
                # Tasks submitted while paused queued with no
                # executor thread left alive; flipping the
                # flag alone wedged them queued forever.
                # Re-drive exactly those (the panel marks
                # them; no-surface/restart-queued tasks are
                # not silently executed here).
                try:
                    hook = getattr(
                        self.panel, "resume_paused_tasks", None)
                    if callable(hook):
                        hook()
                except Exception as exc:  # noqa: BLE001
                    self._note_error(
                        "resume paused tasks", exc)
            self._event(
                "resume_failed" if diverged else "resumed",
                source)
            self._heartbeat_tick()
            return self.status()

    def kill(self, *, source: str = "api") -> dict:
        # Canonical kill (friday.kill_control): same trip,
        # task/progress/persist/cursor/voice cleanup and
        # preview cancel as panel /kill and conversation.
        # Daemon only adds its event/heartbeat bookkeeping.
        from friday.kill_control import trip_kill
        verdict = trip_kill(self.panel)
        for label, detail in verdict.get("errors") or []:
            self._note_error(label, RuntimeError(detail))
        if verdict.get("detail"):
            # Killed now but not durable: same honest detail
            # the panel route returns, recorded here.
            self._note_error("kill switch trip",
                             RuntimeError(verdict["detail"]))
        # Tasks were killed either way, but a switch that
        # refused to trip is not a killed daemon: governed
        # work may still run and the event must say so.
        self._event("killed" if verdict["tripped"]
                    else "kill_failed", source)
        self._heartbeat_tick()
        return self.status()

    def reset_kill(self, *, source: str = "api") -> dict:
        # Canonical reset: explicit-failure return, raise, or
        # still tripped/unknown afterwards is not a reset (no
        # kill_reset event, no idle orb).
        from friday.kill_control import reset_kill
        verdict = reset_kill(self.panel)
        for label, detail in verdict.get("errors") or []:
            self._note_error(label, RuntimeError(detail))
        self._event("kill_reset" if verdict["reset"]
                    else "kill_reset_failed", source)
        self._heartbeat_tick()
        return self.status()

    def request(self, action: str, *, source: str = "cli") -> dict:
        """Write a control request for a daemon in another process."""
        path = write_control_request(
            self.state_dir, action, source=source,
            ts=self._now())
        return {"requested": action,
                "source": _safe_text(source, cap=80) or "cli",
                "control_file": str(path)}

    def _control_requested_stop(self) -> bool:
        return getattr(self, "_stop_requested", False) is True

    def _control_queue_dir(self) -> Path:
        return self.state_dir / _CONTROL_QUEUE_DIR

    def _queued_control_paths(self, limit: int) -> list:
        """Oldest queued command files first (timestamp-prefixed
        names sort chronologically), bounded so a flooded or
        planted queue cannot stall the control loop. A symlinked
        queue dir or file is never followed: commands must come
        from inside this profile's daemon dir."""
        queue = self._control_queue_dir()
        try:
            if queue.is_symlink() or not queue.is_dir():
                return []
            import heapq
            _linked_names = []

            def _queued_names():
                for entry in queue.iterdir():
                    if not entry.name.endswith(".json") \
                            or entry.name.startswith("."):
                        continue
                    if entry.is_symlink() or (
                            entry.is_file()
                            and entry.stat().st_nlink > 1):
                        _linked_names.append(entry.name)
                        continue
                    if entry.is_file():
                        yield entry.name

            names = heapq.nsmallest(limit, _queued_names())
            if _linked_names:
                self._note_error(
                    "control queue list",
                    OSError(
                        "linked control command(s) "
                        "refused, not executed: "
                        + ", ".join(
                            sorted(_linked_names)[:4])))
        except OSError as exc:
            self._note_error("control queue list", exc)
            return []
        return [queue / name for name in names]

    def _claim_path(self, path: Path) -> Optional[Path]:
        """Atomically claim one command file by rename.

        Read-then-unlink races the writer: a command written
        between our read and unlink would be deleted without
        ever executing. Renaming first means we execute exactly
        the file we claimed; newer writes land at fresh names
        and are handled next tick."""
        # Linked command file (prod31-a): a hardlink
        # (queue or legacy slot) or a symlinked legacy
        # control.json imported a foreign file's
        # kill/pause command and executed it; only the
        # queued symlink form was excluded. Refuse the
        # alias -- never read or execute through it.
        # Removing the claimed name afterwards touches
        # neither a symlink's target nor a hardlink's
        # other name.
        def _linked(candidate) -> bool:
            try:
                return candidate.is_symlink() or (
                    candidate.is_file()
                    and candidate.stat().st_nlink > 1)
            except OSError:
                return True
        if _linked(path):
            self._note_error(
                "control claim",
                OSError(
                    f"{path.name} is linked; refusing "
                    "to execute a command through a "
                    "link"))
            return None
        claimed = path.parent / (
            f".control-claimed-{uuid.uuid4().hex}.json")
        try:
            os.replace(path, claimed)
            if _linked(claimed):
                # Swapped for a link between the check
                # and the rename: drop this name only.
                claimed.unlink(missing_ok=True)
                self._note_error(
                    "control claim",
                    OSError(
                        f"{path.name} became linked "
                        "during claim; command refused"))
                return None
        except FileNotFoundError:
            return None
        except OSError as exc:
            self._note_error("control claim", exc)
            return None
        return claimed

    def _read_control_record(self, path: Path) -> dict:
        from friday.bounded_io import read_text_capped
        def _no_dupes(pairs):
            obj = {}
            for k, v in pairs:
                if k in obj:
                    raise ValueError(
                        "duplicate JSON key in control record")
                obj[k] = v
            return obj
        data = json.loads(read_text_capped(
            path, _CONTROL_MAX_BYTES),
            object_pairs_hook=_no_dupes)
        if not isinstance(data, dict):
            raise ValueError("control record is not an object")
        return data

    def _remember_control(self, ts: float, cid: str) -> None:
        # A future-dated baseline record must not poison the
        # watermark so every later legitimate command reads
        # as stale forever.
        ts = _finite_float(ts)
        if ts is None:
            ts = 0.0
        ts = min(ts, self._now() + 300.0)
        if ts > self._control_seen:
            self._control_seen = ts
        if cid:
            self._control_seen_id = cid
            if cid not in self._control_seen_ids:
                self._control_seen_ids.append(cid)
                del self._control_seen_ids[:-256]

    def _baseline_control(self, *, delete: bool) -> None:
        """Baseline to commands queued before this daemon owned
        the loops: remember their ids/timestamps so they cannot
        replay, and (only when this daemon is the owner) clear
        them. Read-only baselining in a second instance must not
        eat the running owner's pending commands."""
        if delete:
            # Clear claim leftovers from a crash mid-tick, in
            # both the state dir (legacy slot) and the queue.
            for folder in (self.state_dir,
                           self._control_queue_dir()):
                try:
                    for stale in list(folder.glob(
                            ".control-claimed-*.json"))[:50]:
                        stale.unlink(missing_ok=True)
                except OSError as exc:
                    self._note_error(
                        "stale control claim clear", exc)
            # Drain every pre-start command, bounded per pass
            # so a planted flood cannot hang start() forever;
            # anything beyond the bound is still baselined by
            # id on later passes before loops tick.
            for _pass in range(20):
                paths = [self.state_dir / "control.json"] + \
                    self._queued_control_paths(_CONTROL_TICK_MAX)
                claimed_any = False
                for path in paths:
                    claimed = self._claim_path(path)
                    if claimed is None:
                        continue
                    claimed_any = True
                    try:
                        data = self._read_control_record(claimed)
                        ts = _finite_float(data.get("ts")) or 0.0
                        cid = data.get("id")
                        self._remember_control(
                            ts, cid if isinstance(cid, str)
                            else "")
                    except Exception as exc:  # noqa: BLE001
                        self._note_error(
                            "stale control baseline", exc)
                        try:
                            self._remember_control(
                                claimed.stat().st_mtime, "")
                        except OSError:
                            pass
                    finally:
                        try:
                            claimed.unlink(missing_ok=True)
                        except OSError as exc:
                            self._note_error(
                                "control claim clear", exc)
                if not claimed_any:
                    break
            return
        paths = [self.state_dir / "control.json"] + \
            self._queued_control_paths(_CONTROL_TICK_MAX)
        for path in paths:
            try:
                if not path.exists() or path.is_symlink():
                    continue
                data = self._read_control_record(path)
                ts = _finite_float(data.get("ts")) or 0.0
                cid = data.get("id")
                self._remember_control(
                    ts, cid if isinstance(cid, str) else "")
            except Exception as exc:  # noqa: BLE001
                self._note_error("stale control baseline", exc)
                try:
                    self._remember_control(
                        path.stat().st_mtime, "")
                except OSError:
                    pass

    def _control_tick(self) -> None:
        """Apply every queued command in timestamp order.

        Concurrent writers each queue their own file, so a
        kill and a pause issued inside one poll window both
        run (the old single slot silently dropped one). A
        corrupt record is noted and skipped; it never blocks
        the commands behind it."""
        paths = [self.state_dir / "control.json"] + \
            self._queued_control_paths(_CONTROL_TICK_MAX)
        records = []
        for path in paths:
            claimed = self._claim_path(path)
            if claimed is None:
                continue
            try:
                try:
                    data = self._read_control_record(claimed)
                except Exception as exc:  # noqa: BLE001
                    # Corrupt control != no command: record it
                    # once (the claimed file is deleted below,
                    # so this cannot spam every tick) -- the
                    # command, whatever it was, did NOT run.
                    self._note_error("control read", exc)
                    continue
            finally:
                try:
                    claimed.unlink(missing_ok=True)
                except OSError as exc:
                    self._note_error("control claim clear", exc)
            ts = _finite_float(data.get("ts"))
            records.append((ts if ts is not None else 0.0,
                            path.name, data))
        records.sort(key=lambda item: (item[0], item[1]))
        for _ts, _name, data in records:
            self._dispatch_control(data)

    def _dispatch_control(self, data: dict) -> None:
        action = data.get("action")
        source = data.get("source", "cli")
        ts = _finite_float(data.get("ts"))
        cid = data.get("id", "")
        if action not in _CONTROL_ACTIONS or \
                not isinstance(source, str) or \
                not isinstance(cid, str) or len(cid) > 128 or \
                ts is None or ts <= 0 or \
                ts > self._now() + 300.0:
            # Malformed/future-dated records must not execute,
            # poison the seen-watermark (NaN/inf did), or trip
            # the control loop that carries kill/stop.
            self._note_error(
                "control record",
                ValueError(
                    f"invalid control record action={action!r}"))
            return
        source = _safe_text(source, cap=80) or "cli"
        if cid and cid in self._control_seen_ids:
            return  # replay of an already-consumed command
        started = _finite_float(
            getattr(self, "started_at", None))
        if started is not None and ts < started - 300.0:
            # Queued before this daemon owned the loops (a
            # restored queue folder, a flood beyond the
            # baseline drain bound): pre-start commands are
            # discarded by contract, never replayed -- an old
            # reset_kill/resume must not undo a later kill.
            self._note_error(
                "control record",
                ValueError("pre-start control record ignored"))
            return
        if cid and self._control_seen and \
                ts < self._control_seen - 300.0:
            # An id proves a fresh write only near its own
            # timestamp; a long-stale record restored into the
            # control slot is a replay, not a new command.
            self._note_error(
                "control record",
                ValueError("stale control record ignored"))
            return
        if not cid and ts <= self._control_seen:
            self._note_error(
                "control record",
                ValueError("stale control record ignored"))
            return
        self._remember_control(ts, cid)
        try:
            if action == "pause":
                self.pause(source=source)
            elif action == "resume":
                self.resume(source=source)
            elif action == "kill":
                self.kill(source=source)
            elif action == "reset_kill":
                self.reset_kill(source=source)
            elif action == "status":
                self._heartbeat_tick()
            elif action == "stop":
                self._stop_requested = True
                self._stop.set()
                self._event("stop_requested", source)
                if self._stopper_started is not True:
                    # Actually stop the loops (panel mode has
                    # no run_forever watching the flag), from a
                    # side thread: supervisor.stop() joining the
                    # control thread from itself would hang.
                    self._stopper_started = True
                    threading.Thread(
                        target=self.stop,
                        name="jarvis-daemon-stop",
                        daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            # One bad dispatch must not trip the control loop;
            # the command is consumed and the failure recorded.
            self._note_error(f"control {action}", exc)

    # -- loops ----------------------------------------------------------------
    def _governed(self) -> bool:
        try:
            # Corrupt pause/kill flags fail closed: only an
            # exact False pause and exact False kill govern-on.
            from friday.kill_control import kill_blocked
            return _strict_bool(self.paused) is False and \
                self._panel_paused() is False and \
                not kill_blocked(self.panel)
        except Exception as exc:  # noqa: BLE001
            # Unknown kill/pause state fails closed: heavy and
            # scheduled work does not run on a guess.
            self._note_error("governance check", exc)
            return False

    def _scheduler_tick(self) -> None:
        if not self._governed():
            return
        try:
            results = self.panel.scheduler.run_due()
        except Exception as exc:  # noqa: BLE001
            # One bad job/store must not trip the scheduler loop
            # into circuit-breaker death; next interval retries
            # and status reports the degradation meanwhile.
            self._tick_error("scheduler", exc)
            return
        if results is None:
            self._tick_ok("scheduler")
            return
        if not isinstance(results, (list, tuple)):
            self._tick_error(
                "scheduler",
                TypeError(f"run_due returned "
                          f"{type(results).__name__}"))
            return
        failed = [r for r in results
                  if isinstance(r, dict) and _explicit_failure(r)]
        if failed:
            self._tick_error(
                "scheduler",
                RuntimeError(
                    f"{len(failed)} job result(s) reported "
                    "failure"))
        else:
            self._tick_ok("scheduler")
        for result in list(results)[:20]:
            if isinstance(result, dict):
                self._log("job %s -> %s", result.get("job"),
                          result.get("status"))
        if len(results) > 20:
            self._log("job results truncated: %s total",
                      len(results))

    def _watcher_tick(self) -> None:
        """File watchers poll faster than the scheduler loop."""
        if not self._governed():
            return
        scheduler = self.panel.scheduler
        try:
            has_watchers = getattr(scheduler, "has_watchers", None)
            if callable(has_watchers):
                watchers = has_watchers() is True
            else:
                summary = getattr(
                    scheduler, "active_summary", None)
                if callable(summary):
                    agg = summary()
                    count = _count_value(agg.get("watchers")) \
                        if isinstance(agg, dict) else None
                    if count is None:
                        raise TypeError("watcher count malformed")
                    watchers = count > 0
                else:
                    watchers = any(
                        getattr(j, "kind", "") == "watch_file"
                        for j in list(scheduler.list())[:1000])
            if watchers:
                results = scheduler.run_due()
                if isinstance(results, (list, tuple)) and any(
                        isinstance(r, dict)
                        and _explicit_failure(r) for r in results):
                    raise RuntimeError(
                        "watcher job result reported failure")
                if _explicit_failure(results):
                    raise RuntimeError(
                        "watcher run_due reported failure")
        except Exception as exc:  # noqa: BLE001
            self._tick_error("watchers", exc)
            return
        self._tick_ok("watchers")

    def _heartbeat_tick(self) -> None:
        # Each sub-step isolated: a lock-write or panel-beat
        # failure must not kill the heartbeat loop (a tripped
        # heartbeat loop stops lock heartbeats, and after the
        # stale window a second daemon could steal the lock
        # beside still-running scheduler loops).
        failures = []
        try:
            # heartbeat() returns False (lock.lost) when the
            # lock file was replaced/taken over: another
            # daemon may now own this profile, so surface it
            # as a degraded tick instead of silently running
            # beside it. Not-held-by-design (no acquire) is
            # not a failure.
            if (self.lock.held is True
                    or self.lock.lost is True) and \
                    self.lock.heartbeat() is not True:
                failures.append((
                    "lock heartbeat",
                    RuntimeError(
                        self.lock.last_error
                        or "single-instance lock lost")))
        except Exception as exc:  # noqa: BLE001
            failures.append(("lock heartbeat", exc))
        try:
            if self._heartbeat_owned is True and \
                    self._write_heartbeat() is not True:
                failures.append((
                    "heartbeat write",
                    RuntimeError("heartbeat write failed")))
        except Exception as exc:  # noqa: BLE001
            failures.append(("heartbeat write", exc))
        try:
            self.panel.heartbeat.beat()
        except Exception as exc:  # noqa: BLE001
            failures.append(("panel heartbeat", exc))
        for what, exc in failures:
            self._note_error(what, exc)
        if failures:
            self._tick_error("heartbeat", failures[0][1])
        else:
            self._tick_ok("heartbeat")

    def _maintenance_tick(self) -> None:
        """Heavy work only inside idle/battery budgets."""
        if not self._governed():
            self._store_maintenance({
                "deferred": True, "reasons": ["paused or killed"],
                "ts": self._now()})
            return
        decision = self._idle_decision()
        if decision.get("defer") is not False:
            raw_reasons = decision.get("reasons")
            reasons = [str(r)[:200] for r in raw_reasons[:10]] \
                if isinstance(raw_reasons, (list, tuple)) \
                and raw_reasons else ["idle budget"]
            self._store_maintenance({
                "deferred": True, "reasons": reasons,
                "ts": self._now()})
            self._log("maintenance deferred: %s",
                      ", ".join(str(r) for r in reasons[:5]))
            return
        done: Dict[str, Any] = {}
        step_failures: list = []

        def _step(key, fn, merge=False):
            # Governance is re-checked before every heavy step:
            # a kill/pause landing mid-maintenance must stop
            # the remaining steps, not just the next tick.
            if not self._governed():
                if merge:
                    done[key] = {"skipped": "paused or killed"}
                else:
                    done[key] = {"skipped": "paused or killed"}
                return
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001
                step_failures.append((key, exc))
                done[key] = {"error": _safe_text(
                    f"{type(exc).__name__}: {exc}", cap=500)}
                return
            if result is None and not merge:
                return  # not configured: key stays absent
            if _explicit_failure(result):
                step_failures.append((key, RuntimeError(
                    "step reported failure")))
            if merge and isinstance(result, dict):
                done.update(result)
            else:
                done[key] = result

        def _offline_drill():
            # hardening.offline_drill_enabled: periodically
            # verify what still works offline, inside the idle
            # maintenance budget. The controller itself refuses
            # when disabled.
            hardening = getattr(self.panel, "hardening", None)
            if hardening is None:
                return None
            return hardening.run_offline_drill()

        def _lifecycle():
            poller = getattr(self.panel, "lifecycle_poller", None)
            if poller is None:
                return {"status": "not_configured"}
            return poller.poll_once()

        def _cloud():
            # Cloud queue + prospective memory were manual-only;
            # maintenance syncs (when configured), expires due
            # queue rows, and claiming/executing GUI tasks goes
            # through the governed panel submit path.
            queue = getattr(self.panel, "cloud_queue", None)
            client = getattr(self.panel, "cloud_client", None)
            cloud: Dict[str, Any] = {}
            if queue is not None:
                cloud["expired"] = queue.expire_due()
            if client is not None:
                cloud["sync"] = client.sync()
                cloud["claimed"] = self._claim_cloud_tasks(queue)
            return cloud or {"status": "not_configured"}

        _step("offline_drill", _offline_drill)
        _step("lifecycle", _lifecycle)
        # Stale-state sync: settings changed after boot must
        # change behaviour without a restart.
        _step("memory_sync", self._sync_memory_state)
        _step("consolidation",
              lambda: self.panel.memory_brain.sleep_consolidate())
        _step("cloud", _cloud)
        _step("prospective", self._prospective_step, merge=True)
        # Agent resume: crash/sleep leftovers finish from their
        # checkpoint, governed by pause/kill above.
        _step("agent_resume", self._resume_agents)
        if step_failures:
            self._tick_error(
                "maintenance",
                RuntimeError(
                    "steps failed: " + ", ".join(
                        key for key, _exc in step_failures)))
        else:
            self._tick_ok("maintenance")
        self._store_maintenance({
            "deferred": False, "done": done, "ts": self._now()})

    def _store_maintenance(self, record: dict) -> None:
        safe = _safe_value(record)
        lock = getattr(self, "_state_lock", None)
        if lock is None:
            self.maintenance_state["last"] = safe
            return
        with lock:
            self.maintenance_state["last"] = safe

    def _prospective_step(self) -> dict:
        due = self.panel.memory_brain.due_prospective()
        if not isinstance(due, (list, tuple)):
            raise TypeError("due_prospective did not return a list")
        due_total = len([i for i in list(due)[:500]
                         if isinstance(i, dict)])
        due_truncated = len(due) > 500
        due = [item for item in list(due)[:500]
               if isinstance(item, dict)
               and isinstance(item.get("id"), (str, int))
               and not isinstance(item.get("id"), bool)]
        seen = getattr(self, "_prospective_notified", None)
        if seen is None:
            seen = self._prospective_notified = set()
        # Bound the dedupe set to what is currently due: ids of
        # items no longer due are forgotten, so the set cannot
        # grow for the daemon's whole lifetime and a re-due
        # item can notify again.
        seen.intersection_update({i.get("id") for i in due})
        fresh = []
        fresh_ids = set()
        for item in due:
            if item.get("id") in seen or \
                    item.get("id") in fresh_ids:
                continue  # duplicate delivery counted once
            fresh_ids.add(item.get("id"))
            fresh.append(item)
        notified = 0
        for item in fresh:
            if not self._governed():
                break
            result = self._notify_once(
                "Prospective reminder",
                _safe_text(item.get("text", ""), cap=500))
            if result is _NOTIFY_FAILED:
                # Delivery failed: do not mark seen, or the
                # reminder is lost for as long as it stays due.
                continue
            seen.add(item.get("id"))
            if result is True:
                notified += 1
        return {"prospective_due": due_total,
                "prospective_notified": notified,
                "prospective_truncated": due_truncated}

    def _notify_once(self, title: str, body: str):
        """Notification dedupe across ticks and restarts: an
        identical unread notification is not re-added.

        Returns True (added), False (already present), or
        _NOTIFY_FAILED (delivery failed; caller may retry).
        """
        title = _safe_text(title, cap=200)
        body = _safe_text(body, cap=500)
        scheduler = self.panel.scheduler
        try:
            page = getattr(scheduler, "notifications_page", None)
            if callable(page):
                rows = page(unread_only=True,
                            limit=500)["notifications"]
            else:
                rows = scheduler.notifications(unread_only=True)
            for note in list(rows or [])[:500]:
                if isinstance(note, dict) and \
                        note.get("title") == title and \
                        note.get("body") == body:
                    return False
        except Exception as exc:  # noqa: BLE001
            # Dedupe check failed: still notify (a duplicate
            # beats a lost reminder), but record it.
            note = getattr(self, "_note_error", None)
            if callable(note):
                note("notification dedupe check", exc)
        try:
            if _explicit_failure(
                    scheduler.add_notification(title, body)):
                note = getattr(self, "_note_error", None)
                if callable(note):
                    note("notification add", RuntimeError(
                        "add_notification reported refusal"))
                return _NOTIFY_FAILED
        except Exception as exc:  # noqa: BLE001
            note = getattr(self, "_note_error", None)
            if callable(note):
                note("notification add", exc)
            return _NOTIFY_FAILED
        return True

    def _sync_memory_state(self) -> dict:
        panel = self.panel
        brain = getattr(panel, "memory_brain", None)
        out: Dict[str, Any] = {}
        if brain is None:
            return {"status": "no_memory_brain"}
        settings = getattr(
            getattr(panel, "profile", None), "settings", None)
        if not isinstance(settings, dict):
            settings = {}
        try:
            out["consent_changed"] = brain.sync_consent(settings)
        except Exception as exc:  # noqa: BLE001
            # One bad sub-step must not block attach/reembed/
            # revalidation for the whole maintenance tick.
            out["consent_error"] = _safe_text(
                f"{type(exc).__name__}: {exc}", cap=500)
            self._note_error("memory consent sync", exc)
        # Shared attach helper (panel probe and the probe endpoint
        # use the same one): embedder AND reranker attach,
        # replace on identity change, detach only on a ready
        # probe with no candidate. Failures are typed in the
        # status, never raised into the maintenance tick.
        try:
            from friday.wiring import attach_memory_models
            memory_models = attach_memory_models(
                panel.router_service, brain,
                getattr(panel, "local_models", None))
            if not isinstance(memory_models, dict):
                raise TypeError(
                    "attach_memory_models did not return a dict")
        except Exception as exc:  # noqa: BLE001
            memory_models = {}
            out["memory_models_error"] = _safe_text(
                f"{type(exc).__name__}: {exc}", cap=500)
            self._note_error("memory model attach", exc)
        out["memory_models"] = memory_models
        if memory_models.get("embedder"):
            out["embedder"] = memory_models["embedder"]
        for kind in ("embedder", "reranker"):
            if memory_models.get(f"{kind}_error"):
                out[f"{kind}_error"] = \
                    memory_models[f"{kind}_error"]
        out["embedder_active"] = getattr(
            getattr(brain, "embedder", None), "name",
            None) or "hashing-v1-fallback"
        out["reranker_active"] = getattr(
            getattr(brain, "reranker", None), "name",
            None) or None
        try:
            out["reembed"] = brain.reembed_batch(limit=100)
        except Exception as exc:  # noqa: BLE001
            out["reembed"] = {"error": _safe_text(
                f"{type(exc).__name__}: {exc}", cap=500)}
        try:
            queue = brain.revalidation_queue(limit=20)
            if not isinstance(queue, (list, tuple)):
                raise TypeError(
                    "revalidation_queue did not return a list")
            queue = [item for item in queue
                     if isinstance(item, dict)]
        except Exception as exc:  # noqa: BLE001
            # Unknown queue is not an empty queue.
            queue = []
            out["revalidation_error"] = _safe_text(
                f"{type(exc).__name__}: {exc}", cap=500)
            self._note_error("revalidation queue", exc)
        notified = 0
        for item in queue:
            result = self._notify_once(
                "Memory needs re-checking",
                f"'{str(item.get('text', ''))[:120]}' may be "
                f"stale ({item.get('reason', '')}). Confirm "
                "or correct it in the panel.")
            if result is True:
                notified += 1
        out["revalidation_pending"] = (
            None if "revalidation_error" in out else len(queue))
        out["revalidation_notified"] = notified
        return out

    # Panel task outcome taxonomy for cloud settle: only a
    # terminal panel status settles the queue lease.
    # queued/running/waiting_approval are NOT done -- the
    # lease is renewed with the panel task id persisted, and
    # later ticks poll that panel task instead of letting
    # the lease reclaim into a duplicate submit.
    _PANEL_SUCCESS = ("done", "completed", "succeeded",
                      "success", "finished", "complete")
    _PANEL_FAILURE = ("denied", "killed", "error", "failed",
                      "unverified", "interrupted", "cancelled",
                      "canceled", "timeout", "timed_out",
                      "expired", "rejected", "declined",
                      "stopped", "halted", "aborted",
                      "terminated", "errored", "failure",
                      "crashed")
    _PANEL_NONTERMINAL = ("queued", "running",
                          "waiting_approval",
                          "awaiting_approval",
                          "needs_approval", "paused", "blocked",
                          "cancelling", "pending", "created",
                          "started", "in_progress", "processing")

    @staticmethod
    def _queue_settle(queue, method, key, value, token,
                      panel_task_id):
        """queue.complete/fail with lease proof when the
        queue accepts it (real LocalQueue does; minimal
        fakes keep their old two-argument shape)."""
        fn = getattr(queue, method)
        kwargs = {}
        try:
            import inspect
            params = inspect.signature(fn).parameters
            variadic = any(
                p.kind == inspect.Parameter.VAR_KEYWORD
                for p in params.values())
        except (TypeError, ValueError):
            params, variadic = {}, True
        if token and (variadic or "claim_token" in params):
            kwargs["claim_token"] = token
        if panel_task_id and (variadic
                              or "panel_task_id" in params):
            kwargs["panel_task_id"] = panel_task_id
        return fn(key, value, **kwargs)

    def _settle_panel_outcome(self, queue, key, goal, token,
                              panel_task_id, status, result):
        """Settle or renew one claimed lease from a panel
        outcome. Returns the claimed-entry dict."""
        if _explicit_failure({"status": status,
                              "result": result}) \
                and status in self._PANEL_SUCCESS:
            status = "error"
        try:
            settle = None
            if status in self._PANEL_FAILURE:
                settle = self._queue_settle(
                    queue, "fail", key,
                    _safe_text(result or status, cap=500),
                    token, panel_task_id)
            elif status in self._PANEL_SUCCESS:
                settle = self._queue_settle(
                    queue, "complete", key,
                    {"task_id": panel_task_id,
                     "status": status, "result": result},
                    token, panel_task_id)
            elif status in self._PANEL_NONTERMINAL:
                renew = getattr(queue, "renew_claim", None)
                if callable(renew):
                    renewed = renew(
                        key, claim_token=token or None,
                        panel_task_id=panel_task_id or None)
                    if renewed is False:
                        raise RuntimeError(
                            "queue lease renew refused")
                # No renew support: lease reclaim is the
                # fallback, never a fabricated completion.
            else:
                # Unknown outcome is never a completed lease.
                settle = self._queue_settle(
                    queue, "fail", key,
                    _safe_text(
                        f"unknown submit status {status!r}",
                        cap=200), token, panel_task_id)
            if _explicit_failure(settle):
                raise RuntimeError(
                    "queue settle reported refusal")
        except Exception as exc:  # noqa: BLE001
            self._note_error("cloud queue settle", exc)
            return {"goal": _safe_text(goal),
                    "status": "settle_error",
                    "error": _safe_text(
                        f"{type(exc).__name__}: {exc}", cap=500)}
        return {"goal": _safe_text(goal),
                "status": _safe_text(status, cap=80)}

    def _poll_executing_cloud(self, queue) -> list:
        """Settle/renew executing leases from their persisted
        panel task. A missing panel task renews (never
        resubmits): the work may have finished while this
        process was down, and TTL expiry is the honest end."""
        poll = getattr(queue, "executing_claims", None)
        if not callable(poll):
            return []
        try:
            rows = poll()
        except Exception as exc:  # noqa: BLE001
            self._note_error("cloud queue poll", exc)
            return []
        if not isinstance(rows, (list, tuple)):
            return []
        tasks = getattr(self.panel, "tasks", None)
        out = []
        for queued in list(rows)[:500]:
            panel_task_id = getattr(
                queued, "panel_task_id", "") or ""
            if not panel_task_id:
                continue  # legacy lease: reclaim path owns it
            key = getattr(queued, "idempotency_key", "")
            goal = getattr(queued, "goal", "")
            token = getattr(queued, "claim_token", "") or None
            panel_task = tasks.get(panel_task_id) \
                if isinstance(tasks, dict) else None
            if panel_task is None:
                entry = self._settle_panel_outcome(
                    queue, key, goal, token, panel_task_id,
                    "running", None)
                if entry["status"] == "running":
                    entry["status"] = "awaiting_panel_task"
                out.append(entry)
                continue
            if isinstance(panel_task, dict):
                status = panel_task.get("status", "")
                result = panel_task.get("result")
                failed = _explicit_failure(panel_task)
            else:
                status = getattr(panel_task, "status", "")
                result = getattr(panel_task, "result", None)
                failed = _explicit_failure(
                    {"status": status, "result": result})
            if failed and status in self._PANEL_SUCCESS:
                status = "error"
            out.append(self._settle_panel_outcome(
                queue, key, goal, token, panel_task_id,
                status if isinstance(status, str) else "",
                result))
        return out

    def _claim_cloud_tasks(self, queue) -> list:
        panel = self.panel
        submit = getattr(getattr(panel, "conversation", None),
                         "submit_task", None)
        claimed = []
        if queue is None or submit is None:
            return claimed
        # Persisted panel tasks settle/renew first; claiming
        # new work must not starve or duplicate them.
        claimed.extend(self._poll_executing_cloud(queue))
        rows = queue.claim_ready_gui(allow_local=False)
        if not isinstance(rows, (list, tuple)):
            raise TypeError("claim_ready_gui did not return a list")
        seen_keys = set()
        for queued in list(rows)[:100]:
            goal = getattr(queued, "goal", "")
            key = getattr(queued, "idempotency_key", "")
            token = getattr(queued, "claim_token", "") or None
            if key and key in seen_keys:
                # Duplicate delivery of one lease submits once.
                claimed.append({"goal": _safe_text(goal),
                                "status": "duplicate"})
                continue
            if key:
                seen_keys.add(key)
            if not self._governed():
                # Remaining claimed leases expire and retry;
                # executing them after kill/pause would not.
                claimed.append({"goal": _safe_text(goal),
                                "status": "skipped_governed"})
                continue
            try:
                task = submit(goal)
                if not isinstance(task, dict):
                    raise TypeError(
                        "submit_task did not return a dict")
            except Exception as exc:  # noqa: BLE001
                # Per-task isolation: one bad submission must
                # not strand every other claimed task.
                try:
                    self._queue_settle(
                        queue, "fail", key, exc_note(exc),
                        token, None)
                except Exception as fail_exc:  # noqa: BLE001
                    self._note_error("cloud queue fail", fail_exc)
                claimed.append({
                    "goal": _safe_text(goal), "status": "error",
                    "error": _safe_text(
                        f"{type(exc).__name__}: {exc}", cap=500)})
                continue
            status = task.get("status", "queued")
            if _explicit_failure(task) and status in (
                    self._PANEL_SUCCESS
                    + self._PANEL_NONTERMINAL):
                # ok:False/error beside a live/completed
                # status is not that status.
                status = "error"
            panel_task_id = task.get("id")
            if not isinstance(panel_task_id, str) \
                    or len(panel_task_id) > 128:
                panel_task_id = None
            claimed.append(self._settle_panel_outcome(
                queue, key, goal, token, panel_task_id,
                status if isinstance(status, str) else "",
                task.get("result")))
        if len(rows) > 100:
            claimed.append({"status": "truncated",
                            "skipped": len(rows) - 100})
        return claimed

    def _resume_agents(self) -> dict:
        agents = getattr(self.panel, "agents", None)
        if agents is None:
            return {"status": "no_agent_runtime"}
        incomplete = agents.store.incomplete()
        if not isinstance(incomplete, (list, tuple)):
            raise TypeError("incomplete() did not return a list")
        incomplete_truncated = len(incomplete) > 200
        incomplete = [t for t in incomplete
                      if isinstance(t, dict)][:200]
        if not incomplete:
            return {"status": "idle", "resumed": 0,
                    "truncated": incomplete_truncated}
        # Same stranding rules as AgentRuntime.resume_incomplete:
        # identity mismatch, corrupt/truncated state, or an
        # execute that may have landed are notified, never run.
        resumable = [t for t in incomplete
                     if t.get("stage") in ("plan", "execute",
                                           "verify", "curate")
                     and t.get("identity_match") is True
                     and isinstance(t.get("state"), dict)
                     and "_corrupt_state" not in t["state"]
                     and not ("_truncated_state" in t["state"]
                              and t["state"].get(
                                  "_truncated_state") is not False)
                     and not ("_execute_started" in t["state"]
                              and "result" not in t["state"])]
        resumable_ids = {id(t) for t in resumable}
        stranded = [t for t in incomplete
                    if id(t) not in resumable_ids]
        for task in stranded[:20]:
            self._notify_once(
                "Interrupted task needs a decision",
                f"'{str(task.get('goal', ''))[:120]}' was "
                "interrupted and its checkpoint cannot be "
                "verified for this profile; JARVIS will not "
                "blindly re-run it. Re-issue it if "
                "still wanted.")
        if not resumable:
            return {"status": "stranded_only",
                    "stranded": len(stranded), "resumed": 0,
                    "truncated": incomplete_truncated}
        if getattr(self, "_resuming_agents", False) is True:
            return {"status": "already_resuming"}
        self._resuming_agents = True
        try:
            import asyncio
            results = asyncio.run(agents.resume_incomplete())
        finally:
            self._resuming_agents = False
        if not isinstance(results, (list, tuple)):
            raise TypeError(
                "resume_incomplete did not return a list")
        resumed_ids = set()
        resumed = 0
        for r in results:
            if not isinstance(r, dict) or _explicit_failure(r):
                continue
            if r.get("status") not in ("resumed", "completed",
                                       "done", "running"):
                continue
            rid = r.get("id")
            if rid is not None:
                if rid in resumed_ids:
                    continue  # duplicate evidence counted once
                resumed_ids.add(rid)
            resumed += 1
        return {"status": "resumed", "resumed": resumed,
                "stranded": len(stranded),
                "truncated": incomplete_truncated
                or len(results) > 20,
                "results": [{"id": r.get("id"),
                             "status": r.get("status")}
                            for r in results[:20]
                            if isinstance(r, dict)]}

    def _idle_decision(self) -> dict:
        """Unknown presence defers heavy work; it never runs
        maintenance on a guessed plugged-in/idle machine and
        never trips the maintenance loop."""
        try:
            from friday.router.buddy import (
                Presence, background_decision)
            if self.presence_probe is not None:
                presence = self.presence_probe()
                # A snapshot converts with unknowns intact; a
                # probe returning None/corrupt is unknown and
                # defers, never fabricated idle (the old code
                # substituted an all-clear Presence() here, so
                # maintenance ran during fullscreen/meetings).
                from friday.presence import PresenceSnapshot
                if isinstance(presence, PresenceSnapshot):
                    presence = presence.to_presence()
                elif presence is None:
                    presence = Presence.unknown()
            else:
                # Real sample: last-input/fullscreen/meeting
                # probe + battery/CPU. Unread signals stay
                # unknown and gate; platform-absent signals
                # are labelled unavailable.
                from friday.presence import sample_presence
                presence, _snapshot = sample_presence()
                self.last_presence = _snapshot.to_dict()
            decision = background_decision(
                presence, self.panel.router_service.budgets)
            out = decision.to_dict()
            if not isinstance(out, dict) or \
                    not isinstance(out.get("defer"), bool):
                raise TypeError("idle decision malformed")
            reasons = out.get("reasons")
            out["reasons"] = [str(r) for r in reasons[:10]] \
                if isinstance(reasons, (list, tuple)) else []
            notes = out.get("notes")
            if isinstance(notes, (list, tuple)) and notes:
                out["notes"] = [str(n)[:200]
                                for n in notes[:10]]
            else:
                out.pop("notes", None)
            return out
        except Exception as exc:  # noqa: BLE001
            self._tick_error("maintenance", exc)
            return {"defer": True,
                    "reasons": [f"presence unknown: "
                                f"{type(exc).__name__}"]}

    # -- status ------------------------------------------------------------------
    def _kill_tripped(self) -> Optional[bool]:
        from friday.kill_control import kill_state
        return kill_state(self.panel)

    def state(self) -> str:
        killed = self._kill_tripped()
        if killed is None:
            return "unknown"
        if killed:
            return "killed"
        if getattr(self, "_stop_failed", False) is True \
                and self.running:
            return "stop_failed"
        if getattr(self, "_stopped_clean", False) is True or (
                getattr(self, "_ever_started", False) is True
                and self._stop.is_set() and not self.running):
            return "stopped"
        if self._pause_diverged():
            return "unknown"
        if _strict_bool(self.paused) is True:
            return "paused"
        if self.running:
            return "running"
        return "stopped"

    def status(self) -> dict:
        """Never raises, never invents idle/zero for unknown.

        Status backs the orb poll, heartbeat file and API: a
        failing subsystem reports None + a degraded reason
        instead of taking the whole payload (and the heartbeat
        loop) down with it.
        """
        panel = self.panel
        degraded: list = []
        # Scheduler aggregate.
        jobs_count = nxt = watchers = None
        try:
            summary = getattr(panel.scheduler,
                              "active_summary", None)
            if callable(summary):
                agg = summary()
                if not isinstance(agg, dict):
                    raise TypeError("scheduler summary malformed")
                jobs_count = _count_value(agg.get("count"))
                nxt = _finite_float(agg.get("next_run"))
                watchers = _count_value(agg.get("watchers"))
                if jobs_count is None or watchers is None:
                    raise TypeError("scheduler counts malformed")
            else:
                all_jobs = list(panel.scheduler.list())
                if len(all_jobs) > 10000:
                    # A truncated count presented as exact is
                    # fabricated; unknown is honest.
                    raise TypeError(
                        "too many jobs to count exactly")
                jobs = all_jobs
                jobs_count = len(jobs)
                nxt = min(
                    (v for v in (_finite_float(
                        getattr(j, "next_run", None)) for j in jobs)
                     if v is not None),
                    default=None)
                watchers = sum(
                    1 for j in jobs
                    if getattr(j, "kind", "") == "watch_file")
        except Exception as exc:  # noqa: BLE001
            degraded.append(_safe_text(
                f"scheduler status unknown: "
                f"{type(exc).__name__}: {exc}"))
        # Tasks / approvals.
        def _count(collection, statuses, cap=10000):
            values = list(collection.values())
            if cap is not None and len(values) > cap:
                # A truncated count presented as exact is
                # fabricated; unknown is honest.
                return None
            return sum(1 for item in values
                       if getattr(item, "status", None)
                       in statuses)
        try:
            active_tasks = _count(
                panel.tasks,
                ("queued", "running", "waiting_approval",
                 "paused", "blocked", "cancelling"))
            if active_tasks is None:
                degraded.append(
                    "task status unknown: too many tasks to count")
        except Exception as exc:  # noqa: BLE001
            active_tasks = None
            degraded.append(_safe_text(
                f"task status unknown: "
                f"{type(exc).__name__}: {exc}"))
        try:
            # Panel approvals are uncapped by design. The
            # snapshot expires past-due cards first: an
            # expired approval is not a decision still owed,
            # however long the raw orb state lingered.
            _snapshot = getattr(panel, "_approvals_snapshot",
                                None)
            if callable(_snapshot):
                pending_approvals = sum(
                    1 for a in _snapshot()
                    if getattr(a, "status", None) == "pending")
            else:
                pending_approvals = _count(
                    panel.approvals, ("pending",), cap=None)
        except Exception as exc:  # noqa: BLE001
            pending_approvals = None
            degraded.append(_safe_text(
                f"approval status unknown: "
                f"{type(exc).__name__}: {exc}"))
        # Loops.
        try:
            loops = self.supervisor.status()
            if not isinstance(loops, dict):
                raise TypeError("supervisor status malformed")
            loops = _safe_value(loops)
        except Exception as exc:  # noqa: BLE001
            loops = {}
            degraded.append(_safe_text(
                f"loop status unknown: "
                f"{type(exc).__name__}: {exc}"))
        for name, loop in loops.items():
            if isinstance(loop, dict) and loop.get("state") in (
                    "tripped", "hung"):
                degraded.append(
                    f"loop {name} is {loop['state']}")
        with self._state_lock:
            tick_errors = _safe_value(dict(self._tick_errors))
            events = _safe_value(list(self.events[-20:]))
            errors = _safe_value(list(self.errors[-20:]))
            maintenance = _safe_value(
                dict(self.maintenance_state))
        if loops.get("_truncated") is True or \
                tick_errors.get("_truncated") is True:
            degraded.append(
                "loop/tick status truncated; health unknown "
                "for omitted entries")
        for name in tick_errors:
            if name == "_truncated":
                continue
            degraded.append(f"{name} tick failing")
        if isinstance(self._log_error, str) and self._log_error:
            degraded.append(
                "daemon logging unavailable: "
                + _safe_text(self._log_error, cap=300))
        pause_persist_error = _safe_text(
            getattr(panel, "_pause_persist_error", "") or "",
            cap=300)
        if pause_persist_error:
            degraded.append(
                "pause state not durable: "
                + pause_persist_error)
        if getattr(self, "_stop_failed", False) is True \
                and self.running:
            degraded.append("stop failed: loops still alive")
        killed = self._kill_tripped()
        if killed is None:
            degraded.append("kill switch state unknown")
        paused = _strict_bool(self.paused)
        if paused is None or self._pause_diverged():
            # Daemon/panel flags disagree: reporting either
            # one as THE pause state fabricates the other
            # lane. Unknown + degraded is the honest claim.
            paused = None
            degraded.append(
                "pause state unknown: daemon/panel pause "
                "flags disagree")
        progress = self._progress_summary()
        if isinstance(progress, dict) and progress.get("error"):
            degraded.append("progress status unknown")
        _orb_states = ("idle", "listening", "thinking",
                       "acting", "waiting", "error", "offline",
                       "background_busy", "paused")
        try:
            orb = _safe_text(panel.orb_state.value, cap=80)
            if orb not in _orb_states:
                # Corrupt raw state is unknown, never passed
                # through verbatim as a real orb state.
                raise ValueError("orb state corrupt")
        except Exception:  # noqa: BLE001
            orb = "unknown"
            degraded.append("orb state unknown")
        if orb == "listening":
            # Stale listening with voice off is not a live
            # mic on the tray surface either.
            voice = getattr(panel, "voice", None)
            if voice is not None:
                try:
                    enabled = getattr(voice, "enabled", None)
                except Exception:  # noqa: BLE001
                    enabled = None
                if enabled is False:
                    orb = "idle"
                elif enabled is not True:
                    orb = "unknown"
        progress_orb = progress.get("orb_state") \
            if isinstance(progress, dict) else None
        if progress_orb not in _orb_states:
            progress_orb = "unknown"
        # Panel lane: running/queued/waiting panel tasks are
        # work even with no progress card (tray read idle).
        # Corrupt lane entries are unknown, mirroring the
        # panel aggregate exactly (one orb truth).
        _lane = set()
        _lane_corrupt = False
        try:
            _tasks = getattr(panel, "tasks", None)
            if _tasks is not None and not isinstance(
                    _tasks, dict):
                _lane_corrupt = True
            elif isinstance(_tasks, dict):
                _lane = {getattr(t, "status", None)
                         for t in list(_tasks.values())}
                if _lane - {"queued", "running",
                            "waiting_approval", "paused",
                            "blocked", "cancelling", "done",
                            "error", "denied", "killed",
                            "unverified"}:
                    _lane_corrupt = True
            _approvals = getattr(panel, "approvals", None)
            if _approvals is not None and not isinstance(
                    _approvals, dict):
                _lane_corrupt = True
            elif isinstance(_approvals, dict):
                _astatuses = {
                    getattr(a, "status", None)
                    for a in list(_approvals.values())}
                if _astatuses - {"pending", "approved",
                                 "always", "denied",
                                 "expired"}:
                    _lane_corrupt = True
        except Exception:  # noqa: BLE001
            _lane_corrupt = True
        # Background lane, same strict busy reading as panel.
        _background_busy = False
        _background_corrupt = False
        _background = getattr(panel, "background", None)
        if _background is not None:
            try:
                _view = _background.status()
                if not isinstance(_view, dict) or type(
                        _view.get("busy")) is not bool:
                    _background_corrupt = True
                else:
                    _background_busy = _view["busy"]
            except Exception:  # noqa: BLE001
                _background_corrupt = True
        _waiting_lane = bool(
            progress_orb == "waiting" or pending_approvals
            or _lane & {"waiting_approval", "blocked"})
        if orb == "waiting" and not _waiting_lane \
                and isinstance(getattr(panel, "approvals", None),
                               dict):
            # Stale raw waiting after expiry/decide.
            orb = "idle"
        # One orb truth on tray/heartbeat and panel alike:
        # kill > waiting (progress or pending approvals) >
        # unknown lanes > acting > background > paused >
        # queued > raw state. Unreadable kill/pause is
        # unknown, never idle.
        if killed is True:
            orb = "killed"
        elif killed is None or paused is None:
            orb = "unknown"
        elif _waiting_lane or orb == "waiting":
            orb = "waiting"
        elif progress_orb == "unknown" or _lane_corrupt \
                or _background_corrupt \
                or pending_approvals is None \
                or active_tasks is None:
            orb = "unknown"
        elif progress_orb == "acting" or (
                _lane & {"running", "cancelling"}
                and paused is not True):
            orb = "acting"
        elif progress_orb == "background_busy" \
                or _background_busy:
            orb = "background_busy" if orb in (
                "idle", "background_busy", "unknown") else orb
        elif progress_orb == "paused" or paused is True \
                or "paused" in _lane:
            orb = "paused"
        elif orb == "acting" or _lane & {
                "running", "cancelling"}:
            orb = "acting"
        elif (progress_orb == "thinking"
              or "queued" in _lane) and orb in (
                "idle", "unknown", "thinking"):
            orb = "thinking"
        try:
            lock_held = _strict_bool(self.lock.held)
            if lock_held is None:
                raise TypeError("lock held flag malformed")
        except Exception:  # noqa: BLE001
            lock_held = None
            degraded.append("lock state unknown")
        lock_error = _safe_text(
            getattr(self.lock, "last_error", "") or "")
        state = self.state()
        started_at = _finite_float(self.started_at)
        uptime = 0.0
        if started_at is not None and self._ever_started is True:
            uptime = round(max(0.0, self._now() - started_at), 1)
        if degraded:
            health = "degraded"
        elif state == "running":
            health = "ok"
        else:
            health = state
        return {
            "state": state, "health": health,
            "degraded_reasons": degraded[:20],
            "degraded_reasons_truncated": len(degraded) > 20,
            "pid": os.getpid(),
            "started_at": started_at,
            "uptime_s": uptime,
            "paused": paused, "killed": killed,
            "orb": orb,
            "lock_held": lock_held,
            "loops": loops,
            "active_tasks": active_tasks,
            "pending_approvals": pending_approvals,
            "progress": progress,
            "jobs": jobs_count, "next_job_at": nxt,
            "watchers": watchers,
            "maintenance": maintenance,
            # Last real presence sample; unknown until the
            # maintenance lane has sampled, never idle-by-
            # default.
            "presence": getattr(self, "last_presence", None)
            if isinstance(getattr(self, "last_presence", None),
                          dict) else {
                "activity": "unknown", "fullscreen": None,
                "meeting_or_mic": None, "quiet": None,
                "degraded": ["presence not sampled yet"]},
            "heartbeat_file": str(
                self.state_dir / "heartbeat.json"),
            "log_file": str(self.state_dir / "logs" / "daemon.log"),
            "log_error": _safe_text(self._log_error, cap=500),
            "tick_errors": tick_errors,
            "events": events,
            "errors": errors,
            "lock_error": lock_error,
        }

    def _progress_summary(self) -> dict:
        tracker = getattr(self.panel, "progress", None)
        if tracker is None:
            return {"active": 0, "queued": 0,
                    "waiting_approval": 0, "orb_state": "idle"}
        try:
            snap = tracker.snapshot(include_finished=0)
            if not isinstance(snap, dict):
                raise TypeError("progress snapshot malformed")
            tasks = snap.get("tasks") or []
            if not isinstance(tasks, (list, tuple)):
                raise TypeError("progress tasks malformed")
            counts = {k: _count_value(snap.get(k)) for k in
                      ("active", "queued", "waiting_approval")}
            if any(v is None for v in counts.values()):
                raise TypeError("progress counts malformed")
            current = ""
            if tasks and isinstance(tasks[0], dict):
                current = _safe_text(tasks[0].get("goal", ""))
            return {"active": counts["active"],
                    "queued": counts["queued"],
                    "waiting_approval": counts["waiting_approval"],
                    "orb_state": _safe_text(
                        snap["orb_state"], cap=80),
                    "current": current}
        except Exception as exc:  # noqa: BLE001
            # Unknown progress is not idle/empty.
            self._note_error("progress snapshot", exc)
            return {"active": None, "queued": None,
                    "waiting_approval": None,
                    "orb_state": "unknown",
                    "error": _safe_text(
                        f"{type(exc).__name__}: {exc}", cap=500)}

    def orb_status(self) -> dict:
        """Tray/orb payload: one glance, no panel needed."""
        status = self.status()
        return {
            "state": status["state"], "orb": status["orb"],
            "health": status["health"],
            "label": {
                "running": "JARVIS running",
                "paused": "JARVIS paused",
                "killed": "JARVIS stopped (kill switch)",
                "stopped": "JARVIS not running",
                "stop_failed": "JARVIS stop failed (loops alive)",
                "unknown": "JARVIS state unknown",
            }.get(status["state"],
                  f"JARVIS {status['state']}"),
            "pending_approvals": status["pending_approvals"],
            "active_tasks": status["active_tasks"],
            "presence": status.get("presence"),
            "progress": status.get("progress", {}),
            "next_job_at": status["next_job_at"],
            "actions": ["pause", "resume", "kill", "reset_kill",
                        "open_panel"],
        }

    def _write_heartbeat(
            self, state: Optional[str] = None) -> bool:
        if getattr(self, "_heartbeat_owned", False) is not True:
            return False
        data = self.status()
        if state in ("stopped", "stop_failed"):
            data["state"] = state
        elif state is not None:
            # Callers may only force a stopped-ish state; a
            # forced "running" beside dead loops is a lie.
            data["state"] = "stop_failed" if self.running \
                else "stopped"
        elif self._stop.is_set():
            # An in-flight heartbeat tick must not overwrite a
            # stopped/stop_failed heartbeat with "running".
            data["state"] = "stop_failed" if self.running \
                else "stopped"
        if data["state"] == "stopped" and self.running:
            data["state"] = "stop_failed"
        data["heartbeat_at"] = self._now()
        try:
            _atomic_write_json(self.state_dir / "heartbeat.json",
                               data)
        except Exception as exc:  # noqa: BLE001
            self._note_error("heartbeat write", exc)
            return False
        return True

    @staticmethod
    def read_heartbeat(state_dir: Path) -> Optional[dict]:
        path = Path(state_dir) / "heartbeat.json"
        try:
            # A linked/wrong-type heartbeat is a foreign
            # record, never this daemon's (prod32-a): the
            # write side already quarantines it aside
            # (prod30-a), but readers followed the link,
            # so a planted fresh "running" heartbeat read
            # as a live daemon. Refuse it as corrupt;
            # the owner's next write heals the path.
            from friday.atomic_io import (
                is_hardlinked_file, is_link_like)
            if is_link_like(path) or is_hardlinked_file(path):
                logger.warning(
                    "heartbeat read failed: linked heartbeat")
                return None
            from friday.bounded_io import read_text_capped
            def _no_dupes(pairs):
                obj = {}
                for k, v in pairs:
                    if k in obj:
                        raise ValueError(
                            "duplicate JSON key in heartbeat")
                    obj[k] = v
                return obj
            data = json.loads(read_text_capped(
                path, _HEARTBEAT_MAX_BYTES),
                object_pairs_hook=_no_dupes)
            return data if isinstance(data, dict) else None
        except FileNotFoundError:
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("heartbeat read failed: %s",
                           _safe_text(
                               f"{type(exc).__name__}: {exc}"))
            return None

    # -- events / logging -----------------------------------------------------------
    def _event(self, name: str, source: str) -> None:
        entry = {"event": _safe_text(name, cap=80),
                 "source": _safe_text(source, cap=80),
                 "ts": self._now()}
        with self._state_lock:
            self.events.append(entry)
            del self.events[:-100]
        self._log("%s via %s", entry["event"], entry["source"])

    def _on_loop_event(self, event: dict) -> None:
        safe = _safe_value(event) if isinstance(event, dict) \
            else {"event": "unknown"}
        with self._state_lock:
            self.events.append(safe)
            del self.events[:-100]
        self._log("loop %s %s %s", safe.get("loop"),
                  safe.get("event"), safe.get("error", ""))

    def _log(self, message: str, *args) -> None:
        try:
            text = message % args if args else message
        except Exception:  # noqa: BLE001
            text = f"{message} {args!r}"
        try:
            self.logger.info(_safe_text(text, cap=2000))
        except Exception as exc:  # noqa: BLE001
            with self._state_lock:
                self.errors.append({
                    "error": _safe_text(
                        f"log failed: {type(exc).__name__}: {exc}",
                        cap=500),
                    "ts": self._now()})
                del self.errors[:-50]
