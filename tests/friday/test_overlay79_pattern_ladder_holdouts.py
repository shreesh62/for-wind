"""Overlay79 holdouts: pattern-availability ladder + delivery
dispositions. Unseen elements/apps; fakes model the real
pywinauto contract (iface_* raises bare
NoPatternInterfaceError when the pattern is absent)."""
from __future__ import annotations

from friday.human.surfaces import (
    DELIVERY_NOT_DELIVERED, DELIVERY_UNCERTAIN,
    DELIVERY_UNVERIFIED, DELIVERY_VERIFIED, DesktopSurface)


class NoPatternInterfaceError(Exception):
    pass


class Rect:
    left, top = 100, 100

    def width(self):
        return 200

    def height(self):
        return 40


class Info:
    def __init__(self, name, role):
        self.name, self.control_type = name, role
        self.rectangle = Rect()
        self.enabled = True


def surface():
    return DesktopSurface(
        desktop_factory=lambda: None,
        launcher=lambda *a, **k: "opened",
        window_lister=lambda: [], sleeper=lambda s: None)


class PatternlessRow:
    """CEF-style row: no invoke/select/toggle pattern, but a
    coordinate click works. Pattern methods must never be
    called (they would raise in real pywinauto)."""
    def __init__(self):
        self.element_info = Info("Harbour Lights row", "ListItem")
        self.clicked = 0
        self.pattern_calls = []

    @property
    def iface_invoke(self):
        raise NoPatternInterfaceError()

    @property
    def iface_selection_item(self):
        raise NoPatternInterfaceError()

    @property
    def iface_toggle(self):
        raise NoPatternInterfaceError()

    def invoke(self):
        self.pattern_calls.append("invoke")
        raise NoPatternInterfaceError()

    def select(self):
        self.pattern_calls.append("select")
        raise NoPatternInterfaceError()

    def click_input(self):
        self.clicked += 1


def test_patternless_row_uses_coordinate_rung_never_pattern():
    s, row = surface(), PatternlessRow()
    assert s._click_control(row, prefer_invoke=True) is True
    assert row.pattern_calls == []
    assert row.clicked == 1
    d = s.last_delivery
    assert d["disposition"] == DELIVERY_UNVERIFIED
    assert d["method"] == "click_input"
    assert d["rungs"] == ["invoke:unsupported",
                          "click_input:done"]
    assert d["retry_safe"] is False


class SelectableTab:
    def __init__(self):
        self.element_info = Info("Notes tab", "TabItem")
        self.iface_selection_item = object()
        self.selected = 0
        self.clicked = 0

    @property
    def iface_invoke(self):
        raise NoPatternInterfaceError()

    def invoke(self):
        raise AssertionError("invoke must not be called")

    def select(self):
        self.selected += 1

    def click_input(self):
        self.clicked += 1


def test_offered_pattern_chosen_pointer_untouched():
    s, tab = surface(), SelectableTab()
    assert s._click_control(tab, prefer_select=True) is True
    assert tab.selected == 1 and tab.clicked == 0
    assert s.last_delivery["method"] == "select"


class UncertainButton:
    """Dispatch may have acted, then raised: ladder must stop,
    never repeat with coordinate click on top."""
    def __init__(self):
        self.element_info = Info("Publish", "Button")
        self.iface_invoke = object()
        self.invoked = 0
        self.clicked = 0

    def invoke(self):
        self.invoked += 1
        raise RuntimeError("COM died after dispatch")

    def click_input(self):
        self.clicked += 1


def test_uncertain_dispatch_not_repeated():
    s, btn = surface(), UncertainButton()
    assert s._click_control(btn, prefer_invoke=True) is False
    assert btn.invoked == 1 and btn.clicked == 0
    d = s.last_delivery
    assert d["disposition"] == DELIVERY_UNCERTAIN
    assert d["retry_safe"] is False
    assert s.last_click_error == \
        "invoke: RuntimeError: COM died after dispatch"


class PreDeliveryFailure:
    def __init__(self):
        self.element_info = Info("Open folder", "Button")
        self.clicked = 0

    def click_input(self):
        raise NoPatternInterfaceError()

    def invoke(self):
        self.clicked += 1


def test_pre_delivery_failure_continues_ladder():
    s, el = surface(), PreDeliveryFailure()
    assert s._click_control(el) is True
    assert el.clicked == 1
    assert s.last_delivery["method"] == "invoke"
    assert s.last_delivery["rungs"] == [
        "click_input:failed:NoPatternInterfaceError",
        "invoke:done"]


class NothingWorks:
    def __init__(self):
        self.element_info = Info("Ghost", "ListItem")

    @property
    def iface_invoke(self):
        raise NoPatternInterfaceError()

    @property
    def iface_selection_item(self):
        raise NoPatternInterfaceError()

    @property
    def iface_toggle(self):
        raise NoPatternInterfaceError()


def test_no_rung_is_not_delivered_retry_safe_pointer_only():
    s, el = surface(), NothingWorks()
    # Occluded-style pattern-only ladder: no coordinate rung.
    assert s._dispatch_activation(
        el, ("invoke", "select", "toggle")) is False
    d = s.last_delivery
    assert d["disposition"] == DELIVERY_NOT_DELIVERED
    assert d["retry_safe"] is True
    assert d["rungs"] == ["invoke:unsupported",
                          "select:unsupported",
                          "toggle:unsupported"]
    assert d["method"] == ""
    assert d["note"] == ("pointer_only: no pattern offered "
                         "and coordinate rung unavailable")


def test_verified_upgrade_only_from_unverified():
    s, row = surface(), PatternlessRow()
    assert s._click_control(row, prefer_invoke=True) is True
    s.mark_delivery_verified("row now playing verified")
    assert s.last_delivery["disposition"] == DELIVERY_VERIFIED
    # Uncertain never upgrades.
    s2, btn = surface(), UncertainButton()
    assert s2._click_control(btn, prefer_invoke=True) is False
    s2.mark_delivery_verified()
    assert s2.last_delivery["disposition"] == DELIVERY_UNCERTAIN


def test_fake_without_iface_attrs_still_activates():
    class Plain:
        def __init__(self):
            self.element_info = Info("Plain", "Button")
            self.invoked = False

        def invoke(self):
            self.invoked = True

    s, el = surface(), Plain()
    assert s._click_control(el, prefer_invoke=True) is True
    assert el.invoked is True
