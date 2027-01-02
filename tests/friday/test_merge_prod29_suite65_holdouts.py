"""Merge prod29 + suite65: labelled BOM truth vs lying BOM.

Prod29 strips stacked/mismatched BOMs and re-sniffs the
body; suite65 made search decode strict and NUL text
binary. Merged, a correctly labelled UTF-16/32 body with
an embedded NUL (or unicode-only text with no state
syntax) must still decode by its label, while a lying
BOM over plain/cp1252 text stays undecodable and binary
under a BOM stays fail-closed.
"""
import pytest

from friday.bounded_io import decode_state_text


@pytest.mark.parametrize("codec", ["utf-16", "utf-32",
                                   "utf-16-be", "utf-32-be"])
def test_labelled_embedded_nul_decodes_by_label(codec):
    raw = "budget\x00tail".encode(codec)
    if codec.endswith("-be"):
        bom = b"\xfe\xff" if "16" in codec \
            else b"\x00\x00\xfe\xff"
        raw = bom + raw
    assert decode_state_text(
        raw, salvage_truncated=False) == "budget\x00tail"


@pytest.mark.parametrize("text", [
    "नमस्ते दुनिया",          # Devanagari, no syntax
    "नमस्ते",                 # single unicode word
    "😀😀😀 note",
])
def test_labelled_unicode_only_decodes_by_label(text):
    for codec in ("utf-16", "utf-32"):
        assert decode_state_text(
            text.encode(codec),
            salvage_truncated=False) == text


@pytest.mark.parametrize("raw", [
    b"\xff\xfe budget",                       # lying, plain
    b"\xff\xfe" + "café budget note".encode("cp1252"),
    b"\xfe\xff" + "café budget note".encode("cp1252"),
    b"\xff\xfe" + bytes(range(256)) * 2,      # binary
])
def test_lying_or_binary_bom_still_refused(raw):
    with pytest.raises(UnicodeDecodeError):
        decode_state_text(raw, salvage_truncated=False)


def test_mismatched_structured_still_salvages():
    profile = '[identity]\nuser_name = "café"\n'
    for raw in (b"\xff\xfe" + profile.encode("utf-8"),
                b"\xff\xfe" + profile.encode("cp1252")):
        assert "café" in decode_state_text(raw)
