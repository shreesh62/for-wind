"""Overlay69 holdouts: Windows-host leaks in round6 targets.

PC overlay68 failed 2 round6 tests: classify(["/bin/echo"])
gave approval on Windows (correct there: /bin is not a
Windows system dir, the test assumed POSIX), and the
corrupt-DB test overwrote DB files a live panel still had
open (Windows cannot overwrite/rename open files; POSIX
masks it).  Fixes are general: terminal argv0 trust is
decided in the target platform's flavour with system roots
from the environment, and panels/stores can close() to
release DB handles as process exit would.
"""
from __future__ import annotations

import sqlite3

import pytest

from friday.terminal import TerminalRunner


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def _win(tmp_path, **env):
    base = {"SystemRoot": r"D:\Windows",
            "ProgramFiles": r"D:\Program Files",
            "ProgramFiles(x86)": r"D:\Program Files (x86)"}
    base.update(env)
    return TerminalRunner(tmp_path, platform_name="win32",
                          environ=base)


def test_win32_posix_system_spelling_not_trusted(tmp_path):
    win = _win(tmp_path)
    for argv in [["/bin/echo", "hi"],
                 ["/usr/bin/git", "status"],
                 ["/usr/local/bin/python3", "--version"],
                 [r"\bin\echo.exe", "hi"]]:
        assert win.classify(argv).level == "approval", argv


def test_win32_system_roots_from_environ_any_drive(tmp_path):
    win = _win(tmp_path)
    assert win.classify(
        [r"D:\Windows\System32\echo.exe", "hi"]
    ).level == "safe_read"
    assert win.classify(
        [r"D:\Program Files\Git\cmd\git.exe", "status"]
    ).level == "safe_read"
    assert win.classify(
        [r"D:\Program Files (x86)\Git\cmd\git.exe", "status"]
    ).level == "safe_read"
    # Same layout on the wrong drive is not the system dir.
    assert win.classify(
        [r"C:\Windows\System32\echo.exe", "hi"]
    ).level == "approval"
    # Traversal out of a system dir loses trust.
    assert win.classify(
        [r"D:\Windows\System32\..\..\Users\x\echo.exe", "hi"]
    ).level == "approval"
    # Bare allowlisted names keep working on either platform.
    assert win.classify(["echo", "hi"]).level == "safe_read"
    assert win.classify(["git", "status"]).level == "safe_read"


def test_win32_no_environ_standard_layout_any_drive(tmp_path):
    win = TerminalRunner(tmp_path, platform_name="win32",
                         environ={})
    assert win.classify(
        [r"E:\Windows\System32\echo.exe", "hi"]
    ).level == "safe_read"
    assert win.classify(
        [r"E:\Users\x\echo.exe", "hi"]).level == "approval"


def test_posix_system_roots_and_windows_spelling(tmp_path):
    posix = TerminalRunner(tmp_path, platform_name="linux",
                           environ={})
    assert posix.classify(
        ["/bin/echo", "hi"]).level == "safe_read"
    assert posix.classify(
        ["/usr/bin/git", "status"]).level == "safe_read"
    assert posix.classify(
        ["/usr/bin/../tmp/git", "status"]).level == "approval"
    # A Windows system spelling earns nothing on POSIX.
    assert posix.classify(
        [r"C:\Windows\System32\echo.exe", "hi"]
    ).level == "approval"


def test_panel_close_releases_db_handles(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.memory.add_fact("remember this")
    db = panel.profile_dir / "memory" / "memory.db"
    conn = panel.memory._conn
    panel.close()
    panel.close()  # idempotent
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")
    # The Windows operations that failed on PC: overwrite and
    # rename the DB file after close.
    db.write_bytes(b"GARBAGE" * 200)
    db.rename(db.with_name("memory.db.moved"))
    assert (db.parent / "memory.db.moved").is_file()


def test_corrupt_notice_after_close_and_reboot(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.memory.add_fact("remember this")
    profile_dir = panel.profile_dir
    panel.close()
    (profile_dir / "memory" / "memory.db").write_bytes(
        b"GARBAGE" * 200)
    (profile_dir / "brain.db").write_bytes(b"GARBAGE" * 200)
    panel2 = PanelState(store=ProfileStore(tmp_path))
    notices = " ".join(panel2.degraded_notices)
    assert "memory.db" in notices and "corrupt" in notices
    assert "brain.db" in notices and "lost" in notices
    doctor = panel2.doctor_view()
    install = [c for c in doctor["checks"]
               if c["name"] == "install"]
    assert install and install[0]["status"] == "warn"
    panel2.close()
