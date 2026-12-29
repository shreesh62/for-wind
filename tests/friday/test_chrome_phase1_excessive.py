"""Phase 1 excessive Chrome primary-profile regressions.

Every test here pins a defect found by adversarial probing:
ambiguous/duplicate profiles, stale selections silently switching,
traversal in Local State, symlink-to-Chromium, generic CDP ports
mislabelled as the selected profile, dedicated/real mislabelling,
remote/other-brand CDP endpoints, parser questions switching
profiles, and stealth/captcha-click instructions.
"""
from __future__ import annotations

import json
import os

import pytest

from friday.actions import chrome_profiles as cp
from friday.actions.chrome_profiles import ChromeProfileError


def _udd(tmp_path, cache, last="Default"):
    root = tmp_path / "User Data"
    for d in cache:
        if ".." not in d:
            (root / d).mkdir(parents=True, exist_ok=True)
    (root / "Local State").write_text(json.dumps(
        {"profile": {"info_cache": cache, "last_used": last}}), encoding="utf-8")
    return str(root)


@pytest.fixture()
def udd(tmp_path):
    return _udd(tmp_path, {
        "Default": {"name": "Work", "user_name": "a@example.com"},
        "Profile 1": {"name": "Work"},
        "Profile 2": {"name": "Personal"},
    })


def test_duplicate_display_name_is_ambiguous(udd):
    profs = cp.discover_profiles(udd)
    assert cp.resolve_profile("Work", profiles=profs) is None
    assert cp.resolve_profile("Personal", profiles=profs).directory \
        == "Profile 2"
    with pytest.raises(ChromeProfileError):
        cp.make_selection("selected", "Work", profiles=profs,
                          user_data_dir=udd)


def test_stale_directory_never_switches_to_name_match(udd):
    profs = cp.discover_profiles(udd)
    with pytest.raises(ChromeProfileError):
        cp.selection_from_settings(
            {"browser.chrome_profile_mode": "selected",
             "browser.chrome_profile_directory": "Profile 9",
             "browser.chrome_profile_name": "Personal"},
            profiles=profs, user_data_dir=udd)


def test_directory_identity_survives_rename(udd):
    profs = cp.discover_profiles(udd)
    sel = cp.selection_from_settings(
        {"browser.chrome_profile_mode": "selected",
         "browser.chrome_profile_directory": "Profile 2",
         "browser.chrome_profile_name": "Old Name"},
        profiles=profs, user_data_dir=udd)
    assert sel.profile_directory == "Profile 2"


def test_make_selection_contradictions_refuse(udd):
    profs = cp.discover_profiles(udd)
    for mode, text in [("primary", "Personal"), ("bogus", "primary"),
                       ("selected", ""), ("dedicated_fallback", "")]:
        with pytest.raises(ChromeProfileError):
            cp.make_selection(mode, text, profiles=profs,
                              user_data_dir=udd)


def test_local_state_traversal_and_corruption(tmp_path):
    (tmp_path / "outside").mkdir()
    root = _udd(tmp_path, {"../outside": {"name": "Evil"},
                           "Default": {"name": "Me"}},
                last="../outside")
    profs = cp.discover_profiles(root)
    assert [p.directory for p in profs] == ["Default"]
    assert profs[0].is_primary is True
    for i, content in enumerate([
            '{"profile":{"info_cache":[]}}',
            '{"profile":{"info_cache":{"Default":"oops",'
            '"Profile 1":{"name":"Ok"}}}}',
            '{"profile":"oops"}', "[]", "not json",
            '{"profile":{"info_cache":{"Default":'
            '{"name":123,"user_name":456}}}}']):
        r = tmp_path / f"c{i}"
        (r / "Default").mkdir(parents=True)
        (r / "Profile 1").mkdir()
        (r / "Local State").write_text(content, encoding="utf-8")
        found = cp.discover_profiles(str(r))  # never raises
        assert all(cp._PROFILE_DIR_RE.match(p.directory)
                   for p in found)


def test_symlink_chrome_to_chromium_refused(tmp_path):
    fake = tmp_path / "chromium"
    fake.write_text("x", encoding="utf-8")
    link = tmp_path / "chrome"
    link.symlink_to(fake)
    assert not cp.is_real_chrome_executable(str(link))
    assert cp.find_chrome_executable(
        environ={"JARVIS_CHROME_EXE": str(link)}) is None


def test_chromium_user_data_env_refused(tmp_path):
    d = tmp_path / ".config" / "chromium"
    d.mkdir(parents=True)
    assert cp.default_user_data_dir(
        environ={"JARVIS_CHROME_USER_DATA_DIR": str(d)},
        home=tmp_path) is None


def test_verify_cdp_loopback_and_brands():
    ok = {"Browser": "Chrome/130.0", "User-Agent": "Chrome/130"}
    assert cp.verify_cdp_is_real_chrome(
        "http://127.0.0.1:9222", opener=lambda u, t: ok)
    for endpoint, payload in [
            ("http://203.0.113.9:9222", ok),
            ("file:///etc", ok),
            ("https://127.0.0.1:9222", ok),
            ("http://127.0.0.1:9222",
             {"Browser": "Chrome/130", "User-Agent": "Edg/130"}),
            ("http://127.0.0.1:9222",
             {"Browser": "Chrome/130", "User-Agent": "Brave/130"}),
            ("http://127.0.0.1:9222",
             {"Browser": "Chromium/130", "User-Agent": "x"})]:
        with pytest.raises(ChromeProfileError):
            cp.verify_cdp_is_real_chrome(
                endpoint, opener=lambda u, t, p=payload: p)


def test_launch_args_validation(udd, tmp_path):
    profs = cp.discover_profiles(udd)
    sel = cp.selection_from_settings({}, profiles=profs,
                                     user_data_dir=udd)
    for port in (0, -1, 99999, "9222;evil", None, True):
        with pytest.raises(ChromeProfileError):
            cp.real_chrome_launch_args(
                "/usr/bin/google-chrome", sel, debugging_port=port)
    ded = cp.make_selection("dedicated_fallback",
                            explicit_fallback=True,
                            user_data_dir=udd)
    with pytest.raises(ChromeProfileError):
        cp.real_chrome_launch_args(
            "/usr/bin/google-chrome", ded,
            dedicated_user_data_dir=udd)  # real UDD mislabelled
    args = cp.real_chrome_launch_args(
        "/usr/bin/google-chrome", ded,
        dedicated_user_data_dir=str(tmp_path / "ded"))
    assert "--no-sync" not in args  # launcher adds it, dedicated


def test_devtools_active_port_malformed(tmp_path):
    root = tmp_path / "ud"
    root.mkdir()
    for content in ("", "abc\n", "0\n/devtools/x\n",
                    "99999\n/devtools/x\n", "9222\nevil\n",
                    "-5\n/devtools/x\n"):
        (root / "DevToolsActivePort").write_text(content, encoding="utf-8")
        assert cp.devtools_active_port(str(root)) is None
    (root / "DevToolsActivePort").write_text(
        "9222\n/devtools/browser/abc\n", encoding="utf-8")
    assert cp.devtools_active_port(str(root))["port"] == 9222


def test_generic_cdp_port_not_mislabelled(udd, monkeypatch):
    from friday.actions import chrome_launcher as launcher
    monkeypatch.setattr(launcher, "cdp_reachable",
                        lambda port=9222, **k: True)
    verify = lambda e: {"is_real_chrome": True}  # noqa: E731
    r = launcher.ensure_chrome_debug(
        port=9222, user_data_dir=udd, profile_directory="Profile 2",
        verify_fn=verify)
    assert not r.ok and "cannot be verified" in r.error
    r = launcher.ensure_chrome_debug(
        port=9222, force_dedicated=True,
        explicit_dedicated_fallback=True, verify_fn=verify)
    assert not r.ok and not r.used_dedicated_profile
    r = launcher.ensure_chrome_debug(
        port=9222, user_data_dir=udd, profile_directory="Profile 2",
        verify_fn=verify, trust_existing_cdp=True)
    assert r.ok and "Personal" in r.profile_label


def test_stale_autoconnect_falls_through(udd, monkeypatch):
    from friday.actions import chrome_launcher as launcher
    (tmp := __import__("pathlib").Path(udd) / "DevToolsActivePort")
    tmp.write_text("9333\n/devtools/browser/abc\n", encoding="utf-8")
    monkeypatch.setattr(launcher, "cdp_reachable",
                        lambda port=9222, **k: port == 9333)
    monkeypatch.setattr(launcher, "_find_chrome_exe",
                        lambda: "/opt/google/chrome/chrome")
    monkeypatch.setattr(launcher, "chrome_running_without_debug",
                        lambda port=9222: True)

    def bad(endpoint):
        raise ChromeProfileError("not chrome")
    r = launcher.ensure_chrome_debug(
        port=9222, user_data_dir=udd, verify_fn=bad)
    # Falls through to locked-profile refusal, not stale hard-fail.
    assert not r.ok and "already running" in r.error


def test_login_clone_refused(udd, monkeypatch):
    from friday.actions import chrome_launcher as launcher
    monkeypatch.setattr(launcher, "cdp_reachable",
                        lambda port=9222, **k: False)
    monkeypatch.setattr(launcher, "_find_chrome_exe",
                        lambda: "/opt/google/chrome/chrome")
    r = launcher.ensure_chrome_debug(
        port=9222, user_data_dir=udd, login_clone=True,
        explicit_dedicated_fallback=True)
    assert not r.ok and "cloning" in r.error


def test_controller_dedicated_dir_not_real(tmp_path, monkeypatch):
    from friday.actions.browser_controller import BrowserController
    ded = tmp_path / "debug"
    (ded / "Default").mkdir(parents=True)
    monkeypatch.setenv("JARVIS_CHROME_DEDICATED_PROFILE", str(ded))
    c = BrowserController(chrome_user_data_dir=str(ded),
                          profile_directory="Default",
                          dedicated_fallback_explicit=True)
    sel = c._resolve_selection()
    assert sel.is_dedicated_fallback is True
    src = open(os.path.join(
        os.path.dirname(__file__), "..", "..", "friday", "actions",
        "browser_controller.py"), encoding="utf-8").read()
    assert "navigator, 'webdriver'" not in src
    assert "__playwright" not in src


@pytest.mark.parametrize("text,intent", [
    ("what happens if I use the dedicated jarvis profile?",
     "chrome_profile_status"),
    ("should I use the dedicated jarvis profile?",
     "chrome_profile_status"),
    ("use chrome profile Work but don't switch yet",
     "chrome_profile_status"),
    ("stop using the dedicated jarvis profile",
     "chrome_profile_set"),
    ("Work wala chrome profile use karo", "chrome_profile_set"),
    ("chrome profile Work wala use karo", "chrome_profile_set"),
    ("mera Work chrome profile use karo", "chrome_profile_set"),
    ("don't use my chrome profile Work", "answer"),
    ("never use the dedicated jarvis profile", "answer"),
])
def test_parser_profile_safety(text, intent):
    from friday.conversation.parser import parse
    assert parse(text).intent == intent


def test_parser_compound_selection_clean():
    from friday.conversation.parser import parse
    p = parse("use my chrome profile Work and open gmail")
    assert p.intent == "chrome_profile_set"
    assert p.slots["selection"] == "Work"
    assert p.slots["trailing_goal"] == "open gmail"


def test_panel_summary_corrupt_not_primary():
    from friday.api.routes.panel import PanelState
    panel = PanelState.__new__(PanelState)

    class _Profile:
        settings = {"browser.chrome_profile_mode":
                    "dedicated_fallback",
                    "browser.allow_dedicated_fallback": False}
    panel.profile = _Profile()
    summary = panel.chrome_profile_summary()
    assert summary["mode"] == "unresolved"
    _Profile.settings = {"browser.chrome_profile_mode": "bogus"}
    assert panel.chrome_profile_summary()["mode"] == "unresolved"


def test_signin_plan_labels_dedicated():
    from friday.actions.chrome_profiles import DEDICATED_LABEL
    from friday.signin import plan_sign_in
    plan = plan_sign_in("gmail", profile_label=DEDICATED_LABEL)
    assert DEDICATED_LABEL in plan[0]
    assert "real Chrome profile" not in plan[0]


def test_no_captcha_click_instruction():
    root = os.path.join(os.path.dirname(__file__), "..", "..")
    src = open(os.path.join(
        root, "friday", "capabilities", "desktop_agent.py"),
        encoding="utf-8").read()
    assert "click on it to try solving" not in src


def test_hinglish_arithmetic_suffix():
    from friday.conversation.parser import parse
    p = parse("85000-22000-15000 kitna hua?")
    assert p.slots.get("answer_intent") == "arithmetic"
    assert p.slots["result"] == 48000
