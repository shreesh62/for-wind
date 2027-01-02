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
import stat as _stat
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


def _open_regular(path: PathLike):
    """Open a regular file, refusing FIFO/device/socket.

    A wrong-type state file restored over a store (FIFO,
    device, socket) blocked open()/read() forever in
    every bounded reader that had no is_file() pre-check
    of its own -- the memory store hung boot outright
    (prod28-a), and any future caller would too. The cap
    contract is about bytes, so a non-regular file is
    refused here once, generally: O_NONBLOCK makes the
    open itself non-blocking on POSIX, fstat then judges
    the opened inode (no stat/open race), and the flag
    is cleared so reads behave normally. Symlinks to a
    regular file still follow: per-store link contracts
    judge those before reading, as before.
    """
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) \
        | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode):
            raise OSError(
                f"{path} is not a regular file; "
                "refusing to read it")
        if hasattr(os, "O_NONBLOCK"):
            import fcntl
            current = fcntl.fcntl(fd, fcntl.F_GETFL)
            fcntl.fcntl(fd, fcntl.F_SETFL,
                        current & ~os.O_NONBLOCK)
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb")


def read_bytes_capped(path: PathLike, max_bytes: int) -> bytes:
    """Read at most ``max_bytes``; raise OversizedFileError beyond."""
    _check_cap(max_bytes, "max_bytes")
    with _open_regular(path) as fh:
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


def _decode_trimmed(raw: bytes, codec: str,
                    salvage: bool = True) -> str:
    """Strict decode, salvaging a truncated final unit.

    A hard-kill/restore copy can cut the last UTF-8
    sequence or UTF-16/32 unit in half: strict decode
    then quarantined a state file whose every complete
    character was intact (prod28-a). Only an incomplete
    unit at the very end is dropped; the caller's
    JSON/TOML parse still judges the result, so a file
    truncated mid-value stays corrupt exactly as before.
    Any other decode error re-raises untouched.

    salvage=False is for callers that must account for
    every byte (content search): a truncated final unit
    there means the file was not fully examined, so it
    must fail rather than silently drop the tail.
    """
    if not salvage:
        return raw.decode(codec)
    try:
        return raw.decode(codec)
    except UnicodeDecodeError as exc:
        # Incomplete sequence reaching EOF: the error
        # span runs to the end of the input. A corrupt
        # sequence with bytes after it is not truncation.
        if exc.end < len(raw):
            raise
        trimmed = raw[:exc.start]
        if not trimmed:
            raise
        return trimmed.decode(codec)


_STATE_SYNTAX = frozenset('{}[]":,=\n')


def _unicode_heavy_candidate(raw: bytes,
                             salvage: bool = True):
    """BOM-less UTF-16/32 whose text is mostly non-ASCII.

    The NUL-parity sniffs assume ASCII-dominated state
    text; a memory/profile file whose values are mostly
    Devanagari (or any script past U+00FF) has a non-NUL
    high byte on most characters, both sniffs missed,
    and the valid file read as corrupt and quarantined
    (prod28-a). Score strict decodes instead: the right
    endian yields printable text whose JSON/TOML syntax
    characters survive as themselves, while the wrong
    endian turns that syntax into CJK codepoints and
    binary yields controls/private-use. Require near-
    total printability plus real syntax density, so
    arbitrary binary is still never guessed into text.
    """
    candidates = []
    # Odd/truncated lengths included: _decode_trimmed
    # drops only the incomplete final unit, so a copy
    # cut mid-unit still salvages (prod28-a).
    if len(raw) >= 8:
        candidates += ["utf-16-le", "utf-16-be"]
    if len(raw) >= 16:
        candidates += ["utf-32-le", "utf-32-be"]
    best = None
    for codec in candidates:
        try:
            text = _decode_trimmed(raw, codec, salvage)
        except (UnicodeDecodeError, ValueError):
            continue
        if len(text) < 4:
            continue
        printable = sum(
            ch.isprintable() or ch in "\t\r\n"
            for ch in text)
        if printable < len(text) * 0.98:
            continue
        if "\x00" in text:
            continue
        syntax = sum(ch in _STATE_SYNTAX for ch in text)
        # A long unicode value dilutes syntax density
        # below 1% in a perfectly valid JSON array; the
        # wrong endian still yields ~zero syntax chars.
        if syntax < max(4, len(text) * 0.001):
            continue
        # Astral-heavy values are real state too
        # (prod29-a): a name/memory of emoji is mostly
        # astral codepoints, and the old 1% astral cap
        # quarantined it exactly like the Devanagari
        # shape prod28-a fixed. Astral alone is not the
        # binary signal -- unassigned/private-use/control
        # codepoints are. The right width/endian yields
        # assigned printable characters (emoji are So,
        # astral scripts are Lo) plus surviving syntax;
        # the wrong width/endian reading binary yields
        # Cn/Co/Cc soup and no syntax. Require the
        # assigned-printable shape, not a BMP majority.
        import unicodedata as _ud
        bad = sum(
            _ud.category(ch) in ("Cn", "Co", "Cc", "Cs")
            and ch not in "\t\r\n" for ch in text)
        if bad > len(text) * 0.005:
            continue
        stripped = text.lstrip(" \t\r\n\ufeff")
        if not stripped or not (
                stripped[0] in '{["#'
                or stripped[0].isascii()
                and (stripped[0].isalpha()
                     or stripped[0] == "_")):
            continue
        score = (syntax, printable / len(text), -bad)
        if best is None or score > best[0]:
            best = (score, text, codec)
    return (best[1], best[2]) if best else None


_BOM_SEQUENCES = (
    (b"\x00\x00\xfe\xff", "utf-32", "utf-32-be"),
    (b"\xff\xfe\x00\x00", "utf-32", "utf-32-le"),
    (b"\xef\xbb\xbf", "utf-8", "utf-8"),
    (b"\xff\xfe", "utf-16", "utf-16-le"),
    (b"\xfe\xff", "utf-16", "utf-16-be"))


def _cp1252_candidate(raw: bytes):
    """Tightly scored cp1252 structured state text, or None.

    A profile/queue/memory restored through a legacy
    Windows editor comes back cp1252: cafe with an acute
    e and curly quotes are single bytes strict UTF-8
    rejects, so the valid file quarantined and identity
    reset (prod29-a). cp1252 decodes almost any byte,
    so this is structured-text only: no NUL/control/C1
    bytes, a JSON/TOML opening shape, real syntax
    density in at least two syntax kinds, an ASCII
    majority (keys/structure are ASCII; only values
    carry the accents), and every non-ASCII character
    an assigned letter/punctuation/symbol. Binary --
    which carries controls or no structure -- still
    fails closed, and the caller's JSON/TOML parse
    judges the salvaged text exactly as before.
    """
    if not raw or b"\x00" in raw:
        return None
    try:
        text = raw.decode("cp1252")
    except UnicodeDecodeError:
        return None
    stripped = text.lstrip(" \t\r\n\ufeff")
    if len(stripped) < 4 or not (
            stripped[0] in '{["#'
            or stripped[0].isascii()
            and (stripped[0].isalpha()
                 or stripped[0] == "_")):
        return None
    import unicodedata as _ud
    ascii_printable = 0
    syntax_kinds = set()
    syntax = 0
    for ch in text:
        code = ord(ch)
        if code < 0x20 and ch not in "\t\r\n":
            return None
        if 0x7F <= code <= 0x9F:
            return None
        if code < 0x7F:
            ascii_printable += 1
        elif _ud.category(ch)[0] not in "LPSZ":
            return None
        if ch in _STATE_SYNTAX:
            syntax += 1
            syntax_kinds.add(ch)
    if ascii_printable < len(text) * 0.85:
        return None
    if syntax < max(4, len(text) * 0.01) \
            or len(syntax_kinds) < 2:
        return None
    return text


def _structured_shape(text: str) -> bool:
    """JSON/TOML-shaped state text (mismatched-BOM gate)."""
    stripped = text.lstrip(" \t\r\n\ufeff")
    if len(stripped) < 4 or not (
            stripped[0] in '{["#'
            or stripped[0].isascii()
            and (stripped[0].isalpha()
                 or stripped[0] == "_")):
        return False
    syntax = 0
    kinds = set()
    for ch in text:
        if (ord(ch) < 0x20 and ch not in "\t\r\n") \
                or 0x7F <= ord(ch) <= 0x9F:
            return False
        if ch in _STATE_SYNTAX:
            syntax += 1
            kinds.add(ch)
    return syntax >= 4 and len(kinds) >= 2


def _decode_no_bom(raw: bytes, salvage: bool = True):
    """(text, encoding family) for a BOM-less body."""
    utf32 = sniff_utf32_nobom(raw)
    if utf32 is not None:
        return _decode_trimmed(raw, utf32, salvage), "utf-32"
    if len(raw) >= 4 and len(raw) % 2 == 0:
        sample = raw[:4096]
        even_nuls = sample[0::2].count(0)
        odd_nuls = sample[1::2].count(0)
        pairs = len(sample) // 2
        # ASCII text in UTF-16: one parity is mostly NUL,
        # the other almost never. Require both signals so
        # binary data with incidental NULs is not decoded.
        if odd_nuls > pairs * 0.3 and even_nuls < pairs * 0.05:
            return _decode_trimmed(raw, "utf-16-le", salvage), "utf-16"
        if even_nuls > pairs * 0.3 and odd_nuls < pairs * 0.05:
            return _decode_trimmed(raw, "utf-16-be", salvage), "utf-16"
    # NULs present but parity inconclusive: unicode-heavy
    # BOM-less UTF-16/32 (prod28-a). Plain UTF-8 state
    # text has no NUL bytes, so this never reinterprets
    # a file the strict UTF-8 path would have accepted.
    if b"\x00" in raw[:4096]:
        salvaged = _unicode_heavy_candidate(raw, salvage)
        if salvaged is not None:
            text, codec = salvaged
            family = "utf-32" if codec.startswith(
                "utf-32") else "utf-16"
            return text, family
    try:
        return _decode_trimmed(raw, "utf-8", salvage), "utf-8"
    except UnicodeDecodeError:
        # Only a strict-UTF-8 failure may be cp1252, and
        # only in the tightly scored structured shape;
        # everything else re-raises fail-closed.
        salvaged = _cp1252_candidate(raw)
        if salvaged is not None:
            return salvaged, "cp1252"
        raise


def _ascii_word_run(text: str) -> bool:
    """A run of 3+ ASCII letters: word-shaped legacy text,
    unlike isolated letters between UTF-16 high bytes."""
    run = 0
    for ch in text:
        run = run + 1 if ch.isascii() and ch.isalpha() else 0
        if run >= 3:
            return True
    return False


def _labelled_unicode_word(body: bytes, plain: str,
                           codecs) -> str:
    """Labelled reading of an all-ASCII-byte body, or "".

    A short non-ASCII word in UTF-16 can be all-ASCII
    bytes (suite66-b: a two-character CJK display name
    is 30 75 2D 4E, plain-reading as a punctuation-
    broken token), so the plain-UTF-8 reading looked
    like a lying BOM and the pointer quarantined.
    Honour the label only when the plain reading is
    not word-shaped text at all -- not spaced words,
    not structured state syntax, not a slug/word
    token (alphanumeric-led, slug charset, a 3+
    letter run) -- with exact unit alignment, and
    the labelled reading is entirely non-ASCII
    letters/marks. Real plain text under a lying
    BOM (spaces, words, slugs) and binary (controls,
    unassigned/symbol soup) still fall through to
    the mismatch refusal below.
    """
    if not plain or _structured_shape(plain):
        return ""
    if any(ch.isspace() for ch in plain):
        if _ascii_word_run(plain):
            return ""
    elif plain[0].isascii() and plain[0].isalnum() \
            and all(ch.isascii() and (ch.isalnum()
                    or ch in "-_.:/") for ch in plain) \
            and _ascii_word_run(plain):
        return ""
    import unicodedata as _ud
    for codec in dict.fromkeys(codecs):
        if codec == "utf-8":
            continue
        unit = 4 if codec.startswith("utf-32") else 2
        if len(body) < unit or len(body) % unit:
            continue
        try:
            text = body.decode(codec)
        except (UnicodeDecodeError, ValueError):
            continue
        if text and all(
                ord(ch) >= 0x80
                and _ud.category(ch)[0] in "LM"
                for ch in text):
            return text
    return ""


def decode_state_text(raw: bytes, *,
                      salvage_truncated: bool = True) -> str:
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
    salvage_truncated=False keeps every byte accounted
    for (content search): a truncated final unit fails
    instead of being dropped (suite65-fix-b).
    """
    # Double/mismatched BOMs (prod29-a): an editor/merge
    # stacking a UTF-8 BOM on a UTF-16 body, repeating
    # the BOM, or labelling a UTF-8/cp1252 body UTF-16
    # quarantined a valid profile. A BOM is a label, not
    # content: strip every leading BOM byte sequence
    # (any order/count) and let the body itself -- NUL
    # parity, unicode-heavy scoring, strict UTF-8, then
    # tightly scored cp1252 -- name its real encoding.
    # A correctly labelled file decodes identically.
    # A mismatched label salvages structured state
    # text only: a lying BOM over arbitrary plain text
    # stays undecodable (file-search honesty, run69),
    # never guessed into readable content.
    body = raw
    bom_kinds = []
    bom_codecs = []
    while True:
        for bom, kind, codec in _BOM_SEQUENCES:
            if body.startswith(bom):
                body = body[len(bom):]
                bom_kinds.append(kind)
                bom_codecs.append(codec)
                break
        else:
            break
    if bom_kinds and not body.strip(b" \t\r\n\x00"):
        return ""
    if bom_codecs and _cp1252_candidate(body) is None:
        # A correctly labelled body whose own bytes are
        # not plain UTF-8 text: honour the label's exact
        # codec/endian (merge prod29+suite65). Stripping
        # the BOM and re-sniffing lost that truth -- a
        # UTF-16 note with one embedded NUL broke the
        # parity sniff, decoded as control-laden UTF-8,
        # and read undecodable instead of binary, and a
        # unicode-only UTF-16 note had no syntax for the
        # heavy candidate. A lying BOM is still refused:
        # a plain-UTF-8 body, a cp1252-structured body
        # (above), or a cp1252 ASCII-majority body whose
        # labelled reading is ASCII-free CJK pairs all
        # fall through to the mismatch logic below, and
        # binary under a BOM fails the assigned-printable
        # shape exactly as BOM-less binary does.
        try:
            plain = body.decode("utf-8")
        except UnicodeDecodeError:
            plain = None
        # Tab on every other byte is a UTF-16 high-byte
        # pattern, not plain text, however ASCII the
        # body bytes look (single Devanagari word).
        if plain is None or plain.count("\t") \
                > max(2, len(plain) // 10) or any(
                ord(ch) < 0x20 and ch not in "\t\r\n"
                or 0x7F <= ord(ch) <= 0x9F
                for ch in plain):
            import unicodedata as _ud
            for codec in dict.fromkeys(bom_codecs):
                if codec == "utf-8":
                    continue
                try:
                    text = _decode_trimmed(
                        body, codec, salvage_truncated)
                except (UnicodeDecodeError, ValueError):
                    continue
                if not text:
                    continue
                bad = sum(
                    _ud.category(ch)
                    in ("Cn", "Co", "Cs")
                    or (_ud.category(ch) == "Cc"
                        and ch not in "\t\r\n\x00")
                    for ch in text)
                nuls = text.count("\x00")
                if bad or nuls > max(1, len(text) // 10):
                    continue
                ascii_share = sum(
                    0x20 <= ord(ch) < 0x7F
                    for ch in text) / len(text)
                if ascii_share < 0.2:
                    try:
                        legacy = body.decode("cp1252")
                    except UnicodeDecodeError:
                        legacy = ""
                    if legacy and sum(
                            0x20 <= ord(ch) < 0x7F
                            for ch in legacy) \
                            >= len(legacy) * 0.85 \
                            and (any(ord(ch) >= 0x80
                                     for ch in legacy)
                                 or _ascii_word_run(legacy)):
                        continue
                return text.lstrip("\ufeff")
        else:
            word = _labelled_unicode_word(
                body, plain, bom_codecs)
            if word:
                return word.lstrip("\ufeff")
    text, family = _decode_no_bom(body, salvage_truncated)
    if bom_kinds and family not in bom_kinds \
            and not _structured_shape(text):
        raise UnicodeDecodeError(
            "utf-8", raw, 0, len(raw),
            "BOM label does not match body encoding")
    return text.lstrip("\ufeff") if bom_kinds else text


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
    with _open_regular(path) as fh:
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
    with _open_regular(path) as fh:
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
    with _open_regular(path) as fh:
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


def salvage_json_array_prefix(text: str, **loads_kwargs):
    """Complete leading elements of a truncated JSON array.

    A restore/copy truncated mid-element made the whole
    memory store read corrupt: every complete row before
    the cut was quarantined with the torn tail
    (prod28-a). Parse element by element with the
    caller's hooks (duplicate-key/non-finite marking
    still applies per row) and stop at the first
    incomplete/corrupt element. Returns (elements,
    complete?) -- complete only when the closing bracket
    and nothing but whitespace follows, so callers can
    tell a salvaged prefix from a clean parse and keep
    the original preserved/noticed. Anything that is not
    an array prefix returns ([], False).
    """
    import json as _json
    decoder = _json.JSONDecoder(**loads_kwargs)
    stripped = text.lstrip(" \t\r\n\ufeff")
    if not stripped.startswith("["):
        return [], False
    pos = len(text) - len(stripped) + 1
    elements = []
    while True:
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1
        if pos >= len(text):
            return elements, False
        if text[pos] == "]":
            rest = text[pos + 1:].strip()
            return elements, not rest
        try:
            value, pos = decoder.raw_decode(text, pos)
        except (ValueError, RecursionError):
            return elements, False
        elements.append(value)
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1
        if pos < len(text) and text[pos] == ",":
            pos += 1
            continue
        if pos < len(text) and text[pos] == "]":
            rest = text[pos + 1:].strip()
            return elements, not rest
        return elements, False


def salvage_json_object_prefix(text: str, **loads_kwargs):
    """Complete leading entries of a truncated JSON object.

    Same contract as salvage_json_array_prefix for the
    object-shaped stores (routines): entries before the
    torn tail survive, the caller notices/preserves the
    original. Duplicate keys are the caller's hook
    concern at the top level -- raw_decode per value
    cannot see them, so pairs are collected and a
    duplicated key is reported in the returned set for
    the caller to drop exactly that entry, matching the
    whole-file duplicate contract. Returns (entries,
    duplicate_keys, complete?).
    """
    import json as _json
    decoder = _json.JSONDecoder(**loads_kwargs)
    stripped = text.lstrip(" \t\r\n\ufeff")
    if not stripped.startswith("{"):
        return {}, set(), False
    pos = len(text) - len(stripped) + 1
    entries = {}
    duplicates = set()
    while True:
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1
        if pos >= len(text):
            return entries, duplicates, False
        if text[pos] == "}":
            rest = text[pos + 1:].strip()
            return entries, duplicates, not rest
        try:
            key, pos = decoder.raw_decode(text, pos)
            if not isinstance(key, str):
                return entries, duplicates, False
            while pos < len(text) and text[pos] in " \t\r\n":
                pos += 1
            if pos >= len(text) or text[pos] != ":":
                return entries, duplicates, False
            pos += 1
            while pos < len(text) and text[pos] in " \t\r\n":
                pos += 1
            value, pos = decoder.raw_decode(text, pos)
        except (ValueError, RecursionError):
            return entries, duplicates, False
        if key in entries:
            duplicates.add(key)
        entries[key] = value
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1
        if pos < len(text) and text[pos] == ",":
            pos += 1
            continue
        if pos < len(text) and text[pos] == "}":
            rest = text[pos + 1:].strip()
            return entries, duplicates, not rest
        return entries, duplicates, False
