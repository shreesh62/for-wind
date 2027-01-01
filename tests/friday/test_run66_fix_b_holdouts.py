"""Run66 fix lane B holdouts (unseen shapes).

Bounded-subprocess final-output shapes the prod22
caps test did not pin, plus the broken-junction cwd
scan:

- stderr is capped like stdout (head by default,
  tail when asked), counted whole, and stdout stays
  usable beside a spewing stderr.
- overflow_kill_chars kills the tree on either
  stream instead of waiting out the timeout, and
  the kill is reported as overflow, not timeout.
- NaN/bool caps and timeouts fall back to the
  defaults, never to a 0/1-char cap, a 1s timeout
  or an instant overflow kill; a negative cap is
  a real zero cap.
- A CRLF/CR-speaking child (the Windows shape)
  judges as LF text on both streams, including a
  CRLF split across writes and a trailing CR.
- A broken junction (Windows) or broken symlink
  inside cwd names no plant: the cwd scans do not
  read the tree as unprovable/truncated and a clean
  tool beside it still resolves.  A junction is not
  a symlink to DirEntry.is_symlink(), so the
  exemption must judge link-likeness (reparse tag),
  not symlink-ness.

Children are sys.executable -c only (no /bin/sh or
/bin/echo: absent on Windows).  Tmp fixtures only;
no PC, no voice, no sends, no secrets.
"""
from __future__ import annotations

import math
import os
import shutil
import sys

import pytest

os.environ["FRIDAY_DRY_RUN"] = "1"

PY = sys.executable


def _run(code, **kwargs):
    from friday.bounded_subprocess import run_bounded
    kwargs.setdefault("timeout_s", 15)
    return run_bounded([PY, "-c", code], **kwargs)


# -- stderr cap ----------------------------------------

def test_stderr_head_cap_counts_whole_stream():
    result = _run(
        "import sys; sys.stdout.write('ok\\n');"
        "sys.stderr.write('e' * 100000)",
        max_stderr_chars=1000)
    assert result.returncode == 0
    assert result.stdout == "ok\n"
    assert result.stderr == "e" * 1000
    assert result.stderr_total == 100000
    assert result.overflow
    assert not result.overflow_killed
    assert not result.timed_out


def test_stderr_tail_cap_keeps_the_end():
    result = _run(
        "import sys;"
        "sys.stderr.write('HEAD' + 'e' * 100000"
        " + 'TAILMARKER')",
        max_stderr_chars=1000, stderr_tail=True)
    assert result.returncode == 0
    assert len(result.stderr) == 1000
    assert result.stderr.endswith("TAILMARKER")
    assert "HEAD" not in result.stderr
    assert result.stderr_total == 100014
    assert result.overflow


def test_stderr_under_cap_is_not_overflow():
    result = _run(
        "import sys; sys.stderr.write('warn\\n')",
        max_stderr_chars=1000)
    assert result.returncode == 0
    assert result.stderr == "warn\n"
    assert result.stderr_total == 5
    assert not result.overflow


# -- overflow kill -------------------------------------

@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_overflow_kill_either_stream(stream):
    result = _run(
        "import sys, time;"
        f"sys.{stream}.write('x' * 100000);"
        f"sys.{stream}.flush(); time.sleep(30)",
        timeout_s=20, overflow_kill_chars=1000)
    assert result.overflow_killed
    assert not result.timed_out
    assert not result.kill_failed
    assert result.returncode not in (0, None)
    total = (result.stdout_total if stream == "stdout"
             else result.stderr_total)
    assert total > 1000
    # Killed on overflow, not waited out.
    assert result.elapsed_s < 10


def test_no_overflow_kill_under_threshold():
    result = _run(
        "import sys; sys.stdout.write('x' * 500)",
        overflow_kill_chars=1000)
    assert result.returncode == 0
    assert not result.overflow_killed
    assert result.stdout_total == 500


# -- NaN / bool caps -----------------------------------

def test_clean_cap_nan_bool_and_friends():
    from friday.bounded_subprocess import _clean_cap
    for bad in (float("nan"), float("inf"),
                float("-inf"), True, False, None,
                "1000", object()):
        assert _clean_cap(bad, 12345) == 12345, bad
    assert _clean_cap(0, 12345) == 0
    assert _clean_cap(-5, 12345) == 0
    assert _clean_cap(10 ** 18, 12345) == 64_000_000
    assert _clean_cap(1000.9, 12345) == 1000


def test_nan_and_bool_stdout_cap_use_default():
    for cap in (float("nan"), True, False):
        result = _run(
            "import sys; sys.stdout.write('x' * 100)",
            max_stdout_chars=cap)
        assert result.returncode == 0, cap
        # Default cap, not True==1 / False==0 / NaN.
        assert result.stdout == "x" * 100, cap
        assert not result.overflow, cap


def test_nan_and_bool_stderr_cap_use_default():
    for cap in (float("nan"), True, False):
        result = _run(
            "import sys; sys.stderr.write('e' * 100)",
            max_stderr_chars=cap)
        assert result.returncode == 0, cap
        assert result.stderr == "e" * 100, cap
        assert not result.overflow, cap


def test_nan_bool_overflow_kill_never_kills():
    for kill_at in (float("nan"), True, False,
                    float("inf")):
        result = _run(
            "import sys; sys.stdout.write('x' * 5000)",
            overflow_kill_chars=kill_at)
        assert result.returncode == 0, kill_at
        assert not result.overflow_killed, kill_at
        assert result.stdout_total == 5000, kill_at


def test_nan_and_bool_timeout_use_default():
    # NaN timeout: default, child completes.
    result = _run("print('hi')", timeout_s=float("nan"))
    assert result.returncode == 0
    assert result.stdout == "hi\n"
    assert not result.timed_out
    # Bool timeout is not 1 second: a 1.2s child
    # completes under the default.
    result = _run(
        "import time; time.sleep(1.2); print('done')",
        timeout_s=True)
    assert result.returncode == 0
    assert result.stdout == "done\n"
    assert not result.timed_out


def test_negative_cap_is_zero_not_default():
    result = _run(
        "import sys; sys.stdout.write('x' * 100);"
        "sys.stderr.write('e' * 100)",
        max_stdout_chars=-5, max_stderr_chars=-1)
    assert result.returncode == 0
    assert result.stdout == ""
    assert result.stderr == ""
    assert result.stdout_total == 100
    assert result.stderr_total == 100
    assert result.overflow


# -- CRLF child ----------------------------------------

def test_crlf_and_cr_child_judges_as_lf():
    result = _run(
        "import sys;"
        "sys.stdout.buffer.write("
        "b'one\\r\\ntwo\\rthree\\r\\n');"
        "sys.stdout.buffer.flush();"
        "sys.stderr.buffer.write(b'warn\\r\\n');"
        "sys.stderr.buffer.flush()")
    assert result.returncode == 0
    assert result.stdout == "one\ntwo\nthree\n"
    assert result.stderr == "warn\n"
    assert "\r" not in result.stdout
    assert "\r" not in result.stderr


def test_split_crlf_and_trailing_cr_child():
    # CR at the end of one write, LF starting the
    # next: one newline, not two.  A trailing lone
    # CR at EOF is one newline too.
    result = _run(
        "import sys, time;"
        "sys.stdout.buffer.write(b'one\\r');"
        "sys.stdout.buffer.flush(); time.sleep(0.3);"
        "sys.stdout.buffer.write(b'\\ntwo\\r');"
        "sys.stdout.buffer.flush()")
    assert result.returncode == 0
    assert result.stdout == "one\ntwo\n"


def test_crlf_child_counts_after_normalisation():
    # Totals/caps judge the normalised text callers
    # see: 4 CRLF lines are 8 chars, not 12.
    result = _run(
        "import sys; sys.stdout.buffer.write("
        "b'a\\r\\n' * 4); sys.stdout.buffer.flush()",
        max_stdout_chars=100)
    assert result.stdout == "a\n" * 4
    assert result.stdout_total == 8
    assert not result.overflow
    assert math.isfinite(result.elapsed_s)


# -- broken junction / symlink cwd scan ----------------

def _clean_tool_beside(tmp_path):
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    cwd.mkdir(parents=True, exist_ok=True)
    tools.mkdir(parents=True, exist_ok=True)
    suffix = ".exe" if os.name == "nt" else ""
    clean = tools / ("clean" + suffix)
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    env = {"PATH": str(tools)}
    if os.name == "nt":
        env["PATHEXT"] = ".EXE;.CMD"
    return cwd, clean, env


def _assert_scan_and_resolve_clean(cwd, clean, env,
                                   monkeypatch):
    from friday.bounded_subprocess import (
        _cwd_files, _cwd_identity_search,
        resolve_executable)
    # Neither scan reads the broken link as an
    # unprovable/truncated tree.
    _inodes, _paths, truncated, _unidentified = \
        _cwd_files(str(cwd))
    assert truncated is False
    stat = os.stat(clean)
    assert _cwd_identity_search(
        str(cwd), (stat.st_dev, stat.st_ino),
        stat.st_size, stat.st_mtime_ns,
        str(clean)) is False
    monkeypatch.chdir(cwd)
    got = resolve_executable("clean", env=env)
    assert got is not None
    assert os.path.normcase(os.path.realpath(got)) == \
        os.path.normcase(os.path.realpath(str(clean)))


def test_broken_symlink_in_cwd_scan_clean(
        tmp_path, monkeypatch):
    cwd, clean, env = _clean_tool_beside(tmp_path)
    try:
        os.symlink(tmp_path / "gone-target",
                   cwd / "brokenlink")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert not os.path.exists(cwd / "brokenlink")
    _assert_scan_and_resolve_clean(
        cwd, clean, env, monkeypatch)


@pytest.mark.skipif(os.name != "nt",
                    reason="junctions are Windows-only")
def test_broken_junction_in_cwd_scan_clean(
        tmp_path, monkeypatch):
    cwd, clean, env = _clean_tool_beside(tmp_path)
    target = tmp_path / "junction-target"
    target.mkdir()
    link = cwd / "brokenjunction"
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    except (ImportError, OSError, NotImplementedError):
        pytest.skip("junction creation unavailable")
    # Break it: the junction leaf stands, its target
    # does not.  It is link-like (reparse) but not a
    # symlink to is_symlink()/Path.is_symlink().
    shutil.rmtree(target)
    assert not os.path.exists(link)
    from friday.atomic_io import is_link_like
    assert is_link_like(link)
    _assert_scan_and_resolve_clean(
        cwd, clean, env, monkeypatch)
