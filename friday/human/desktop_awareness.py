"""Persistent desktop awareness: inventory, ownership ledger, planner.

JARVIS used to meet the desktop fresh on every command.  Session
restore (reboot, sleep/wake, editor restart) then resurrected tabs
for files JARVIS itself had deleted, stacked duplicate app windows
from earlier launches, and raised cannot-find modals nobody owned
cleaning up -- clutter JARVIS caused but could not prove was its
own, so it either ignored it or risked touching the user's tabs.

This module is the memory that closes that gap, profile-based and
app-agnostic:

- ``CleanupLedger``: persistent JSON in the profile data folder
  recording what JARVIS created/launched/opened (files, tabs,
  windows, app launches) with timestamps and the proof that makes
  it JARVIS's own.  Corrupt/missing ledger fails safe: ownership
  is unproven and nothing unproven is ever closed.  Content
  hashes are line-ending-normalised (CRLF/CR -> LF): an editor
  re-saving the same document with Windows line endings is
  still unmodified, while any other byte change is not.
- ``inventory_snapshot`` / ``snapshot_diff``: bounded window
  inventory (process/title/foreground/rect) and its change vs the
  last known snapshot.  Persisted form stores title hashes only,
  never neighbour tab/window titles.
- ``classify_tab`` / ``plan_duplicate_windows``: pure planners.
  A tab is closed only when the ledger proves JARVIS owns it and
  its file is gone, or when a filename ownership marker combines
  with ledger path evidence for a missing, unmodified file.
  Untitled, modified and unowned tabs are always preserved.
  Duplicate windows are closed only when the ledger proves
  JARVIS launched that exact window (hwnd+pid+process); proven
  duplicates that are unsafe to close are minimized instead.
"""
from __future__ import annotations

import hashlib
import math
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

MAX_LEDGER_ENTRIES = 500
MAX_INVENTORY_WINDOWS = 200

# Filename tokens that weakly suggest JARVIS created a file.  A
# marker alone proves nothing; it only counts combined with
# ledger/path evidence (see classify_tab).
_OWNER_MARKERS = ("jarvis", "friday")
_MODIFIED_MARKERS = ("●", "•", "*", "(modified)", "[modified]")
_UNTITLED_RE = re.compile(
    r"^(untitled|new document|document\s*\d*|unnamed)\b",
    re.IGNORECASE)


def _norm_path(raw: str) -> str:
    if not isinstance(raw, str) or len(raw) > 4096:
        return ""  # truncated path prefix is another file
    return raw.replace("\\", "/").strip().lower()


def _basename(raw: str) -> str:
    return _norm_path(raw).rsplit("/", 1)[-1]


def _safe_int(value, default: int = 0) -> int:
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return default
    if abs(value) > 2**53:
        return default
    number = float(value)
    if not math.isfinite(number) or not number.is_integer():
        return default  # 123.9 is not hwnd 123
    return int(number)


def _exact_id(value) -> int:
    """Window/process identity: only an exact bounded int.
    Huge values must never collapse to a shared 0 sentinel
    that then 'matches' a different huge hwnd/pid."""
    return value if isinstance(value, int) \
        and not isinstance(value, bool) \
        and 0 < value <= 2**53 else 0


def _valid_sha(value) -> str:
    if isinstance(value, str):
        value = value.strip().lower()
        if len(value) == 64 and all(
                c in "0123456789abcdef" for c in value):
            return value
    return ""


def _valid_ts(value) -> float:
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return 0.0
    if not 0 <= value <= 4102444800:
        return 0.0
    number = float(value)
    return number if math.isfinite(number) else 0.0


def _safe_proof(value) -> str:
    if not isinstance(value, str) or not value:
        return ""
    from friday.human.perception import (
        contains_secret_shape, redact_secret_shapes)
    if contains_secret_shape(value):
        return ""
    return redact_secret_shapes(value)[:128]


def _parent(raw: str) -> str:
    norm = _norm_path(raw)
    return norm.rsplit("/", 1)[0] if "/" in norm else ""


def title_hash(title: str) -> str:
    # Hash the whole title: a 1000-char prefix hash collides
    # distinct documents sharing the prefix.
    text = title if isinstance(title, str) else ""
    return hashlib.sha256(
        text.encode("utf-8")).hexdigest()[:16]


def normalize_line_endings(data):
    """CRLF and lone CR become LF (str in -> str out, bytes in
    -> bytes out).  Editors and text-mode writes on Windows
    re-save the same document with different line endings than
    it was created with; that is not a content edit, so
    ownership/unmodified proof must not treat it as one.
    Nothing else is normalised: trailing spaces, extra blank
    lines, a CR in the middle of a line and every other byte
    still change the result."""
    if isinstance(data, str):
        return data.replace("\r\n", "\n").replace("\r", "\n")
    if data is None:
        return b""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("content must be str or bytes")
    raw = bytes(data)
    return raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _text_like(raw: bytes) -> bool:
    """Line-ending equivalence is a text concept.  Binary or
    non-UTF-8 content keeps exact-byte proof only, so distinct
    binary payloads can never collapse into one another."""
    if b"\x00" in raw:
        return False
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def content_sha256(data) -> str:
    """Ownership hash for file content JARVIS created.

    Text is hashed after line-ending normalisation, so the
    stored proof matches the same document however an editor
    later re-saves it (LF, CRLF or CR).  Non-text content is
    hashed exactly."""
    if isinstance(data, str):
        raw = data.encode("utf-8")
    elif data is None:
        raw = b""
    elif isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
    else:
        raise TypeError("content must be str or bytes")
    if _text_like(raw):
        raw = normalize_line_endings(raw)
    return hashlib.sha256(raw).hexdigest()


def content_matches_sha256(data, expected: str) -> bool:
    """True when ``data`` is the content ``expected`` proves,
    allowing line endings alone to differ.

    Accepts the exact bytes, the normalised form, and the
    uniform CRLF / CR forms of the normalised content.  The
    uniform variants cover ledger/registry hashes recorded
    before normalisation existed (hashed over whatever line
    endings the content then had) checked against a file an
    editor has since converted; every accepted form is the
    same document modulo line endings, so modified content
    -- any other byte difference -- still fails.  Binary or
    non-UTF-8 data matches exact bytes only."""
    want = str(expected or "").strip().lower()
    if not want:
        return False
    if isinstance(data, str):
        raw = data.encode("utf-8")
    elif data is None:
        raw = b""
    elif isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
    else:
        raise TypeError("content must be str or bytes")
    candidates = {raw}
    if _text_like(raw):
        normalized = normalize_line_endings(raw)
        candidates.add(normalized)
        candidates.add(normalized.replace(b"\n", b"\r\n"))
        candidates.add(normalized.replace(b"\n", b"\r"))
    return any(
        hashlib.sha256(candidate).hexdigest() == want
        for candidate in candidates)


def tab_is_modified(name: str) -> bool:
    if isinstance(name, str) and len(name) > 1000:
        return True  # marker may hide past the cap: preserve
    low = (name if isinstance(name, str) else "").strip().lower()
    return any(marker in low for marker in _MODIFIED_MARKERS)


def tab_is_untitled(name: str) -> bool:
    cleaned = (name if isinstance(name, str)
               and len(name) <= 1000 else "").strip().lstrip("●•* ").strip()
    return bool(_UNTITLED_RE.match(cleaned))


def tab_display_name(name: str) -> str:
    """Tab label without modified markers / editor suffixes."""
    cleaned = (name[:1000] if isinstance(name, str) else "").strip()
    for marker in ("●", "•"):
        cleaned = cleaned.replace(marker, " ").strip()
    cleaned = re.sub(r"\s*\((?:modified)\)\s*$", "",
                     cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.rstrip("*").strip()
    return cleaned


class CleanupLedger:
    """What JARVIS created/launched, persisted across restarts.

    Entries: {id, kind: file|tab|window|launch, path, basename,
    process, app, hwnd, pid, sha256, state: open|closed|deleted|
    tombstone, proof, created_ts, updated_ts}.  No file content,
    no neighbour titles.  ``path=None`` = session-only (tests).
    """

    def __init__(self, path: Optional[str] = None,
                 clock: Optional[Callable[[], float]] = None):
        self._path = Path(path).expanduser() \
            if isinstance(path, (str, Path)) and str(path) else None
        self._clock = clock if callable(clock) else time.time
        self.entries: List[Dict[str, Any]] = []
        self.corrupt = False
        self._loaded = False
        self._seq = 0
        self.last_save_error = ""
        # Cross-process (prod8-a): owner + second instance
        # each hold a ledger on the same profile file and
        # load() used to run once, so every later save wrote
        # the boot snapshot over the other instance's
        # ownership proof (or resurrected closed/deleted
        # entries). Mutations now refresh under the
        # interprocess lock; reads refresh on signature
        # change.
        self._lock = threading.RLock()
        self._signature = None
        self._dirty = False
        self._quarantine_failed = False
        # Name of a linked/wrong-type ledger quarantined
        # aside by _recover_linked (prod32-a), "" if none.
        self.recovered = ""

    # -- persistence ------------------------------------------------
    def _sig(self):
        from friday.atomic_io import file_signature
        return file_signature(self._path)

    def _mutation_lock(self):
        """Thread + interprocess lock for one
        refresh-mutate-save cycle (both reentrant)."""
        from contextlib import ExitStack, contextmanager

        @contextmanager
        def _held():
            with ExitStack() as stack:
                stack.enter_context(self._lock)
                if self._path is not None:
                    # Before the lock: it refuses a hardlinked
                    # leaf and resolves through a symlink to
                    # a foreign sidecar (prod32-a).
                    self._recover_linked()
                    from friday.atomic_io import \
                        interprocess_lock
                    stack.enter_context(
                        interprocess_lock(self._path))
                yield
        return _held()

    def _recover_linked(self) -> None:
        """Quarantine a link/wrong-type entry standing
        where the ledger belongs (prod32-a).

        A symlinked/hardlinked ledger imported a foreign
        file's entries as ownership proof -- a planted
        entry naming a user file with its (computable)
        hash made that file deletable/closable -- and
        then wedged every save against the atomic
        writer's link refusal (symlink) or crashed the
        mutation on the lock's hardlink refusal. Moving
        the entry itself aside preserves it and its
        target/other name untouched; the ledger restarts
        empty at its own path, proving nothing, exactly
        once via the shared recovery. Caller holds
        ``self._lock`` and NOT the interprocess lock."""
        if self._path is None:
            return
        from friday.atomic_io import \
            recover_linked_or_wrong_type_state_file
        try:
            dest = recover_linked_or_wrong_type_state_file(
                self._path)
        except OSError:
            # Unmovable blocker: load() reads it as corrupt
            # (proves nothing) and quarantine_copy keeps
            # saves from overwriting the only copy.
            return
        if dest is not None:
            self.recovered = dest.name
            self.corrupt = True
            # The file we had loaded (if any) is gone from
            # our path: force the next load to re-read
            # instead of trusting the stale signature.
            self._signature = object()

    def _quarantine_copy(self) -> bool:
        """Preserve the original bytes beside the cache.
        False: a save must not overwrite the only copy.
        Exact bytes via quarantine_copy: a non-UTF-8
        original used to fail the surrogateescape round
        trip and wedge saves forever (prod11-a)."""
        from friday.atomic_io import quarantine_copy
        return quarantine_copy(self._path) is not None

    def load(self) -> None:
        """Load, and refresh when the file changed under us
        (the other instance saved). Unchanged: memory stands,
        including unsaved in-memory entries."""
        with self._lock:
            if self._path is None:
                self._loaded = True
                return
            # A linked/wrong-type ledger is foreign proof,
            # never ours (prod32-a): quarantine it aside
            # before any read, even when the signature
            # still matches a snapshot taken through it.
            recovered_before = self.recovered
            self._recover_linked()
            if self._loaded and self._sig() == self._signature:
                return
            first = not self._loaded
            self._loaded = True
            memory = list(self.entries)
            was_dirty = self._dirty
            # A just-quarantined link reads as absent below;
            # that absence is damage noticed, not a clean
            # empty ledger.
            corrupt = self.recovered != recovered_before
            try:
                from friday.bounded_io import read_text_capped

                def _no_dupes(pairs):
                    obj = {}
                    for k, v in pairs:
                        if k in obj:
                            raise ValueError(
                                "duplicate ledger key")
                        obj[k] = v
                    return obj
                data = json.loads(read_text_capped(
                    self._path, 1048576),
                    object_pairs_hook=_no_dupes)
                if not isinstance(data, dict):
                    raise ValueError("ledger not an object")
                raw = data.get("entries", [])
                if not isinstance(raw, list):
                    raise ValueError("entries not a list")
                clean = []
                if len(raw) > MAX_LEDGER_ENTRIES:
                    corrupt = True  # truncated proof inventory
                for e in raw[-MAX_LEDGER_ENTRIES:]:
                    if not isinstance(e, dict) \
                            or e.get("kind") not in (
                                "file", "tab", "window",
                                "launch"):
                        corrupt = True
                        continue
                    state = e.get("state")
                    if state not in ("open", "closed",
                                     "deleted", "tombstone"):
                        corrupt = True
                        continue
                    if any(isinstance(e.get(k), str)
                           and len(e[k]) > cap
                           for k, cap in (("path", 4096),
                                          ("basename", 500),
                                          ("process", 256),
                                          ("app", 256))):
                        corrupt = True
                        continue  # truncated identity
                    if isinstance(e.get("id"), str) \
                            and len(e["id"]) > 128:
                        corrupt = True
                        continue  # truncated id collides
                    entry = {
                        "id": e.get("id")
                        if isinstance(e.get("id"), str) else "",
                        "kind": e["kind"], "state": state,
                        "created_ts": _valid_ts(
                            e.get("created_ts")),
                        "updated_ts": _valid_ts(
                            e.get("updated_ts")),
                        "proof": _safe_proof(e.get("proof")),
                    }
                    for key, cap in (("path", 4096),
                                     ("basename", 500),
                                     ("process", 256),
                                     ("app", 256)):
                        if isinstance(e.get(key), str):
                            entry[key] = e[key][:cap]
                    if e["kind"] in ("file", "tab") \
                            and not entry.get("path"):
                        corrupt = True
                        continue
                    if entry["id"] and any(
                            c["id"] == entry["id"]
                            for c in clean):
                        corrupt = True
                        continue  # duplicate proves neither
                    entry["sha256"] = _valid_sha(e.get("sha256"))
                    entry["hwnd"] = max(
                        0, _safe_int(e.get("hwnd")))
                    entry["pid"] = max(0, _safe_int(e.get("pid")))
                    clean.append(entry)
                disk_entries = clean
            except FileNotFoundError:
                disk_entries = []
            except Exception:
                # Fail safe: a corrupt ledger proves nothing,
                # so recovery closes nothing unproven.
                disk_entries = []
                corrupt = True
            self.corrupt = corrupt
            if corrupt and self._path.exists() \
                    and not self._quarantine_copy():
                # The only copy could not be preserved: a
                # save must not overwrite it.
                self._quarantine_failed = True
            elif not corrupt:
                self._quarantine_failed = False
            if was_dirty and not first:
                # Our last save failed and the other instance
                # wrote meanwhile: union by id, newer
                # updated_ts wins, so neither side's proof
                # is silently erased.
                merged = {e["id"]: e for e in disk_entries
                          if e.get("id")}
                order = [e["id"] for e in disk_entries
                         if e.get("id")]
                anonymous = [e for e in disk_entries
                             if not e.get("id")]
                for entry in memory:
                    eid = entry.get("id")
                    if not eid:
                        if entry not in anonymous:
                            anonymous.append(entry)
                        continue
                    current = merged.get(eid)
                    if current is None:
                        merged[eid] = entry
                        order.append(eid)
                    elif _valid_ts(entry.get("updated_ts")) \
                            > _valid_ts(
                                current.get("updated_ts")):
                        merged[eid] = entry
                self.entries = [merged[eid] for eid in order] \
                    + anonymous
            else:
                self.entries = disk_entries
            self._signature = self._sig()

    def save(self) -> None:
        if self._path is None:
            return
        with self._mutation_lock():
            if self._quarantine_failed:
                self.last_save_error = "QuarantineFailed"
                self._dirty = True
                return
            try:
                from friday.atomic_io import write_text_atomic
                write_text_atomic(self._path, json.dumps(
                    {"version": 1, "entries": self.entries}),
                    mode=0o600)
                self.corrupt = False
                self.last_save_error = ""
                self._dirty = False
                self._signature = self._sig()
            except Exception as exc:
                # Ledger not persisted: recovery after restart
                # cannot prove ownership from it.
                self.last_save_error = type(exc).__name__
                self._dirty = True


    # -- recording --------------------------------------------------
    def _now(self) -> float:
        try:
            return _valid_ts(self._clock()) or time.time()
        except Exception:
            return time.time()

    def _add(self, kind: str, **fields: Any) -> Dict[str, Any]:
        with self._mutation_lock():
            self.load()
            now = self._now()
            self._seq += 1
            entry = {
                # Unique across processes too: timestamp+seq
            # collided between instances in the same
            # millisecond and load dropped one as a
            # duplicate identity (prod8-a).
            "id": f"{int(now * 1000)}-{self._seq}-"
                  f"{uuid.uuid4().hex[:8]}",
                "kind": kind, "state": "open",
                "created_ts": now, "updated_ts": now,
            }
            entry.update(fields)
            self.entries.append(entry)
            # Bounded: oldest closed/deleted entries drop first,
            # then oldest overall.  Open proof is kept longest.
            while len(self.entries) > MAX_LEDGER_ENTRIES:
                drop = next(
                    (e for e in self.entries
                     if e.get("state") != "open"),
                    self.entries[0])
                self.entries.remove(drop)
            self.save()
            return entry

    def record_file(self, path: str, sha256: str = "",
                    proof: str = "created") -> Dict[str, Any]:
        with self._mutation_lock():
            if not isinstance(path, str) or not path.strip() \
                    or len(path) > 4096:
                raise ValueError("invalid ledger file path")
            sha256 = _valid_sha(sha256)
            proof = _safe_proof(proof) or "created"
            existing = self.file_entry(path)
            if existing is not None:
                existing["sha256"] = sha256 or existing.get(
                    "sha256", "")
                existing["state"] = "open"
                existing["updated_ts"] = self._now()
                self.save()
                return existing
            return self._add(
                "file", path=path, basename=_basename(path),
                sha256=sha256, proof=proof)

    def record_tab(self, path: str, process: str = "",
                   proof: str = "opened-tab") -> Dict[str, Any]:
        with self._mutation_lock():
            if not isinstance(path, str) or not path.strip() \
                    or len(path) > 4096:
                raise ValueError("invalid ledger tab path")
            return self._add(
                "tab", path=path, basename=_basename(path),
                process=process[:256].lower()
                if isinstance(process, str) else "",
                proof=_safe_proof(proof) or "opened-tab")

    def record_launch(self, app: str, process: str = "",
                      hwnd: int = 0, pid: int = 0,
                      proof: str = "launched") -> Dict[str, Any]:
        with self._mutation_lock():
            app = app[:256] if isinstance(app, str) else ""
            process = process[:256] \
                if isinstance(process, str) else ""
            proof = _safe_proof(proof) or "launched"
            hwnd = hwnd if isinstance(hwnd, int) \
                and not isinstance(hwnd, bool) and hwnd > 0 else 0
            pid = pid if isinstance(pid, int) \
                and not isinstance(pid, bool) and pid > 0 else 0
            # One open entry per exact window: relaunch/refocus of
            # the same hwnd refreshes instead of stacking proof.
            self.load()
            for entry in self.entries:
                if entry.get("kind") in ("launch", "window") \
                        and hwnd and _safe_int(entry.get("hwnd")) \
                        == _safe_int(hwnd) \
                        and _safe_int(entry.get("pid")) \
                        == _safe_int(pid):
                    old_process = str(
                        entry.get("process") or "").lower()
                    new_process = str(process or "").lower()
                    if old_process and new_process and \
                            old_process != new_process:
                        # hwnd+pid were reused by another app:
                        # the old proof must not transfer.
                        entry["state"] = "closed"
                        entry["updated_ts"] = self._now()
                        continue
                    entry["state"] = "open"
                    if new_process:
                        entry["process"] = new_process
                    if app:
                        entry["app"] = app
                    entry["updated_ts"] = self._now()
                    self.save()
                    return entry
            return self._add(
                "launch", app=app,
                process=process.lower(),
                hwnd=hwnd, pid=pid,
                proof=proof)

    def _set_state(self, predicate, state: str) -> int:
        with self._mutation_lock():
            self.load()
            changed = 0
            for entry in self.entries:
                if predicate(entry) \
                        and entry.get("state") != state:
                    entry["state"] = state
                    entry["updated_ts"] = self._now()
                    changed += 1
            if changed:
                self.save()
            return changed

    def mark_file_state(self, path: str, state: str) -> int:
        if state not in ("open", "closed", "deleted",
                         "tombstone"):
            return 0
        norm = _norm_path(path)
        if not norm:
            return 0
        return self._set_state(
            lambda e: e.get("kind") in ("file", "tab")
            and _norm_path(e.get("path", "")) == norm, state)

    def mark_tab_closed(self, basename: str) -> int:
        base = _basename(basename)
        if not base:
            return 0
        return self._set_state(
            lambda e: e.get("kind") in ("file", "tab")
            and _basename(e.get("path", "")) == base
            and e.get("state") == "open", "closed")

    def mark_window_closed(self, hwnd: int, pid: int = 0) -> int:
        if isinstance(hwnd, bool) or not isinstance(hwnd, int) \
                or hwnd <= 0 or isinstance(pid, bool) \
                or not isinstance(pid, int) or pid < 0:
            return 0
        if not _exact_id(hwnd) or (pid and not _exact_id(pid)):
            return 0
        return self._set_state(
            lambda e: e.get("kind") in ("launch", "window")
            and _exact_id(e.get("hwnd")) == hwnd
            and (not pid
                 or _exact_id(e.get("pid")) == pid),
            "closed")

    # -- ownership proof --------------------------------------------
    def file_entry(self, path: str) -> Optional[Dict[str, Any]]:
        self.load()
        norm = _norm_path(path)
        if not norm:
            return None
        for entry in self.entries:
            if entry.get("kind") in ("file", "tab") \
                    and _norm_path(entry.get("path", "")) == norm:
                return entry
        return None

    def owned_basename(self, basename: str
                       ) -> Optional[Dict[str, Any]]:
        """Ledger entry for a tab label, only when the basename
        match is unique (two same-named files prove neither)."""
        self.load()
        base = _basename(tab_display_name(basename))
        if not base:
            return None
        matches = [
            e for e in self.entries
            if e.get("kind") in ("file", "tab")
            and e.get("state") in ("open", "tombstone")
            and _basename(e.get("path", "")) == base]
        paths = {_norm_path(e.get("path", "")) for e in matches}
        return matches[0] if len(paths) == 1 else None

    def ledger_directories(self) -> set:
        self.load()
        return {_parent(e.get("path", ""))
                for e in self.entries
                if e.get("kind") in ("file", "tab")
                and _parent(e.get("path", ""))}

    def window_owned(self, hwnd: int, pid: int,
                     process: str) -> bool:
        """Exact-window proof: hwnd+pid+process all match an
        open launch entry.  After a reboot hwnd/pid are reused
        by unrelated windows, so any mismatch is unproven."""
        self.load()
        if isinstance(hwnd, bool) or not isinstance(hwnd, int) \
                or hwnd <= 0 or isinstance(pid, bool) \
                or not isinstance(pid, int) or pid <= 0:
            return False
        proc = process.lower() \
            if isinstance(process, str) \
            and len(process) <= 256 else ""
        if not proc:
            return False
        if not _exact_id(hwnd) or not _exact_id(pid):
            return False
        return any(
            e.get("kind") in ("launch", "window")
            and e.get("state") == "open"
            and _exact_id(e.get("hwnd")) == hwnd
            and _exact_id(e.get("pid")) == pid
            and str(e.get("process") or "").lower() == proc
            for e in self.entries)

    def launch_count(self, process: str) -> int:
        self.load()
        proc = process.lower() \
            if isinstance(process, str) \
            and len(process) <= 256 else ""
        if not proc:
            return 0
        return sum(
            1 for e in self.entries
            if e.get("kind") in ("launch", "window")
            and str(e.get("process") or "").lower() == proc)

    def reconcile(self, existing_paths: Sequence[str],
                  live_windows: Sequence[Dict[str, Any]]) -> dict:
        with self._mutation_lock():
            """Startup reconcile: ledger vs actual files/windows.
            Open window entries whose hwnd+pid are gone are closed
            (stale proof must not close a reused hwnd later); file
            entries are reported missing/existing, never deleted."""
            self.load()
            if not isinstance(existing_paths, (list, tuple)) \
                    or not isinstance(live_windows, (list, tuple)):
                # Unknown inventory is not empty inventory: close
                # nothing and report the gap.
                return {"windows_closed": 0, "files_missing": 0,
                        "entries": len(self.entries),
                        "corrupt": self.corrupt,
                        "error": "inventory_unknown"}
            if len(live_windows) > 10000 \
                    or len(existing_paths) > 10000 \
                    or any(not isinstance(w, dict)
                           for w in live_windows) \
                    or any(not isinstance(p, str)
                           for p in existing_paths):
                return {"windows_closed": 0, "files_missing": 0,
                        "entries": len(self.entries),
                        "corrupt": self.corrupt,
                        "error": "inventory_unknown"}
            live = {(_safe_int(w.get("hwnd")),
                     _safe_int(w.get("pid")))
                    for w in live_windows if isinstance(w, dict)}
            closed = self._set_state(
                lambda e: e.get("kind") in ("launch", "window")
                and e.get("state") == "open"
                and _safe_int(e.get("hwnd"))
                and (_safe_int(e.get("hwnd")),
                     _safe_int(e.get("pid"))) not in live,
                "closed")
            existing = {_norm_path(p) for p in existing_paths
                        if isinstance(p, str)}
            missing = [
                e for e in self.entries
                if e.get("kind") == "file"
                and e.get("state") in ("open", "tombstone")
                and _norm_path(e.get("path", "")) not in existing]
            return {"windows_closed": closed,
                    "files_missing": len(missing),
                    "entries": len(self.entries),
                    "corrupt": self.corrupt}


# ------------------------------------------------------------- inventory
@dataclass
class Inventory:
    windows: List[Dict[str, Any]] = field(default_factory=list)
    ts: float = 0.0
    truncated: bool = False

    def __post_init__(self):
        _unknown = not isinstance(self.windows, (list, tuple))
        raw = self.windows \
            if isinstance(self.windows, (list, tuple)) else []
        windows = []
        _identity_truncated = False
        for win in raw[:MAX_INVENTORY_WINDOWS]:
            if not isinstance(win, dict):
                continue
            title = win.get("title")
            if (isinstance(title, str) and len(title) > 1000) or \
                    (isinstance(win.get("process"), str)
                     and len(win["process"]) > 256):
                # Truncated title/process collides distinct
                # windows into one identity/group.
                _identity_truncated = True
            title = title[:1000] if isinstance(title, str) else ""
            process = win.get("process")
            rect = win.get("rect")
            if not isinstance(rect, (list, tuple)) \
                    or len(rect) != 4 or any(
                        isinstance(v, bool)
                        or not isinstance(v, (int, float))
                        or abs(v) > 100000
                        or not math.isfinite(float(v))
                        for v in rect):
                rect = ()
            else:
                rect = tuple(float(v) for v in rect)
            windows.append({
                "hwnd": max(0, _safe_int(win.get("hwnd"))),
                "pid": max(0, _safe_int(win.get("pid"))),
                "process": process[:256].lower()
                if isinstance(process, str) else "",
                "title": title,
                "title_hash": title_hash(title),
                "foreground": win.get("foreground") is True,
                "minimized": win.get("minimized") is True,
                "rect": rect,
            })
        self.windows = windows
        self.ts = _valid_ts(self.ts)
        self.truncated = self.truncated is True or _unknown \
            or _identity_truncated \
            or len(raw) > MAX_INVENTORY_WINDOWS
        if len(windows) != min(len(raw), MAX_INVENTORY_WINDOWS):
            self.truncated = True  # dropped rows are unknown

    @property
    def count(self) -> int:
        return len(self.windows)

    def signature(self) -> tuple:
        return tuple(sorted(
            (w["hwnd"], w["pid"], w["process"],
             w["title_hash"], w["foreground"])
            for w in self.windows))

    def persisted(self) -> dict:
        """Last-known snapshot for disk: hashes, never titles."""
        windows = self.windows if isinstance(
            self.windows, (list, tuple)) else []
        return {"ts": _valid_ts(self.ts),
                "truncated": self.truncated is not False
                or len(windows) > MAX_INVENTORY_WINDOWS,
                "windows": [
                    {"hwnd": _exact_id(w.get("hwnd")),
                     "pid": _exact_id(w.get("pid")),
                     "process": w["process"][:256]
                     if isinstance(w.get("process"), str)
                     else "",
                     "title_hash": w["title_hash"][:64]
                     if isinstance(w.get("title_hash"), str)
                     else "",
                     "foreground": w.get("foreground") is True,
                     "minimized": w.get("minimized") is True}
                    for w in windows[:MAX_INVENTORY_WINDOWS]
                    if isinstance(w, dict)]}


def inventory_snapshot(infos: Sequence[Any],
                       ts: float = 0.0) -> Inventory:
    windows = []
    if isinstance(infos, (list, tuple)):
        all_infos = list(infos[:MAX_INVENTORY_WINDOWS + 1])
    elif hasattr(infos, "__next__"):
        # A bounded iterator is a real inventory source: consume
        # at most cap+1 rows so truncation stays honest.
        from itertools import islice
        try:
            all_infos = list(islice(
                infos, MAX_INVENTORY_WINDOWS + 1))
        except Exception:  # noqa: BLE001 - unknown inventory
            return Inventory(windows=[], ts=_valid_ts(ts),
                             truncated=True)
    elif infos is None:
        return Inventory(windows=[], ts=_valid_ts(ts),
                         truncated=True)
    else:
        # Unknown/non-sequence inventory reads as truncated,
        # never as a clean empty desktop.
        return Inventory(windows=[], ts=_valid_ts(ts),
                         truncated=True)
    _identity_truncated = False
    for info in all_infos[:MAX_INVENTORY_WINDOWS]:
        raw_process = getattr(info, "app_process", "") \
            or getattr(info, "process", "")
        raw_title = getattr(info, "title", "")
        if (isinstance(raw_process, str)
                and len(raw_process) > 256) or \
                (isinstance(raw_title, str)
                 and len(raw_title) > 1000):
            _identity_truncated = True
        process = raw_process[:256].lower() \
            if isinstance(raw_process, str) else ""
        title = raw_title[:1000] \
            if isinstance(raw_title, str) else ""
        rect = getattr(info, "rect", ())
        if not isinstance(rect, (list, tuple)) \
                or len(rect) != 4 or any(
                    isinstance(v, bool)
                    or not isinstance(v, (int, float))
                    or abs(v) > 100000
                    or not math.isfinite(float(v)) for v in rect):
            rect = ()
        else:
            rect = tuple(float(v) for v in rect)
        windows.append({
            "hwnd": _safe_int(getattr(info, "hwnd", 0)),
            "pid": _safe_int(getattr(info, "pid", 0)),
            "process": process,
            "title": title,
            "title_hash": title_hash(title),
            "foreground":
                getattr(info, "foreground", False) is True,
            "minimized":
                getattr(info, "minimized", False) is True,
            "rect": rect,
        })
    ts_number = _valid_ts(ts)
    return Inventory(
        windows=windows, ts=ts_number,
        truncated=len(all_infos) > MAX_INVENTORY_WINDOWS
        or _identity_truncated)


def snapshot_diff(previous: Optional[Inventory],
                  current: Inventory) -> dict:
    if not isinstance(current, Inventory):
        return {"new": 0, "gone": 0, "changed": 0,
                "first": False, "unknown": True}
    if previous is None:
        return {"new": current.count, "gone": 0,
                "changed": 0, "first": True,
                "unknown": current.truncated is not False}
    if not isinstance(previous, Inventory) \
            or previous.truncated is not False \
            or current.truncated is not False \
            or not isinstance(previous.windows, (list, tuple)) \
            or not isinstance(current.windows, (list, tuple)):
        return {"new": 0, "gone": 0, "changed": 0,
                "first": False, "unknown": True}
    def _by_id(windows):
        out = {}
        for w in windows:
            if not isinstance(w, dict):
                return None
            key = (_exact_id(w.get("hwnd")),
                   _exact_id(w.get("pid")))
            if not key[0] or not key[1] or key in out:
                # Unknown/duplicate identity (incl. shared
                # 0,0 sentinel) collapses distinct windows.
                return None
            if not isinstance(w.get("title_hash"), str):
                return None
            out[key] = w
        return out

    prev = _by_id(previous.windows)
    cur = _by_id(current.windows)
    if prev is None or cur is None:
        return {"new": 0, "gone": 0, "changed": 0,
                "first": False, "unknown": True}
    changed = sum(
        1 for key in cur.keys() & prev.keys()
        if cur[key]["title_hash"]
        != prev[key]["title_hash"])
    return {"new": len(cur.keys() - prev.keys()),
            "gone": len(prev.keys() - cur.keys()),
            "changed": changed, "first": False,
            "unknown": False}


def duplicate_groups(inventory: Inventory) -> List[List[Dict]]:
    """Same process + same normalized title, 2+ windows."""
    groups: Dict[tuple, List[Dict]] = {}
    windows = inventory.windows if isinstance(
        getattr(inventory, "windows", None), (list, tuple)) else []
    for win in windows[:MAX_INVENTORY_WINDOWS]:
        if not isinstance(win, dict) \
                or not isinstance(win.get("process"), str) \
                or not isinstance(win.get("title"), str) \
                or not win["process"] or not win["title"].strip():
            continue
        key = (win["process"],
               " ".join(win["title"].lower().split()))
        groups.setdefault(key, []).append(win)
    return [g for g in groups.values() if len(g) > 1]


def _generic_title(title: str) -> bool:
    """App-shell title with no document identity: no path, no
    file extension, no modified marker."""
    low = str(title or "").lower()
    if tab_is_modified(low) or "\\" in low or "/" in low:
        return False
    return not re.search(r"\.[a-z0-9]{1,8}(\s|-|$)", low)


def plan_duplicate_windows(inventory: Inventory,
                           ledger: CleanupLedger,
                           keep_hwnd: int = 0) -> List[Dict]:
    """[{window, action: close|minimize|preserve, reason}] for
    every duplicate beyond the keeper.  Keeper = foreground,
    else task target, else first.  Only ledger-proven windows
    are closed/minimized; unproven duplicates are preserved
    (counted, never touched) however cluttered the desktop."""
    plan = []
    if not isinstance(inventory, Inventory) \
            or inventory.truncated is not False:
        # Keeper may hide past the cap: closing the visible
        # "duplicate" could close the last window.
        return [{"window": win, "action": "preserve",
                 "reason": "inventory-truncated"}
                for group in duplicate_groups(inventory)
                for win in group[1:]] \
            if isinstance(inventory, Inventory) else []
    for group in duplicate_groups(inventory):
        keeper = next(
            (w for w in group if w["foreground"]), None) \
            or next((w for w in group
                     if keep_hwnd
                     and w["hwnd"] == keep_hwnd), None) \
            or group[0]
        for win in group:
            if win is keeper:
                continue
            owned = ledger.window_owned(
                win["hwnd"], win["pid"], win["process"])
            if not owned:
                plan.append({"window": win,
                             "action": "preserve",
                             "reason": "unproven-duplicate"})
            elif _generic_title(win["title"]) \
                    and not win["foreground"]:
                plan.append({"window": win, "action": "close",
                             "reason": "proven-duplicate"})
            else:
                # Proven but carrying document identity or in
                # front: reversible tidy only.
                plan.append({"window": win,
                             "action": "minimize",
                             "reason": "proven-duplicate-unsafe"})
    return plan


def classify_tab(name: str, ledger: CleanupLedger, *,
                 file_exists: Callable[[str], bool],
                 keep_name: str = "",
                 host_dir: str = "") -> Dict[str, Any]:
    if (isinstance(name, str) and len(name) > 1000) or \
            (isinstance(keep_name, str)
             and len(keep_name) > 1000) or \
            (isinstance(host_dir, str)
             and len(host_dir) > 4096):
        return {"action": "preserve",
                "reason": "identity-too-long", "entry": None}
    keep_name = keep_name if isinstance(keep_name, str) else ""
    host_dir = host_dir if isinstance(host_dir, str) else ""
    """One editor tab: {action: close|preserve, reason, entry}.

    Close requires proof plus staleness: ledger-owned tab whose
    file is gone, or filename marker + ledger directory + file
    gone.  Untitled/modified/keep/unowned always preserve --
    modified stale tabs may hold the only copy of an edit."""
    def exists(path):
        try:
            result = file_exists(path)
        except Exception:
            return None
        return result if result is True or result is False \
            else None

    display = tab_display_name(name)
    base = _basename(display)
    if keep_name and base == _basename(keep_name):
        return {"action": "preserve", "reason": "keep",
                "entry": None}
    if tab_is_untitled(display):
        return {"action": "preserve", "reason": "untitled",
                "entry": None}
    if tab_is_modified(name):
        return {"action": "preserve", "reason": "modified",
                "entry": ledger.owned_basename(display)}
    entry = ledger.owned_basename(display)
    if entry is not None:
        path = str(entry.get("path") or "")
        if entry.get("state") == "tombstone":
            return {"action": "close",
                    "reason": "tombstone", "entry": entry}
        if path and exists(path) is False:
            return {"action": "close",
                    "reason": "ledger-owned-missing",
                    "entry": entry}
        return {"action": "preserve",
                "reason": "ledger-owned-live", "entry": entry}
    # Weak marker only counts with ledger/path evidence: the
    # tab's file would live in a directory JARVIS files live
    # in, and it is gone.  Marker alone preserves.
    low = base.lower()
    if any(marker in low for marker in _OWNER_MARKERS):
        dirs = ledger.ledger_directories()
        candidate_dirs = dirs | (
            {_norm_path(host_dir)} if host_dir else set())
        # The tab's directory is unknown: if the file exists
        # in ANY candidate directory it may be that live
        # file.  Closing because it is missing from a
        # different ledger directory touched a live tab.
        if dirs and candidate_dirs and all(
                directory and exists(
                    f"{directory}/{base}") is False
                for directory in candidate_dirs):
            return {"action": "close",
                    "reason": "marker+ledger-dir",
                    "entry": None}
    return {"action": "preserve", "reason": "unowned",
            "entry": None}


def occlusion_ratio(target_rect, other_rect) -> float:
    """Fraction of target covered by other (0..1)."""
    def valid(rect):
        return isinstance(rect, (list, tuple)) \
            and len(rect) == 4 and all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and abs(v) <= 100000
                and math.isfinite(float(v)) for v in rect)
    if not valid(target_rect) or not valid(other_rect):
        return 0.0
    tx, ty, tw, th = (float(v) for v in target_rect)
    ox, oy, ow, oh = (float(v) for v in other_rect)
    if tw <= 0 or th <= 0 or ow <= 0 or oh <= 0:
        return 0.0
    ix = max(0, min(tx + tw, ox + ow) - max(tx, ox))
    iy = max(0, min(ty + th, oy + oh) - max(ty, oy))
    return min(1.0, max(0.0, (ix * iy) / float(tw * th)))


def awareness_evidence(*, inventory: int, modals: int,
                       dismissed: int, stale_closed: int,
                       preserved: int, duplicates: int = 0,
                       minimized: int = 0,
                       closed_windows: int = 0,
                       diff: Optional[dict] = None,
                       vision_counters: str = "") -> str:
    def count(value):
        return value if isinstance(value, int) \
            and not isinstance(value, bool) \
            and 0 <= value <= 1000000 else 0

    inventory, modals, dismissed, stale_closed, preserved, \
        duplicates, minimized, closed_windows = (
            count(v) for v in (
                inventory, modals, dismissed, stale_closed,
                preserved, duplicates, minimized,
                closed_windows))
    diff = diff if isinstance(diff, dict) else {}
    _diff_unknown = diff.get("unknown") is not False \
        if diff else False
    from friday.human.perception import contains_secret_shape
    if isinstance(vision_counters, str) and (
            contains_secret_shape(vision_counters)
            or re.search(
                r"(?i)(?:password|passwd|secret|token|session|"
                r"cookie|auth|bearer|credential|api[-_ ]?key)"
                r"\s*[:=]", vision_counters)):
        vision_counters = ""
    elif isinstance(vision_counters, str) and re.fullmatch(
            r"vision-counters\[[A-Za-z0-9_=+./: -]{0,180}\]",
            vision_counters.strip()):
        vision_counters = vision_counters.strip()
    elif isinstance(vision_counters, str):
        vision_counters = re.sub(
            r"[^A-Za-z0-9_=+./:-]", "_",
            vision_counters[:200])
    else:
        vision_counters = ""
    parts = [
        f"inventory={inventory}", f"modals={modals}",
        f"dismissed={dismissed}",
        f"stale_closed={stale_closed}",
        f"preserved={preserved}",
    ]
    if vision_counters:
        parts.append(vision_counters)
    parts += [
        f"duplicates={duplicates}",
        f"minimized={minimized}",
        f"closed_windows={closed_windows}",
        "diff=unknown" if _diff_unknown else
        f"diff=+{count(diff.get('new'))}"
        f"/-{count(diff.get('gone'))}",
    ]
    return "desktop-awareness[" + " ".join(parts) + "]"
