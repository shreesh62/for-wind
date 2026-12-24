"""Vision28 holdouts: strict-bool, fabricated success, bounds, privacy.

Fakes/fixtures only: no screen, camera, network or model calls.
"""
import math

from PIL import Image

from friday.human import vision_loop as vl
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.perception import (
    Element, Observation, observation_from_dom, observation_from_uia)
from friday.human.unknown_ui import UnknownUiHook
from friday.perception.browser import BrowserPerception
from friday.perception.desktop import DesktopPerception
from friday.perception.environment import EnvironmentObserver, EnvironmentState, RunningApp
from friday.perception.fingerprint import compute_ui_fingerprint
from friday.perception.fingerprint_monitor import FingerprintMonitor
from friday.perception.ocr import OCREngine
from friday.perception.priority import PerceptionResolver
from friday.perception.screen import ScreenCapture
from friday.perception.types import (
    BoundingBox, BrowserElement, OCRRegion, UIElement, WindowInfo)
from friday.perception.vision import VisionPerception
from friday.perception.world_state import WorldState, WorldStateBuilder


def _png_bytes(w=400, h=300):
    import io
    img = Image.new("RGB", (w, h), (30, 30, 30))
    for x in range(w):
        for y in range(h):
            if (x // 16 + y // 16) % 2:
                img.putpixel((x, y), (240, 240, 240))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# --- types: strict bool / finite confidence / rect sanity -----------
def test_types_strict_bool_and_finite_confidence():
    e = UIElement(text="x" * 9000, control_type="button",
                  bbox=BoundingBox(0, 0, -5, float("nan")),
                  focused="false", enabled=1, confidence=float("nan"))
    assert e.focused is False and e.enabled is False
    assert e.confidence == 0.0 and e.bbox.width == 0 and e.bbox.height == 0
    assert len(e.text) <= 4000
    r = OCRRegion(text="hi", bbox=BoundingBox(0, 0, 10, 10),
                  confidence=float("inf"))
    assert r.confidence == 0.0
    b = BrowserElement(tag="button", text="Go", role="button",
                       clickable="false", visible="false",
                       attributes={"value": "hunter2secret", "id": "ok"})
    assert b.clickable is False and b.visible is False
    assert "hunter2secret" not in str(b.attributes)
    w = WindowInfo(title="t", process_name="p", pid=-3, is_foreground="false")
    assert w.pid == 0 and w.is_foreground is False


def test_world_state_empty_query_never_matches():
    ws = WorldState(timestamp=0, ui_elements=[
        UIElement("Submit", "button", BoundingBox(0, 0, 10, 10))],
        ocr_regions=[OCRRegion("hello", BoundingBox(0, 0, 10, 10), 0.9)],
        browser_elements=[BrowserElement("button", "Go", "button", True)])
    assert ws.find_ui_element("") is None
    assert ws.find_ocr_text("  ") is None
    assert ws.find_browser_element("") is None
    assert ws.contains_text("") is False


def test_world_state_hash_identity_and_summary_privacy():
    a = WorldState(timestamp=0, ui_elements=[
        UIElement("Alpha", "button", BoundingBox(0, 0, 10, 10))],
        browser_url="https://x.test/?token=supersecretvalue")
    b = WorldState(timestamp=0, ui_elements=[
        UIElement("Beta", "button", BoundingBox(0, 0, 10, 10))])
    assert a.state_hash != b.state_hash
    assert "supersecretvalue" not in str(a.to_summary())
    builder = WorldStateBuilder()
    builder.set_browser_state("https://x.test", "t", [], connected="false")
    assert builder.build().browser_connected is False


def test_priority_ignores_invisible_disabled_and_empty():
    ws = WorldState(timestamp=0,
                    browser_elements=[BrowserElement(
                        "button", "Submit", "button", True, visible=False,
                        bbox=BoundingBox(0, 0, 10, 10))],
                    ui_elements=[UIElement(
                        "Submit", "button", BoundingBox(0, 0, 10, 10),
                        enabled=False, confidence=float("nan"))])
    assert PerceptionResolver().find_element(ws, "Submit") is None
    assert PerceptionResolver().find_element(ws, "") is None


def test_ocr_threshold_and_confidence_honesty(monkeypatch):
    import friday.perception.ocr as ocr_mod
    data = {"text": ["hello", "world", "again"],
            "conf": ["95", "999", "nan"],
            "left": [0, 0, 0], "top": [0, 0, 0],
            "width": [50, 50, 50], "height": [10, 10, 10]}
    monkeypatch.setattr(ocr_mod, "TESSERACT_AVAILABLE", True)
    monkeypatch.setattr(ocr_mod, "pytesseract", type("T", (), {
        "image_to_data": staticmethod(lambda *a, **k: data),
        "Output": type("O", (), {"DICT": 1})})(), raising=False)
    regions = OCREngine(min_confidence=float("nan")).extract_regions(object())
    assert [r.text for r in regions] == ["hello"]


def test_ocr_error_redacted_bounded_and_region_validated(monkeypatch):
    import friday.perception.ocr as ocr_mod
    monkeypatch.setattr(ocr_mod, "TESSERACT_AVAILABLE", True)
    def boom(*a, **k):
        raise RuntimeError("token=supersecretvalue " + "x" * 2000)
    monkeypatch.setattr(ocr_mod, "pytesseract", type("T", (), {
        "image_to_string": staticmethod(boom)})(), raising=False)
    eng = OCREngine()
    assert eng.extract_text(object()) == ""
    assert "supersecretvalue" not in eng.last_error
    assert len(eng.last_error) <= 400
    assert eng.extract_from_region(Image.new("RGB", (10, 10)),
                                   (0, 0, -5, 5)) == []
    assert eng.last_error


def test_screen_region_and_monitor_validated(monkeypatch):
    import friday.perception.screen as screen_mod
    monkeypatch.setattr(screen_mod, "MSS_AVAILABLE", True)
    cap = ScreenCapture.__new__(ScreenCapture)
    cap.last_error = ""
    grabbed = []
    class FakeSct:
        monitors = [{"left": 0, "top": 0, "width": 10, "height": 10}]
        def grab(self, area):
            grabbed.append(area)
            return type("R", (), {"rgb": b"\x00" * 300,
                                  "width": 10, "height": 10})()
    cap._sct = FakeSct()
    assert cap.grab(monitor="false", region=(0, 0, -1, 10)) is None
    assert grabbed == [] and cap.last_error


def test_vision_parse_unknown_and_negation_not_confident():
    v = VisionPerception()
    a = v._parse_response("APP: unknown | SCREEN: unknown | DESC: unknown")
    assert a.confidence == 0.0
    b = v._parse_response("APP: browser | SCREEN: content | DESC: "
                          "not a login screen, no error")
    assert b.is_login is False and b.is_error is False
    assert len(v._parse_response("x" * 5000).raw_response) <= 1000


def test_browser_hints_and_element_strict_bool():
    class Cache:
        def get_browser_summary(self):
            return {"hints": {"login": "false", "error": 1, "ok": True},
                    "elements": [{"tag": "div", "text": "Go",
                                  "clickable": "false",
                                  "visible": "false",
                                  "value": "hunter2secret"}],
                    "inputs": [{"type": "password", "label": "Password",
                                "value": "hunter2secret"}]}
    bp = BrowserPerception(state_cache=Cache())
    hints = bp.get_hints()
    assert hints.get("login") is not True and hints.get("error") is not True
    elems = bp.get_visible_elements()
    assert elems[0].clickable is False and elems[0].visible is False
    assert "hunter2secret" not in str([e.attributes for e in elems])


def test_desktop_strict_bool_and_unknown_empty():
    class Cache:
        def get_uia_elements(self):
            return [{"text": "Go", "control_type": "button",
                     "bbox": (0, 0, 10, 10), "focused": "false",
                     "enabled": "false"}]
    elems = DesktopPerception(state_cache=Cache()).get_ui_elements()
    assert elems[0].focused is False and elems[0].enabled is False
    bare = DesktopPerception()
    assert bare.get_ui_elements() == [] and bare.last_error


def test_environment_empty_query_and_strict_flags():
    env = EnvironmentState(running_apps=[RunningApp("chrome.exe", 1)])
    assert env.is_app_running("") is False
    assert env.find_window("") is None
    obs = EnvironmentObserver()
    assert obs.last_apps_error == "" and obs.last_windows_error == ""


def test_fingerprint_monitor_caps_and_key_bounded():
    mon = FingerprintMonitor(max_environments=10 ** 9)
    assert mon._max_environments <= 4096
    mon.observe("k" * 5000, None)
    assert all(len(k) <= 256 for k in mon._registry)


# --- human perception -------------------------------------------------
def test_human_perception_strict_and_bounds():
    e = Element(ref="e1", role="textbox", name="Password", value="hunter2",
                enabled="false", bounds=(0, 0, float("nan"), -1))
    assert e.enabled is False and e.bounds is None
    assert "hunter2" not in str(e.to_dict())
    obs = observation_from_dom({
        "title": "t", "url": "https://x.test/?token=supersecretvalue",
        "elements": [{"ref": "e1", "role": "button", "name": "Go",
                      "enabled": "false", "bounds": [0, 0, 10, 10]}] * 5000,
        "text": "y" * 50000,
        "geometry": {"device_pixel_ratio": float("nan"),
                     "page_visible": "false", "page_focused": 1,
                     "viewport_css": [800, 600], "screen_x": 0,
                     "screen_y": 0, "outer_w": 800, "outer_h": 600}})
    assert len(obs.elements) <= 1000 and len(obs.text) <= 20000
    assert obs.elements[0].enabled is False
    assert obs.geometry["page_visible"] is False
    assert obs.geometry["page_focused"] is False
    assert math.isfinite(obs.geometry["device_pixel_ratio"])
    assert "supersecretvalue" not in obs.summary()
    uia = observation_from_uia("t", [{"ref": "e1", "name": "Go",
                                      "enabled": "false"}],
                               truncated="false", total_seen=-5)
    assert uia.truncated is False and uia.total_seen >= 0
    stale = Observation(surface="fake", taken_at=float("nan"))
    assert stale.is_fresh(now=1000.0) is False


def test_unknown_ui_sensitive_target_and_ttl():
    seen = []
    hook = UnknownUiHook(researcher=lambda q: seen.append(q) or ("", ()),
                         ttl_s=float("nan"))
    result = hook.lookup(title="App", process="app.exe", layout_hash="h",
                         action="click", target="password hunter2secret",
                         labels_seen=["Go"])
    assert seen == [] and not result.candidate
    assert math.isfinite(hook._ttl) and hook._ttl > 0


def test_dialogs_allow_retry_strict():
    snap = DialogSnapshot(title="Error", texts=["something went wrong"],
                          buttons=["Retry", "OK"])
    decision = classify_dialog(snap, allow_retry="false")
    assert decision.button != "retry"


# --- vision loop --------------------------------------------------------
def test_vision_loop_strict_bool_gates():
    exp = vl.Expectation(action="click", label="Go",
                         neighbours_safe="false", after_proof="false",
                         local_only="false", needs_highlight="false")
    assert exp.neighbours_safe is False and exp.after_proof is False
    assert exp.local_only is False and exp.needs_highlight is False
    cand = vl.Candidate(label="Go", enabled="false", highlighted=1,
                        truncated_label="false")
    assert cand.enabled is False and cand.highlighted is False
    assert cand.truncated_label is False
    loop = vl.VisionClosedLoop(enabled="false")
    assert loop.enabled is False


def test_vision_loop_assess_nonbool_foreground_unknown():
    loop = vl.VisionClosedLoop()
    exp = vl.Expectation(action="click", label="Go")
    state, reasons = loop.assess(
        exp, [vl.Candidate(label="Go", bounds=(0, 0, 10, 10))],
        foreground="false", occluded="false", modal_present="false")
    assert state == "ambiguous" and reasons


def test_vision_loop_confidence_bool_and_label_redaction():
    loop = vl.VisionClosedLoop(
        capture=lambda region: _png_bytes(320, 240),
        vision=lambda prompt, path: {
            "match": True, "confidence": True,
            "observed_label": "token=supersecretvalue " + "x" * 500,
            "observed_kind": "button", "modal_present": False,
            "occluded": False})
    exp = vl.Expectation(action="click", label="Go", kind="button",
                         window_rect=(0, 0, 800, 600),
                         target_bounds=(300, 250, 80, 30),
                         neighbours_safe=True)
    d = loop.verify_before(
        exp, [vl.Candidate(label="Go"), vl.Candidate(label="Go")],
        foreground=True)
    assert d.verdict != "proceed"
    assert "supersecretvalue" not in d.observed_label
    assert len(d.observed_label) <= 200


def test_vision_loop_ocr_rows_capped():
    loop = vl.VisionClosedLoop(
        ocr=lambda path, region: [("row %d" % i, (0, 0, 10, 10))
                                  for i in range(5000)])
    rows, calls, ok = loop._run_ocr(vl.FrameCapture(path="x"), (0, 0, 10, 10))
    assert ok and len(rows) <= 1000


def test_crop_rect_huge_rejected():
    assert vl.crop_region((0, 0, 10 ** 9, 10 ** 9), None) is None
    assert vl._rect((0, 0, float("inf"), 10)) is None
