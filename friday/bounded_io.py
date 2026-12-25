"""Bounded file reads: own-state files must never OOM the daemon.

Every read here caps bytes actually pulled into memory, regardless
of what stat() claimed (a file can grow between stat and read, and
special files lie about size). Callers that need truncation honesty
get it from the ``*_capped`` return shape or an exception, never a
silently partial parse.
"""

from __future__ import annotations

import os
import re
from typing import Iterator, List, Tuple, Union

PathLike = Union[str, os.PathLike]


class OversizedFileError(ValueError):
    """File exceeds the caller's byte cap; nothing was parsed."""


_MAX_CAP = 2 * 1024 * 1024 * 1024


def _check_cap(value, name: str, *, minimum: int = 0,
               maximum: int = _MAX_CAP) -> int:
    # An absurd cap (corrupt config, 10**400) is refused, not
    # handed to read()/slicing where it overflows or OOMs.
    if isinstance(value, bool) or not isinstance(value, int) \
            or value < minimum or value > maximum:
        raise ValueError(
            f"{name} must be an int in [{minimum}, {maximum}], "
            f"got {type(value).__name__}")
    return value


def read_bytes_capped(path: PathLike, max_bytes: int) -> bytes:
    """Read at most ``max_bytes``; raise OversizedFileError beyond."""
    _check_cap(max_bytes, "max_bytes")
    with open(path, "rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise OversizedFileError(
            f"{path} exceeds {max_bytes} byte read cap")
    return data


def read_text_capped(path: PathLike, max_bytes: int,
                     encoding: str = "utf-8",
                     errors: str = "strict") -> str:
    return read_bytes_capped(path, max_bytes).decode(encoding, errors)


def read_prefix(path: PathLike, max_bytes: int) -> Tuple[bytes, bool]:
    """(first ``max_bytes`` bytes, truncated?) for display reads."""
    _check_cap(max_bytes, "max_bytes")
    with open(path, "rb") as fh:
        data = fh.read(max_bytes + 1)
    return data[:max_bytes], len(data) > max_bytes


_LINE_SPLIT = re.compile(r"\r\n|\r|\n")


def _split_lines(text: str) -> List[str]:
    """Split on CR, LF or CRLF only. str.splitlines() also
    splits on U+2028/U+0085/VT/FF, which can occur inside a
    JSON string value and would tear one ledger line in two."""
    if not text:
        return []
    lines = _LINE_SPLIT.split(text)
    if text[-1] in "\r\n":
        lines.pop()  # trailing terminator: no phantom last line
    return lines


def tail_lines(path: PathLike, max_lines: int,
               max_bytes: int = 1024 * 1024) -> List[str]:
    """Last ``max_lines`` lines reading at most ``max_bytes``.

    For append-only JSONL audit/ledger files: the previous hash and
    recent entries live at the tail, so record() stays O(tail), not
    O(whole history) on every append. A partial first line (cut by
    the byte cap) is dropped rather than parsed as corrupt.
    Line endings may be LF, CRLF or lone CR (Windows tools and
    older editors write all three into the same profile files).
    """
    _check_cap(max_lines, "max_lines", maximum=1_000_000)
    _check_cap(max_bytes, "max_bytes")
    if max_lines == 0 or max_bytes == 0:
        return []
    size = os.path.getsize(path)
    start = max(0, size - max_bytes)
    with open(path, "rb") as fh:
        # A start exactly on a line boundary keeps that complete
        # first line; only a mid-line cut drops the partial.
        # Boundary = previous byte is LF, or CR not followed by
        # LF at start (lone-CR ending; CR+LF with start on the
        # LF is mid-terminator, the empty first piece drops).
        at_boundary = start == 0
        if start > 0:
            fh.seek(start - 1)
            prev = fh.read(1)
            fh.seek(start)
            first = fh.read(1)
            at_boundary = prev == b"\n" or (
                prev == b"\r" and first != b"\n")
        fh.seek(start)
        raw = fh.read(max_bytes)
    text = raw.decode("utf-8", errors="replace")
    lines = _split_lines(text)
    if start > 0 and lines and not at_boundary:
        lines = lines[1:]  # partial line cut by the cap
    return lines[-max_lines:]


def iter_lines_capped(path: PathLike,
                      max_line_bytes: int = 1024 * 1024
                      ) -> Iterator[str]:
    # Validate now, not on first next(): a generator body
    # defers the cap check, so a corrupt cap looked accepted
    # until iteration (or forever, if never iterated).
    _check_cap(max_line_bytes, "max_line_bytes", minimum=1)
    return _iter_lines_capped(path, max_line_bytes)


def _iter_lines_capped(path: PathLike,
                       max_line_bytes: int = 1024 * 1024
                       ) -> Iterator[str]:
    """Stream lines with bounded memory; an over-long line yields
    its capped prefix (callers parsing JSONL will treat it as
    corrupt, which is the honest outcome for a line that big).
    LF, CRLF and lone CR all terminate a line, matching
    tail_lines: a CR-only ledger must not read as one giant
    corrupt line here while tail_lines sees every entry."""
    _check_cap(max_line_bytes, "max_line_bytes", minimum=1)
    buf = bytearray()
    overlong = False
    pending_cr = False  # CR at chunk end: CRLF or lone CR?
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            i = 0
            if pending_cr:
                pending_cr = False
                if chunk[:1] == b"\n":
                    i = 1  # CRLF: LF belongs to the CR terminator
                yield bytes(buf).decode("utf-8", errors="replace")
                buf = bytearray()
                overlong = False
            while i < len(chunk):
                byte = chunk[i:i + 1]
                if byte == b"\n":
                    yield bytes(buf).decode(
                        "utf-8", errors="replace")
                    buf = bytearray()
                    overlong = False
                    i += 1
                elif byte == b"\r":
                    if i + 1 < len(chunk):
                        if chunk[i + 1:i + 2] == b"\n":
                            i += 1
                        yield bytes(buf).decode(
                            "utf-8", errors="replace")
                        buf = bytearray()
                        overlong = False
                        i += 1
                    else:
                        pending_cr = True
                        i += 1
                else:
                    # Consume a run up to the next terminator.
                    j = i
                    while j < len(chunk) and chunk[j:j + 1] \
                            not in (b"\r", b"\n"):
                        j += 1
                    if not overlong:
                        room = max_line_bytes - len(buf)
                        buf += chunk[i:min(j, i + room)]
                        if j - i > room:
                            overlong = True
                    i = j
    if pending_cr or buf or overlong:
        yield bytes(buf).decode("utf-8", errors="replace")
