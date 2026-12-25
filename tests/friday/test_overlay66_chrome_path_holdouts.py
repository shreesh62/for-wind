"""Overlay66 holdouts: Chrome OS user-data paths under simulated
hosts and LOCALAPPDATA variants (overlay65 PC failure: simulating
darwin/linux on a Windows host built host-flavour paths, so the
target layout string mismatched). Profile identity (Profile 1
primary) and never-Chromium must survive every variant."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from friday.actions.chrome_profiles import (
    candidate_user_data_dirs, default_user_data_dir,
    discover_profiles, primary_profile)


# Target-flavour paths are host-independent by construction;
# this suite running green on either host is the PC-condition
# simulation (overlay65 failed only on the Windows host).  (An
# earlier unused `host` fixture returning None was removed: it
# simulated nothing.)


def norm(path) -> str:
    return str(path).replace("\\", "/")


def test_os_paths_exact_on_either_host():
    win = candidate_user_data_dirs(
        "win32", {"LOCALAPPDATA": "C:/Users/x/AppData/Local"},
        Path("C:/Users/x"))
    assert norm(win[0]) == \
        "C:/Users/x/AppData/Local/Google/Chrome/User Data"
    mac = candidate_user_data_dirs("darwin", {}, Path("/Users/x"))
    assert str(mac[0]) == ("/Users/x/Library/Application Support/"
                           "Google/Chrome")
    linux = candidate_user_data_dirs("linux", {}, Path("/home/x"))
    assert str(linux[0]) == "/home/x/.config/google-chrome"
    assert "chromium" not in norm(linux[0]).lower()


@pytest.mark.parametrize("env", [
    {"LOCALAPPDATA": r"C:\Users\A B\AppData\Local"},
    {"LOCALAPPDATA": "C:/Users/A B/AppData/Local/"},
    {"LOCALAPPDATA": r"C:\Users\A B\AppData\Local\\"},
    {"LocalAppData": r"C:\Users\A B\AppData\Local"},
    {"localappdata": r"c:\users\a b\appdata\local"},
    {"LOCALAPPDATA": r'  "C:\Users\A B\AppData\Local"  '},
    {"LOCALAPPDATA": r"%USERPROFILE%\AppData\Local",
     "USERPROFILE": r"C:\Users\A B"},
    {"LOCALAPPDATA": r"%userprofile%\AppData\Local",
     "UserProfile": r"C:\Users\A B"},
])
def test_localappdata_variants(env):
    win = candidate_user_data_dirs(
        "win32", env, Path(r"C:\Users\SomeoneElse"))
    assert norm(win[0]).lower() == \
        "c:/users/a b/appdata/local/google/chrome/user data"
    assert "chromium" not in norm(win[0]).lower()


@pytest.mark.parametrize("env", [
    {}, {"LOCALAPPDATA": ""}, {"LOCALAPPDATA": "   "},
    {"LOCALAPPDATA": '""'},
])
def test_localappdata_missing_falls_back_home(env):
    win = candidate_user_data_dirs(
        "win32", env, Path(r"D:\Profiles\Me"))
    assert norm(win[0]) == \
        "D:/Profiles/Me/AppData/Local/Google/Chrome/User Data"
    assert len(win) == 1


def test_stale_localappdata_keeps_home_fallback_second():
    win = candidate_user_data_dirs(
        "win32", {"LOCALAPPDATA": r"E:\Redirected\Local"},
        Path(r"C:\Users\Me"))
    assert norm(win[0]).startswith("E:/Redirected/Local/")
    assert norm(win[1]) == \
        "C:/Users/Me/AppData/Local/Google/Chrome/User Data"
    # Same location via different case/separators dedupes to one.
    same = candidate_user_data_dirs(
        "win32", {"LOCALAPPDATA": "c:/users/me/appdata/local/"},
        Path(r"C:\Users\Me"))
    assert len(same) == 1


def test_unc_and_xdg_variants():
    win = candidate_user_data_dirs(
        "win32", {"LOCALAPPDATA": r"\\server\share\Local"},
        Path(r"C:\Users\Me"))
    assert norm(win[0]) == \
        "//server/share/Local/Google/Chrome/User Data"
    linux = candidate_user_data_dirs(
        "linux", {"XDG_CONFIG_HOME": "/home/x/.cfg/"},
        Path("/home/x"))
    assert str(linux[0]) == "/home/x/.cfg/google-chrome"
    empty = candidate_user_data_dirs(
        "linux", {"XDG_CONFIG_HOME": "  "}, Path("/home/x"))
    assert str(empty[0]) == "/home/x/.config/google-chrome"


def test_profile1_primary_and_chromium_refusal_survive(tmp_path):
    udd = tmp_path / "User Data"
    for name in ("Default", "Profile 1"):
        (udd / name).mkdir(parents=True)
    (udd / "Local State").write_text(json.dumps({"profile": {
        "last_used": "Profile 1",
        "info_cache": {
            "Default": {"name": "Personal",
                        "user_name": "a@example.com"},
            "Profile 1": {"name": "Main",
                          "user_name": "m@example.com"}}}}),
        encoding="utf-8")
    profiles = discover_profiles(str(udd))
    assert primary_profile(profiles=profiles).directory == \
        "Profile 1"
    # Chromium override (any case/separator) refused, falls through
    # to no candidate rather than using it.
    chrom = tmp_path / "Chromium" / "User Data"
    chrom.mkdir(parents=True)
    assert default_user_data_dir(
        "linux", {"JARVIS_CHROME_USER_DATA_DIR": str(chrom)},
        tmp_path / "nohome") is None
