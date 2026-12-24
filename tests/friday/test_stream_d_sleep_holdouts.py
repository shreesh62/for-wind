"""Stream D sleep holdouts (VM): DM quoted parse, thread URL escaping,
Guest/System never primary, Chromium path segment refused."""
import json

from friday.actions.chrome_profiles import (
    discover_profiles, is_real_chrome_executable, resolve_profile)
from friday.human.fast_dm import instagram_thread_url, parse_dm_command


def test_quoted_dm_message_with_to_inside():
    plan = parse_dm_command(
        "send 'meet at 5 to discuss' to alice on whatsapp")
    assert plan is not None
    assert plan.recipient == "alice"
    assert plan.message == "meet at 5 to discuss"
    plan2 = parse_dm_command(
        'send "go to bed" to bob on instagram')
    assert plan2.recipient == "bob" and plan2.message == "go to bed"
    # Unquoted shape still parses as before.
    plan3 = parse_dm_command("send hi there to alice on whatsapp")
    assert plan3.recipient == "alice" and plan3.message == "hi there"


def test_thread_url_escapes_path_segments():
    # Non-handle characters are refused, never linked.
    assert instagram_thread_url("@a/b?x=1") == ""
    assert instagram_thread_url("alice.smith") == \
        "https://www.instagram.com/direct/t/alice.smith/"


def _udd(tmp_path, last_used, dirs):
    for d in dirs:
        (tmp_path / d).mkdir()
    (tmp_path / "Local State").write_text(json.dumps(
        {"profile": {"last_used": last_used, "info_cache": {
            d: {"name": d} for d in dirs}}}), encoding="utf-8")
    return str(tmp_path)


def test_guest_system_never_primary_or_selected(tmp_path):
    udd = _udd(tmp_path, "Guest Profile",
               ["Default", "Profile 1", "Guest Profile",
                "System Profile"])
    profs = discover_profiles(user_data_dir=udd)
    assert [p.directory for p in profs] == ["Default", "Profile 1"]
    assert profs[0].is_primary
    assert resolve_profile("Guest Profile", profiles=profs) is None
    assert resolve_profile("primary", profiles=profs).directory \
        == "Default"


def test_only_guest_system_discovers_nothing(tmp_path):
    udd = _udd(tmp_path, "", ["Guest Profile", "System Profile"])
    assert discover_profiles(user_data_dir=udd) == []


def test_profile1_last_used_stays_primary(tmp_path):
    udd = _udd(tmp_path, "Profile 1",
               ["Default", "Profile 1", "Guest Profile"])
    profs = discover_profiles(user_data_dir=udd)
    assert profs[0].directory == "Profile 1" and profs[0].is_primary


def test_chromium_path_segment_refused():
    assert not is_real_chrome_executable(
        r"C:\Users\x\AppData\Local\Chromium\Application\chrome.exe")
    assert not is_real_chrome_executable("/opt/chromium/chrome")
    assert is_real_chrome_executable(
        r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    assert is_real_chrome_executable("/usr/bin/google-chrome")
