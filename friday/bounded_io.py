"""Bounded file reads: own-state files must never OOM the daemon.

Every read here caps bytes actually pulled into memory, regardless
of what stat() claimed (a file can grow between stat and read, and
special files lie about size). Callers that need truncation honesty
get it from the ``*_capped`` return shape or an exception, never a
silently partial parse.
"""

from __future__ import annotations

import os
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


def tail_lines(path: PathLike, max_lines: int,
               max_bytes: int = 1024 * 1024) -> List[str]:
    """Last ``max_lines`` lines reading at most ``max_bytes``.

    For append-only JSONL audit/ledger files: the previous hash and
    recent entries live at the tail, so record() stays O(tail), not
    O(whole history) on every append. A partial first line (cut by
    the byte cap) is dropped rather than parsed as corrupt.
    """
    _check_cap(max_lines, "max_lines", maximum=1_000_000)
    _check_cap(max_bytes, "max_bytes")
    if max_lines == 0:
        return []
    size = os.path.getsize(path)
    start = max(0, size - max_bytes)
    with open(path, "rb") as fh:
        # A start exactly on a line boundary keeps that complete
        # first line; only a mid-line cut drops the partial.
        at_boundary = start == 0
        if start > 0:
            fh.seek(start - 1)
            at_boundary = fh.read(1) == b"\n"
        fh.seek(start)
        raw = fh.read(max_bytes)
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if start > 0 and lines and not at_boundary:
        lines = lines[1:]  # partial line cut by the cap
    return lines[-max_lines:]


def iter_lines_capped(path: PathLike,
                      max_line_bytes: int = 1024 * 1024
                      ) -> Iterator[str]:
    """Stream lines with bounded memory; an over-long line yields
    its capped prefix (callers parsing JSONL will treat it as
    corrupt, which is the honest outcome for a line that big)."""
    _check_cap(max_line_bytes, "max_line_bytes", minimum=1)
    with open(path, "rb") as fh:
        while True:
            chunk = fh.readline(max_line_bytes + 1)
            if not chunk:
                return
            if len(chunk) > max_line_bytes and \
                    not chunk.endswith(b"\n"):
                # Drain the rest of this line without storing it.
                while True:
                    rest = fh.readline(65536)
                    if not rest or rest.endswith(b"\n"):
                        break
            yield chunk[:max_line_bytes].decode(
                "utf-8", errors="replace").rstrip("\r\n")
