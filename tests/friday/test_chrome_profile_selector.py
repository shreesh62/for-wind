"""Real-Chrome-only profile selector: discovery, primary, panel,
conversation, autoConnect, explicit dedicated fallback, refusals.

Fake Chrome User Data dirs + Local State fixtures only; no browser
is ever launched here (FRIDAY_DRY_RUN also guards the suite).
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.actions.chrome_profiles import (
    DEDICATED_LABEL,
    ChromeProfileError,
    apply_selection_to_settings,
    candidate_user_data_dirs,
    devtools_active_port,
    discover_profiles,
    find_chrome_executable,
    is_real_chrome_executable,
    make_selection,
    mask_email,
    playwright_real_chrome_kwargs,
    primary_profile,
    real_chrome_launch_args,
    resolve_profile,
    selection_from_settings,
    verify_cdp_is_real_chrome,
)
from friday.conversation.parser import parse
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)

ROOT = Path(__file__).resolve().parents[2]


def make_user_data(tmp_path: Path, *, last_used="Profile 1") -> Path:
    udd = tmp_path / "User Data"
    (udd / "Default").mkdir(parents=True)
    (udd / "Profile 1").mkdir()
    (udd / "Profile 2").mkdir()
    (udd / "Local State").write_text(json.dumps({"profile": {
        "last_used": last_used,
        "info_cache": {
            "Default": {"name": "Personal",
                        "user_name": "alex.person@example.com"},
            "Profile 1": {"name": "Work",
                          "user_name": "work@example.com"},
            "Profile 2": {"name": "Work Alt",
                          "user_name": "alt@example.com"},
        }}}), encoding="utf-8")
    return udd


@pytest.fixture()
def udd(tmp_path, monkeypatch):
    path = make_user_data(tmp_path)
    monkeypatch.setenv("JARVIS_CHROME_USER_DATA_DIR", str(path))
    monkeypatch.delenv("FRIDAY_CHROME_PROFILE", raising=False)
    monkeypatch.delenv("JARVIS_CHROME_PROFILE", raising=False)
    return path


def make_panel(tmp_path):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name="Test User",
                      autonomy_preset="balanced")
    store = ProfileStore(tmp_path / "profiles")
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


# ------------------------------------------------------------ discovery
def test_discovery_names_masked_emails_primary_first(udd):
    profiles = discover_profiles(str(udd))
    assert [p.directory for p in profiles][0] == "Profile 1"
    work = profiles[0]
    assert work.display_name == "Work" and work.is_primary
    assert work.email_masked == "w***@example.com"
    blob = json.dumps([p.to_dict() for p in profiles])
    assert "alex.person@example.com" not in blob
    assert "work@example.com" not in blob
    assert mask_email("a@b.co") == "a***@b.co"
    assert primary_profile(profiles=profiles).directory == "Profile 1"


def test_primary_defaults_to_default_without_last_used(tmp_path):
    path = make_user_data(tmp_path, last_used="")
    assert primary_profile(user_data_dir=str(path)).directory == \
        "Default"


def test_os_user_data_paths():
    win = candidate_user_data_dirs(
        "win32", {"LOCALAPPDATA": "C:/Users/x/AppData/Local"})
    assert str(win[0]).replace("\\", "/").endswith(
        "Google/Chrome/User Data")
    mac = candidate_user_data_dirs("darwin", {}, Path("/Users/x"))
    assert str(mac[0]) == ("/Users/x/Library/Application Support/"
                           "Google/Chrome")
    linux = candidate_user_data_dirs("linux", {}, Path("/home/x"))
    assert str(linux[0]) == "/home/x/.config/google-chrome"
    assert "chromium" not in str(linux[0])


def test_resolve_primary_selected_and_ambiguous(udd):
    assert resolve_profile("primary", user_data_dir=str(udd)) \
        .directory == "Profile 1"
    assert resolve_profile("Personal", user_data_dir=str(udd)) \
        .directory == "Default"
    assert resolve_profile("Profile 2", user_data_dir=str(udd)) \
        .display_name == "Work Alt"
    # Ambiguous partial ("Work" exact wins; "wor" matches two).
    assert resolve_profile("wor", user_data_dir=str(udd)) is None
    assert resolve_profile("Nope", user_data_dir=str(udd)) is None


# ------------------------------------------------------------- selection
def test_default_selection_is_primary(udd):
    sel = selection_from_settings({}, user_data_dir=str(udd))
    assert sel.mode == "primary"
    assert sel.profile_directory == "Profile 1"
    assert "Real Chrome profile" in sel.label
    assert not sel.is_dedicated_fallback


def test_selected_selection_and_settings_roundtrip(udd):
    sel = make_selection("selected", "Personal",
                         user_data_dir=str(udd))
    settings = apply_selection_to_settings({}, sel)
    assert settings["browser.chrome_profile_mode"] == "selected"
    assert settings["browser.chrome_profile_directory"] == "Default"
    again = selection_from_settings(settings, user_data_dir=str(udd))
    assert again.profile.display_name == "Personal"


def test_missing_selected_profile_refuses_never_fallback(udd):
    with pytest.raises(ChromeProfileError, match="No real Chrome profile matches"):
        make_selection("selected", "Ghost", user_data_dir=str(udd))
    with pytest.raises(ChromeProfileError, match="Refusing"):
        selection_from_settings(
            {"browser.chrome_profile_mode": "selected",
             "browser.chrome_profile_directory": "Profile 99"},
            user_data_dir=str(udd))


def test_dedicated_requires_explicit_opt_in(udd, caplog):
    with pytest.raises(ChromeProfileError, match="explicit"):
        make_selection("dedicated_fallback", user_data_dir=str(udd))
    with pytest.raises(ChromeProfileError, match="explicit"):
        selection_from_settings(
            {"browser.chrome_profile_mode": "dedicated_fallback"},
            user_data_dir=str(udd))
    with caplog.at_level(logging.WARNING):
        sel = make_selection("dedicated_fallback",
                             explicit_fallback=True,
                             user_data_dir=str(udd))
        settings = apply_selection_to_settings({}, sel)
        again = selection_from_settings(settings,
                                        user_data_dir=str(udd))
    assert again.label == DEDICATED_LABEL
    assert again.is_dedicated_fallback and again.explicit_fallback
    assert settings["browser.allow_dedicated_fallback"] is True
    assert DEDICATED_LABEL in caplog.text  # labelled in logs


# ------------------------------------------------------- executable gate
def test_chromium_executable_refused(tmp_path, monkeypatch):
    assert not is_real_chrome_executable("/usr/bin/chromium")
    assert not is_real_chrome_executable(
        r"C:\Program Files\Chromium\Application\chromium.exe")
    assert is_real_chrome_executable(
        r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    assert is_real_chrome_executable(
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    fake = tmp_path / "chromium"
    fake.write_text("x", encoding="utf-8")
    monkeypatch.setenv("JARVIS_CHROME_EXE", str(fake))
    assert find_chrome_executable() is None


def test_launch_args_and_playwright_kwargs_real_chrome(udd, tmp_path):
    sel = make_selection("selected", "Work", user_data_dir=str(udd))
    chrome = tmp_path / "chrome"
    chrome.write_text("x", encoding="utf-8")
    args = real_chrome_launch_args(str(chrome), sel,
                                   debugging_port=9222)
    assert f"--user-data-dir={udd}" in args
    assert "--profile-directory=Profile 1" in args
    kwargs = playwright_real_chrome_kwargs(sel, chrome_exe=str(chrome))
    assert kwargs["channel"] == "chrome"
    assert kwargs["executable_path"] == str(chrome)
    assert kwargs["user_data_dir"] == str(udd)
    assert kwargs["args"] == ["--profile-directory=Profile 1"]
    with pytest.raises(ChromeProfileError, match="never launches Chromium"):
        real_chrome_launch_args("/usr/bin/chromium", sel)
    with pytest.raises(ChromeProfileError, match="not found|never"):
        playwright_real_chrome_kwargs(
            sel, platform="linux", environ={}, home=tmp_path,
            which=lambda name: None)


# ------------------------------------------------------------ autoConnect
def test_devtools_active_port_autoconnect(udd):
    assert devtools_active_port(str(udd)) is None
    (udd / "DevToolsActivePort").write_text(
        "9333\n/devtools/browser/abc-123\n", encoding="utf-8")
    auto = devtools_active_port(str(udd))
    assert auto["port"] == 9333
    assert auto["endpoint"] == "http://127.0.0.1:9333"
    assert auto["source"] == "chrome_autoconnect"


def test_verify_cdp_endpoint_must_be_real_chrome():
    ok = verify_cdp_is_real_chrome(
        "http://127.0.0.1:9333",
        opener=lambda url, timeout: {
            "Browser": "Chrome/140.0.0.0",
            "User-Agent": "Mozilla/5.0 Chrome/140.0.0.0 Safari/537.36"})
    assert ok["is_real_chrome"]
    for payload in (
            {"Browser": "Chromium/140.0.0.0", "User-Agent": "Chromium"},
            {"Browser": "HeadlessChrome/140.0.0.0",
             "User-Agent": "HeadlessChrome"},
            {"Browser": "Firefox/140", "User-Agent": "Firefox"}):
        with pytest.raises(ChromeProfileError, match="Refusing"):
            verify_cdp_is_real_chrome(
                "http://127.0.0.1:9333",
                opener=lambda url, timeout, p=payload: p)
    with pytest.raises(ChromeProfileError, match="never|will not"):
        verify_cdp_is_real_chrome(
            "http://127.0.0.1:9",
            opener=lambda url, timeout: (_ for _ in ()).throw(
                OSError("refused")))


def test_launcher_autoconnect_and_refusals(udd, monkeypatch):
    from friday.actions import chrome_launcher as launcher
    (udd / "DevToolsActivePort").write_text("9333\n/devtools/x\n", encoding="utf-8")
    monkeypatch.setattr(launcher, "cdp_reachable",
                        lambda port, **k: port == 9333)
    result = launcher.ensure_chrome_debug(
        port=9222, user_data_dir=str(udd),
        verify_fn=lambda endpoint: {"is_real_chrome": True})
    assert result.ok and result.autoconnect and result.port == 9333
    assert "Work" in result.profile_label
    assert not result.used_dedicated_profile

    # Chrome running locked + no explicit fallback -> refusal.
    (udd / "DevToolsActivePort").unlink()
    monkeypatch.setattr(launcher, "cdp_reachable",
                        lambda port, **k: False)
    monkeypatch.setattr(launcher, "_find_chrome_exe",
                        lambda: "/opt/google/chrome/chrome")
    monkeypatch.setattr(launcher, "chrome_running_without_debug",
                        lambda port=9222: True)
    refused = launcher.ensure_chrome_debug(
        port=9222, user_data_dir=str(udd))
    assert not refused.ok and not refused.used_dedicated_profile
    assert "explicitly choose the dedicated" in refused.error

    # Missing Chrome -> clear refusal, no Chromium substitute.
    monkeypatch.setattr(launcher, "_find_chrome_exe", lambda: None)
    missing = launcher.ensure_chrome_debug(
        port=9222, user_data_dir=str(udd))
    assert not missing.ok and "never" in missing.error
    assert "Chromium" in missing.error


def test_launcher_dedicated_only_explicit_and_labelled(
        udd, monkeypatch, caplog):
    from friday.actions import chrome_launcher as launcher
    monkeypatch.setattr(launcher, "cdp_reachable",
                        lambda port, **k: False)
    monkeypatch.setattr(launcher, "_find_chrome_exe", lambda: None)
    # Without explicit opt-in and no Chrome, still refuses; with a
    # fake Chrome + explicit fallback it launches labelled.
    monkeypatch.setattr(launcher, "_find_chrome_exe",
                        lambda: "/opt/google/chrome/chrome")
    monkeypatch.setattr(launcher, "chrome_running_without_debug",
                        lambda port=9222: True)
    launched = {}

    class FakePopen:
        def __init__(self, args, **kwargs):
            launched["args"] = args
            monkeypatch.setattr(launcher, "cdp_reachable",
                                lambda port, **k: True)
    monkeypatch.setattr(launcher.subprocess, "Popen", FakePopen)
    with caplog.at_level(logging.WARNING):
        result = launcher.ensure_chrome_debug(
            port=9222, user_data_dir=str(udd),
            explicit_dedicated_fallback=True,
            verify_fn=lambda endpoint: {"is_real_chrome": True})
    assert result.ok and result.used_dedicated_profile
    assert result.profile_label == DEDICATED_LABEL
    assert result.to_dict()["is_dedicated_fallback"] is True
    assert DEDICATED_LABEL in caplog.text
    assert any("friday_chrome_debug" in a for a in launched["args"])


def test_browser_controller_never_fresh_chromium():
    from friday.actions.browser_controller import BrowserController
    controller = BrowserController(require_real_chrome=False)
    assert controller._require_real_chrome is True
    assert controller.connection_mode is None
    assert not controller.is_real_chrome_profile
    src = (ROOT / "friday/actions/browser_controller.py").read_text(encoding="utf-8")
    assert ".chromium.launch(" not in src
    assert 'channel="chrome"' in (
        ROOT / "friday/actions/chrome_profiles.py").read_text(encoding="utf-8")


def test_product_code_has_no_chromium_launch():
    offenders = []
    for base in ("friday", "automation"):
        for path in (ROOT / base).rglob("*.py"):
            text = path.read_text(encoding="utf-8", errors="replace")
            if ".chromium.launch(" in text:
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


# ------------------------------------------------------------ panel API
def test_panel_selector_persists_to_profile_toml(
        tmp_path, udd, monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.app import create_jarvis_api
    panel = make_panel(tmp_path)
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        view = c.get("/api/panel/chrome-profiles").json()
        assert view["selection"]["mode"] == "primary"
        assert view["profiles"][0]["email_masked"] == \
            "w***@example.com"
        assert "work@example.com" not in json.dumps(view)
        assert view["dedicated_option"]["label"] == DEDICATED_LABEL

        # Dedicated without explicit confirmation is refused.
        refused = c.post("/api/panel/chrome-profile", json={
            "mode": "dedicated_fallback"})
        assert refused.status_code == 422

        chosen = c.post("/api/panel/chrome-profile", json={
            "mode": "selected", "selection": "Personal"})
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["selection"]["profile_directory"] == \
            "Default"
        profile_view = c.get("/api/panel/profile").json()
        assert "Personal" in profile_view["chrome_profile"]["label"]

        missing = c.post("/api/panel/chrome-profile", json={
            "mode": "selected", "selection": "Ghost"})
        assert missing.status_code == 422

        dedicated = c.post("/api/panel/chrome-profile", json={
            "mode": "dedicated_fallback",
            "explicit_fallback": True})
        assert dedicated.status_code == 200
        assert dedicated.json()["selection"]["label"] == \
            DEDICATED_LABEL
    toml = (panel.profile_dir / "profile.toml").read_text(encoding="utf-8")
    assert "browser.chrome_profile_mode" in toml
    assert "dedicated_fallback" in toml
    assert "browser.allow_dedicated_fallback" in toml


def test_panel_html_has_selector_with_dedicated_label():
    html = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
    assert "Chrome profile (real Chrome only)" in html
    assert 'id="chromeProfileSelect"' in html
    assert "/api/panel/chrome-profiles" in html
    assert "explicit fallback" in html
    assert "never Chromium" in html


# ---------------------------------------------------------- conversation
@pytest.mark.parametrize("text,mode,selection", [
    ("use my Chrome profile Work", "selected", "Work"),
    ("use my Chrome profile Profile 1", "selected", "Profile 1"),
    ("switch to my Personal Chrome profile", "selected", "Personal"),
    ("use my primary Chrome profile", "primary", "primary"),
    ("use primary profile", "primary", "primary"),
    ("use the dedicated JARVIS Chrome profile",
     "dedicated_fallback", "dedicated"),
])
def test_conversation_parser_chrome_profile(text, mode, selection):
    parsed = parse(text)
    assert parsed.intent == "chrome_profile_set"
    assert parsed.slots["mode"] == mode
    assert parsed.slots["selection"] == selection


def test_conversation_set_status_and_dedicated_confirm(
        tmp_path, udd, monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    panel = make_panel(tmp_path)
    out = panel.conversation.handle("use my Chrome profile Personal")
    assert out["intent"] == "chrome_profile_set"
    assert "Personal" in out["answer"]
    assert panel.profile.settings[
        "browser.chrome_profile_directory"] == "Default"
    toml = (panel.profile_dir / "profile.toml").read_text(encoding="utf-8")
    assert "selected" in toml

    out = panel.conversation.handle("list Chrome profiles")
    assert out["intent"] == "chrome_profile_status"
    assert "w***@example.com" in out["answer"]
    assert "work@example.com" not in out["answer"]

    out = panel.conversation.handle("use my primary Chrome profile")
    assert "primary" in out["answer"].lower()
    assert panel.profile.settings[
        "browser.chrome_profile_mode"] == "primary"

    # Dedicated asks for explicit confirmation, labelled.
    out = panel.conversation.handle(
        "use the dedicated JARVIS Chrome profile")
    assert out["status"] == "confirm"
    assert "explicit fallback" in out["answer"]
    assert panel.profile.settings[
        "browser.chrome_profile_mode"] == "primary"
    out = panel.conversation.handle("yes")
    assert DEDICATED_LABEL in out["answer"]
    assert panel.profile.settings[
        "browser.chrome_profile_mode"] == "dedicated_fallback"

    out = panel.conversation.handle("use my Chrome profile Ghost")
    assert out["status"] == "refused"
