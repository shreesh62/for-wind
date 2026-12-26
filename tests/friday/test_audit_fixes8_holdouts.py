"""Audit fixes8 holdouts: signin CAPTCHA substring tiering +
surfaces NaN/inf guards.

Sign-in: bare "captcha"/"security check"/"robot" substrings
footer-badged, help-discussed or nav-labelled pages into the
human lane; real challenges (robot checkbox, challenge phrase,
captcha input, challenge URL, title interstitial, widget-only)
must still human-lane.

Surfaces: inf rect exposed fraction clamped to perfect 1.0,
inf media position manufactured advancing/end proof, inf
budget = unbounded loop, NaN settle skipped the settle rescan.
"""
from types import SimpleNamespace

NAN = float("nan")
INF = float("inf")


def _obs(text="", elements=(), url="https://www.instagram.com/",
         title="Instagram"):
    from friday.human.perception import Observation
    return Observation(surface="browser", title=title, url=url,
                       elements=tuple(elements), text=text)


def _el(label, role="button", type_=""):
    from friday.human.perception import Element
    return Element(ref=label[:8], role=role, name=label,
                   text=label, attrs={"type": type_})


PW = _el("Password", role="input", type_="password")
USER = _el("Username", role="input", type_="text")
LOGIN = _el("Log in")


def _state(observation):
    from friday.signin import detect_state, resolve_service
    return detect_state(observation, resolve_service("instagram"))


# -- signin false positives fixed ------------------------------------

def test_login_form_recaptcha_footer_badge_is_form():
    page = _obs("Log in Protected by reCAPTCHA. Privacy Terms",
                [USER, PW, LOGIN])
    assert _state(page) == "form"


def test_help_article_about_captcha_is_not_captcha():
    page = _obs("Why we use captcha and recaptcha to stop bots",
                [_el("About")], title="Help centre")
    assert _state(page) == "unknown"


def test_robotics_label_strong_signed_in():
    page = _obs("Home Search Explore Messages Profile",
                [_el("Sign out"), _el("Robotics Club", role="link")])
    assert _state(page) == "signed_in"


def test_weak_signed_in_security_check_settings():
    page = _obs("Home Settings Security check: review activity",
                [_el("Sign out")])
    assert _state(page) == "signed_in"


def test_generic_signed_in_bare_mention():
    from friday.signin import detect_state
    page = _obs("Settings Security check Captcha",
                [_el("Sign out")], url="https://bank.example/",
                title="Bank")
    assert detect_state(page, None) == "signed_in"


def test_chooser_and_oneclick_not_preempted_by_badge():
    chooser = _obs(
        "Choose an account alice@example.com "
        "Protected by reCAPTCHA Privacy",
        [_el("alice@example.com")],
        url="https://accounts.google.com/", title="Sign in")
    assert _state(chooser) == "account_chooser"
    oneclick = _obs("Continue as alice@example.com recaptcha",
                    [_el("Continue as alice@example.com")],
                    url="https://accounts.google.com/",
                    title="Sign in")
    assert _state(oneclick) == "google_oneclick"


def test_wrong_password_not_masked_by_badge():
    page = _obs("Wrong password. Protected by reCAPTCHA Privacy",
                [USER, PW, LOGIN])
    assert _state(page) == "wrong_password"


# -- signin real challenges still human-lane --------------------------

def test_robot_checkbox_strong_signed_in_still_captcha():
    page = _obs("Home Search Explore Messages Profile",
                [_el("Sign out"),
                 _el("I'm not a robot", role="input",
                     type_="checkbox")])
    assert _state(page) == "captcha"


def test_challenge_phrase_on_form_still_captcha():
    page = _obs("Log in Complete the captcha to continue",
                [USER, PW, LOGIN])
    assert _state(page) == "captcha"


def test_curly_apostrophe_robot_text_captcha():
    page = _obs("I\u2019m not a robot", [_el("Continue")])
    assert _state(page) == "captcha"


def test_captcha_input_beside_password_captcha():
    page = _obs("Log in", [USER, PW,
                           _el("Enter captcha", role="input",
                               type_="text"), LOGIN])
    assert _state(page) == "captcha"


def test_pw_plus_bare_recaptcha_still_captcha():
    # Bare marker + password field, no badge sentence: the
    # corroborated tier keeps the human lane.
    page = _obs("Log in reCAPTCHA", [USER, PW, LOGIN])
    assert _state(page) == "captcha"


def test_title_only_security_check_captcha():
    page = _obs("", [_el("Continue")], title="Security check")
    assert _state(page) == "captcha"


def test_widget_only_bare_page_captcha():
    page = _obs("reCAPTCHA", [], title="Verify")
    assert _state(page) == "captcha"


def test_captcha_url_segment_captcha():
    page = _obs("Please wait", [_el("Continue")],
                url="https://www.instagram.com/challenge/captcha/",
                title="Instagram")
    assert _state(page) == "captcha"


def test_captcha_history_url_not_captcha():
    page = _obs("The history of the captcha",
                [_el("About")],
                url="https://example.com/captcha-history",
                title="Article")
    assert _state(page) == "unknown"


# -- surfaces NaN/inf --------------------------------------------------

def test_exposed_fraction_inf_rect_not_perfect():
    from friday.human.surfaces import DesktopSurface
    assert DesktopSurface._exposed_fraction(
        (0, 0, INF, 100), [(0, 0, 50, 100)]) == 0.0
    assert DesktopSurface._exposed_fraction(
        (0, 0, 100, 100), [(0, 0, NAN, 100)]) == 0.0
    assert DesktopSurface._exposed_fraction(
        (0, 0, 100, 100), [(0, 0, 50, 100)]) == 0.5


def test_usable_and_element_rect_reject_inf():
    from friday.human.surfaces import DesktopSurface
    win = SimpleNamespace(rect=(0, 0, INF, 100))
    assert DesktopSurface._usable_rect(win) is None
    rect = SimpleNamespace(left=NAN, top=0, right=10, bottom=10)
    ctrl = SimpleNamespace(
        element_info=SimpleNamespace(rectangle=rect))
    assert DesktopSurface._element_rect(ctrl) is None
    rect2 = SimpleNamespace(left=0, top=0, right=INF, bottom=10)
    ctrl2 = SimpleNamespace(
        element_info=SimpleNamespace(rectangle=rect2))
    assert DesktopSurface._element_rect(ctrl2) is None


def test_rect_gap_nan_never_colocated():
    from friday.human.surfaces import DesktopSurface
    assert DesktopSurface._rect_gap(
        (NAN, 0, 10, 10), (0, 0, 5, 5)) == INF
    assert DesktopSurface._rect_gap(
        (0, 0, 10, 10), (20, 0, 30, 10)) == 10.0


def test_ctor_budgets_and_caps_finite():
    surface = _surface(
        open_timeout_s=INF, poll_s=NAN, spotify_budget_s=INF,
        element_cap=NAN, vision_max_calls=INF)
    assert surface._open_timeout_s == 10.0
    assert surface._poll_s == 0.12
    assert surface._spotify_budget_s == 18.0
    assert surface._element_cap == 800
    assert surface._vision_loop.max_vision_calls == 2


def test_spotify_time_left_nonfinite_expired():
    surface = _surface(clock=lambda: 100.0)
    surface._spotify_deadline_extended = INF
    assert surface._spotify_time_left(150.0) == 50.0
    assert surface._spotify_time_left(NAN) == 0.0
    assert surface._spotify_time_left(INF) == 0.0


def _surface(**kwargs):
    from friday.human.surfaces import DesktopSurface
    kwargs.setdefault("desktop_factory", lambda: None)
    kwargs.setdefault("sleeper", lambda _s: None)
    return DesktopSurface(**kwargs)


def _media(title="Song", artist="Artist", playing=True,
           position_s=None, duration_s=None):
    return SimpleNamespace(
        title=title, artist=artist, album="", playing=playing,
        position_s=position_s, duration_s=duration_s,
        source_app="spotify")


def test_version_transition_nan_duration_not_version():
    from friday.human.surfaces import DesktopSurface
    pre = _media(position_s=10.0, duration_s=NAN)
    same = _media(position_s=12.0, duration_s=NAN)
    assert DesktopSurface._version_transition_vs(
        pre, same, elapsed_s=2.0) is False
    inf_pre = _media(position_s=INF, duration_s=200.0)
    landed = _media(position_s=5.0, duration_s=200.0)
    assert DesktopSurface._version_transition_vs(
        inf_pre, landed, elapsed_s=INF) is False


def test_short_item_note_nonfinite_duration():
    from friday.human.surfaces import DesktopSurface
    assert DesktopSurface._short_item_note(
        _media(duration_s=-INF)) == ""
    note = DesktopSurface._short_item_note(_media(duration_s=30.0))
    assert note == "; short item (30s), identity change verified"


def test_verify_transport_inf_position_no_advancing_proof():
    surface = _surface()
    before = _media(playing=False, position_s=10.0,
                    duration_s=200.0)
    glitch = _media(position_s=INF, duration_s=200.0)
    audio = SimpleNamespace()
    surface._safe_now_playing = lambda *a, **k: glitch
    note = surface._verify_transport(audio, "play", before)
    assert "advancing" not in note
    assert "end of" not in note


def test_confirm_advancing_inf_position_not_proof():
    surface = _surface()
    first = _media(position_s=10.0, duration_s=200.0)
    glitch = _media(position_s=INF, duration_s=200.0)
    surface._safe_now_playing = lambda *a, **k: glitch
    surface._exact_media = lambda *a, **k: True
    assert surface._confirm_advancing(
        SimpleNamespace(), "Song by Artist", first) is None


def test_volume_brightness_nonfinite_rejected():
    import pytest
    from friday.human.surfaces import (
        SurfaceUnavailable)
    surface = _surface()
    with pytest.raises(SurfaceUnavailable, match="brightness|volume|finite|number|invalid"):
        surface.set_brightness("nan")
    with pytest.raises(SurfaceUnavailable, match="brightness|volume|finite|number|invalid"):
        surface.set_brightness("inf")
    backend = SimpleNamespace(
        volume_control=lambda *a: "ok")
    surface._audio_backend = lambda: backend
    with pytest.raises(SurfaceUnavailable, match="brightness|volume|finite|number|invalid"):
        surface.set_volume("nan")


def test_type_text_all_routes_fail_typed_not_nameerror():
    import pytest
    from friday.human.surfaces import SurfaceUnavailable
    surface = _surface()

    def boom(*a, **k):
        raise RuntimeError("route down")
    surface._win = lambda: SimpleNamespace(type_keys=boom)
    surface._send_unicode = boom
    # Second route is pywinauto keyboard: on a real Windows
    # desktop it would actually type into the foreground.
    import sys as _sys
    import types as _types
    _fake = _types.ModuleType("pywinauto")
    _fake.keyboard = SimpleNamespace(send_keys=boom)
    _old = _sys.modules.get("pywinauto")
    _sys.modules["pywinauto"] = _fake
    try:
        with pytest.raises(SurfaceUnavailable) as caught:
            surface.type_text(None, "hello")
    finally:
        if _old is None:
            _sys.modules.pop("pywinauto", None)
        else:
            _sys.modules["pywinauto"] = _old
    assert "typing failed on every route" in str(caught.value)
    assert "RuntimeError" in str(caught.value)
    return
    with pytest.raises(SurfaceUnavailable) as caught:
        surface.type_text(None, "hello")
    assert "typing failed on every route" in str(caught.value)
    assert "RuntimeError" in str(caught.value)
