"""Suite65 fix lane B holdouts (unseen).

Locale-IO: the 21 bare read_text/write_text sites in
prod28_a now name UTF-8, and the scanner still catches
the same shapes in a fresh tree (not weakened to pass).

Search honesty: content search must account for every
byte. The state decoder's truncated-final-unit salvage
turned a lying BOM (UTF-16 BOM over plain ASCII) into
plausible CJK text counted as examined, so
skipped/complete lied. Search now decodes strictly:
lying/truncated BOMs and control-laden text in any
codec are undecodable, NUL text is binary, a needle in
the salvageable prefix of a truncated file does not
match, and every valid Windows/ANSI encoding still
matches. State-file salvage itself is unchanged.
"""
import ast

import pytest

from friday.bounded_io import decode_state_text
from friday.human.file_ops import search_files
from tests.friday.test_overlay62_encoding_holdouts import (
    ROOT, _violations, _violations_in)


def _docs(tmp_path, files):
    docs = tmp_path / "Documents"
    docs.mkdir()
    for name, data in files.items():
        (docs / name).write_bytes(data)
    return tmp_path


def _search(tmp_path, files, query="budget", **kw):
    home = _docs(tmp_path, files)
    return search_files("Documents", query, home=home,
                        mode="content", **kw)


# -- locale-IO: fixed sites explicit, scanner unweakened -----

def test_prod28_sites_all_name_utf8():
    rel = "tests/friday/test_prod28_a_holdouts.py"
    source = (ROOT / rel).read_text(encoding="utf-8")
    calls = [node for node in ast.walk(ast.parse(source))
             if isinstance(node, ast.Call)
             and isinstance(node.func, ast.Attribute)
             and node.func.attr in ("read_text", "write_text")]
    assert len(calls) >= 21
    for call in calls:
        keywords = {kw.arg: kw.value
                    for kw in call.keywords}
        assert "encoding" in keywords, call.lineno
        assert ast.literal_eval(
            keywords["encoding"]) == "utf-8", call.lineno


def test_scanner_still_catches_prod28_shapes(tmp_path):
    pkg = tmp_path / "friday"
    pkg.mkdir()
    (pkg / "fresh.py").write_text(
        "def load(p, data):\n"
        "    p.write_text(data)\n"
        "    return p.read_text(errors='replace')\n",
        encoding="utf-8")
    kinds = [kind for _path, _line, kind
             in _violations(root=tmp_path)]
    assert kinds == ["write_text", "read_text"]
    assert _violations_in(ast.parse(
        "p.read_text(encoding='utf-8')")) == []


# -- lying / truncated BOMs stay undecodable ------------------

@pytest.mark.parametrize("raw", [
    b"\xff\xfe budget",                 # UTF-16LE BOM, ASCII
    b"\xfe\xff budget",                 # UTF-16BE BOM, ASCII
    "budget note".encode("utf-32")[:-1],        # cut unit
    b"\x00\x00\xfe\xff" + "budget note".encode(
        "utf-32-be")[:-2],                      # cut unit
    b"\xef\xbb\xbfbudget caf\xc3",      # cut UTF-8 sequence
    b"\xff\xfe" + "budget ".encode("utf-16-le")
    + b"\x00\xd8x\x00",                 # unpaired surrogate
    "budget note".encode("utf-16")[:-1],        # cut unit
])
def test_lying_or_truncated_bom_undecodable(tmp_path, raw):
    out = _search(tmp_path, {"note.txt": raw})
    assert out["matches"] == [], out
    assert out["skipped"]["undecodable"] == 1, out
    assert out["skipped"]["binary"] == 0, out
    assert out["complete"] is False
    assert out["scanned"] == 1


def test_needle_in_salvageable_prefix_does_not_match(tmp_path):
    # The complete prefix contains the needle, but the file
    # was not fully examined: no match may be claimed.
    out = _search(tmp_path, {
        "a.txt": "budget note".encode("utf-16")[:-1],
        "b.txt": b"\xef\xbb\xbfbudget caf\xc3",
    })
    assert out["matches"] == [], out
    assert out["skipped"]["undecodable"] == 2, out
    assert out["complete"] is False


def test_bomless_truncated_unicode_heavy_not_examined(tmp_path):
    text = '{"budget": "' + "नमस्ते दुनिया " * 4 + '"}'
    out = _search(tmp_path, {
        "note.txt": text.encode("utf-16-le")[:-1]})
    assert out["matches"] == [], out
    assert out["complete"] is False
    skipped = out["skipped"]
    assert skipped["binary"] + skipped["undecodable"] == 1


# -- valid encodings still match ------------------------------

def test_valid_windows_and_ansi_encodings_match(tmp_path):
    out = _search(tmp_path, {
        "le16.txt": "budget le16\r\n".encode("utf-16"),
        "be16.txt": b"\xfe\xff" + "budget be16\r\n".encode(
            "utf-16-be"),
        "le32.txt": "budget le32\r\n".encode("utf-32"),
        "be32.txt": b"\x00\x00\xfe\xff" + (
            "budget be32\r\n".encode("utf-32-be")),
        "bom8.txt": b"\xef\xbb\xbfbudget bom8\r\n",
        "bare16.txt": "budget bare16\r\n".encode("utf-16-le"),
        "ansi.txt": "caf\u00e9 budget \u201cok\u201d\r\n"
                    .encode("cp1252"),
        "plain.txt": b"budget\tplain\r\nsecond line\n",
    })
    names = sorted(m["path"].rsplit("/", 1)[-1]
                   for m in out["matches"])
    assert names == ["ansi.txt", "bare16.txt", "be16.txt",
                     "be32.txt", "bom8.txt", "le16.txt",
                     "le32.txt", "plain.txt"], out
    assert out["complete"] is True, out
    assert not any(out["skipped"].values()), out


def test_empty_and_bom_only_files_are_examined(tmp_path):
    out = _search(tmp_path, {
        "empty.txt": b"",
        "bom16.txt": b"\xff\xfe",
        "bom8.txt": b"\xef\xbb\xbf",
    })
    assert out["matches"] == []
    assert out["scanned"] == 3
    assert out["complete"] is True, out


# -- controls / binary / undefined slots ----------------------

@pytest.mark.parametrize("raw", [
    b"budget \x01\x02",
    b"budget \x7f",
    "budget \x1b[31mred".encode("utf-16"),
    b"\xef\xbb\xbfbudget \x1b[31mred",
    "budget \u009f".encode("utf-8"),
    b"budget \x81 note",        # undefined cp1252 slot
])
def test_control_or_undefined_text_undecodable(tmp_path, raw):
    out = _search(tmp_path, {"note.txt": raw})
    assert out["matches"] == [], out
    assert out["skipped"]["undecodable"] == 1, out
    assert out["complete"] is False


@pytest.mark.parametrize("raw", [
    b"\x00\x01budget\x00",
    "budget\x00tail".encode("utf-16"),
    "budget\x00tail".encode("utf-32"),
])
def test_nul_text_is_binary(tmp_path, raw):
    out = _search(tmp_path, {"note.dat": raw})
    assert out["matches"] == [], out
    assert out["skipped"]["binary"] == 1, out
    assert out["complete"] is False


def test_mixed_folder_counts_exact(tmp_path):
    out = _search(tmp_path, {
        "good.txt": b"budget good\n",
        "bin.dat": b"\x00budget\x00",
        "lying.txt": b"\xff\xfe budget",
        "ctrl.txt": b"budget \x01",
        "big.txt": b"budget " + b"x" * 5000,
    }, max_content_bytes=1000)
    assert [m["path"].rsplit("/", 1)[-1]
            for m in out["matches"]] == ["good.txt"], out
    assert out["scanned"] == 5
    assert out["skipped"]["binary"] == 1
    assert out["skipped"]["undecodable"] == 2
    assert out["skipped"]["too_large"] == 1
    assert out["complete"] is False


# -- state salvage unchanged; strict mode opt-in --------------

def test_state_salvage_default_unchanged_strict_opt_in():
    raw8 = b'{"a": 1}\xe0\xa4'
    assert decode_state_text(raw8) == '{"a": 1}'
    with pytest.raises(UnicodeDecodeError):
        decode_state_text(raw8, salvage_truncated=False)
    raw16 = '{"a": 1}'.encode("utf-16")[:-1]
    assert decode_state_text(raw16) == '{"a": 1'
    with pytest.raises(UnicodeDecodeError):
        decode_state_text(raw16, salvage_truncated=False)
    # Complete files decode identically either way.
    for raw in (b"plain", "caf\u00e9".encode("utf-16"),
                "caf\u00e9".encode("utf-32")):
        assert decode_state_text(
            raw, salvage_truncated=False) == \
            decode_state_text(raw)
