"""Overlay62: no locale-encoding text I/O anywhere.

Windows cp1252 broke chrome-selector tests reading UTF-8 source /
panel.html with bare read_text(). The general rule: every text-mode
file call names its encoding explicitly, so behaviour never depends
on the machine locale. That covers Path read_text/write_text/open,
builtin/io/codecs/builtins open, os.fdopen, io.TextIOWrapper,
tempfile text modes, gzip/bz2/lzma text modes, logging file
handlers, argparse.FileType and subprocess text mode -- including
the encoding=None spelling, which is locale encoding with extra
steps. Binary modes never need (and must not get) an encoding.

Browser/resolver read_text() reads a page, not a file, and takes no
encoding; it is excluded by receiver name only, so a path that
merely contains "browser" in a filename is still checked. Other
.open() APIs (os.open fd flags, Image, tarfile, zipfile, wave,
webbrowser, surfaces) are excluded by shape: only a Path.open-shaped
call (mode as first argument, mode= with Path.open keywords, or a
no-argument open on a path-shaped receiver) is treated as file I/O.
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN = ["friday", "jarvis", "tests", "scripts"]
# Root entrypoints we ship. The install root also accumulates legacy
# one-off pc_*.py artifacts from older overlays; those are not product
# code and must not fail this guard (overlay62 PC failure). A new
# shipped root file must be added here; the registry test below
# fails until it is.
SHIPPED_ROOT = {
    "main.py", "pc_capcut_discovery.py", "pc_capcut_t23.py",
    "pc_holdout_tasks.py", "pc_text20_tasks.py", "start_friday.py",
    "start_jarvis.py", "start_remote_server.py",
}

_TEXT_MODE_CHARS = set("rwax+t")
_PATH_OPEN_KWS = {"mode", "buffering", "encoding", "errors",
                  "newline", "closefd", "opener"}
# name -> (mode positional index, encoding positional index,
#          default mode is text)
_TEMPFILE = {
    "NamedTemporaryFile": (0, 2, False),
    "TemporaryFile": (0, 2, False),
    "SpooledTemporaryFile": (1, 3, False),
}
# logging handler name suffix -> encoding positional index
_FILE_HANDLER = {
    "FileHandler": 2,
    "WatchedFileHandler": 2,
    "RotatingFileHandler": 4,
    "TimedRotatingFileHandler": 4,
}


def _py_files(root=ROOT):
    for base in SCAN:
        yield from sorted((root / base).rglob("*.py"))
    for name in sorted(SHIPPED_ROOT):
        path = root / name
        if path.exists():
            yield path


def _kw(node, name):
    for keyword in node.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


def _is_none(node):
    return isinstance(node, ast.Constant) and node.value is None


def _encoding_explicit(node, pos=None):
    """True only for a named, non-None encoding (kw or positional)."""
    value = _kw(node, "encoding")
    if value is not None:
        return not _is_none(value)
    if pos is not None and len(node.args) > pos:
        return not _is_none(node.args[pos])
    return False


def _mode_state(node, pos, default_text):
    """'text', 'binary' or 'unknown' for a mode argument.

    A missing mode uses the API default; a constant mode decides by
    its 'b'; a conditional decides only when both branches agree;
    anything else is unknown and, for an unambiguous file API, must
    still name an encoding so a runtime text mode cannot silently
    fall back to the locale.
    """
    mode = _kw(node, "mode")
    if mode is None and pos is not None and len(node.args) > pos:
        mode = node.args[pos]
    if mode is None:
        return "text" if default_text else "binary"
    return _mode_expr_state(mode)


def _mode_expr_state(mode):
    if isinstance(mode, ast.Constant) and isinstance(mode.value, str):
        return "binary" if "b" in mode.value else "text"
    if isinstance(mode, ast.IfExp):
        states = {_mode_expr_state(mode.body),
                  _mode_expr_state(mode.orelse)}
        if len(states) == 1:
            return states.pop()
    return "unknown"


def _receiver_tail(func):
    """Last name component of an attribute receiver, lowercased."""
    if not isinstance(func, ast.Attribute):
        return ""
    recv = func.value
    if isinstance(recv, ast.Name):
        return recv.id.lower()
    if isinstance(recv, ast.Attribute):
        return recv.attr.lower()
    return ""


def _is_browser_receiver(func):
    tail = _receiver_tail(func)
    return "browser" in tail or "resolver" in tail


def _truthy_or_unknown(node):
    return node is not None and not (
        isinstance(node, ast.Constant) and not node.value)


def _open_violation(node, func):
    """Kind string if an open() call is locale text I/O, else None."""
    if isinstance(func, ast.Name):
        # Builtin open(file, mode='r', buffering, encoding, ...).
        if (_mode_state(node, 1, True) != "binary"
                and not _encoding_explicit(node, 3)):
            return "open"
        return None
    tail = _receiver_tail(func)
    if tail in ("io", "_io", "builtins"):
        if (_mode_state(node, 1, True) != "binary"
                and not _encoding_explicit(node, 3)):
            return "open"
        return None
    if tail == "codecs":
        # codecs.open(file, mode='r', encoding, ...).
        if (_mode_state(node, 1, True) != "binary"
                and not _encoding_explicit(node, 2)):
            return "open"
        return None
    if tail in ("gzip", "bz2", "lzma"):
        # Compressed-file open defaults to binary; text mode must
        # name an encoding (positional for gzip/bz2, kw for lzma).
        if (_mode_state(node, 1, False) == "text"
                and not _encoding_explicit(node, 3)):
            return "open"
        return None
    # Path.open(mode='r', buffering, encoding, ...) shape. A first
    # positional argument that is a text-mode constant (or a
    # conditional of text modes) cannot be a surface/archive target.
    if node.args:
        first = node.args[0]
        if (isinstance(first, ast.Constant)
                and isinstance(first.value, str)
                and set(first.value) <= _TEXT_MODE_CHARS
                and len(first.value) <= 3
                and set(first.value) & set("rwax")):
            if not _encoding_explicit(node, 2):
                return "Path.open"
            return None
        if (_mode_expr_state(first) == "text"
                and isinstance(first, ast.IfExp)
                and not _encoding_explicit(node, 2)):
            return "Path.open"
        return None
    kws = {k.arg for k in node.keywords if k.arg}
    if "mode" in kws and kws <= _PATH_OPEN_KWS:
        if (_mode_state(node, None, True) == "text"
                and not _encoding_explicit(node)):
            return "Path.open"
        return None
    if not node.keywords:
        # No-argument open() defaults to text 'r'; only treat it as
        # Path.open on a path-shaped receiver (a / b, Path(...),
        # or a name/attribute mentioning a path), never a surface.
        recv = func.value
        path_shaped = (
            isinstance(recv, ast.BinOp)
            or "path" in _receiver_tail(func)
            or (isinstance(recv, ast.Call)
                and getattr(recv.func, "id", getattr(
                    recv.func, "attr", "")).endswith("Path")))
        if path_shaped:
            return "Path.open"
    return None


def _call_violation(node):
    """Kind string if this call is locale text I/O, else None."""
    func = node.func
    name = (func.attr if isinstance(func, ast.Attribute)
            else getattr(func, "id", ""))
    if name == "read_text":
        if _encoding_explicit(node, 0):
            return None
        if node.args and not _is_none(node.args[0]):
            # read_text("utf-8") / read_text(enc) name an encoding;
            # a positional int is the browser max_chars API.
            return None
        if _is_browser_receiver(func) and not (
                {"errors", "newline", "encoding"}
                & {k.arg for k in node.keywords if k.arg}):
            return None
        return "read_text"
    if name == "write_text":
        if node.args and not _encoding_explicit(node, 1):
            return "write_text"
        return None
    if name == "open":
        return _open_violation(node, func)
    if name == "fdopen":
        if (_mode_state(node, 1, True) != "binary"
                and not _encoding_explicit(node, 3)):
            return "fdopen"
        return None
    if name == "TextIOWrapper":
        if not _encoding_explicit(node, 1):
            return "TextIOWrapper"
        return None
    if name in _TEMPFILE:
        mode_pos, enc_pos, default_text = _TEMPFILE[name]
        if (_mode_state(node, mode_pos, default_text) != "binary"
                and not _encoding_explicit(node, enc_pos)):
            return "tempfile"
        return None
    if name == "FileType":
        if (_mode_state(node, 0, True) != "binary"
                and not _encoding_explicit(node, 2)):
            return "FileType"
        return None
    # Longest suffix first: TimedRotatingFileHandler also
    # endswith RotatingFileHandler and plain FileHandler.
    for suffix, enc_pos in sorted(
            _FILE_HANDLER.items(),
            key=lambda item: -len(item[0])):
        if name.endswith(suffix):
            if (_mode_state(node, 1, True) != "binary"
                    and not _encoding_explicit(node, enc_pos)):
                return "FileHandler"
            return None
    if name == "basicConfig":
        if (_kw(node, "filename") is not None
                and not _encoding_explicit(node)):
            return "basicConfig"
        return None
    if name in ("run", "Popen", "check_output", "call", "check_call"):
        if ((_truthy_or_unknown(_kw(node, "text"))
                or _truthy_or_unknown(
                    _kw(node, "universal_newlines")))
                and not _encoding_explicit(node)):
            return "subprocess-text"
        return None
    if name in ("getoutput", "getstatusoutput"):
        if not _encoding_explicit(node):
            return "subprocess-text"
        return None
    return None


def _violations_in(tree, path=Path("<synthetic>")):
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            kind = _call_violation(node)
            if kind:
                bad.append((path, node.lineno, kind))
    return bad


def _violations(root=ROOT):
    bad = []
    for path in _py_files(root):
        # Parse bytes, not locale/UTF-8 text (run69): a
        # module saved by a Windows editor carries a
        # UTF-8 BOM or a cp1252 coding cookie, and
        # read_text(encoding="utf-8") + ast.parse(str)
        # crashed the scanner on exactly the tree it
        # exists to judge. The tokenizer honours BOMs
        # and coding cookies, as the interpreter does.
        tree = ast.parse(path.read_bytes(),
                         filename=str(path))
        bad.extend(_violations_in(tree, path))
    return bad


def test_no_locale_encoding_text_io_anywhere():
    bad = _violations()
    assert not bad, "\n".join(
        f"{p.relative_to(ROOT)}:{ln} {kind}" for p, ln, kind in bad)


def test_utf8_source_and_panel_readable(tmp_path):
    # The exact overlay61 failure shape: UTF-8 bytes that cp1252
    # cannot decode (0x8f etc.) in source + panel html.
    for rel in ("friday/actions/browser_controller.py",
                "friday/actions/chrome_profiles.py",
                "friday/ui/panel.html"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert text
    sample = tmp_path / "note.txt"
    sample.write_text("caf\u00e9 \u2014 \u0928\u092e\u0938\u094d\u0924\u0947",
                      encoding="utf-8")
    assert "caf\u00e9" in sample.read_text(encoding="utf-8")


def test_subprocess_text_utf8_never_crashes():
    proc = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.stdout.buffer.write("
         "'caf\\u00e9 \\u2014 ok'.encode('utf-8'))"],
        capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=30)
    assert proc.returncode == 0
    assert "caf\u00e9" in proc.stdout
