"""Overnight crazy88 holdouts: perception/OCR round 2.

Unseen labels, building on crazy42 (state/occlusion/virtual
rows) without repeating it.  Gaps probed at base: a bare
"Delete" substring-matched the scope-widened "Delete all /
Delete account / Send to everyone" neighbour; aria-disabled
custom controls read as enabled in the DOM lane (the
controller lane already refused them); fully off-viewport
DOM rows stayed enabled targets; duplicate labels carried
no distinguishing context to candidates/summary; role
matching was case-sensitive across lanes; OCR confidence
was dropped so a 0.42 read claimed candidate score 1.0;
icon-only buttons named only by aria-labelledby / img alt /
svg title were invisible or unnamed; aria-haspopup and
grid/tree position (rowindex/colindex/level) state was
dropped; diff() carried secret-shaped labels verbatim.
Neighbours pin what must keep working: ordinary
qualified labels still substring-match, below-fold and
negative-coordinate desktop elements stay targets, secret
OCR text stays redacted, stale refs still refuse.
"""
from __future__ import annotations

import inspect
import threading

import pytest

from friday.human.perception import (
    DOM_SNAPSHOT_JS, Element, Observation, clean_element_state,
    diff, observation_from_dom, observation_from_uia)


def _obs(elements, **kw):
    kw.setdefault("title", "Panel")
    return Observation(surface="browser",
                       url="https://x.example/", elements=tuple(elements),
                       **kw)


def _el(name, role="button", ref="e0", bounds=(0, 0, 120, 32),
        **kw):
    return Element(ref=ref, role=role, name=name,
                   bounds=bounds, **kw)


def _dom_row(**kw):
    row = {"ref": "e0", "role": "button", "name": "Archive",
           "text": "Archive", "value": "", "enabled": True,
           "bounds": [0, 0, 120, 32], "selector": "#a",
           "type": ""}
    row.update(kw)
    return {"title": "Panel", "url": "https://x.example/",
            "elements": [row], "text": "", "truncated": False,
            "total_seen": 1}


# ----------------------- 1 similar labels: scope never widens
@pytest.mark.parametrize("query,label", [
    ("Delete", "Delete all"),
    ("Delete", "Delete account"),
    ("Remove", "Remove everything"),
    ("Send", "Send to everyone"),
    ("Close", "Close account"),
    ("Archive", "Archive all chats"),
    ("Sign out", "Sign out everywhere"),
    ("Mute", "Mute everyone"),
    ("Erase", "Erase permanently"),
    ("Block", "Block anyone"),
])
def test_scope_widened_neighbour_is_not_the_target(query, label):
    obs = _obs([_el(label)])
    with pytest.raises(LookupError):
        obs.find(query)
    # Fuzzy repair must not resurrect the widened neighbour.
    with pytest.raises(LookupError):
        obs.find(query, fuzzy=True)
    cands = obs.candidates(query)
    assert all(c["score"] < 0.75 for c in cands), cands


@pytest.mark.parametrize("query,label", [
    ("Save", "Save changes"),
    ("Send", "Send message"),
    ("Close", "Close tab"),
    ("Archive", "Archive chat"),
    ("Delete", "Delete photo"),
    ("Delete all", "Delete all"),
    ("Delete account", "Delete account"),
])
def test_ordinary_qualified_label_still_matches(query, label):
    obs = _obs([_el(label)])
    assert obs.find(query).label == label


def test_exact_wins_over_widened_neighbour():
    obs = _obs([_el("Delete"),
                _el("Delete all", ref="e1",
                    bounds=(0, 40, 120, 32))])
    assert obs.find("Delete").label == "Delete"


def test_vision_grounding_uses_same_scope_judgement():
    import friday.human.executor as executor
    src = inspect.getsource(
        executor.HumanOperator._resolve)
    assert "scope_widened" in src


# ----------------- 2 disabled / offscreen refusal (DOM lane)
@pytest.mark.parametrize("extra", [
    {"aria-disabled": "true"},
    {"aria-disabled": True},
    {"aria-disabled": "yes"},
    {"ariaDisabled": "true"},
    {"bounds": [-400, 0, 120, 32]},
    {"bounds": [0, -400, 120, 32]},
    {"bounds": [-120, 0, 120, 32]},
])
def test_dom_disabled_or_offviewport_row_not_a_target(extra):
    obs = observation_from_dom(_dom_row(**extra))
    assert obs.elements[0].enabled is False, extra
    assert obs.find("Archive") is None


@pytest.mark.parametrize("extra", [
    {"aria-disabled": "false"},
    {"aria-disabled": "FALSE"},
    {"bounds": [0, 5000, 120, 32]},   # below fold: scrollable
    {"bounds": [-40, 0, 120, 32]},    # partly in viewport
])
def test_dom_enabled_neighbour_stays_a_target(extra):
    obs = observation_from_dom(_dom_row(**extra))
    assert obs.elements[0].enabled is True, extra
    assert obs.find("Archive") is not None


def test_desktop_negative_coordinates_stay_a_target():
    # Second monitor left of primary: negative is on-screen.
    obs = observation_from_uia("App", [{
        "ref": "e0", "role": "button", "name": "Archive",
        "bounds": [-1500, 100, 120, 32], "enabled": True}])
    assert obs.find("Archive") is not None


def test_element_attrs_aria_disabled_disables():
    el = _el("Archive", attrs={"aria-disabled": "true"})
    assert el.enabled is False
    el = _el("Archive", attrs={"aria-disabled": "false"})
    assert el.enabled is True


def test_dom_js_reports_aria_disabled_and_inert():
    assert "aria-disabled" in DOM_SNAPSHOT_JS
    assert "inert" in DOM_SNAPSHOT_JS


# ---------------- 3 duplicate labels: context disambiguates
def test_duplicate_candidates_carry_distinguishing_text():
    obs = _obs([
        Element(ref="e0", role="button", name="Delete",
                text="Delete photo", bounds=(0, 0, 120, 32)),
        Element(ref="e1", role="button", name="Delete",
                text="Delete account",
                bounds=(0, 40, 120, 32))])
    cands = obs.candidates("Delete")
    assert len(cands) == 2
    assert {c.get("text") for c in cands} == {
        "Delete photo", "Delete account"}
    summary = obs.summary()
    assert "Delete photo" in summary
    assert "Delete account" in summary
    with pytest.raises(LookupError):
        obs.find("Delete")
    assert obs.find("Delete photo").text == "Delete photo"


def test_role_matching_is_case_insensitive():
    obs = _obs([_el("Save", role="Button")])
    assert obs.find("Save", role="button") is not None
    assert obs.candidates("Save", role="BUTTON")
    obs = _obs([_el("Save", role="button")])
    assert obs.find("Save", role="Button") is not None


# ----------------------- 4 OCR honesty: confidence + confusion
def test_ocr_candidate_never_claims_exact_score():
    obs = _obs([_el("Delete", attrs={"source": "ocr"})],
               source="ocr")
    cands = obs.candidates("Delete")
    assert cands and cands[0]["score"] < 1.0
    assert cands[0].get("source") == "ocr"


def test_ocr_confidence_caps_candidate_score():
    obs = _obs([_el("Delete", attrs={
        "source": "ocr", "confidence": 0.42})], source="ocr")
    cands = obs.candidates("Delete")
    assert cands and cands[0]["score"] <= 0.42


def test_rapidocr_confidence_survives_into_element():
    from friday.human.surfaces import OcrFallback
    box = [[0, 0], [100, 0], [100, 30], [0, 30]]
    engine = lambda path: (  # noqa: E731
        [[box, "Archive", 0.42],
         [box, "Delete", 0.97]], None)
    obs = OcrFallback(engine=engine).read("shot.png")
    by_label = {e.label: e for e in obs.elements}
    assert by_label["Archive"].attrs.get("confidence") == \
        pytest.approx(0.42)
    assert by_label["Delete"].attrs.get("confidence") == \
        pytest.approx(0.97)
    cands = obs.candidates("Archive")
    assert cands and cands[0]["score"] <= 0.42


@pytest.mark.parametrize("read,query", [
    ("De1ete", "Delete"),
    ("C1ose", "Close"),
    ("rnail", "mail"),
    ("Save O", "Save 0"),
    ("Pay $1OO", "Pay $100"),
])
def test_ocr_confusion_never_exact_claims(read, query):
    obs = _obs([_el(read, attrs={"source": "ocr"})],
               source="ocr")
    assert obs.find(query, exact_only=True) is None
    cands = obs.candidates(query)
    assert all(c["score"] < 0.9 for c in cands), cands


# ----------------------- 5 icon-only buttons: honest naming
def test_dom_js_names_icon_buttons_from_accessible_sources():
    for marker in ("aria-labelledby", "alt", "svg"):
        assert marker in DOM_SNAPSHOT_JS, marker


def test_unlabeled_icon_button_is_not_invented_a_name():
    obs = _obs([_el("", bounds=(0, 0, 32, 32)),
                _el("🗑", ref="e1", bounds=(40, 0, 32, 32))])
    assert obs.find("Delete") is None
    assert obs.candidates("Delete") == []


# ----------------------- 6 element state read-back, round 2
def test_haspopup_and_grid_position_state_survives():
    state = clean_element_state({
        "aria-haspopup": "menu", "aria-rowindex": 42,
        "aria-colindex": "3", "aria-level": 2,
        "aria-expanded": "false"})
    assert state["aria-haspopup"] == "menu"
    assert state["aria-rowindex"] == "42"
    assert state["aria-colindex"] == "3"
    assert state["aria-level"] == "2"
    obs = observation_from_dom(_dom_row(**{
        "name": "More", "aria-haspopup": "dialog",
        "aria-rowindex": 7}))
    assert obs.elements[0].state["aria-haspopup"] == "dialog"
    assert obs.elements[0].state["aria-rowindex"] == "7"
    assert "aria-haspopup=dialog" in obs.summary()


def test_corrupt_haspopup_and_position_dropped():
    state = clean_element_state({
        "aria-haspopup": "banana", "aria-rowindex": 0,
        "aria-colindex": -1, "aria-level": "x"})
    assert state == {}


def test_dom_js_captures_haspopup_and_position():
    for marker in ("aria-haspopup", "aria-rowindex",
                   "aria-colindex", "aria-level"):
        assert marker in DOM_SNAPSHOT_JS, marker


# ----------------------- controller lane parity
class _Page:
    def __init__(self, value):
        self.url = "https://x.example/"
        self._value = value
        self.handlers = {}
        self.frames = []
        self.js = ""

    def is_closed(self):
        return False

    def on(self, event, fn):
        self.handlers[event] = fn

    async def title(self):
        return "Panel"

    async def wait_for_load_state(self, *a, **k):
        pass

    async def evaluate(self, js, *a):
        self.js = js
        return self._value


@pytest.fixture
def controller():
    from friday.actions.browser_controller import BrowserController
    made = []

    def factory(value):
        c = BrowserController()
        c._thread = threading.Thread(target=c._run_loop,
                                     daemon=True)
        c._thread.start()
        for _ in range(200):
            if c._loop is not None:
                break
            threading.Event().wait(0.01)
        page = _Page(value)
        c._started = True
        c._page = page
        c._context = None
        c._own_tab = True
        made.append(c)
        return c, page

    yield factory
    for c in made:
        c.stop()


def _ctrl_element(**kw):
    el = {"index": 0, "role": "button", "tag": "button",
          "text": "Archive", "editable": False,
          "selector": "", "frame_url": "", "occluded": False,
          "type": "", "name": "", "truncated_label": False,
          "disabled": False, "visible": True, "in_view": True,
          "x": 60, "y": 16}
    el.update(kw)
    return el


def test_controller_aria_disabled_row_is_disabled(controller):
    c, page = controller({"elements": [_ctrl_element(
        **{"aria-disabled": "true",
           "aria-haspopup": "menu", "aria-rowindex": "9"})],
        "partial_reasons": []})
    out = c.observe_interactive()
    el = out["elements"][0]
    assert el["disabled"] is True
    assert el["state"]["aria-haspopup"] == "menu"
    assert el["state"]["aria-rowindex"] == "9"
    for marker in ("aria-labelledby", "aria-haspopup",
                   "aria-rowindex"):
        assert marker in page.js, marker


# ----------------------- neighbours: secrets / stale / DPI
def test_secret_ocr_text_stays_redacted_everywhere():
    secret = "sk-" + "live-" + "abcdefgh" + "12345678"
    obs = _obs([_el(f"Key {secret}",
                    attrs={"source": "ocr"})],
               title=f"Token {secret}", source="ocr")
    assert secret not in obs.summary()
    assert secret not in str(obs.candidates("Key"))
    assert secret not in str(diff(_obs([]), obs))
    assert secret not in str(obs.elements[0].to_dict())


def test_stale_ref_after_rerender_refuses():
    before = _obs([_el("Delete")])
    after = _obs([_el("Delete account")])
    with pytest.raises(LookupError):
        after.resolve_ref(before.elements[0].ref)
    moved = _obs([_el("Delete", bounds=(0, 400, 120, 32))])
    assert diff(before, moved).moved


def test_dpi_scaling_places_click_centre():
    from friday.overlay.geometry import (
        geometry_from_observation)
    obs = _obs([_el("Save", bounds=(100, 50, 80, 30))],
               geometry={
                   "viewport_css": [1280, 720],
                   "device_pixel_ratio": 2.0,
                   "scroll_css": [0, 0],
                   "content_origin_screen": [0, 100],
                   "window_rect_screen": [0, 0, 2560, 1600],
                   "page_visible": True,
                   "page_focused": True})
    rect = geometry_from_observation(
        obs.elements[0].bounds, obs).to_screen()
    assert (rect.x, rect.y, rect.w, rect.h) == \
        (200.0, 200.0, 160.0, 60.0)


def test_canvas_page_is_honest_partial_not_empty():
    assert "canvas-only content not in DOM" in DOM_SNAPSHOT_JS
    obs = observation_from_dom({
        "title": "Game", "url": "https://x.example/",
        "elements": [], "text": "", "truncated": True,
        "total_seen": 0,
        "partial_reasons": ["canvas-only content not in DOM"]})
    assert obs.truncated is True
    assert obs.find("Play") is None
