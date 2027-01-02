"""Ch 21 — Event System: append-only EventStore with replay and checkpoints.

Storage is a JSON-lines file: one deterministic-serialized Event per line.
Checkpoints are JSON files pairing arbitrary state with a logical time.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple

from friday.events.event import Event

_MAX_LINE_BYTES = 4 * 1024 * 1024
_CHECKPOINT_RE = re.compile(
    r"\.checkpoint\.(-?\d+)\.(\d+)(?:\.[0-9a-f]+)?\.json$")


def _strict_loads(text: str):
    """JSON with duplicate object keys refused: last-wins
    parsing let a line carry two payloads/event_types where
    different readers see different records."""
    def _no_dupes(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key: {key}")
            obj[key] = value
        return obj
    return json.loads(
        text, object_pairs_hook=_no_dupes,
        parse_constant=lambda c: (_ for _ in ()).throw(
            ValueError(f"non-finite JSON constant {c}")))


def _canonical_state(state) -> None:
    """Canonical JSON only, bounded in total: int keys
    silently became strings, tuples became lists, huge
    ints/NaN/surrogates changed or crashed across the
    checkpoint round-trip, and node/string totals were
    unbounded until the serialized text was built."""
    counter = [0, 0]

    def walk(value, depth=0):
        counter[0] += 1
        if counter[0] > 200_000 or depth > 32:
            raise ValueError("checkpoint state too large/deep")
        if isinstance(value, dict):
            if len(value) > 10000:
                raise ValueError("checkpoint state too large")
            for key, item in value.items():
                if not isinstance(key, str) \
                        or len(key) > 512 \
                        or any(0xD800 <= ord(c) <= 0xDFFF
                               for c in key):
                    raise ValueError(
                        "checkpoint state key is not a "
                        "bounded string")
                counter[1] += len(key)
                walk(item, depth + 1)
        elif isinstance(value, list):
            if len(value) > 10000:
                raise ValueError("checkpoint state too large")
            for item in value:
                walk(item, depth + 1)
        elif isinstance(value, bool) or value is None:
            pass
        elif isinstance(value, str):
            if len(value) > 1_000_000 or any(
                    0xD800 <= ord(c) <= 0xDFFF
                    for c in value):
                raise ValueError(
                    "checkpoint string too large")
            counter[1] += len(value)
        elif isinstance(value, int):
            if value.bit_length() > 127:
                raise ValueError("checkpoint int too large")
        elif isinstance(value, float):
            import math
            if not math.isfinite(value):
                raise ValueError(
                    "checkpoint float is not finite")
        else:
            raise ValueError(
                "checkpoint state is not JSON data: "
                f"{type(value).__name__}")
        if counter[1] > 8_000_000:
            raise ValueError("checkpoint state too large")

    walk(state)


def _sniff_log_encoding(head: bytes):
    """Codec for a log saved by a Windows editor, or None
    for plain UTF-8 (prod25-a).

    decode_state_text already salvages UTF-16/32 state
    files (prod21-a: Notepad / PowerShell 5.1 restore),
    but the event log streamed raw bytes as UTF-8, so a
    UTF-16 log replayed zero events, degraded as
    "corrupt", and appends then fused UTF-8 lines into
    the UTF-16 file, mangling it further every boot.
    BOMs are honoured; BOM-less UTF-16 only by its
    unmistakable NUL parity, exactly as decode_state_text.
    """
    if head.startswith((b"\xff\xfe\x00\x00",
                        b"\x00\x00\xfe\xff")):
        return "utf-32"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    from friday.bounded_io import sniff_utf32_nobom
    utf32 = sniff_utf32_nobom(head)
    if utf32 is not None:
        return utf32
    if len(head) >= 4:
        sample = head[:4096]
        if len(sample) % 2:
            sample = sample[:-1]
        even_nuls = sample[0::2].count(0)
        odd_nuls = sample[1::2].count(0)
        pairs = len(sample) // 2
        if odd_nuls > pairs * 0.3 and even_nuls < pairs * 0.05:
            return "utf-16-le"
        if even_nuls > pairs * 0.3 and odd_nuls < pairs * 0.05:
            return "utf-16-be"
    return None


def _iter_encoded_lines(path, codec, max_chars):
    """Stream lines from a UTF-16/32 log, bounded.

    Yields str lines (capped prefix for an over-long
    line, so the JSON parse counts it corrupt), or one
    None for a tail that does not decode at all (torn
    surrogate pair / truncated code unit): alignment
    past that point is unknowable, so it counts once.
    """
    import codecs
    decoder = codecs.getincrementaldecoder(codec)()
    buf = []
    buf_len = 0
    overlong = False
    pending_cr = False

    def _take():
        nonlocal buf, buf_len, overlong
        line = "".join(buf)
        buf, buf_len, overlong = [], 0, False
        return line

    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            final = not chunk
            try:
                text = decoder.decode(chunk, final)
            except UnicodeDecodeError:
                yield None
                return
            if final and not text and not buf and not pending_cr:
                return
            i = 0
            if pending_cr:
                pending_cr = False
                if text[:1] == "\n":
                    i = 1
                yield _take()
            while i < len(text):
                ch = text[i]
                if ch == "\n":
                    yield _take()
                    i += 1
                elif ch == "\r":
                    if i + 1 < len(text):
                        if text[i + 1] == "\n":
                            i += 1
                        yield _take()
                    elif final:
                        yield _take()
                    else:
                        pending_cr = True
                    i += 1
                else:
                    j = i
                    while j < len(text) and text[j] not in "\r\n":
                        j += 1
                    if not overlong:
                        room = max_chars - buf_len
                        piece = text[i:min(j, i + room)]
                        buf.append(piece)
                        buf_len += len(piece)
                        if j - i > room:
                            overlong = True
                    i = j
            if final:
                if buf or overlong:
                    yield _take()
                return


class EventStore:
    """Append-only durable event log."""

    def __init__(self, path: str) -> None:
        self._path = Path(os.path.expanduser(path))
        self._lock = threading.RLock()
        self._append_count = 0
        # Corrupt/torn/duplicate lines skipped by the most
        # recent replay: replay degradation is observable,
        # never read as a clean complete log.
        self.last_replay_skipped = 0
        # Linked/wrong-type heal evidence (prod31-a):
        # the kernel event log was the last append-only
        # store still refusing a link forever (the task
        # ledger heals; only the audit trail and toast
        # queue fail closed). A symlink/hardlink/FIFO/
        # folder standing where events.jsonl belongs
        # degraded kernel health on every boot and every
        # append failed, with no recovery short of
        # manual removal. Quarantine the entry itself
        # aside exactly once (target/other name
        # untouched) and restart the log at its own
        # path, like the ledger.
        self.last_recovery = ""
        self.quarantined = None
        try:
            from friday.atomic_io import ensure_state_dir
            ensure_state_dir(self._path.parent)
        except Exception:  # noqa: BLE001
            # Parent unusable: append/replay refuse
            # honestly below; construction must not
            # brick kernel boot.
            pass
        self._heal_linked_or_wrong_type()

    def _heal_linked_or_wrong_type(self) -> None:
        """Quarantine a link/wrong-type entry at the log
        path; record the recovery. Never raises: a heal
        that cannot land leaves the refusal paths below
        to fail closed visibly. Callers run this BEFORE
        taking interprocess_lock(path), which itself
        refuses a hardlinked leaf."""
        try:
            from friday.atomic_io import (
                recover_linked_or_wrong_type_state_file)
            dest = recover_linked_or_wrong_type_state_file(
                self._path)
        except Exception:  # noqa: BLE001
            return
        if dest is not None:
            self.quarantined = str(dest)
            self.last_recovery = (
                f"{self._path.name} was not a regular "
                f"file; quarantined to {dest.name} "
                "(contents preserved; a link's target "
                "is untouched) and the event log "
                "restarted empty")

    @property
    def path(self) -> Path:
        return self._path

    def _refuse_non_file(self) -> None:
        # A directory (or fifo/device) where the log belongs
        # is corrupt state: typed refusal, never a raw
        # IsADirectoryError from deep in append/replay.
        if self._path.exists() and not self._path.is_file():
            raise ValueError(
                "event store path is not a regular file; "
                "refusing to use it as an event log")

    def _refuse_linked(self, action: str) -> None:
        # Post-heal fail-closed (suite68-a): the heal above
        # quarantines a link/wrong-type entry aside exactly
        # once with a notice (prod31-a, ledger shape; the
        # audit trail/toast queue fail closed instead
        # because a linked chain/queue is evidence). If the
        # heal could not land, the link still stands and
        # every operation refuses typed rather than follow
        # it: append/replay never write/read through a
        # foreign alias, and checkpoint must not mint state
        # against a foreign log (its lock sidecar resolved
        # through the symlink into the victim's folder).
        if self._path.is_symlink() or (
                self._path.exists()
                and self._path.is_file()
                and self._path.stat().st_nlink > 1):
            raise ValueError(
                "event store path is linked; refusing to "
                f"{action} through a link")

    @property
    def append_count(self) -> int:
        with self._lock:
            return self._append_count

    def append(self, event: Event) -> None:
        if not isinstance(event, Event):
            raise TypeError(
                f"event is {type(event).__name__}, not Event")
        if event.signature and not event.verify():
            # Appending a tampered signed event reported
            # durability for a record replay would skip.
            raise ValueError(
                "event signature does not verify; refusing "
                "to append a tampered event")
        # Strict JSON, proven before the file is touched: NaN
        # payloads wrote invalid JSON other parsers reject, and
        # a serialization failure must not leave a torn line.
        line = json.dumps(event.to_dict(), sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
        if len(line.encode("utf-8")) > _MAX_LINE_BYTES:
            raise ValueError("event too large to append")
        # Heal a mid-run link/wrong-type swap before the
        # per-file lock (prod31-a), after validation so a
        # refused event never mutates state.
        self._heal_linked_or_wrong_type()
        self._refuse_non_file()
        self._refuse_linked("append")
        # Cross-process (prod8-a): two kernels on one log
        # could interleave the torn-tail newline + line
        # writes and fuse/corrupt events; serialise append
        # (and replay below) across processes.
        from friday.atomic_io import interprocess_lock
        with self._lock, interprocess_lock(self._path):
            existed = self._path.exists()
            if existed and self._path.stat().st_size > 0:
                with self._path.open("rb") as fh:
                    codec = _sniff_log_encoding(fh.read(4096))
                if codec is not None:
                    # Appending UTF-8 into a UTF-16/32 log
                    # fuses encodings and loses both the
                    # salvaged history and the new event
                    # (prod25-a). Transcode the whole log
                    # to UTF-8 atomically first; a log that
                    # does not decode refuses the append
                    # with the original preserved, never a
                    # half-converted file.
                    self._transcode_to_utf8(codec)
            needs_newline = False
            if existed and self._path.stat().st_size > 0:
                # A previous torn write left no trailing newline;
                # appending straight onto it would fuse two
                # events into one corrupt line and lose both.
                with self._path.open("rb") as fh:
                    fh.seek(-1, os.SEEK_END)
                    needs_newline = fh.read(1) != b"\n"
            # Create with 0o600 from the first byte: chmod after
            # writing left a world-readable window (and a
            # pre-existing loose file stayed loose forever).
            fd = os.open(str(self._path),
                         os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                         0o600)
            try:
                if existed:
                    try:
                        os.fchmod(fd, 0o600)
                    except (OSError, AttributeError):
                        pass
                with os.fdopen(fd, "a", encoding="utf-8") as fh:
                    fd = None
                    if needs_newline:
                        fh.write("\n")
                    fh.write(line + "\n")
                    fh.flush()
                    # "Durable" must survive a crash, not just close.
                    os.fsync(fh.fileno())
            finally:
                if fd is not None:
                    os.close(fd)
            if not existed:
                # Directory entry durability for the new log.
                try:
                    dir_fd = os.open(str(self._path.parent),
                                     os.O_RDONLY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                except OSError:
                    pass
            self._append_count += 1

    def _transcode_to_utf8(self, codec: str) -> None:
        """Rewrite an encoded log as UTF-8, atomically.

        Streaming (log size is unbounded), fsynced temp
        beside the log, os.replace into place; any decode
        failure deletes the temp and raises with the
        original byte-identical. Caller holds the locks.
        Corrupt lines transcode as text and still count
        as skipped on replay; only the encoding changes.
        """
        import codecs
        import tempfile
        decoder = codecs.getincrementaldecoder(codec)()
        fd, tmp_name = tempfile.mkstemp(
            prefix=self._path.name + ".transcode-",
            dir=str(self._path.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                try:
                    os.fchmod(out.fileno(), 0o600)
                except (OSError, AttributeError):
                    pass
                with self._path.open("rb") as fh:
                    while True:
                        chunk = fh.read(65536)
                        text = decoder.decode(
                            chunk, not chunk)
                        if text:
                            out.write(text.encode("utf-8"))
                        if not chunk:
                            break
                out.flush()
                os.fsync(out.fileno())
            os.replace(tmp, self._path)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        try:
            dir_fd = os.open(str(self._path.parent),
                             os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass

    def replay(self, from_logical_time: int = 0) -> Iterator[Event]:
        """Yield stored events with logical_time > from_logical_time, in order.

        A torn final line (crash mid-append) or one corrupt
        line must not make the whole log unreplayable forever:
        bad lines are skipped and counted in
        ``last_replay_skipped``. Duplicate ids (a retried
        append) replay once. Lines are read under the lock so
        a concurrent append cannot tear a line mid-read.
        """
        if isinstance(from_logical_time, bool) or not isinstance(
                from_logical_time, int) \
                or from_logical_time < 0 \
                or from_logical_time > 2 ** 62:
            raise ValueError(
                "replay from_logical_time is not a valid int")
        threshold = from_logical_time
        self._heal_linked_or_wrong_type()
        self._refuse_non_file()
        # Replay reading through an unhealed link would
        # present another file's events as this store's
        # history.
        self._refuse_linked("replay")
        events = list(self._iter_events(threshold))
        # Eager snapshot: as a generator, validation and the
        # skipped count were deferred until first iteration,
        # so a caller checking last_replay_skipped right after
        # replay() read a stale clean 0, and appends between
        # call and iteration leaked into the replay.
        return iter(events)

    def scan_corrupt(self) -> int:
        """Count corrupt/duplicate/tampered lines without
        retaining events (boot health, prod24-a).

        Corrupt lines used to surface only as a replay
        count nobody read at boot: the kernel started over
        a damaged log and health said ok. Streaming scan
        with the exact replay parse rules; sets
        ``last_replay_skipped`` and returns it. A linked /
        wrong-type log heals aside first (prod31-a); one
        that cannot heal raises the same typed refusal as
        replay so the caller can degrade visibly.
        """
        self._heal_linked_or_wrong_type()
        for _event in self._iter_events(-1):
            pass
        return self.last_replay_skipped

    def _iter_events(self, threshold):
        self._refuse_non_file()
        self._refuse_linked("replay")
        skipped = 0
        seen_ids = set()
        from contextlib import ExitStack
        with ExitStack() as stack:
            stack.enter_context(self._lock)
            if self._path.exists():
                from friday.atomic_io import interprocess_lock
                stack.enter_context(
                    interprocess_lock(self._path))
            if self._path.exists():
                with self._path.open("rb") as fh:
                    codec = _sniff_log_encoding(fh.read(4096))
                if codec is not None:
                    lines = _iter_encoded_lines(
                        self._path, codec, _MAX_LINE_BYTES)
                else:
                    from friday.bounded_io import (
                        iter_lines_capped)
                    # strict: undecodable bytes are a
                    # corrupt line, never replacement-
                    # mangled text replayed as genuine.
                    lines = iter_lines_capped(
                        self._path, _MAX_LINE_BYTES,
                        errors="strict")
                for raw in lines:
                    if raw is None:
                        skipped += 1
                        continue
                    raw = raw.strip().lstrip("\ufeff")
                    if not raw:
                        continue
                    try:
                        event = Event.from_dict(
                            _strict_loads(raw))
                    except Exception:
                        skipped += 1
                        continue
                    # A signed event whose signature no
                    # longer matches was tampered with or
                    # torn; never replay it as genuine.
                    # Unsigned legacy rows still replay.
                    if event.signature and not event.verify():
                        skipped += 1
                        continue
                    if event.logical_time > threshold:
                        # Dedupe among yielded events only:
                        # a below-threshold first copy must
                        # not swallow the in-range duplicate.
                        if event.id:
                            if event.id in seen_ids:
                                skipped += 1
                                continue
                            seen_ids.add(event.id)
                        yield event
            self.last_replay_skipped = skipped

    def checkpoint(self, state: Dict[str, Any], at_logical_time: int) -> str:
        """Persist a state snapshot; returns the checkpoint file path."""
        if not isinstance(state, dict):
            raise ValueError("checkpoint state is not an object")
        # Canonical JSON only: int keys silently became
        # strings, tuples became lists and huge ints crashed
        # or changed value across the checkpoint round-trip,
        # so the restored state was not the state saved.
        _canonical_state(state)
        # Strict: "5"/1.9/negative/huge are corrupt, not a time
        # to truncate into a plausible checkpoint name.
        if isinstance(at_logical_time, bool) \
                or not isinstance(at_logical_time, int) \
                or at_logical_time < 0 or at_logical_time > 2 ** 62:
            raise ValueError("checkpoint logical_time is invalid")
        logical = at_logical_time
        payload = {"logical_time": logical, "state": state}
        # Serialize strictly before writing; write atomically
        # so a crash never leaves a torn checkpoint that
        # latest_checkpoint then hands to a restore.
        text = json.dumps(payload, sort_keys=True, allow_nan=False)
        if len(text.encode("utf-8")) > 16777216:
            # load_checkpoint caps reads at 16MB; writing more
            # would create a checkpoint that can never restore.
            raise ValueError("checkpoint state too large")
        self._heal_linked_or_wrong_type()
        self._refuse_non_file()
        self._refuse_linked("checkpoint")
        with self._lock:
            from friday.atomic_io import (
                interprocess_lock, write_text_atomic)
            # The name's ordering stamp must be monotonic
            # per store, not raw wall time (prod9-a): after
            # a clock jump backwards, a newer checkpoint at
            # the same logical time carried a smaller stamp
            # and latest_checkpoint restored the older
            # state. Stamp past every existing checkpoint
            # under the interprocess lock so concurrent
            # processes cannot mint the same ordering.
            with interprocess_lock(self._path):
                stamp = int(time.time() * 1000)
                # Namespace by full file name, not stem
                # (prod10-a): ev.jsonl and ev.json in one
                # directory shared the ev.checkpoint.*
                # namespace, so each store's
                # latest_checkpoint could restore the
                # other's state. Legacy stem-named
                # checkpoints still count for the stamp
                # floor and for latest (below).
                prefixes = (self._path.name + ".checkpoint.",
                            self._path.stem + ".checkpoint.")
                try:
                    candidates = self._path.parent.iterdir()
                except OSError:
                    candidates = iter(())
                for scanned, candidate in enumerate(candidates):
                    if scanned > 100_000:
                        break
                    if not candidate.name.startswith(prefixes):
                        continue
                    match = _CHECKPOINT_RE.search(
                        candidate.name)
                    if match and len(match.group(2)) <= 19:
                        stamp = max(
                            stamp, int(match.group(2)) + 1)
                # Unique suffix: two checkpoints in the same
                # millisecond at the same logical time
                # overwrote each other.
                checkpoint_path = self._path.with_name(
                    f"{self._path.name}.checkpoint."
                    f"{logical}.{stamp}"
                    f".{uuid.uuid4().hex[:8]}.json")
                write_text_atomic(
                    checkpoint_path, text, mode=0o600)
        return str(checkpoint_path)

    def load_checkpoint(self, path: str) -> Tuple[Dict[str, Any], int]:
        if Path(path).is_symlink() or (
                Path(path).exists()
                and Path(path).is_file()
                and Path(path).stat().st_nlink > 1):
            raise ValueError(
                "checkpoint is linked; refusing to restore "
                "through a link")
        from friday.bounded_io import read_text_capped
        payload = _strict_loads(read_text_capped(path, 16777216))
        if not isinstance(payload, dict):
            raise ValueError("checkpoint payload is not an object")
        state = payload.get("state")
        if not isinstance(state, dict):
            raise ValueError("checkpoint state is not an object")
        # Write-side canonical validation must hold on load
        # too: a hand-written checkpoint carrying NaN, a
        # huge int, surrogates or unbounded nesting restored
        # state checkpoint() would never have written.
        _canonical_state(state)
        if "logical_time" not in payload:
            raise ValueError("checkpoint has no logical_time")
        logical = payload["logical_time"]
        if isinstance(logical, bool) or not isinstance(logical, int) \
                or logical < 0 or logical > 2 ** 62:
            raise ValueError("checkpoint logical_time is invalid")
        # Name/content binding: latest_checkpoint picks by
        # the name's logical time, so a checkpoint whose
        # payload time disagrees restores older state (and
        # replays from the wrong threshold) while looking
        # like the latest.
        match = _CHECKPOINT_RE.search(Path(path).name)
        if match and (len(match.group(1)) > 19
                      or int(match.group(1)) != logical):
            raise ValueError(
                "checkpoint name/content logical_time mismatch")
        return state, logical

    def replay_from_checkpoint(
        self, checkpoint_path: str
    ) -> Tuple[Dict[str, Any], Iterator[Event]]:
        state, logical_time = self.load_checkpoint(checkpoint_path)
        return state, self.replay(from_logical_time=logical_time)

    def latest_checkpoint(self) -> Optional[str]:
        """Newest checkpoint by logical time, then write time.

        mtime alone picks a copied/restored old checkpoint
        over the real latest; glob patterns built from the
        file stem also misfire on stems containing glob
        characters, and a file vanishing mid-scan crashed it.
        """
        # Full-name namespace (prod10-a, see checkpoint);
        # legacy stem-named files remain restorable.
        prefixes = (self._path.name + ".checkpoint.",
                    self._path.stem + ".checkpoint.")
        best = None
        best_key = None
        try:
            candidates = self._path.parent.iterdir()
        except OSError:
            return None
        scanned = 0
        for candidate in candidates:
            scanned += 1
            if scanned > 100_000:
                break  # bounded scan; best-so-far stands
            if candidate.is_symlink():
                continue  # never restore through a link
            if not candidate.name.startswith(prefixes):
                continue
            match = _CHECKPOINT_RE.search(candidate.name)
            if not match:
                continue
            try:
                if not candidate.is_file() or \
                        candidate.stat().st_nlink > 1:
                    # Hardlinked checkpoints are refused by
                    # load_checkpoint; presenting one as the
                    # latest hands restore an unusable path.
                    continue
                mtime = candidate.stat().st_mtime
            except OSError:
                continue
            # Absurd digit runs are not a logical time: int()
            # on thousands of digits raises, and a negative
            # logical time is never a real checkpoint.
            if len(match.group(1)) > 19 or len(match.group(2)) > 19 \
                    or match.group(1).startswith("-"):
                continue
            key = (int(match.group(1)), int(match.group(2)), mtime)
            if key[0] > 2 ** 62:
                continue
            if best_key is None or key > best_key:
                best_key = key
                best = candidate
        return str(best) if best is not None else None
