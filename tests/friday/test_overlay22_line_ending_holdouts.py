"""Overlay22 line-ending ownership-proof holdouts.

PC failure shape: on Windows a text-mode write / editor re-save
turns LF into CRLF, so the on-disk bytes no longer hash to the
ledger's LF hash and a blocked-tab delete was preserved instead
of tombstoned.  Line endings alone are not a content edit;
every other byte change still is.  Unseen names/contents, disk
bytes written exactly (write_bytes) so the cases mean the same
on Linux and Windows.
"""
from __future__ import annotations

import hashlib

import pytest

from friday.human.desktop_awareness import (
    content_matches_sha256, content_sha256,
    normalize_line_endings)
from tests.friday.test_overlay20_smoke_fix_holdouts import (
    HostWindow)
from tests.friday.test_overlay21_desktop_awareness_holdouts import (
    editor_info, make, tab)


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def blocked_delete(tmp_path, disk: bytes, ledger_sha: str,
                   name="field-notes.txt"):
    host = HostWindow(title=f"{name} - Notepad")
    note = tmp_path / name
    note.write_bytes(disk)
    host.elements = [tab(host, name, selected=True,
                         closeable=False)]
    surface, _now = make(
        host, [editor_info(title=f"{name} - Notepad")],
        tmp_path)
    surface._close_tab_by_name = lambda *a, **k: False
    surface._ledger().record_file(str(note), sha256=ledger_sha)
    return surface, host, note, surface.delete_jarvis_file(
        str(note))


# ------------------------------------------- unmodified modulo
# line endings: tombstone, never tab-blocked-preserved
@pytest.mark.parametrize("disk,ledger", [
    # Exact PC shape: ledger hashed LF, disk re-saved CRLF.
    (b"alpha\r\nbeta\r\n", sha(b"alpha\nbeta\n")),
    (b"alpha\rbeta\r", sha(b"alpha\nbeta\n")),          # CR
    (b"alpha\r\nbeta\ngamma\rdelta\r\n",
     sha(b"alpha\nbeta\ngamma\ndelta\n")),              # mixed
    # Legacy ledger hashed over CRLF/CR, disk since converted.
    (b"alpha\nbeta\n", sha(b"alpha\r\nbeta\r\n")),
    (b"alpha\r\nbeta\r\n", sha(b"alpha\rbeta\r")),
    (b"alpha\rbeta\ngamma\r\n",
     sha(b"alpha\r\nbeta\r\ngamma\r\n")),
    # No trailing newline / single line / empty document.
    (b"alpha\r\nbeta", sha(b"alpha\nbeta")),
    (b"alpha", sha(b"alpha")),
    (b"", sha(b"")),
    (b"\r\n\r\n", sha(b"\n\n")),
    # Unicode + tabs survive; only the endings differ.
    ("caf\u00e9\t\u2713\r\nsecond\r\n".encode("utf-8"),
     sha("caf\u00e9\t\u2713\nsecond\n".encode("utf-8"))),
])
def test_blocked_tab_line_endings_tombstone(tmp_path, disk,
                                            ledger):
    surface, _host, note, result = blocked_delete(
        tmp_path, disk, ledger)
    assert result["reason"] == "tombstone", result
    assert note.exists()  # placeholder for session restore
    assert surface._ledger().file_entry(
        str(note))["state"] == "tombstone"


def test_crlf_tombstone_then_awareness_cleanup(tmp_path):
    surface, host, note, result = blocked_delete(
        tmp_path, b"one\r\ntwo\r\n", sha(b"one\ntwo\n"),
        name="scratch-pad.txt")
    assert result["reason"] == "tombstone"
    del surface._close_tab_by_name
    host.elements = [tab(host, "scratch-pad.txt",
                         selected=True)]
    out = surface.desktop_awareness_startup()
    assert out["stale_closed"] == 1
    assert not note.exists()


# ------------------------------------- modified content: still
# preserved byte-for-byte, however the endings look
@pytest.mark.parametrize("disk", [
    b"alpha\r\nBETA\r\n",            # word changed
    b"alpha\r\nbeta\r\ngamma\r\n",  # line added
    b"alpha\r\n",                   # line removed
    b"alpha\r\n\r\nbeta\r\n",       # extra blank line
    b"alpha \r\nbeta\r\n",          # trailing space
    b"alpha\r\nbeta",               # final newline dropped
    b"al\rpha\nbeta\n",             # CR mid-line is content
    b"alpha\nbeta\n ",              # trailing space, LF
])
def test_blocked_tab_modified_still_preserved(tmp_path, disk):
    surface, _host, note, result = blocked_delete(
        tmp_path, disk, sha(b"alpha\nbeta\n"))
    assert result["reason"] == "tab-blocked-preserved", result
    assert note.read_bytes() == disk       # untouched
    assert surface._ledger().file_entry(
        str(note))["state"] == "open"      # not tombstoned


def test_blocked_tab_no_hash_still_preserved(tmp_path):
    _surface, _host, note, result = blocked_delete(
        tmp_path, b"alpha\r\nbeta\r\n", "")
    assert result["reason"] == "tab-blocked-preserved"
    assert note.read_bytes() == b"alpha\r\nbeta\r\n"


def test_binary_content_exact_bytes_only(tmp_path):
    # NUL-bearing content: line-ending equivalence must not
    # collapse distinct binary payloads.
    _s, _h, note, result = blocked_delete(
        tmp_path, b"a\r\nb\x00c\r\n", sha(b"a\nb\x00c\n"),
        name="payload.bin")
    assert result["reason"] == "tab-blocked-preserved"
    assert note.read_bytes() == b"a\r\nb\x00c\r\n"
    # Exact binary bytes still prove unmodified.
    _s, _h, _n, result = blocked_delete(
        tmp_path, b"a\r\nb\x00c\r\n", sha(b"a\r\nb\x00c\r\n"),
        name="payload2.bin")
    assert result["reason"] == "tombstone"


# ------------------------------------------------- recording
def test_recorded_hash_is_normalised(tmp_path):
    host = HostWindow(title="memo.txt - Notepad")
    host.elements = [tab(host, "memo.txt", selected=True)]
    surface, _now = make(
        host, [editor_info(title="memo.txt - Notepad")],
        tmp_path)
    note = tmp_path / "memo.txt"
    # Created with CRLF content; editor later saves LF/mixed.
    surface._record_jarvis_file(
        str(note), "first\r\nsecond\r\n")
    entry = surface._ledger().file_entry(str(note))
    assert entry["sha256"] == sha(b"first\nsecond\n")
    note.write_bytes(b"first\nsecond\r\n")
    surface._close_tab_by_name = lambda *a, **k: False
    assert surface.delete_jarvis_file(
        str(note))["reason"] == "tombstone"


def test_write_file_crlf_content_exact(tmp_path):
    host = HostWindow(title="field.txt - Notepad")
    host.elements = [tab(host, "field.txt", selected=True)]
    surface, _now = make(
        host, [editor_info(title="field.txt - Notepad")],
        tmp_path)
    target = tmp_path / "field.txt"
    surface.write_file(str(target), "alpha\r\nbeta\r\n")
    # Written and read back exactly, endings included...
    assert target.read_bytes() == b"alpha\r\nbeta\r\n"
    # ...while the ownership hash is the normalised form.
    assert surface._ledger().file_entry(
        str(target))["sha256"] == sha(b"alpha\nbeta\n")


# ------------------------------------------------------ units
def test_normalize_and_hash_matrix():
    assert normalize_line_endings("a\r\nb\rc\n") == "a\nb\nc\n"
    assert normalize_line_endings(b"a\r\nb\rc\n") == b"a\nb\nc\n"
    assert normalize_line_endings("") == ""
    assert normalize_line_endings(b"") == b""
    # Idempotent; nothing but endings is touched.
    once = normalize_line_endings(b"a \r\n\tb\r\r\n")
    assert once == b"a \n\tb\n\n"
    assert normalize_line_endings(once) == once
    for form in ("a\nb\n", "a\r\nb\r\n", "a\rb\r",
                 "a\r\nb\n", b"a\rb\r\n"):
        assert content_sha256(form) == sha(b"a\nb\n"), form
        assert content_matches_sha256(form, sha(b"a\nb\n"))
        assert content_matches_sha256(
            form, sha(b"a\r\nb\r\n"))
    assert not content_matches_sha256(b"a\nb\n", "")
    assert not content_matches_sha256(b"a\nb\n", "x")
    assert not content_matches_sha256(
        b"a\nb \n", sha(b"a\nb\n"))
    assert content_matches_sha256(
        b"a\nb\n", sha(b"a\nb\n").upper())
