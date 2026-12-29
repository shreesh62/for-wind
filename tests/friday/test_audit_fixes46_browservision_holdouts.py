"""Audit-fixes46 browservision holdouts (fakes only, no real browser/screen)."""
import asyncio
from types import SimpleNamespace


# --- browser_unknown -------------------------------------------------------

def test_viewport_contradictory_signals_unknown():
    from friday.browser_unknown import measured_viewport
    base = {"width": 800, "height": 600}
    for extra in ({"status": "pending"}, {"status": "incomplete"},
                  {"failed": True}, {"errors": ["boom"]},
                  {"status": 123}, {"unknown": True}):
        w, h, err = measured_viewport({**base, **extra})
        assert (w, h) == (None, None) and err, extra


def test_result_notes_contradictory_signals():
    from friday.browser_unknown import result_notes
    for extra in ({"errors": ["boom"]}, {"unknown": True},
                  {"incomplete": True}, {"pending": True},
                  {"status": "pending"}, {"status": 123},
                  {"skipped": True}):
        assert result_notes({"ok": True, **extra}), extra


def test_landed_unknown_ok_spellings_no_retry():
    from friday.browser_unknown import landed_unknown
    for ok in ("TRUE", "Yes", 1.0):
        assert landed_unknown({"ok": ok, "partial": True}) is True
    # Pinned: explicit failure spelling is not landed-unknown.
    assert landed_unknown({"ok": "false", "partial": True}) is False


def test_bounded_note_encoded_userinfo_and_session_param():
    from friday.browser_unknown import _bounded_note
    out = _bounded_note(
        "failed https%3A%2F%2Fuser%3Apw12345%40example.com%2Fx"
        "%3Ftoken%3Dabc12345")
    assert "pw12345" not in out and "abc12345" not in out
    out2 = _bounded_note(
        "https://example.com/x;jsessionid=abc12345/y")
    assert "abc12345" not in out2


def test_screenshot_whitespace_unknown():
    from friday.browser_unknown import screenshot_unknown
    assert screenshot_unknown(object(), "   ") is not None
    assert screenshot_unknown(object(), b"") is not None


# --- browser config --------------------------------------------------------

def test_config_json_directory_not_primary_substitution(tmp_path):
    from friday.config.browser_config import resolve_browser_choice
    (tmp_path / "config.json").mkdir()
    choice = resolve_browser_choice(
        environ={"HOME": str(tmp_path)}, config_dir=str(tmp_path),
        home=tmp_path)
    assert choice.source == "none"
    assert choice.configured_missing is True


def test_config_corrupt_dir_type_and_env_type_no_fallback(tmp_path):
    from friday.config.browser_config import (
        get_configured_profile, resolve_browser_choice)
    choice = resolve_browser_choice(
        environ={"HOME": str(tmp_path)}, config_dir=12345,
        home=tmp_path)
    assert choice.configured_missing is True
    # Corrupt primary env value must not fall through to the legacy var.
    assert get_configured_profile(
        {"JARVIS_CHROME_PROFILE": 123,
         "FRIDAY_CHROME_PROFILE": "Profile 1"}, str(tmp_path)) is None


def test_choice_to_dict_contradictions_and_label_secret():
    from friday.config.browser_config import ResolvedBrowserChoice
    out = ResolvedBrowserChoice(
        None, "Profile 1", None, "none",
        label=r"C:\Users\alice99 profile").to_dict()
    assert out["profile_directory"] is None
    assert "alice99" not in out["label"]
    out2 = ResolvedBrowserChoice(
        "/tmp/x", "Default", None, "dedicated",
        is_dedicated_fallback=False).to_dict()
    assert out2["source"] != "dedicated"
    choice = ResolvedBrowserChoice(
        "/tmp/Chrome/User Data", "Profile 1", None, "primary")
    choice.user_data_dir = 12345  # mutation after validation
    assert choice.to_dict()["never_chromium"] is False


# --- perception types / observation ---------------------------------------


def test_attrs_secret_key_variants_and_collision():
    from friday.perception.browser import _safe_attrs
    from friday.perception.types import BrowserElement
    out = _safe_attrs({"signingKey": "plainsecretvalue",
                       "pass\u200bword": "hunter2plain"})
    assert "plainsecretvalue" not in repr(out)
    assert "hunter2plain" not in repr(out)
    attrs = BrowserElement(
        "a", "t", "link", True,
        attributes={"k" * 200 + "A": "first",
                    "k" * 200 + "B": "second"}).attributes
    assert "second" not in attrs.values() or "first" in attrs.values()
    assert len(attrs) == 1  # truncated-key collision drops, never overwrites


# --- browser perception ----------------------------------------------------

class _Cache:
    def __init__(self, summary):
        self.summary = summary

    def get_browser_summary(self):
        return self.summary


def test_browser_clickable_false_and_corrupt_not_clickable():
    from friday.perception.browser import BrowserPerception
    bp = BrowserPerception(_Cache({
        "elements": [{"tag": "button", "text": "B",
                      "clickable": "false"}],
        "links": [{"text": "L", "href": "https://e.com",
                   "clickable": False}],
        "buttons": [{"text": "Go", "clickable": False}],
        "inputs": [{"type": "text", "label": "Name",
                    "clickable": False}],
    }))
    elems = bp.get_visible_elements()
    assert elems and all(e.clickable is False for e in elems)


def test_browser_hints_secret_key_not_emitted():
    from friday.perception.browser import BrowserPerception
    bp = BrowserPerception(_Cache(
        {"hints": {"password=hunter2plain": True, "login": True}}))
    hints = bp.get_hints()
    assert "hunter2plain" not in repr(hints)
    assert hints.get("login") is True
    assert bp.last_error


def test_browser_summary_contradictory_partial_and_url_userinfo():
    from friday.perception.browser import BrowserPerception
    bp = BrowserPerception(_Cache({
        "url": "https://user:pw12345@example.com/x?token=abc",
        "status": "pending", "errors": ["boom"]}))
    url = bp.get_current_url()
    assert url and "pw12345" not in url and "example.com" in url
    assert bp.last_error


# --- desktop perception ----------------------------------------------------

def test_desktop_disabled_hidden_and_duplicate_focus():
    from friday.perception.desktop import DesktopPerception

    class Cache:
        def get_uia_elements(self):
            return [
                {"text": "Pw", "control_type": "edit",
                 "bbox": [0, 0, 10, 10], "disabled": True},
                {"text": "Go", "control_type": "button",
                 "bbox": [0, 0, 10, 10], "focused": True},
                {"text": "Go2", "control_type": "button",
                 "bbox": [0, 0, 10, 10], "focused": True},
            ]
    dp = DesktopPerception(Cache())
    elems = dp.get_ui_elements()
    assert elems[0].enabled is False
    assert dp.get_focused_element() is None  # ambiguous, not first-match
    assert dp.last_error


def test_desktop_truncation_and_unknown_empty():
    from friday.perception.desktop import DesktopPerception

    class Many:
        def get_uia_elements(self):
            return [{"text": f"e{i}", "control_type": "button",
                     "bbox": [0, 0, 10, 10]} for i in range(2005)]
    dp = DesktopPerception(Many())
    assert len(dp.get_ui_elements()) == 2000
    assert dp.last_error and "truncat" in dp.last_error

    class Unknown:
        def get_uia_elements(self):
            return None
    dp2 = DesktopPerception(Unknown())
    assert dp2.get_ui_elements() == [] and dp2.last_error


# --- OCR -------------------------------------------------------------------

def _ocr_engine(monkeypatch, fake):
    import friday.perception.ocr as ocr_mod
    monkeypatch.setattr(ocr_mod, "pytesseract", fake,
                        raising=False)
    monkeypatch.setattr(ocr_mod, "TESSERACT_AVAILABLE", True)
    return ocr_mod.OCREngine()


def test_ocr_truncation_and_malformed_not_clean(monkeypatch):
    class Fake:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_string(image, lang=None):
            return "x" * 25000

        @staticmethod
        def image_to_data(image, lang=None, output_type=None):
            n = 6000
            return {"text": ["word"] * n, "conf": [90] * n,
                    "left": [0] * n, "top": [0] * n,
                    "width": [10] * n, "height": [10] * n}
    engine = _ocr_engine(monkeypatch, Fake)
    assert len(engine.extract_text(object())) == 20000
    assert engine.last_error and "truncat" in engine.last_error
    assert len(engine.extract_regions(object())) == 2000
    assert engine.last_error and "truncat" in engine.last_error


def test_ocr_malformed_row_error_not_cleared(monkeypatch):
    class Fake:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(image, lang=None, output_type=None):
            return {"text": ["good", "bad"], "conf": [90, "nan-x"],
                    "left": [0, 0], "top": [0, 0],
                    "width": [10, 10], "height": [10, 10]}
    engine = _ocr_engine(monkeypatch, Fake)
    assert len(engine.extract_regions(object())) == 1
    assert engine.last_error


def test_ocr_region_bounds_and_strict_coords(monkeypatch):
    from PIL import Image
    class Fake:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(image, lang=None, output_type=None):
            return {"text": ["word"], "conf": [90], "left": [0],
                    "top": [0], "width": [10], "height": [10]}
    engine = _ocr_engine(monkeypatch, Fake)
    img = Image.new("RGB", (100, 100))
    for region in ("1234", (0, 0, 200, 50), (True, 0, 10, 10),
                   (0.5, 0, 10, 10), (-5, 0, 10, 10)):
        assert engine.extract_from_region(img, region) == []
        assert engine.last_error, region


def test_ocr_language_corrupt_not_option_injection(monkeypatch):
    import friday.perception.ocr as ocr_mod
    engine = ocr_mod.OCREngine(language="-c preserve_interword_spaces=1")
    assert engine._language == "eng"
    engine._language = "--psm 6"  # mutation after validation
    seen = {}

    class Fake:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_string(image, lang=None):
            seen["lang"] = lang
            return "hi"
    monkeypatch.setattr(ocr_mod, "pytesseract", Fake,
                        raising=False)
    monkeypatch.setattr(ocr_mod, "TESSERACT_AVAILABLE", True)
    assert engine.extract_text(object()) == "hi"
    assert seen["lang"] == "eng"


# --- vision ----------------------------------------------------------------

class _Router:
    def __init__(self, response):
        self.response = response

    def get_models_for_capability(self, capability):
        return [object()]

    async def complete(self, *args, **kwargs):
        return self.response


def _shot():
    from PIL import Image
    from friday.perception.screen import Screenshot
    return Screenshot(image=Image.new("RGB", (4, 4)), width=4, height=4,
                      pixel_hash="h", timestamp=0.0)


def test_vision_contradictory_response_not_confident():
    from friday.perception.vision import VisionPerception
    for extra in ({"failed": True}, {"errors": ["boom"]},
                  {"status": "pending"}, {"finish_reason": "length"},
                  {"incomplete": True}):
        resp = SimpleNamespace(
            text="APP: browser | SCREEN: login | DESC: sign in",
            **extra)
        vision = VisionPerception(model_router=_Router(resp))
        analysis = asyncio.run(vision.analyze(_shot()))
        assert analysis.confidence == 0.0 and analysis.error, extra
        assert analysis.is_login is False


def test_vision_analysis_userinfo_home_stripped():
    from friday.perception.vision import VisionAnalysis
    a = VisionAnalysis(
        description=r"see https://user:pw12345@example.com/x?token=abc "
                    r"at C:\Users\alice99\file")
    assert "pw12345" not in a.description
    assert "alice99" not in a.description


def test_vision_identify_app_secret_withheld():
    from friday.perception.vision import VisionPerception
    resp = SimpleNamespace(text="Chrome token=abc12345")
    vision = VisionPerception(model_router=_Router(resp))
    assert asyncio.run(vision.identify_app(_shot())) == ""
    assert vision.last_error


# --- screen ----------------------------------------------------------------

def test_screen_region_strict_no_backend():
    from friday.perception.screen import ScreenCapture
    sc = ScreenCapture.__new__(ScreenCapture)
    sc._sct = object()
    sc.last_error = ""
    for region in ("1234", (True, 0, 10, 10), (0, 0, 0.5, 10),
                   (10 ** 20, 0, 10, 10), ("10", 0, 10, 10)):
        assert sc.grab(region=region) is None
        assert "region" in sc.last_error, region


def test_screen_wrong_monitor_no_pil_substitution(monkeypatch):
    import friday.perception.screen as screen_mod
    sc = screen_mod.ScreenCapture.__new__(screen_mod.ScreenCapture)
    sc._sct = SimpleNamespace(monitors=[{"left": 0, "top": 0,
                                         "width": 10, "height": 10}])
    sc.last_error = ""
    monkeypatch.setattr(screen_mod, "MSS_AVAILABLE", True)
    monkeypatch.setattr(screen_mod, "PIL_AVAILABLE", True)
    called = []
    sc._grab_pil = lambda region, start: called.append(region) or object()
    assert sc.grab(monitor=2) is None
    assert called == []


def test_screenshot_metadata_validated():
    from PIL import Image
    from friday.perception.screen import Screenshot
    shot = Screenshot(image=Image.new("RGB", (4, 3)), width=999,
                      height=float("nan"), pixel_hash="h" * 500,
                      timestamp=float("inf"), monitor_index="x")
    assert (shot.width, shot.height) == (4, 3)
    assert len(shot.pixel_hash) <= 256
    assert shot.timestamp == 0.0 and shot.monitor_index == 0


# --- world state / priority / environment ---------------------------------

def test_find_exact_wins_and_duplicate_exact_ambiguous():
    from friday.perception.types import BrowserElement
    from friday.perception.world_state import WorldState
    ws = WorldState(timestamp=1.0, browser_elements=[
        BrowserElement("button", "Send money", "button", True),
        BrowserElement("button", "Send", "button", True)])
    assert ws.find_browser_element("Send").text == "Send"
    ws2 = WorldState(timestamp=1.0, browser_elements=[
        BrowserElement("button", "Send", "button", True),
        BrowserElement("button", "Send", "button", True)])
    assert ws2.find_browser_element("Send") is None


def test_world_state_fake_hash_not_trusted_and_summary_userinfo():
    from friday.perception.types import BrowserElement
    from friday.perception.world_state import WorldState
    a = WorldState(timestamp=1.0, browser_elements=[
        BrowserElement("button", "Send", "button", True)],
        browser_url="https://user:pw12345@example.com/x?token=abc")
    b = WorldState(timestamp=2.0, browser_elements=[
        BrowserElement("button", "Delete", "button", True)],
        _hash=a.state_hash)
    assert a.state_hash != b.state_hash
    assert a.diff_from(b)["hash_changed"] is True
    assert "pw12345" not in repr(a.to_summary())


def test_environment_identity_not_substring():
    from friday.perception.environment import (
        BrowserTab, EnvironmentState, RunningApp)
    env = EnvironmentState(
        running_apps=[RunningApp("notchrome.exe", 1)],
        browser_tabs=[BrowserTab(
            "https://evil.example/instagram-login", "x")])
    assert env.is_app_running("chrome") is False
    assert env.is_tab_open("instagram") is False
    env2 = EnvironmentState(
        running_apps=[RunningApp("chrome.exe", 1)],
        browser_tabs=[BrowserTab("https://www.instagram.com/", "x")])
    assert env2.is_app_running("chrome") is True
    assert env2.is_tab_open("instagram") is True


def test_environment_corrupt_entries_strict():
    from friday.perception.environment import (
        BrowserTab, EnvironmentState, OpenWindow, RunningApp)
    assert RunningApp("chrome.exe", True).pid == 0
    assert OpenWindow("t", is_foreground="false").is_foreground is False
    assert BrowserTab("https://e.com", "t", active=1).active is False
    env = EnvironmentState(running_apps=[RunningApp("chrome.exe", 1),
                                         "junk", None])
    assert len(env.running_apps) == 1
    assert env.get_reusable_state("chrome") == {}


def test_priority_corrupt_state_and_strict_clickable():
    from friday.perception.priority import PerceptionResolver
    from friday.perception.types import BrowserElement
    from friday.perception.world_state import WorldState
    resolver = PerceptionResolver()
    assert resolver.find_element(None, "Send") is None
    assert resolver.determine_page_type(None) == "unknown"
    ws = WorldState(timestamp=1.0, browser_elements=[
        BrowserElement("div", "Send", "text", False)])
    # "false" is corrupt, never clickable_only=True.
    found = resolver.find_element(ws, "Send", clickable_only="false")
    assert found is not None and found.clickable is False


# --- fingerprint / fusion / active window ---------------------------------


def test_active_window_partial_signals_propagated():
    from friday.perception.active_window import populate_active_window
    from friday.perception.types import BoundingBox, UIElement
    from friday.perception.world_state import WorldStateBuilder

    class Desk:
        last_error = "UI elements truncated"

        def get_active_window(self):
            return None

        def get_ui_elements(self):
            return [UIElement(f"e{i}", "button", BoundingBox(0, 0, 1, 1))
                    for i in range(2005)]

        def get_cursor_position(self):
            return (0, 0)

        def get_focused_element(self):
            return None

    class Shot:
        pixel_hash = "abc"
        image = object()

    class Screen:
        def grab(self, region=None):
            return Shot()

    class OCR:
        available = True
        last_error = "OCR regions truncated"

        def extract_regions(self, image):
            return []

    builder = WorldStateBuilder()
    populate_active_window(builder, desktop=Desk(), ocr=OCR(),
                           screen=Screen())
    errors = " ".join(builder.sensor_errors)
    assert "truncat" in errors
    assert len(builder.build().ui_elements) == 2000
