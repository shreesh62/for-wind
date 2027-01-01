"""Suite54 lane A holdouts (unseen): the locale-encoding scanner
catches every text-I/O spelling, not just the one site that failed.

Suite54 flagged one bare write_text in prod17_c. The general audit
found the scanner also missed a read_text hidden by "browser" in a
filename and a builtin open() in default text mode, and that whole
spellings (encoding=None, builtin/io/codecs open, Path.open(mode=),
fdopen, TextIOWrapper, tempfile/compressed text modes, logging
handlers, FileType, subprocess text=flag) were unchecked. These
holdouts feed unseen source shapes through the real scanner and pin
the fixed sites explicit, while binary modes and non-file .open()
APIs stay clean.
"""
import ast
from pathlib import Path

import pytest

from tests.friday.test_overlay62_encoding_holdouts import (
    ROOT, _violations, _violations_in)


def _kinds(source):
    return [kind for _path, _line, kind
            in _violations_in(ast.parse(source))]


# -- unseen locale spellings the scanner must catch -------------

@pytest.mark.parametrize("source,kind", [
    # read_text / write_text
    ("p.read_text()", "read_text"),
    ("p.read_text(errors='replace')", "read_text"),
    ("p.read_text(newline='')", "read_text"),
    ("p.read_text(None)", "read_text"),
    ("p.read_text(encoding=None)", "read_text"),
    # "browser" in a filename is not the browser API.
    ("(root / 'browser_notes.txt').read_text()", "read_text"),
    ("Path('resolver_config.py').read_text()", "read_text"),
    ("p.write_text(data)", "write_text"),
    ("p.write_text(data, None)", "write_text"),
    ("p.write_text(data, errors='replace')", "write_text"),
    ("p.write_text(data, encoding=None)", "write_text"),
    # builtin / io / codecs / builtins open, default mode is text
    ("open(p)", "open"),
    ("open(p, 'w')", "open"),
    ("open(p, mode='a')", "open"),
    ("open(file=p)", "open"),
    ("open(p, 'r', errors='replace')", "open"),
    ("open(p, 'r', encoding=None)", "open"),
    ("open(p, mode)", "open"),
    ("io.open(p, 'w')", "open"),
    ("codecs.open(p, 'w')", "open"),
    ("codecs.open(p, 'w', None)", "open"),
    ("builtins.open(p, 'x')", "open"),
    # Path.open shapes
    ("p.open('wt')", "Path.open"),
    ("p.open('r+')", "Path.open"),
    ("p.open(mode='a')", "Path.open"),
    ("p.open('w', -1, None)", "Path.open"),
    ("p.open('w' if fresh else 'a')", "Path.open"),
    ("(root / name).open()", "Path.open"),
    ("Path(p).open()", "Path.open"),
    ("tmp_path.open()", "Path.open"),
    # fd / wrapper / tempfile / compressed text modes
    ("os.fdopen(fd)", "fdopen"),
    ("os.fdopen(fd, 'w')", "fdopen"),
    ("io.TextIOWrapper(buf)", "TextIOWrapper"),
    ("io.TextIOWrapper(buf, None)", "TextIOWrapper"),
    ("tempfile.NamedTemporaryFile('w')", "tempfile"),
    ("NamedTemporaryFile(mode='w+')", "tempfile"),
    ("SpooledTemporaryFile(1024, 'w')", "tempfile"),
    ("gzip.open(p, 'rt')", "open"),
    ("bz2.open(p, 'wt')", "open"),
    ("lzma.open(p, 'rt')", "open"),
    # logging handlers / argparse FileType default to locale text
    ("logging.FileHandler(p)", "FileHandler"),
    ("RotatingFileHandler(p, maxBytes=10)", "FileHandler"),
    ("TimedRotatingFileHandler(p, when='midnight')",
     "FileHandler"),
    ("logging.basicConfig(filename=p)", "basicConfig"),
    ("argparse.FileType('r')", "FileType"),
    ("FileType()", "FileType"),
    # subprocess text mode, incl. a runtime flag and encoding=None
    ("subprocess.run(cmd, text=True)", "subprocess-text"),
    ("subprocess.Popen(cmd, universal_newlines=True,"
     " encoding=None)", "subprocess-text"),
    ("subprocess.run(cmd, text=flag)", "subprocess-text"),
    ("subprocess.getoutput(cmd)", "subprocess-text"),
    ("subprocess.getstatusoutput(cmd)", "subprocess-text"),
])
def test_scanner_catches_unseen_locale_spellings(source, kind):
    assert _kinds(source) == [kind], source


# -- explicit encodings, binary modes, non-file APIs stay clean --

@pytest.mark.parametrize("source", [
    "p.read_text(encoding='utf-8')",
    "p.read_text('utf-8')",
    "p.read_text(enc)",
    # Browser/resolver page text is a different API.
    "browser.read_text()",
    "browser_controller.read_text(max_chars=500)",
    "self._browser.read_text()",
    "resolver.read_text()",
    "p.write_text(data, encoding='utf-8')",
    "p.write_text(data, 'utf-8')",
    "open(p, 'rb')",
    "open(p, 'wb')",
    "open(p, mode='rb')",
    "open(p, 'r', encoding='utf-8')",
    "open(p, 'r', -1, 'utf-8')",
    "io.open(p, 'rb')",
    "codecs.open(p, 'w', 'utf-8')",
    "p.open('rb')",
    "p.open('w', encoding='utf-8')",
    "p.open('w', -1, 'utf-8')",
    "part.open('ab' if existing else 'wb')",
    # Non-file .open() APIs, by shape.
    "os.open(p, os.O_RDONLY)",
    "Image.open(p)",
    "tarfile.open(p, 'w:gz')",
    "tarfile.open(fileobj=buf, mode='w')",
    "zf.open(info, 'w')",
    "wave.open(p, 'wb')",
    "webbrowser.open(url)",
    "surface.open('notepad')",
    "surface.open(target, argument='x')",
    "os.fdopen(fd, 'wb')",
    "os.fdopen(fd, 'w', encoding='utf-8')",
    "io.TextIOWrapper(buf, encoding='utf-8')",
    "tempfile.NamedTemporaryFile()",
    "tempfile.NamedTemporaryFile('wb')",
    "tempfile.NamedTemporaryFile('w', encoding='utf-8')",
    "gzip.open(p, 'rb')",
    "gzip.open(p, 'rt', encoding='utf-8')",
    "logging.FileHandler(p, encoding='utf-8')",
    "RotatingFileHandler(p, 'a', 100, 2, 'utf-8')",
    "TimedRotatingFileHandler(p, 'midnight', 1, 2, 'utf-8')",
    "logging.basicConfig(level=10)",
    "argparse.FileType('rb')",
    "argparse.FileType('r', encoding='utf-8')",
    "subprocess.run(cmd)",
    "subprocess.run(cmd, text=False)",
    "subprocess.run(cmd, text=True, encoding='utf-8')",
    "subprocess.getoutput(cmd, encoding='utf-8')",
])
def test_scanner_leaves_explicit_and_binary_clean(source):
    assert _kinds(source) == [], source


# -- the scanner walks unseen files in a tree, not known sites ---

def test_scanner_flags_unseen_files_in_tree(tmp_path):
    (tmp_path / "friday").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "friday" / "fresh_module.py").write_text(
        "def load(p):\n    return open(p).read()\n",
        encoding="utf-8")
    (tmp_path / "tests" / "test_fresh.py").write_text(
        "def test_x(tmp_path):\n"
        "    (tmp_path / 'a.txt').write_text('hi')\n",
        encoding="utf-8")
    bad = _violations(root=tmp_path)
    assert [(p.name, kind) for p, _ln, kind in bad] == [
        ("fresh_module.py", "open"),
        ("test_fresh.py", "write_text"),
    ]


def test_scanner_clean_tree_passes(tmp_path):
    (tmp_path / "friday").mkdir()
    (tmp_path / "friday" / "tidy.py").write_text(
        "def load(p):\n"
        "    return p.read_text(encoding='utf-8')\n",
        encoding="utf-8")
    assert _violations(root=tmp_path) == []


# -- fixed sites stay explicit; whole tree is clean --------------

@pytest.mark.parametrize("rel,needle", [
    ("tests/friday/test_prod17_c_holdouts.py",
     '(pkg / "cart.py").write_text('),
    ("tests/friday/test_overnight_scripts2_holdouts.py",
     '"probe_desktop_browser_live.py").read_text('),
    ("tests/friday/test_prod_e2e_d_holdouts.py",
     'open("/proc/self/status"'),
])
def test_fixed_sites_name_utf8(rel, needle):
    source = (ROOT / rel).read_text(encoding="utf-8")
    start = source.index(needle)
    call = source[start:start + 400]
    assert 'encoding="utf-8"' in call, rel


def test_whole_tree_has_no_locale_text_io():
    assert _violations() == []


# -- explicit UTF-8 round-trips what cp1252 cannot decode --------

def test_explicit_utf8_open_round_trip(tmp_path):
    sample = tmp_path / "note.txt"
    text = "caf\u00e9 \u2014 \u0928\u092e\u0938\u094d\u0924\u0947 \u2713"
    with open(sample, "w", encoding="utf-8") as handle:
        handle.write(text)
    with open(sample, encoding="utf-8") as handle:
        assert handle.read() == text
    assert Path(sample).read_text(encoding="utf-8") == text
