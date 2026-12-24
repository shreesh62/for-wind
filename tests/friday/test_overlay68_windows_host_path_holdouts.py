"""Overlay68 holdouts: POSIX-layout discovery on a Windows host.

Overlay67 PC failure: 3 holdouts failed on the PC only
(home-in-environ, Chromium refusal, stale-dir fallback). All
three simulate the Linux layout (platform="linux", HOME named
in the environ mapping) with the fake home under the host tmp
dir. On a Windows host that home is C:\\Users\\...\\home, and
_platform_path dropped the drive letter when building the
POSIX-flavour candidate, yielding /Users/.../home/.config/
google-chrome, which does not exist on Windows: discovery
found nothing and resolve answered none. In the VM the tmp
home is POSIX, so the same tests passed.

General fix: POSIX-flavour paths preserve a Windows drive/UNC
prefix as leading segments. A real POSIX home has no drive,
so target spelling there is unchanged; a Windows home stays
the same location and remains probeable on the host that owns
it. These holdouts pin both spellings host-independently and
re-run the three failing resolve shapes with a host-native
tmp home (POSIX in the VM, Windows on the PC), so the suite
is green on either host only if discovery really works there.
Profile 1 primary and never-Chromium survive every variant.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from friday.actions.chrome_profiles import candidate_user_data_dirs
from friday.config import browser_config as bc


def _make_user_data(root: Path, profiles: dict,
                    last_used: str = "") -> Path:
    udd = root / "User Data"
    udd.mkdir(parents=True)
    info_cache = {}
    for directory, name in profiles.items():
        (udd / directory).mkdir()
        info_cache[directory] = {"name": name}
    blob = {"profile": {"info_cache": info_cache}}
    if last_used:
        blob["profile"]["last_used"] = last_used
    (udd / "Local State").write_text(json.dumps(blob),
                                     encoding="utf-8")
    return udd


def _linux_home(tmp_path: Path) -> Path:
    """Fake home with a discoverable Linux-layout Chrome."""
    home = tmp_path / "home"
    linux_udd = home / ".config" / "google-chrome"
    _make_user_data(linux_udd.parent,
                    {"Default": "Other", "Profile 1": "Owner",
                     "Profile 3": "Work"},
                    last_used="Profile 1")
    (linux_udd.parent / "User Data").rename(linux_udd)
    return home


def test_posix_candidate_preserves_windows_drive():
    # The exact overlay67 PC shape: Windows home, Linux layout.
    linux = candidate_user_data_dirs(
        "linux", {}, Path(r"C:\Users\Me"))
    assert str(linux[0]) == \
        "C:/Users/Me/.config/google-chrome"
    mac = candidate_user_data_dirs(
        "darwin", {}, Path(r"D:\Profiles\Me"))
    assert str(mac[0]) == ("D:/Profiles/Me/Library/Application "
                           "Support/Google/Chrome")
    xdg = candidate_user_data_dirs(
        "linux", {"XDG_CONFIG_HOME": r"C:\Users\Me\.cfg"},
        Path("/home/x"))
    assert str(xdg[0]) == "C:/Users/Me/.cfg/google-chrome"
    unc = candidate_user_data_dirs(
        "linux", {}, Path(r"\\server\share\Me"))
    assert str(unc[0]) == "//server/share/Me/.config/google-chrome"


def test_posix_candidate_real_posix_home_unchanged():
    # Neighbours: no drive to preserve, spelling exactly as
    # before, and never Chromium's config dir.
    linux = candidate_user_data_dirs("linux", {}, Path("/home/x"))
    assert str(linux[0]) == "/home/x/.config/google-chrome"
    assert "chromium" not in str(linux[0]).lower()
    mac = candidate_user_data_dirs("darwin", {}, Path("/Users/x"))
    assert str(mac[0]) == ("/Users/x/Library/Application Support/"
                           "Google/Chrome")


def test_home_in_environ_discovers_on_either_host(tmp_path):
    home = _linux_home(tmp_path)
    choice = bc.resolve_browser_choice(
        environ={"HOME": str(home)},
        config_dir=tmp_path / "cfg", platform="linux")
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"
    assert choice.display_name == "Owner"
    assert choice.to_dict()["never_chromium"] is True


def test_chromium_refused_discovery_wins_on_either_host(tmp_path):
    home = _linux_home(tmp_path)
    chromium = _make_user_data(
        tmp_path / "Chromium", {"Default": "Sneaky"},
        last_used="Default")
    for route in ("env", "config"):
        cfg = tmp_path / f"cfg-{route}"
        environ = {"HOME": str(home)}
        if route == "env":
            environ["JARVIS_CHROME_USER_DATA_DIR"] = str(chromium)
        else:
            bc.set_configured_user_data_dir(
                str(chromium), environ={}, config_dir=cfg)
        choice = bc.resolve_browser_choice(
            environ=environ, config_dir=cfg, platform="linux")
        assert choice.source == "primary", route
        assert choice.profile_directory == "Profile 1", route
        assert "Chromium" not in (choice.user_data_dir or ""), route


def test_stale_configured_dir_falls_back_on_either_host(tmp_path):
    home = _linux_home(tmp_path)
    cfg = tmp_path / "cfg"
    bc.set_configured_user_data_dir(
        str(tmp_path / "gone" / "User Data"), environ={},
        config_dir=cfg)
    choice = bc.resolve_browser_choice(
        environ={"HOME": str(home)}, config_dir=cfg,
        platform="linux")
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"


def test_windows_layout_home_environ_on_either_host(tmp_path):
    # Mirror image: Windows layout under a host-native tmp home
    # (USERPROFILE + LOCALAPPDATA in the mapping), Profile 1
    # primary beats last-used neighbours, Chromium refused.
    home = tmp_path / "winhome"
    udd = _make_user_data(
        home / "AppData" / "Local" / "Google" / "Chrome",
        {"Default": "Other", "Profile 1": "Owner"},
        last_used="Profile 1")
    assert udd.name == "User Data"
    environ = {"USERPROFILE": str(home),
               "LOCALAPPDATA": str(home / "AppData" / "Local")}
    choice = bc.resolve_browser_choice(
        environ=environ, config_dir=tmp_path / "cfg",
        platform="win32")
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"
    chromium = _make_user_data(
        tmp_path / "Chromium", {"Default": "Sneaky"},
        last_used="Default")
    environ["JARVIS_CHROME_USER_DATA_DIR"] = str(chromium)
    choice = bc.resolve_browser_choice(
        environ=environ, config_dir=tmp_path / "cfg2",
        platform="win32")
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"
    shutil.rmtree(chromium.parent)
