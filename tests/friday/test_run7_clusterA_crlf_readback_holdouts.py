"""Run7 cluster A: generated-file read-back vs Windows newlines.

On Windows a writer using the platform default text mode
(``Path.write_text`` / ``open("w")`` without ``newline=""``)
stores every ``\\n`` of the produced content as ``\\r\\n``.
The executor read the file back raw (``newline=""``) and
compared byte-for-byte, so ~231 actualwork holdouts whose
fake file tool writes with the default mode failed with
"created file content differs on read-back" even though the
file held exactly the produced text.

Read-back must compare modulo newline spelling (CRLF / CR /
LF are one line break) and stay exact about everything else:
changed words, trailing spaces, missing/extra line breaks
and final-newline differences still fail. ``write_text_atomic``
must store the exact text on every platform.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from friday.atomic_io import write_text_atomic
from friday.executor import (
    ExecutionContext,
    GoalExecutor,
    _same_text_modulo_newlines,
)

CONTENT = "first line\nsecond line\n\nlast line\n"


class TranslatingFileTool:
    """Simulates a Windows-default writer on any platform.

    ``spelling`` is how each ``\\n`` of the content lands on
    disk: CRLF (Windows default text mode), CR, or a mix.
    ``mutate`` optionally corrupts the stored text so the
    negative cases prove read-back is still exact.
    """

    def __init__(self, root, spelling="\r\n", mutate=None):
        self.root = root
        self.spelling = spelling
        self.mutate = mutate

    def _write(self, filename, content):
        path = self.root / str(filename).replace("\\", "/").split("/")[-1]
        stored = content.replace("\n", self.spelling)
        if self.mutate is not None:
            stored = self.mutate(stored)
        path.write_bytes(stored.encode("utf-8"))
        return NS(is_success=True, target=str(path), error="",
                  message=f"Created file: {path}",
                  evidence=NS(raw={"path": str(path)}))

    def create_file(self, filename, content=""):
        return self._write(filename, content)

    def write_file(self, filename, content=""):
        return self._write(filename, content)


def _executor(tmp_path, **tool_kw):
    return GoalExecutor(file_tool=TranslatingFileTool(tmp_path, **tool_kw))


def _ctx(content=CONTENT):
    ctx = ExecutionContext(goal="save the generated text")
    ctx.generated_content = content
    return ctx


# -- equivalence itself ---------------------------------------------------- #

@pytest.mark.parametrize("disk,content", [
    ("a\nb\n", "a\nb\n"),
    ("a\r\nb\r\n", "a\nb\n"),
    ("a\rb\r", "a\nb\n"),
    ("a\r\nb\rc\n", "a\nb\nc\n"),
    ("a\nb\n", "a\r\nb\r\n"),
    ("no breaks", "no breaks"),
    ("", ""),
])
def test_newline_spellings_are_equivalent(disk, content):
    assert _same_text_modulo_newlines(disk, content)


@pytest.mark.parametrize("disk,content", [
    ("a\r\nB\r\n", "a\nb\n"),          # changed word
    ("a \r\nb\r\n", "a\nb\n"),        # trailing space
    ("a\r\nb", "a\nb\n"),             # missing final break
    ("a\r\nb\r\n\r\n", "a\nb\n"),     # extra blank line
    ("a\r\n\r\nb\r\n", "a\nb\n"),     # extra break inside
    ("ab\r\n", "a\nb\n"),             # missing break inside
    ("a\t\r\nb\r\n", "a\nb\n"),       # tab is content
])
def test_other_differences_still_differ(disk, content):
    assert not _same_text_modulo_newlines(disk, content)


# -- create read-back ------------------------------------------------------ #

@pytest.mark.parametrize("spelling", ["\r\n", "\r", "\n"])
def test_create_accepts_translated_newlines(tmp_path, spelling):
    ex = _executor(tmp_path, spelling=spelling)
    ctx = _ctx()
    out = ex._dispatch_create_file("notes.md", None, ctx)
    assert out.startswith("Created file:"), out
    assert len(ctx.created_files) == 1
    # The file really does carry the translated spelling.
    raw = (tmp_path / "notes.md").read_bytes()
    assert raw == CONTENT.replace("\n", spelling).encode("utf-8")


def test_create_accepts_mixed_spellings(tmp_path):
    tool = TranslatingFileTool(
        tmp_path, mutate=lambda s: s.replace("\r\n", "\r", 1))
    ex = GoalExecutor(file_tool=tool)
    out = ex._dispatch_create_file("notes.txt", None, _ctx())
    assert out.startswith("Created file:"), out


@pytest.mark.parametrize("mutate", [
    lambda s: s.replace("second", "SECOND"),
    lambda s: s.replace("first line", "first line "),
    lambda s: s.rstrip("\r\n"),
    lambda s: s + "\r\n",
    lambda s: s.replace("second line", "second  line"),
])
def test_create_still_rejects_real_differences(tmp_path, mutate):
    ex = _executor(tmp_path, mutate=mutate)
    ctx = _ctx()
    out = ex._dispatch_create_file("notes.md", None, ctx)
    assert "differs on read-back" in out, out
    assert ctx.created_files == []


# -- edit read-back -------------------------------------------------------- #

def test_edit_accepts_translated_newlines(tmp_path):
    ex = _executor(tmp_path)
    ctx = _ctx()
    created = ex._dispatch_create_file("notes.md", None, ctx)
    assert created.startswith("Created file:"), created
    ctx.generated_content = "revised\ntext here\n"
    out = ex._dispatch_edit_file("notes.md", None, ctx)
    assert "differs on read-back" not in out, out
    assert (tmp_path / "notes.md").read_bytes() == \
        b"revised\r\ntext here\r\n"


def test_edit_still_rejects_real_differences(tmp_path):
    ex = _executor(tmp_path, mutate=lambda s: s.replace("revised",
                                                         "changed"))
    ctx = _ctx()
    assert ex._dispatch_create_file(
        "notes.md", None, ctx).startswith("Created file:")
    ctx.generated_content = "revised\ntext here\n"
    out = ex._dispatch_edit_file("notes.md", None, ctx)
    assert "differs on read-back" in out, out


# -- atomic writes are exact ----------------------------------------------- #

@pytest.mark.parametrize("text", [
    "a\nb\n",
    "a\r\nb\r\n",
    "a\rb\r",
    "mixed\nline\r\nendings\rhere\n",
    "no breaks",
])
def test_write_text_atomic_stores_exact_text(tmp_path, text):
    path = tmp_path / "state.txt"
    write_text_atomic(path, text)
    assert path.read_bytes() == text.encode("utf-8")
