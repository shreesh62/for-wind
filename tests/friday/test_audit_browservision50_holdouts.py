"""Audit-fixes50 browservision holdouts (VM-only, fakes/static).

New residuals in browser_unknown / perception / browser_config:
contradictory verdicts, secret redaction shapes, ambiguous/truncated
identity, fingerprint/state-hash trust, strict flags, OCR language
injection, wrong-monitor/region honesty.
"""
from types import SimpleNamespace as NS

SECRET = "SECRETXYZ50"


# --- browser_unknown -------------------------------------------------------

def test_bounded_note_encoded_and_schemeless_and_backslash():
    from friday.browser_unknown import _bounded_note
    for raw in (
        f"https://h.example/p%3bjsessionid%3d{SECRET}",
        f"example.com/p?x={SECRET}",
        f"https:\\\\user:{SECRET}@h.example/p",
        f"https://h.example/p;auth_token={SECRET}",
    ):
        assert SECRET not in _bounded_note(raw), raw


def test_result_notes_timed_out_cancelled_codes_approval():
    from friday.browser_unknown import result_notes, landed_unknown
    for extra in ({"timed_out": True}, {"cancelled": True},
                  {"error_code": 500}, {"exit_code": 1},
                  {"needs_approval": True}, {"http_status": 503},
                  {"returncode": "1"}):
        result = {"ok": True, **extra}
        assert result_notes(result), extra
        assert landed_unknown(result) is True, extra
    assert result_notes({"ok": True, "error_code": 0,
                         "exit_code": 0, "http_status": 200}) == []


def test_measured_viewport_measured_fallback_timed_out():
    from friday.browser_unknown import measured_viewport
    for extra in ({"measured": False}, {"fallback": True},
                  {"fabricated": True}, {"timed_out": True},
                  {"error_code": 1}):
        w, h, err = measured_viewport(
            {"width": 800, "height": 600, **extra})
        assert (w, h) == (None, None) and err, extra
    assert measured_viewport(
        {"width": 800, "height": 600, "measured": True}) == (800, 600, None)


def test_nonempty_beside_last_error_is_partial():
    from friday.browser_unknown import list_unknown, screenshot_unknown
    obj = NS(last_error="enumeration truncated")
    assert list_unknown(obj, [object()], "tabs")
    assert screenshot_unknown(obj, b"img")
    assert list_unknown(NS(last_error=""), [1], "tabs") is None


def test_landed_unknown_success_only_spelling():
    from friday.browser_unknown import landed_unknown
    assert landed_unknown(
        {"success": True, "settle_error": "x"}) is True
    # Pinned: explicit ok:false failure is not landed-unknown.
    assert landed_unknown(
        {"ok": False, "success": True, "settle_error": "x"}) is False


# --- perception/types ------------------------------------------------------

def test_types_nonstring_text_not_repr_leak_and_bbox_source():
    from friday.perception.types import (
        BoundingBox, BrowserElement, UIElement)
    el = UIElement(text={"password": SECRET}, control_type="button",
                   bbox="junk", source="browser")
    assert SECRET not in el.text and el.text == ""
    assert isinstance(el.bbox, BoundingBox)
    assert el.bbox.width == 0
    be = BrowserElement(tag="input", text="x", role="textbox",
                        clickable=True, bbox="junk",
                        selector=f"input[value='{SECRET}']")
    assert be.bbox is None
    assert SECRET not in be.selector


def test_safe_attributes_seed_mnemonic_ssn_jwt():
    from friday.perception.types import _safe_attributes
    out = _safe_attributes({
        "seedPhrase": "alpha bravo", "mnemonic": "words",
        "ssn": "123-45-6789", "jwt": "aaa.bbb.ccc",
        "csrfToken": SECRET, "label": "hello"})
    assert out["label"] == "hello"
    for key in ("seedPhrase", "mnemonic", "ssn", "jwt", "csrfToken"):
        assert out[key] == "[redacted]", key


# --- observation / fusion --------------------------------------------------


# --- active_window / desktop ----------------------------------------------

def test_active_window_sensor_note_redacted_cursor_unknown():
    from friday.perception.active_window import populate_active_window
    from friday.perception.world_state import WorldStateBuilder

    class Desk:
        last_error = f"failed https://user:{SECRET}@h.example/p"
        cursor_known = False

        def get_active_window(self):
            return None

        def get_ui_elements(self):
            return []

        def get_cursor_position(self):
            return (0, 0)

        def get_focused_element(self):
            return None

    class Ocr:
        available = False

    class Scr:
        last_error = ""

        def grab(self, region=None):
            return None

    builder = WorldStateBuilder()
    populate_active_window(builder, desktop=Desk(), ocr=Ocr(),
                           screen=Scr())
    assert SECRET not in repr(builder.sensor_errors)
    assert any("cursor" in e for e in builder.sensor_errors)


def test_active_window_string_elements_and_ocr_truncation_noted():
    from friday.perception.active_window import populate_active_window
    from friday.perception.types import BoundingBox, OCRRegion
    from friday.perception.world_state import WorldStateBuilder

    class Desk:
        last_error = ""
        cursor_known = True

        def get_active_window(self):
            return None

        def get_ui_elements(self):
            return "abc"

        def get_cursor_position(self):
            return (1, 2)

        def get_focused_element(self):
            return None

    class Ocr:
        available = True
        last_error = ""

        def extract_regions(self, image):
            return [OCRRegion(text="x", bbox=BoundingBox(0, 0, 1, 1),
                              confidence=0.9) for _ in range(2500)]

    class Scr:
        last_error = ""

        def grab(self, region=None):
            return NS(pixel_hash="abc", image=object())

    builder = WorldStateBuilder()
    populate_active_window(builder, desktop=Desk(), ocr=Ocr(),
                           screen=Scr())
    joined = " ".join(builder.sensor_errors)
    assert "UI element" in joined
    assert "OCR" in joined and "truncat" in joined


def test_desktop_malformed_rows_and_string_bbox_noted():
    from friday.perception.desktop import DesktopPerception

    class Cache:
        def get_uia_elements(self):
            return [123,
                    {"text": "OK", "control_type": "button",
                     "bbox": "1234"},
                    {"text": "Go", "control_type": "button",
                     "bbox": [0, 0, 10, 10]}]

    dp = DesktopPerception(state_cache=Cache())
    elements = dp.get_ui_elements()
    assert [e.text for e in elements] == ["OK", "Go"]
    assert elements[0].confidence == 0.0
    assert elements[0].bbox.width == 0
    assert dp.last_error  # malformed rows survive, not clean


def test_desktop_foreground_not_fabricated():
    from friday.perception.desktop import DesktopPerception

    class Cache:
        def get_window(self):
            return NS(title="Doc", app_exe="app.exe", pid=1)

    dp = DesktopPerception(state_cache=Cache())
    window = dp.get_active_window()
    assert window is not None and window.is_foreground is False


# --- browser perception ----------------------------------------------------

def _bp(summary):
    from friday.perception.browser import BrowserPerception

    class Cache:
        def get_browser_summary(self):
            return summary
    return BrowserPerception(state_cache=Cache())


def test_browser_summary_complete_verified_timed_out():
    bp = _bp({"url": "https://h.example/", "complete": False,
              "verified": False, "timed_out": True})
    assert bp.get_current_url()
    assert bp.last_error


def test_browser_url_path_param_query_encoded_stripped():
    bp = _bp({"url": f"https://h.example/p;jsessionid={SECRET}"
                     f"?token={SECRET}"})
    url = bp.get_current_url()
    assert url and SECRET not in url and "h.example" in url
    bp2 = _bp({"url": f"https%3A%2F%2Fuser%3A{SECRET}%40h.example%2Fp"})
    assert SECRET not in (bp2.get_current_url() or "")


def test_browser_hidden_input_not_clickable_attrs_redacted():
    bp = _bp({"inputs": [{"type": "hidden", "name": "csrf",
                          "id": SECRET, "placeholder": "x"}]})
    elements = bp.get_visible_elements()
    assert elements and elements[0].clickable is False
    assert SECRET not in repr(elements[0].attributes)


# --- ocr -------------------------------------------------------------------

def test_ocr_language_option_shapes_rejected():
    from friday.perception.ocr import OCREngine
    for lang in ("--psm", "-oem", "eng..x", "eng-", "+eng", ".eng"):
        assert OCREngine(language=lang)._language == "eng", lang
    assert OCREngine(language="eng+fra")._language == "eng+fra"
    assert OCREngine(language="chi_sim")._language == "chi_sim"


def test_ocr_threshold_out_of_range_defaults():
    from friday.perception.ocr import OCREngine
    assert OCREngine(min_confidence=-5)._min_confidence == 0.4
    assert OCREngine(min_confidence=5)._min_confidence == 0.4
    assert OCREngine(min_confidence="0.9")._min_confidence == 0.4
    assert OCREngine(min_confidence=0.9)._min_confidence == 0.9


def test_ocr_region_bad_image_size_no_raise():
    from friday.perception.ocr import OCREngine
    import friday.perception.ocr as ocr_mod
    if not ocr_mod.PIL_AVAILABLE:
        return
    from PIL import Image
    img = Image.new("RGB", (10, 10))

    class BadSize(Image.Image):
        @property
        def size(self):
            raise RuntimeError("boom")
    engine = OCREngine()
    assert engine.extract_from_region(BadSize(), (0, 0, 5, 5)) == []
    assert engine.last_error
    assert engine.extract_from_region(img, (0, 0, 5, 5)) == []


# --- environment -----------------------------------------------------------

def test_environment_tab_url_secret_and_find_full_url_and_tld():
    from friday.perception.environment import (
        BrowserTab, EnvironmentState)
    env = EnvironmentState(browser_tabs=[
        BrowserTab(url=f"https://user:{SECRET}@instagram.com/p"
                       f"?token={SECRET}", title="IG")])
    assert SECRET not in env.browser_tabs[0].url
    assert env.find_tab("https://instagram.com/p") is not None
    assert env.is_tab_open("com") is False
    assert env.is_tab_open("instagram") is True


def test_environment_snapshot_duplicate_foreground_ambiguous():
    from friday.perception.environment import (
        EnvironmentObserver, OpenWindow)
    observer = EnvironmentObserver()
    observer._get_running_apps = lambda: []
    observer._get_open_windows = lambda: [
        OpenWindow(title="A", app_name="a.exe", is_foreground=True),
        OpenWindow(title="B", app_name="b.exe", is_foreground=True)]
    env = observer.snapshot()
    assert env.foreground_window is None
    assert observer.last_windows_error


# --- fingerprint / monitor -------------------------------------------------

def _ws(enabled=True, cls="", proc=""):
    return NS(ui_elements=[NS(control_type="button",
                              enabled=enabled)],
              active_window=NS(class_name=cls, process_name=proc)
              if (cls or proc) else None,
              screenshot_hash="")


def test_fingerprint_window_kind_separator_collision():
    from friday.perception.fingerprint import compute_fingerprint
    a = compute_fingerprint(_ws(cls="a|b", proc="c"))
    b = compute_fingerprint(_ws(cls="a", proc="b|c"))
    assert a.digest != b.digest
    assert compute_fingerprint(_ws(cls="C", proc="p")
                               ).components["window_kind"] == "C|p"


def test_fingerprint_monitor_long_key_not_alias_and_type():
    from friday.perception.fingerprint_monitor import (
        FingerprintMonitor)
    monitor = FingerprintMonitor()
    assert monitor.observe("k" * 300 + "one", _ws(True)) == "first_seen"
    assert monitor.observe("k" * 300 + "two", _ws(True)) == "first_seen"
    assert monitor.observe(123, _ws(True)) == "error"
    assert monitor.last_error


def test_fingerprint_to_dict_truncation_honest():
    from friday.perception.fingerprint import EnvironmentFingerprint
    fp = EnvironmentFingerprint(
        digest="d" * 200,
        components={f"k{i}": "v" for i in range(40)},
        ui_fingerprint="u" * 200)
    out = fp.to_dict()
    assert out.get("components_error") or out.get("truncated")
    assert len(out["digest"]) <= 128
    assert out["digest"] != "d" * 128


# --- priority / screen / vision -------------------------------------------

def test_priority_prefer_browser_false_and_resolved_sanitize():
    from friday.perception.priority import (
        PerceptionResolver, ResolvedElement)
    from friday.perception.types import (
        BoundingBox, BrowserElement, PerceptionSource, UIElement)
    from friday.perception.world_state import WorldStateBuilder
    builder = WorldStateBuilder()
    builder.set_browser_state(
        "https://h.example", "t",
        [BrowserElement(tag="button", text="Submit", role="button",
                        clickable=True, bbox=BoundingBox(0, 0, 9, 9))],
        True)
    builder.add_ui_elements([UIElement(
        text="Submit", control_type="button",
        bbox=BoundingBox(0, 0, 9, 9), enabled=True)])
    state = builder.build()
    resolver = PerceptionResolver()
    assert resolver.find_element(
        state, "Submit", prefer_browser=False).source \
        is PerceptionSource.UIA
    assert resolver.find_element(
        state, "Submit", prefer_browser=True).source \
        is PerceptionSource.BROWSER
    junk = ResolvedElement(text={"password": SECRET},
                           source="browser", priority=10 ** 9,
                           confidence=0.5, bbox="junk")
    assert SECRET not in junk.text and junk.bbox is None
    assert junk.priority <= 100


def test_screen_screenshot_bad_image_and_region_monitor():
    from friday.perception.screen import ScreenCapture, Screenshot

    class BadImg:
        @property
        def width(self):
            raise RuntimeError("boom")
    shot = Screenshot(image=BadImg(), width=10, height=10,
                      pixel_hash="x" * 300, timestamp=1)
    assert shot.width == 10
    assert shot.pixel_hash != "x" * 256
    capture = ScreenCapture.__new__(ScreenCapture)
    capture._sct = None
    capture.last_error = ""
    assert capture.grab(monitor=2, region=(0, 0, 10, 10)) is None
    assert "monitor" in capture.last_error
    assert "region" in capture.last_error


def test_vision_analysis_error_clears_flags_and_response_codes():
    from friday.perception.vision import (
        VisionAnalysis, VisionPerception, _response_failed)
    analysis = VisionAnalysis(is_login=True, error="boom",
                              confidence=0.9)
    assert analysis.is_login is False
    assert analysis.confidence == 0.0
    assert _response_failed(NS(text="x", timed_out=True)) is True
    assert _response_failed(NS(text="x", error_code=500)) is True
    assert _response_failed(NS(text="x", complete=False)) is True
    assert VisionPerception()._parse_coords(
        "x=0.5 y=0.5") == (0.5, 0.5)


# --- world_state -----------------------------------------------------------

def test_world_state_hash_canonical_and_geometry():
    from friday.perception.types import BoundingBox, UIElement
    from friday.perception.world_state import WorldState
    a = WorldState(timestamp=1, ui_elements=[UIElement(
        text="x|button:y", control_type="button",
        bbox=BoundingBox(0, 0, 1, 1))])
    b = WorldState(timestamp=1, ui_elements=[
        UIElement(text="x", control_type="button",
                  bbox=BoundingBox(0, 0, 1, 1)),
        UIElement(text="y", control_type="button",
                  bbox=BoundingBox(0, 0, 1, 1))])
    assert a.state_hash != b.state_hash
    c = WorldState(timestamp=1, ui_elements=[UIElement(
        text="Go", control_type="button", bbox=BoundingBox(0, 0, 9, 9),
        enabled=True)])
    d = WorldState(timestamp=1, ui_elements=[UIElement(
        text="Go", control_type="button",
        bbox=BoundingBox(500, 500, 9, 9), enabled=False, focused=True)])
    assert c.state_hash != d.state_hash
    assert d.diff_from(c)["hash_changed"] is True
    assert c.contains_text(123) is False
    assert c.find_ui_element("Go", control_type=123) is None


def test_world_state_derived_word_boundaries():
    from friday.perception.types import BoundingBox, UIElement
    from friday.perception.world_state import WorldStateBuilder
    builder = WorldStateBuilder()
    builder.add_ui_elements([UIElement(
        text="acceptable errorless loadingx", control_type="text",
        bbox=BoundingBox(0, 0, 1, 1))])
    derived = builder.build().derived
    assert derived.possible_consent_dialog is False
    assert derived.possible_error_dialog is False
    assert derived.possible_loading is False


def test_builder_truncation_survives_to_state():
    from friday.perception.types import BoundingBox, UIElement
    from friday.perception.world_state import WorldStateBuilder
    builder = WorldStateBuilder()
    builder.add_ui_elements([UIElement(
        text=f"e{i}", control_type="button",
        bbox=BoundingBox(0, 0, 1, 1)) for i in range(2100)])
    state = builder.build()
    assert len(state.ui_elements) == 2000
    assert any("truncat" in e
               for e in getattr(state, "sensor_errors", []))


# --- browser_config --------------------------------------------------------

def test_config_chromium_zero_width_and_email_no_at():
    import os
    import tempfile
    from friday.config.browser_config import (
        ResolvedBrowserChoice, _validated_user_data_dir)
    with tempfile.TemporaryDirectory() as tmp:
        sneaky = os.path.join(tmp, "chrom\u200bium")
        os.makedirs(sneaky)
        assert _validated_user_data_dir(sneaky) is None
        fullwidth = os.path.join(tmp, "ｃｈｒｏｍｉｕｍ")
        os.makedirs(fullwidth)
        assert _validated_user_data_dir(fullwidth) is None
    choice = ResolvedBrowserChoice(
        user_data_dir="/x/Chrome", profile_directory="Profile 1",
        display_name="n", source="primary",
        email_masked=f"password={SECRET}")
    assert SECRET not in repr(choice.to_dict())
    multi = ResolvedBrowserChoice(
        user_data_dir="/x/Chrome", profile_directory="Profile 1",
        display_name="n", source="primary",
        email_masked="victim@evil.example@example.com")
    assert "evil" not in multi.to_dict()["email_masked"]


def test_config_dedicated_without_flag_and_whitespace_env(tmp_path):
    from friday.config.browser_config import (
        ResolvedBrowserChoice, get_configured_profile)
    choice = ResolvedBrowserChoice(
        user_data_dir="/x", profile_directory="../etc",
        display_name="n", source="dedicated",
        is_dedicated_fallback=False)
    assert choice.source == "none"
    assert choice.profile_directory is None
    assert get_configured_profile(environ={
        "JARVIS_CHROME_PROFILE": "   ",
        "FRIDAY_CHROME_PROFILE": "Profile 9",
        "HOME": str(tmp_path)}, config_dir=tmp_path) is None
