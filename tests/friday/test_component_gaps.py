"""Component-gaps closure: bounds diff, UIA cap/OCR/vision wiring,
unknown-UI research hook, setup diagnosis, legacy telemetry.

General mechanisms only (no task-specific training): simulated
surfaces/engines, no PC, no network (researcher injected).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from friday.human import DesktopSurface, Element, HumanOperator, Observation, OcrFallback, RoutineStep, RoutineStore, diff
from friday.human.unknown_ui import UnknownUiHook, build_query  # noqa: E402
from friday.profile import Profile, ProfileGate  # noqa: E402


def obs(elements, title="App"):
    return Observation("desktop", title, "", tuple(elements),
                       source="fake")


# ---------------------------------------------------------- bounds diff
def test_diff_sees_moved_resized_and_enabled_flip():
    before = obs([Element("e1", "button", "Clip",
                          bounds=(0, 0, 100, 40)),
                  Element("e2", "slider", "Volume",
                          bounds=(0, 50, 80, 10))])
    after = obs([Element("e1", "button", "Clip",
                         bounds=(120, 0, 60, 40)),
                 Element("e2", "slider", "Volume", enabled=False,
                         bounds=(0, 50, 80, 10))])
    d = diff(before, after)
    assert d.changed and d.moved == ("clip",)
    assert d.resized == ("clip",)
    assert d.enabled_changed == ("volume",)
    assert not d.appeared and not d.disappeared


def test_diff_ignores_jitter_and_ambiguous_duplicates():
    before = obs([Element("e1", "button", "Clip",
                          bounds=(0, 0, 100, 40)),
                  Element("e2", "button", "Clip",
                          bounds=(200, 0, 100, 40))])
    after = obs([Element("e1", "button", "Clip",
                         bounds=(1, 1, 101, 40)),
                 Element("e2", "button", "Clip",
                         bounds=(400, 0, 100, 40))])
    assert not diff(before, after).changed


def test_observation_freshness():
    old = Observation("desktop", "A", taken_at=time.time() - 60)
    assert not old.is_fresh(5)
    assert Observation("desktop", "A").is_fresh(5)


# ---------------------------------------------------------- OCR bounds
def test_rapidocr_bounds_are_real_rect():
    engine = lambda path: ([  # noqa: E731
        [[[10, 20], [110, 20], [110, 50], [10, 50]], "Export", 0.9],
    ], None)
    result = OcrFallback(engine=engine).read("shot.png")
    (element,) = result.elements
    assert element.bounds == (10.0, 20.0, 100.0, 30.0)
    assert element.attrs["source"] == "ocr"
    assert result.source == "ocr"


# ------------------------------------------------- fake UIA desktop
class _Rect:
    def __init__(self, left=0, top=0, w=100, h=30):
        self.left, self.top, self._w, self._h = left, top, w, h

    def width(self):
        return self._w

    def height(self):
        return self._h


class _Info:
    def __init__(self, name, role="button", enabled=True):
        self.name, self.control_type = name, role
        self.enabled, self.rectangle = enabled, _Rect()
        self.is_password = False


class _Ctrl:
    def __init__(self, name, role="button", enabled=True):
        self.element_info = _Info(name, role, enabled)
        self.iface_value = None


class _Win:
    def __init__(self, ctrls, title="Editor"):
        self._ctrls, self._title = ctrls, title

    def descendants(self):
        return list(self._ctrls)

    def window_text(self):
        return self._title

    def rectangle(self):
        return _Rect(0, 0, 1280, 800)

    def exists(self, timeout=0):
        return True


class _Desktop:
    def __init__(self, win):
        self._win = win

    def active(self):
        return self._win


def desktop(ctrls, **kw):
    win = _Win(ctrls)
    return DesktopSurface(desktop_factory=lambda: _Desktop(win),
                          launcher=lambda *a, **k: "ok", **kw)


def test_observe_cap_prioritises_named_and_reports_truncation():
    ctrls = [_Ctrl("", "pane") for _ in range(200)]
    ctrls += [_Ctrl(f"Control {i}") for i in range(60)]
    surface = desktop(ctrls, element_cap=50)
    result = surface.observe()
    assert result.truncated and result.total_seen == 260
    assert len(result.elements) == 50
    # Named controls survive even though they came last.
    assert [e.label for e in result.elements] == [
        f"Control {i}" for i in range(50)]


def test_observe_ocr_merge_only_when_uia_sparse():
    ocr = OcrFallback(engine=lambda path: ([
        [[[0, 0], [80, 0], [80, 20], [0, 20]], "Timeline", 0.9],
    ], None))
    sparse = desktop([_Ctrl("", "pane")], ocr_fallback=ocr,
                     screenshot_fn=lambda: "shot.png")
    merged = sparse.observe()
    assert merged.source == "uia+ocr"
    assert [e.label for e in merged.elements] == ["", "Timeline"]

    rich = desktop([_Ctrl(f"C{i}") for i in range(5)],
                   ocr_fallback=ocr,
                   screenshot_fn=lambda: (_ for _ in ()).throw(
                       AssertionError("OCR must not run")))
    assert rich.observe().source == "uia"


def test_observe_ocr_failure_is_recorded_not_fatal():
    def boom(path):
        raise RuntimeError("no backend")
    surface = desktop([_Ctrl("", "pane")],
                      ocr_fallback=OcrFallback(engine=boom),
                      screenshot_fn=lambda: "shot.png")
    result = surface.observe()
    assert result.source == "uia"
    assert surface.last_fallback_error == (
        "OCR fallback unavailable: SurfaceUnavailable: no OCR "
        "backend: install rapidocr-onnxruntime or "
        "pytesseract+Tesseract; structure-first surfaces "
        "remain primary")


def test_ocr_element_click_uses_bounds_centre():
    clicks = []
    # OCR-sourced consequential click: a reader must exist
    # for after-state proof (soft uncertainty without proof
    # refuses); local OCR confirms the Export label/end state.
    import io
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (448, 180), (245, 245, 245))
    ImageDraw.Draw(img).rectangle(
        [40, 60, 300, 120], outline=(20, 20, 20), width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    ocr = OcrFallback(engine=lambda path: ([
        [[[10, 10], [330, 10], [330, 34], [10, 34]],
         "Export action completed", 0.9],
    ], None))
    surface = desktop([], pointer_clicker=lambda x, y:
                      clicks.append((x, y)),
                      ocr_fallback=ocr,
                      vision_capture_fn=lambda region:
                      buf.getvalue())
    element = Element("o0", "text", "Export",
                      bounds=(100, 200, 80, 40),
                      attrs={"source": "ocr"})
    surface.click(element)
    assert clicks == [(140.0, 220.0)]


# ------------------------------------------------ unknown-UI research
def test_unknown_ui_candidate_must_be_on_screen():
    hook = UnknownUiHook(researcher=lambda q: (
        'Use "Create project" then "Export" to finish.',
        ("https://www.capcut.com/resource/x",)))
    result = hook.lookup(
        title="CapCut", process="capcut.exe", layout_hash="abc",
        action="click", target="New project",
        labels_seen=["Create project", "Media"])
    assert result.candidate == "Create project"
    assert result.sources == (
        "https://www.capcut.com/resource/x",)
    assert result.note == "docs candidate found on screen"
    # Second lookup: cache, researcher not needed again.
    again = hook.lookup(
        title="CapCut", process="capcut.exe", layout_hash="abc",
        action="click", target="New project",
        labels_seen=["Create project"])
    assert again.from_cache and again.candidate == "Create project"


def test_unknown_ui_suggestion_never_clicked_and_query_clean():
    queries = []
    hook = UnknownUiHook(researcher=lambda q: (
        queries.append(q) or ('Click "Magic Button".', ())))
    result = hook.lookup(
        title="CapCut - C:\\Users\\someone\\secret-project",
        process="capcut.exe", layout_hash="h", action="click",
        target="Split", labels_seen=["Media", "Export"])
    assert result.candidate == ""
    assert result.suggestion == "Magic Button"
    assert queries == [
        "site:capcut.com capcut click Split control shortcut"]
    assert result.note == "docs researched; no candidate on screen"


def test_unknown_ui_refuses_sensitive_target():
    hook = UnknownUiHook(researcher=lambda q: ("x", ()))
    result = hook.lookup(title="Mail", process="", layout_hash="",
                         action="click",
                         target="someone@example.com",
                         labels_seen=[])
    assert result.researched is False
    assert result.note == (
        "unknown-UI research skipped: target looks "
        "personal/sensitive")
    assert build_query("capcut", "click", "Export") == (
        "site:capcut.com capcut click Export control shortcut")


class _Site:
    name = "desktop"

    def __init__(self):
        self.clicked = []
        self.done = False

    def observe(self):
        els = [Element("e1", "button", "Create project")]
        text = "Editor ready" if self.done else "Home"
        return Observation("desktop", "CapCut", "", tuple(els),
                           text, source="fake")

    def open(self, target):
        pass

    def click(self, element):
        self.clicked.append(element.label)
        self.done = True

    def type_text(self, element, text):
        pass

    def press_key(self, key):
        return "key sent"

    def scroll(self, direction="down", amount=3):
        pass

    def screenshot(self):
        return "shot"


def test_operator_researches_unknown_ui_and_acts_once(tmp_path):
    site = _Site()
    hook = UnknownUiHook(researcher=lambda q: (
        'The control is called "Create project".',
        ("https://www.capcut.com/x",)))
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    operator = HumanOperator(
        site, ProfileGate(profile),
        routines=RoutineStore(tmp_path), pace_seconds=0,
        sleeper=lambda s: None, max_attempts=2,
        unknown_ui_hook=hook)
    result = operator.run(
        "start a project", "browser",
        [RoutineStep("click", "Start editing", expect="Editor ready")])
    assert result.ok, result.evidence
    assert site.clicked == ["Create project"]
    assert "unknown-UI research" in result.steps[0].evidence


def test_operator_never_researches_identity_step(tmp_path):
    site = _Site()
    calls = []
    hook = UnknownUiHook(researcher=lambda q: (
        calls.append(q) or ('"Create project"', ())))
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    operator = HumanOperator(
        site, ProfileGate(profile),
        routines=RoutineStore(tmp_path), pace_seconds=0,
        sleeper=lambda s: None, max_attempts=1,
        unknown_ui_hook=hook)
    result = operator.run(
        "message someone", "browser",
        [RoutineStep("click", "someone", exact=True)])
    assert not result.ok and calls == [] and site.clicked == []


# ------------------------------------------------ setup diagnosis
def _panel(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_PROFILES_ROOT", str(tmp_path))
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    from friday.api.routes.panel import PanelState
    return PanelState()


def test_setup_diagnosis_default_profile_booted(tmp_path,
                                                monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    panel.store.create(Profile(user_name="Shreesh"))
    setup = panel.setup_checklist()
    assert setup["ready"] is False
    assert setup["diagnosis"]["codes"]["profile"] == \
        "default_profile_booted"
    assert "switch to your profile" in next(
        i["next"] for i in setup["items"] if i["id"] == "profile")
    assert "profile" in setup["diagnosis"]["blocking"]


def test_setup_diagnosis_key_saved_not_green(tmp_path, monkeypatch):
    panel = _panel(tmp_path, monkeypatch)
    monkeypatch.setattr(panel.router_service, "providers_view",
                        lambda: [{"id": "nvidia",
                                  "chat_available": True,
                                  "models": [{"id": "m",
                                              "roles": ["answer"]}],
                                  "key": {
                            "saved": True, "state": "saved",
                            "detail": "not tested"}}])
    monkeypatch.setattr(panel.router_service, "route_state",
                        lambda **kw: {"usable": False})
    setup = panel.setup_checklist()
    assert setup["diagnosis"]["codes"]["model_key"] == \
        "key_saved_not_green"
    assert setup["diagnosis"]["keyed_providers"] == ["nvidia"]
    assert setup["diagnosis"]["green_providers"] == []


# ------------------------------------------------ legacy telemetry
def test_legacy_fallback_telemetry_bounded():
    from friday.executor import (
        LEGACY_FALLBACK_EVENTS, record_legacy_fallback)
    LEGACY_FALLBACK_EVENTS.clear()
    record_legacy_fallback("web_agent", "test")
    assert len(LEGACY_FALLBACK_EVENTS) == 1
    event = LEGACY_FALLBACK_EVENTS[0]
    assert event["lane"] == "web_agent"
    assert event["reason"] == "test"
    assert set(event) == {"lane", "reason", "at"}


def test_active_window_raising_image_property_never_raises():
    # Holdout (tests6): shot.image raising escaped the
    # never-raises fused snapshot; unknown pixels must be a
    # named sensor error, and OCR must not claim empty text.
    from friday.perception.active_window import (
        populate_active_window)
    from friday.perception.world_state import WorldStateBuilder

    class Shot:
        pixel_hash = "abc123"

        @property
        def image(self):
            raise RuntimeError("image boom")

    class Screen:
        def grab(self, region=None):
            return Shot()

    class Ocr:
        available = True

        def extract_regions(self, image):
            raise AssertionError("OCR must not run without image")

    class _FakeDesktop:
        cursor_known = True

        def get_active_window(self):
            return None

        def get_ui_elements(self):
            return []

        def get_cursor_position(self):
            return (0, 0)

        def get_focused_element(self):
            return None

    builder = WorldStateBuilder()
    populate_active_window(
        builder, desktop=_FakeDesktop(), ocr=Ocr(),
        screen=Screen())
    assert builder.sensor_errors == [
        "screenshot image read failed: RuntimeError: image boom"]


def test_fingerprint_changed_components_deduped_sorted():
    from types import SimpleNamespace

    from friday.perception.fingerprint_monitor import (
        FingerprintMonitor)
    last = SimpleNamespace(
        components={"ui_fingerprint": "a", "z": "1"},
        ui_fingerprint="a")
    current = SimpleNamespace(
        components={"ui_fingerprint": "b", "z": "2"},
        ui_fingerprint="b")
    assert FingerprintMonitor._changed_components(
        last, current) == ["ui_fingerprint", "z"]
