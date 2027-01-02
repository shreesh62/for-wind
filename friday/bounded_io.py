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


def sniff_utf32_nobom(head: bytes):
    """Codec for BOM-less UTF-32 state text, or None.

    Some editors save UTF-32LE/BE without a BOM. The
    UTF-16 NUL-parity test cannot see it (both parities
    are half NUL), so such a log/queue/profile replayed
    zero records, degraded as corrupt, and appends fused
    UTF-8 into it (prod26-a). BMP text in UTF-32 has an
    unmistakable shape: two of every four bytes are
    always NUL (the high bytes), the next is NUL for the
    ASCII that dominates state JSON/TOML, and the low
    byte is rarely NUL. Require all of that plus a
    printable first character so arbitrary binary is
    never guessed into text.
    """
    sample = head[:4096]
    sample = sample[:len(sample) - len(sample) % 4]
    units = len(sample) // 4
    if units < 2:
        return None
    for codec, low, mid, high in (
            ("utf-32-le", 0, 1, (2, 3)),
            ("utf-32-be", 3, 2, (0, 1))):
        high_nuls = sum(
            sample[i + high[0]] == 0
            and sample[i + high[1]] == 0
            for i in range(0, len(sample), 4))
        mid_nuls = sample[mid::4].count(0)
        low_nuls = sample[low::4].count(0)
        first = sample[low]
        if high_nuls > units * 0.95 \
                and mid_nuls > units * 0.5 \
                and low_nuls < units * 0.05 \
                and 0x20 <= first < 0x7F:
            return codec
    return None


def decode_state_text(raw: bytes) -> str:
    """Decode own-state text saved by any common editor.

    JARVIS writes UTF-8, but a profile restored through
    Windows Notepad / PowerShell 5.1 redirection comes back
    UTF-16LE with a BOM, and other editors add a UTF-8 BOM.
    Treating those byte-for-byte valid state files as corrupt
    quarantined routines/toasts/credential handles/inbox
    tasks and silently reset breakers (prod21-a). BOMs for
    UTF-8/16/32 are honoured; BOM-less UTF-16 is recognised
    only by its unmistakable NUL parity (state JSON/TOML is
    overwhelmingly ASCII), never guessed for arbitrary
    binary. Anything else is strict UTF-8, so genuinely
    corrupt bytes still fail closed exactly as before.
    """
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if raw.startswith((b"\xff\xfe\x00\x00",
                       b"\x00\x00\xfe\xff")):
        return raw.decode("utf-32")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    utf32 = sniff_utf32_nobom(raw)
    if utf32 is not None:
        return raw.decode(utf32)
    if len(raw) >= 4 and len(raw) % 2 == 0:
        sample = raw[:4096]
        even_nuls = sample[0::2].count(0)
        odd_nuls = sample[1::2].count(0)
        pairs = len(sample) // 2
        # ASCII text in UTF-16: one parity is mostly NUL,
        # the other almost never. Require both signals so
        # binary data with incidental NULs is not decoded.
        if odd_nuls > pairs * 0.3 and even_nuls < pairs * 0.05:
            return raw.decode("utf-16-le")
        if even_nuls > pairs * 0.3 and odd_nuls < pairs * 0.05:
            return raw.decode("utf-16-be")
    return raw.decode("utf-8")


def normalize_line_endings(text: str) -> str:
    """CRLF and lone CR become LF (prod27-a).

    Every JSON state file tolerates all three endings as
    whitespace and the JSONL readers split on all three,
    but tomllib accepts only LF/CRLF: a profile.toml
    restored through a CR-only editor (or a mixed-ending
    merge) read as corrupt and boot quarantined/reset a
    byte-for-byte valid profile. Normalising before the
    TOML parse changes nothing for files that already
    parse: multiline strings already normalise CRLF to
    LF, an escaped \\r is two characters and untouched,
    and a literal CR inside a single-line string was
    invalid before and stays invalid as LF.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


def loads_state_toml(raw: bytes) -> dict:
    """tomllib over editor-saved state bytes: any BOM/
    UTF-16/32 encoding decode_state_text salvages, any
    line ending. Raises exactly as tomllib/decode do."""
    import tomllib
    return tomllib.loads(
        normalize_line_endings(decode_state_text(raw)))


def read_text_capped(path: PathLike, max_bytes: int,
                     encoding: str = "utf-8",
                     errors: str = "strict") -> str:
    raw = read_bytes_capped(path, max_bytes)
    if encoding in ("utf-8", "utf-8-sig") and errors == "strict":
        return decode_state_text(raw)
    return raw.decode(encoding, errors)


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
    if start == 0:
        # A UTF-8 BOM an editor prepended is not part of
        # the first ledger/audit entry (prod21-a).
        text = text.lstrip("\ufeff")
    lines = _split_lines(text)
    if start > 0 and lines and not at_boundary:
        lines = lines[1:]  # partial line cut by the cap
    return lines[-max_lines:]


def iter_lines_capped(path: PathLike,
                      max_line_bytes: int = 1024 * 1024,
                      errors: str = "replace"
                      ) -> Iterator:
    # Validate now, not on first next(): a generator body
    # defers the cap check, so a corrupt cap looked accepted
    # until iteration (or forever, if never iterated).
    _check_cap(max_line_bytes, "max_line_bytes", minimum=1)
    if errors not in ("replace", "strict"):
        raise ValueError("errors must be 'replace' or 'strict'")
    return _strip_leading_bom(
        _iter_lines_capped(path, max_line_bytes, errors))


def _strip_leading_bom(lines):
    first = True
    for line in lines:
        if first:
            if line is not None:
                line = line.lstrip("\ufeff")
            first = False
        yield line


def _iter_lines_capped(path: PathLike,
                       max_line_bytes: int = 1024 * 1024,
                       errors: str = "replace"
                       ) -> Iterator:
    """Stream lines with bounded memory; an over-long line yields
    its capped prefix (callers parsing JSONL will treat it as
    corrupt, which is the honest outcome for a line that big).
    LF, CRLF and lone CR all terminate a line, matching
    tail_lines: a CR-only ledger must not read as one giant
    corrupt line here while tail_lines sees every entry."""
    _check_cap(max_line_bytes, "max_line_bytes", minimum=1)

    def _decode(raw: bytes):
        # strict: an undecodable line yields None so a
        # JSONL caller counts it corrupt instead of
        # replaying replacement-mangled text as genuine
        # (prod25-a: latin-1/overlong bytes inside a
        # string silently became U+FFFD and the event
        # replayed as if untampered).
        if errors == "strict":
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                return None
        return raw.decode("utf-8", errors="replace")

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
                yield _decode(bytes(buf))
                buf = bytearray()
                overlong = False
            while i < len(chunk):
                byte = chunk[i:i + 1]
                if byte == b"\n":
                    yield _decode(bytes(buf))
                    buf = bytearray()
                    overlong = False
                    i += 1
                elif byte == b"\r":
                    if i + 1 < len(chunk):
                        if chunk[i + 1:i + 2] == b"\n":
                            i += 1
                        yield _decode(bytes(buf))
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
        yield _decode(bytes(buf))
