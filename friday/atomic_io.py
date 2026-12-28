"""Atomic text writes safe under concurrent writers, on Windows too.

Every writer gets its own unique temp file in the target
directory, so parallel saves (panel toggle flips, memory stores,
daemon state) can never rename each other's temp file away
(FileNotFoundError) or interleave partial content. The final
replace is atomic: readers see the old file or the new one,
never a torn write. Last writer wins, which is the correct
semantics for these state files.

Windows is stricter than POSIX here: MoveFileEx with
REPLACE_EXISTING fails with PermissionError (winerror 5 access
denied, 32 sharing violation, 33 lock violation) when the
destination is momentarily held open without delete sharing --
by another writer's replace in flight, a reader, an antivirus
scan or the search indexer. POSIX rename never fails that way,
which hid the bug until concurrent saves ran on a real Windows
host. Two general defences, neither test-specific:

- replaces to the same destination are serialised in-process
  (striped locks keyed by the normalised destination path), so
  our own writers never collide with each other;
- a transient sharing/lock violation is retried with bounded
  exponential backoff, so a brief external hold (AV, indexer,
  another process) clears instead of crashing the save. A real
  permission error still raises, just after the bounded window.
"""
from __future__ import annotations

import errno
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional, Union

# Seams so tests can simulate a Windows host (sharing violations
# on replace) on any platform without patching stdlib globals.
_WINDOWS = sys.platform == "win32"
_os_replace = os.replace
_sleep = time.sleep

# ERROR_ACCESS_DENIED / ERROR_SHARING_VIOLATION /
# ERROR_LOCK_VIOLATION: the transient holds a replace can hit.
_TRANSIENT_WINERRORS = frozenset({5, 32, 33})
_REPLACE_TIMEOUT_S = 2.0

_STRIPES = tuple(threading.Lock() for _ in range(64))


def _stripe_for(path: Path) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(str(path)))
    return _STRIPES[hash(key) % len(_STRIPES)]


def _is_transient(exc: OSError) -> bool:
    winerror = getattr(exc, "winerror", None)
    if winerror is not None:
        return winerror in _TRANSIENT_WINERRORS
    # No winerror: only a Windows host produces the transient
    # form without one (older runtimes); on POSIX a permission
    # error is real and must surface immediately.
    return _WINDOWS and exc.errno in (errno.EACCES, errno.EBUSY,
                                      errno.EPERM)


def replace_atomic(src: Union[str, Path],
                   dst: Union[str, Path], *,
                   timeout_s: Optional[float] = None) -> Path:
    """os.replace that survives Windows sharing violations.

    Serialised per destination in-process; transient external
    holds retried with backoff until ``timeout_s``. Works for
    files and for directories replacing an empty/absent target.
    """
    src, dst = Path(src), Path(dst)
    with _stripe_for(dst):
        # Bounded (poll14): a non-finite timeout cannot retry
        # forever, and the backoff sleep never overshoots the
        # deadline it is supposed to respect.
        from friday.polling import bounded_seconds
        # A sharing-violation retry is a seconds-scale grace,
        # never an hour: inf/huge clamps to the same ceiling.
        timeout_s = bounded_seconds(
            _REPLACE_TIMEOUT_S if timeout_s is None else timeout_s,
            default=_REPLACE_TIMEOUT_S, maximum=30.0)
        deadline = time.monotonic() + timeout_s
        delay = 0.005
        while True:
            try:
                _os_replace(src, dst)
                return dst
            except OSError as exc:
                remaining = deadline - time.monotonic()
                if not _is_transient(exc) or remaining <= 0:
                    raise
                _sleep(min(delay + random.uniform(0, delay),
                           remaining))
                delay = min(delay * 2, 0.1)


def _fsync_dir(parent: Path) -> None:
    """Best-effort directory fsync so the rename itself is
    durable; unsupported on Windows, where it is skipped."""
    if _WINDOWS:
        return
    try:
        fd = os.open(str(parent), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_text_atomic(path: Union[str, Path], text: str, *,
                      mode: Optional[int] = None) -> Path:
    if mode is not None and (isinstance(mode, bool)
                             or not isinstance(mode, int)
                             or not 0 <= mode <= 0o777):
        raise ValueError(f"mode is not a permission mode: {mode!r}")
    if not isinstance(text, str):
        raise TypeError(
            f"text is {type(text).__name__}, not str")
    path = Path(path)
    # Bound the temp prefix: copying the full target name made
    # legal long filenames (and multibyte names under the byte
    # limit) fail with ENAMETOOLONG once mkstemp's random part
    # and suffix were appended.  A short recognisable head is
    # enough to identify stray temps.
    head = path.name.encode("utf-8", "surrogatepass")[:32]
    prefix = head.decode("utf-8", "ignore") + "."
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                   prefix=prefix,
                                   suffix=".tmp")
    except (FileNotFoundError, NotADirectoryError):
        # Parent missing (first save): create it and retry
        # once.  The common case -- parent already exists --
        # skips the mkdir/stat round-trip on every save
        # (deep-gaps2-d); a parent that is a file still
        # raises from mkdir, as it did when mkdir ran first.
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                                   prefix=prefix,
                                   suffix=".tmp")
    try:
        # newline="" so the stored bytes are exactly the
        # given text on Windows too (no \n -> \r\n rewrite).
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            # Durable before the rename: a crash must not leave
            # the new name pointing at unwritten pages.
            os.fsync(fh.fileno())
        if mode is not None:
            # A requested mode (e.g. 0o600 for credential index)
            # that cannot be applied must not ship wider
            # permissions claiming success; outer handler
            # removes the temp and the old file stands.
            os.chmod(tmp, mode)
        replace_atomic(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path
