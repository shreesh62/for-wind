"""Audit P1 holdouts: Chrome primary pin + confirm, repair sandbox."""
import os
import time

import pytest

from friday.actions.chrome_profiles import (
    ChromeProfile, ChromeProfileError, selection_from_settings)
from friday.conversation.parser import parse
from friday.human.desktop_routines import match_desktop_command
from friday.repair.core import _sandbox_env, default_test_runner


def _profiles():
    return [
        ChromeProfile("Profile 3", "Work", "/udd", is_primary=True),
        ChromeProfile("Profile 1", "Personal", "/udd"),
        ChromeProfile("Default", "Guest-ish", "/udd"),
    ]


def test_primary_pin_does_not_drift_to_last_used():
    # last_used says Profile 3 (Work opened last); the pin wins.
    sel = selection_from_settings(
        {"browser.chrome_profile_mode": "primary",
         "browser.chrome_profile_directory": "Profile 1"},
        profiles=_profiles())
    assert sel.profile_directory == "Profile 1"
    assert sel.mode == "primary"


def test_primary_stale_pin_refuses_not_drifts():
    with pytest.raises(ChromeProfileError):
        selection_from_settings(
            {"browser.chrome_profile_mode": "primary",
             "browser.chrome_profile_directory": "Profile 9"},
            profiles=_profiles())


def test_primary_unpinned_uses_last_used():
    sel = selection_from_settings({}, profiles=_profiles())
    assert sel.profile_directory == "Profile 3"


def test_explicit_profile_confirm_vs_pin():
    plan = match_desktop_command(
        "open chrome profile 1",
        primary_chrome_directory="Profile 1")
    assert plan.args["confirm_required"] is False
    plan = match_desktop_command(
        "open chrome profile 1",
        primary_chrome_directory="Profile 3")
    assert plan.args["confirm_required"] is True
    # No pin known: any explicit profile confirms (fail closed,
    # no hardcoded exempt directory).
    plan = match_desktop_command("open chrome profile 1")
    assert plan.args["confirm_required"] is True
    plan = match_desktop_command(
        "mera chrome profile kholo",
        primary_chrome_directory="Profile 1")
    assert plan.args["confirm_required"] is False


def test_parser_explicit_profile_consequential():
    assert parse("chrome profile 1 kholo").consequential is True
    assert parse("chrome profile 3 kholo").consequential is True
    assert parse("chrome profile 1 kholo").slots[
        "chrome_profile"] == "Profile 1"


def test_repair_sandbox_env_scrubs_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "fake-secret-value")
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-secret-2")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "fake-secret-3")
    env = _sandbox_env(tmp_path)
    assert "NVIDIA_API_KEY" not in env
    assert "OPENROUTER_API_KEY" not in env
    assert "AWS_SECRET_ACCESS_KEY" not in env
    assert env["HOME"].startswith(str(tmp_path))
    assert env["FRIDAY_DRY_RUN"] == "1"
    assert env["https_proxy"] == ""


def test_repair_runner_env_and_timeout_kills_tree(tmp_path,
                                                    monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "fake-secret-value")
    (tmp_path / "test_probe.py").write_text(
        "import os\n"
        "def test_env():\n"
        "    assert 'NVIDIA_API_KEY' not in os.environ\n"
        "    assert os.environ.get('FRIDAY_DRY_RUN') == '1'\n",
        encoding="utf-8")
    result = default_test_runner(tmp_path, ["test_probe.py"],
                                 timeout=60)
    assert result.ok, result.output

    marker = tmp_path / "sleeper-ran.txt"
    child = ("import time; time.sleep(3); "
             f"open({str(marker)!r}, 'w').write('x')")
    (tmp_path / "test_sleeper.py").write_text(
        "import subprocess, sys, time\n"
        "def test_sleep():\n"
        f"    subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        "    time.sleep(30)\n",
        encoding="utf-8")
    started = time.time()
    result = default_test_runner(tmp_path, ["test_sleeper.py"],
                                 timeout=2)
    assert result.timed_out
    assert time.time() - started < 20
    if os.name == "posix":
        time.sleep(4)
        assert not marker.exists()   # whole tree was killed
