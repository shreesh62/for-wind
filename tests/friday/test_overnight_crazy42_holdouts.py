"""Overnight crazy42 holdouts: media/browser traps round 2.

Probed with unseen titles/labels. State that lives only in
aria-pressed/checked/selected/current (shuffle, repeat,
captions, quality, filter chips, sort, wizard step,
autocomplete) was invisible: snapshots dropped it, diff saw
no change, so a landed toggle read as failure and a retry
would toggle it back off. A variant/live/queue tail after
the artist outranked the exact row. Covered controls were
reported as enabled targets in the DOM lane, and the
controller lane never observed option/tab/switch roles.
"""
from __future__ import annotations

import inspect
import threading

import pytest

from friday.human.perception import (
    DOM_SNAPSHOT_JS, Element, Observation, diff,
    observation_from_dom)
from friday.human.surfaces import DesktopSurface

QUERY = "Velvet Harbour by Mira Solace"
EXACT_ROW = "Velvet Harbour Mira Solace North Pier 3:34"


def _obs(elements, **kw):
    return Observation(surface="browser", title="Player",
                       url="https://x.example/watch",
                       elements=tuple(elements), **kw)


def _el(name, role="button", attrs=None, bounds=(0, 0, 120, 32),
        value=""):
    return Element(ref="e0", role=role, name=name, value=value,
                   bounds=bounds, attrs=attrs or {})


# ------------------------------------------- 1 queue / playlist rows
@pytest.mark.parametrize("tail", [
    "Live", "Cover", "Karaoke", "Remix", "Slowed", "Acoustic",
    "Instrumental", "Tribute", "Nightcore", "Demo",
    "Up next", "Autoplay", "Now playing", "In queue",
    "Queued", "Premiere", "Streamed live",
])
def test_variant_live_queue_tail_never_outranks_exact(tail):
    parse = DesktopSurface._candidate_parse
    exact = parse(EXACT_ROW, "ListItem", QUERY)[0]
    score = parse(f"Velvet Harbour Mira Solace {tail} 3:34",
                  "ListItem", QUERY)[0]
    assert 0 < score < exact, tail


def test_requested_live_version_still_matches_live_row():
    parse = DesktopSurface._candidate_parse
    score = parse("Velvet Harbour Mira Solace Live 3:34",
                  "ListItem", "Velvet Harbour (Live) by Mira Solace")
    assert score[0] > 0


def test_album_tail_without_state_words_keeps_exact_rank():
    parse = DesktopSurface._candidate_parse
    assert parse(EXACT_ROW, "ListItem", QUERY)[0] >= 140


# --------------------------------- 2/4/5 toggle state is observable
@pytest.mark.parametrize("name,role,key,before,after", [
    ("Shuffle", "button", "aria-pressed", "false", "true"),
    ("Repeat", "button", "aria-pressed", "true", "false"),
    ("Captions", "switch", "aria-checked", "false", "true"),
    ("1080p", "menuitemradio", "aria-checked", "false", "true"),
    ("Theatre mode", "button", "aria-pressed", "false", "true"),
    ("Fullscreen", "button", "aria-pressed", "false", "true"),
    ("Live", "button", "aria-pressed", "false", "true"),
    ("Newest first", "option", "aria-selected", "false", "true"),
    ("Step 2: Address", "tab", "aria-current", "false", "step"),
    ("City", "combobox", "aria-expanded", "false", "true"),
    ("Email", "textbox", "aria-invalid", "false", "true"),
])
def test_state_flip_is_a_reliable_change(name, role, key,
                                         before, after):
    a = _obs([_el(name, role, {key: before})])
    b = _obs([_el(name, role, {key: after})])
    d = diff(a, b)
    assert d.changed and d.state_changed, (name, d)
    assert a.layout_hash != b.layout_hash
    from friday.human.executor import HumanOperator
    assert HumanOperator._reliable_change(a, b) is True
    # The planner-facing summary names the state, so an
    # already-on toggle is not clicked off again.
    assert after in b.summary()


def test_unchanged_state_is_no_change():
    a = _obs([_el("Shuffle", attrs={"aria-pressed": "true"})])
    b = _obs([_el("Shuffle", attrs={"aria-pressed": "true"})])
    assert diff(a, b).changed is False
    assert a.layout_hash == b.layout_hash


def test_corrupt_state_value_is_not_evidence():
    a = _obs([_el("Shuffle", attrs={"aria-pressed": "false"})])
    b = _obs([_el("Shuffle", attrs={"aria-pressed": "banana"})])
    # Unknown spelling must not fabricate a verified flip.
    assert diff(a, b).state_changed == ()


def _dom_row(**kw):
    row = {"ref": "e0", "role": "switch", "name": "Captions",
           "text": "Captions", "value": "", "enabled": True,
           "bounds": [0, 0, 120, 32], "selector": "#cc",
           "type": ""}
    row.update(kw)
    return {"title": "Player", "url": "https://x.example/",
            "elements": [row], "text": "", "truncated": False,
            "total_seen": 1}


def test_dom_row_state_survives_into_element():
    obs = observation_from_dom(_dom_row(
        **{"aria-checked": "true", "aria-pressed": "mixed",
           "checked": True, "aria-posinset": 42,
           "aria-setsize": 500, "aria-current": "step",
           "aria-invalid": "true", "aria-expanded": "true",
           "aria-selected": "false", "aria-sort": "ascending",
           "aria-busy": "true", "aria-valuenow": "75",
           "aria-valuetext": "75 percent"}))
    attrs = obs.elements[0].attrs
    assert attrs["aria-checked"] == "true"
    assert attrs["aria-pressed"] == "mixed"
    assert attrs["checked"] == "true"
    assert attrs["aria-posinset"] == "42"
    assert attrs["aria-setsize"] == "500"
    assert attrs["aria-current"] == "step"
    assert attrs["aria-invalid"] == "true"
    assert attrs["aria-expanded"] == "true"
    assert attrs["aria-selected"] == "false"
    assert attrs["aria-sort"] == "ascending"
    assert attrs["aria-busy"] == "true"
    assert attrs["aria-valuenow"] == "75"
    assert "true" in obs.summary()
    assert obs.elements[0].to_dict()["state"]["aria-checked"] \
        == "true"
    cands = obs.candidates("Captions")
    assert cands and cands[0]["state"]["aria-checked"] == "true"


def test_dom_row_corrupt_state_dropped_not_invented():
    obs = observation_from_dom(_dom_row(
        **{"aria-checked": "banana", "aria-posinset": -3,
           "checked": "yes", "aria-current": "x" * 200}))
    attrs = obs.elements[0].attrs
    assert "aria-checked" not in attrs
    assert "aria-posinset" not in attrs
    assert "checked" not in attrs
    assert "aria-current" not in attrs


def test_dom_snapshot_js_captures_state_and_occlusion():
    for marker in ("aria-pressed", "aria-checked",
                   "aria-selected", "aria-expanded",
                   "aria-current", "aria-invalid",
                   "aria-posinset", "aria-setsize",
                   "aria-sort", "aria-busy", "aria-valuenow",
                   "elementFromPoint", "occluded"):
        assert marker in DOM_SNAPSHOT_JS, marker


# --------------------------------------- 3 overlay covering controls
def test_covered_control_is_not_an_enabled_target():
    obs = observation_from_dom(_dom_row(
        name="Play", role="button", occluded=True))
    assert obs.elements[0].enabled is False
    assert obs.find("Play") is None


def test_covered_exact_refuses_visible_neighbour():
    data = _dom_row(name="Play", role="button", occluded=True)
    data["elements"].append(
        {"ref": "e1", "role": "button", "name": "Play all",
         "text": "Play all", "value": "", "enabled": True,
         "bounds": [0, 40, 120, 32], "selector": "#all",
         "type": ""})
    data["total_seen"] = 2
    obs = observation_from_dom(data)
    with pytest.raises(LookupError):
        obs.find("Play")


# ------------------------------- 6 virtual list / queue recycling
def test_virtual_row_recycle_same_label_is_state_change():
    a = _obs([_el("Velvet Harbour", "option",
                  {"aria-posinset": "42", "aria-setsize": "500"})])
    b = _obs([_el("Velvet Harbour", "option",
                  {"aria-posinset": "43", "aria-setsize": "500"})])
    assert diff(a, b).state_changed
    assert a.layout_hash != b.layout_hash


def test_duplicate_rows_distinguished_by_state_in_candidates():
    obs = _obs([
        _el("1080p", "menuitemradio", {"aria-checked": "true"},
            bounds=(0, 0, 120, 32)),
        Element(ref="e1", role="menuitemradio", name="1080p",
                bounds=(0, 40, 120, 32),
                attrs={"aria-checked": "false"})])
    cands = obs.candidates("1080p")
    assert len(cands) == 2
    assert {c["state"]["aria-checked"] for c in cands} == \
        {"true", "false"}
    with pytest.raises(LookupError):
        obs.find("1080p")


def test_queue_item_removed_is_disappeared():
    row = lambda ref, y: Element(  # noqa: E731
        ref=ref, role="listitem", name="Velvet Harbour",
        bounds=(0, y, 200, 32))
    a = _obs([row("e0", 0), row("e1", 40)])
    b = _obs([row("e0", 0)])
    assert diff(a, b).changed


# --------------------------------------- controller lane (fake page)
class _Page:
    def __init__(self, value):
        self.url = "https://x.example/watch"
        self._value = value
        self.handlers = {}
        self.frames = []
        self.js = ""

    def is_closed(self):
        return False

    def on(self, event, fn):
        self.handlers[event] = fn

    async def title(self):
        return "Player"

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
    el = {"index": 0, "role": "option", "tag": "div",
          "text": "Newest first", "editable": False,
          "selector": "", "frame_url": "", "occluded": False,
          "type": "", "name": "", "truncated_label": False,
          "disabled": False, "visible": True, "in_view": True,
          "x": 60, "y": 16}
    el.update(kw)
    return el


def test_controller_observe_preserves_state_and_roles(controller):
    c, page = controller({"elements": [_ctrl_element(
        **{"aria-selected": "true", "aria-pressed": "false",
           "aria-posinset": "7", "checked": "true",
           "aria-current": "step", "aria-invalid": "true"})],
        "partial_reasons": []})
    out = c.observe_interactive()
    assert out["ok"] is True, out
    el = out["elements"][0]
    assert el["state"]["aria-selected"] == "true"
    assert el["state"]["aria-pressed"] == "false"
    assert el["state"]["aria-posinset"] == "7"
    assert el["state"]["checked"] == "true"
    assert el["state"]["aria-current"] == "step"
    assert el["state"]["aria-invalid"] == "true"
    # The walk itself must see autocomplete options, wizard
    # tabs, switches and sort radios, not only buttons/links.
    for marker in ("[role=option]", "[role=tab]",
                   "[role=switch]", "[role=checkbox]",
                   "[role=radio]", "[role=menuitemradio]",
                   "[role=treeitem]", "aria-pressed",
                   "aria-checked", "aria-selected",
                   "aria-expanded", "aria-current",
                   "aria-posinset"):
        assert marker in page.js, marker


def test_controller_observe_drops_corrupt_state(controller):
    c, _page = controller({"elements": [_ctrl_element(
        **{"aria-selected": "banana", "aria-posinset": "-1"})],
        "partial_reasons": []})
    out = c.observe_interactive()
    assert out["elements"][0].get("state", {}) == {}


# --------------------------------------------- UIA desktop lane state
def test_uia_observe_captures_toggle_and_selection_state():
    from types import SimpleNamespace

    from tests.friday.test_overlay14_general_holdouts import (
        FakeAudio, FakeElement, FakeWindow, make_surface)
    shuffle = FakeElement("Shuffle", "Button")
    shuffle.element_info.enabled = True
    shuffle.iface_toggle = SimpleNamespace(CurrentToggleState=1)
    shuffle.iface_selection_item = SimpleNamespace(
        CurrentIsSelected=False)
    shuffle.iface_expand_collapse = SimpleNamespace(
        CurrentExpandCollapseState=0)
    window = FakeWindow()
    window.elements = [shuffle]
    surface, _now = make_surface(FakeAudio(), window)
    surface._win = lambda: window
    surface._collect_controls_ex = (
        lambda win, **kw: ([{"ctrl": shuffle}], False))
    surface._maybe_ocr_merge = lambda obs: obs
    obs = surface.observe()
    attrs = obs.elements[0].attrs
    assert attrs.get("aria-pressed") == "true"
    assert attrs.get("aria-selected") == "false"
    assert attrs.get("aria-expanded") == "false"
    assert "true" in obs.summary()


def test_executor_click_verify_accepts_state_only_change():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    before = _obs([_el("Captions", "switch",
                       {"aria-checked": "false"})])
    after = _obs([_el("Captions", "switch",
                      {"aria-checked": "true"})])
    ok, evidence = HumanOperator._verify(
        RoutineStep(action="click", target="Captions"),
        before, after, "")
    assert ok is True, evidence
    # No flip at all still fails honestly.
    ok, _ = HumanOperator._verify(
        RoutineStep(action="click", target="Captions"),
        before, before, "")
    assert ok is False


def test_state_vocabulary_is_shared_not_copied():
    # One judgement for what counts as element state, used by
    # perception and the controller lane (dedup36 lesson).
    import friday.actions.browser_controller as bc
    import friday.human.perception as perception
    assert hasattr(perception, "clean_element_state")
    src = inspect.getsource(bc.BrowserController.observe_interactive)
    assert "clean_element_state" in src
