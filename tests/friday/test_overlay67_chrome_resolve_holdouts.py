"""Overlay67 holdouts: Chrome resolve with a real profile present.

Overlay66 PC failure: test_none_when_unset_and_no_dedicated
asserted source="none" with nothing configured, but on a PC
where a real Chrome profile is discoverable the correct answer
is the primary profile. The test had not isolated discovery
(no user-data-dir env, host home leaked in), so it passed in
the VM (no Chrome) and failed on the PC.

These holdouts simulate the PC condition generally: a real,
discoverable Chrome User Data dir with several profiles, env
isolation via an explicit environ mapping (host process env
polluted with opposite values), configured-but-missing refusal,
settings-selected Profile 1 beating last-used, and Chromium
dirs refused on every configured route. No profile name,
directory ordering or host path is hard-coded in production.
"""

from __future__ import annotations

import json
from pathlib import Path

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


def _pc_like(tmp_path: Path) -> Path:
    """Real discoverable Chrome: Profile 1 is last-used/primary."""
    return _make_user_data(
        tmp_path / "chrome",
        {"Default": "Other", "Profile 1": "Owner",
         "Profile 3": "Work"},
        last_used="Profile 1")


def test_unset_with_discoverable_primary_is_primary(tmp_path):
    udd = _pc_like(tmp_path)
    choice = bc.resolve_browser_choice(
        use_dedicated_if_unset=False,
        environ={"JARVIS_CHROME_USER_DATA_DIR": str(udd)},
        config_dir=tmp_path / "cfg", home=tmp_path)
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"
    assert choice.display_name == "Owner"
    assert choice.is_dedicated_fallback is False
    assert choice.to_dict()["never_chromium"] is True


def test_unset_without_discoverable_is_none_not_dedicated(tmp_path):
    choice = bc.resolve_browser_choice(
        use_dedicated_if_unset=False,
        environ={"JARVIS_CHROME_USER_DATA_DIR":
                 str(tmp_path / "no-chrome")},
        config_dir=tmp_path / "cfg", home=tmp_path)
    assert choice.source == "none"
    assert choice.profile_directory is None
    assert choice.is_dedicated_fallback is False
    # Explicit opt-in is the only way to get the dedicated lane.
    explicit = bc.resolve_browser_choice(
        explicit_dedicated_fallback=True,
        environ={"JARVIS_CHROME_USER_DATA_DIR":
                 str(tmp_path / "no-chrome")},
        config_dir=tmp_path / "cfg", home=tmp_path)
    assert explicit.source == "dedicated"
    assert explicit.is_dedicated_fallback is True


def test_explicit_dedicated_never_beats_discoverable_primary(tmp_path):
    udd = _pc_like(tmp_path)
    choice = bc.resolve_browser_choice(
        explicit_dedicated_fallback=True,
        environ={"JARVIS_CHROME_USER_DATA_DIR": str(udd)},
        config_dir=tmp_path / "cfg", home=tmp_path)
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"


def test_environ_mapping_isolates_host_process_env(tmp_path,
                                                    monkeypatch):
    # Pollute the host env with the opposite of the mapping:
    # resolution must follow the mapping only.
    udd = _pc_like(tmp_path)
    monkeypatch.setenv("JARVIS_CHROME_PROFILE", "Work")
    monkeypatch.setenv("FRIDAY_CHROME_PROFILE", "Other")
    monkeypatch.setenv("JARVIS_CHROME_USER_DATA_DIR",
                       str(tmp_path / "no-chrome"))
    monkeypatch.setenv("FRIDAY_CONFIG_DIR", str(tmp_path / "hostcfg"))
    choice = bc.resolve_browser_choice(
        environ={"JARVIS_CHROME_USER_DATA_DIR": str(udd)},
        config_dir=tmp_path / "cfg", home=tmp_path)
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"
    # And the reverse: mapping says nothing configured/discoverable
    # while the host env points at a real profile.
    monkeypatch.setenv("JARVIS_CHROME_USER_DATA_DIR", str(udd))
    monkeypatch.delenv("JARVIS_CHROME_PROFILE")
    monkeypatch.delenv("FRIDAY_CHROME_PROFILE")
    choice = bc.resolve_browser_choice(
        environ={}, config_dir=tmp_path / "cfg2", home=tmp_path)
    assert choice.source == "none"


def test_home_in_environ_mapping_isolates_discovery(tmp_path):
    # No user-data-dir override at all: discovery follows the
    # HOME named in the mapping, like a real PC home directory.
    home = tmp_path / "home"
    udd = home / ".config" / "google-chrome"
    _make_user_data(udd.parent, {"Profile 1": "Owner"},
                    last_used="Profile 1")
    # _make_user_data created "User Data"; move it into place.
    (udd.parent / "User Data").rename(udd)
    choice = bc.resolve_browser_choice(
        environ={"HOME": str(home)},
        config_dir=tmp_path / "cfg", platform="linux")
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"


def test_configured_missing_profile_refuses_substitute(tmp_path):
    udd = _pc_like(tmp_path)
    choice = bc.resolve_browser_choice(
        environ={"JARVIS_CHROME_USER_DATA_DIR": str(udd),
                 "JARVIS_CHROME_PROFILE": "No Such Person"},
        config_dir=tmp_path / "cfg", home=tmp_path)
    assert choice.source == "none"
    assert "refusing to substitute" in choice.label
    assert choice.is_dedicated_fallback is False


def test_jarvis_env_profile_beats_friday_env(tmp_path):
    udd = _pc_like(tmp_path)
    choice = bc.resolve_browser_choice(
        environ={"JARVIS_CHROME_USER_DATA_DIR": str(udd),
                 "JARVIS_CHROME_PROFILE": "Profile 1",
                 "FRIDAY_CHROME_PROFILE": "Work"},
        config_dir=tmp_path / "cfg", home=tmp_path)
    assert choice.profile_directory == "Profile 1"
    assert choice.source == "primary"


def test_settings_selected_profile1_beats_last_used(tmp_path):
    # Settings chose Profile 1 while Chrome last opened Profile 3:
    # the saved selection is the identity, last-used is not.
    udd = _make_user_data(
        tmp_path / "chrome",
        {"Default": "Other", "Profile 1": "Owner",
         "Profile 3": "Work"},
        last_used="Profile 3")
    settings = {
        "browser.chrome_profile_mode": "selected",
        "browser.chrome_profile_directory": "Profile 1",
        "browser.chrome_profile_name": "Owner",
        "browser.allow_dedicated_fallback": False,
    }
    choice = bc.resolve_browser_choice(
        settings=settings,
        environ={"JARVIS_CHROME_USER_DATA_DIR": str(udd)},
        config_dir=tmp_path / "cfg", home=tmp_path)
    assert choice.source == "selected"
    assert choice.profile_directory == "Profile 1"
    assert choice.is_dedicated_fallback is False


def test_chromium_dir_refused_on_env_and_config_routes(tmp_path):
    real = _pc_like(tmp_path)
    chromium = _make_user_data(
        tmp_path / "Chromium", {"Default": "Sneaky"},
        last_used="Default")
    # Env route: Chromium override refused, real discovery wins
    # via HOME. (Linux layout under the fake home.)
    home = tmp_path / "home"
    linux_udd = home / ".config" / "google-chrome"
    linux_udd.parent.mkdir(parents=True)
    import shutil
    shutil.copytree(real, linux_udd)
    choice = bc.resolve_browser_choice(
        environ={"JARVIS_CHROME_USER_DATA_DIR": str(chromium),
                 "HOME": str(home)},
        config_dir=tmp_path / "cfg", platform="linux")
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"
    assert choice.user_data_dir == str(linux_udd)
    # Config-file route: same refusal, never the Chromium profile.
    cfg = tmp_path / "cfg2"
    bc.set_configured_user_data_dir(str(chromium), environ={},
                                    config_dir=cfg)
    choice = bc.resolve_browser_choice(
        environ={"HOME": str(home)}, config_dir=cfg,
        platform="linux")
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"


def test_stale_configured_dir_falls_back_to_discovery(tmp_path):
    home = tmp_path / "home"
    linux_udd = home / ".config" / "google-chrome"
    _make_user_data(linux_udd.parent, {"Profile 1": "Owner"},
                    last_used="Profile 1")
    (linux_udd.parent / "User Data").rename(linux_udd)
    cfg = tmp_path / "cfg"
    bc.set_configured_user_data_dir(
        str(tmp_path / "gone" / "User Data"), environ={},
        config_dir=cfg)
    choice = bc.resolve_browser_choice(
        environ={"HOME": str(home)}, config_dir=cfg,
        platform="linux")
    assert choice.source == "primary"
    assert choice.profile_directory == "Profile 1"
