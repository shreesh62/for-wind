"""Overnight crazy140 holdouts: perception/unknown-UI round 3.

Unseen shapes probed at base 17060e66.  Gaps: scope words
other/every/entire/whole/permanent/factory (and Devanagari
equivalents) substring-matched the bare action; sponsored
evidence spelled isAd/sponsored=yes/promoted=true or riding
a DOM row was dropped, and Hindi/Marathi ad badges were not
demoted; homoglyph attr keys (Cyrillic in aria-hidden /
enabled / password) evaded hidden/secret judgement while
aria-hidden="false" disabled a visible control; matrix(0..),
translate(-9999px), scale(0.001), inset(100% 0 0 0),
circle(0) and zero-size bounds stayed clickable targets;
OCR engine names (tesseract/easyocr/screenshot) claimed
exact identity, percent-string confidence was ignored and
corrupt confidence capped like absent; a structural exact
twin lost to ambiguity beside an OCR twin; summary hid
cap overflow, reading source, truncated labels, corrupt
visibility and partial reasons; layout_hash ignored visible
text/badge/source/process so a changed screen fenced as
unchanged; posinset>setsize kept corrupt virtual identity;
diff labels leaked phone/email PII and contains() answered
for a password value; point_occluded called an absent
target / corrupt-rect front window clear; restore verified
on missing/corrupt state, process path vs basename read as
identity change, duplicate foreground rows guessed, and a
work area larger than its monitor placed snaps off-screen;
unknown-UI research could candidate a sponsored control or
a factory reset.  Neighbours pin ordinary qualified labels,
visible string-false evidence, icon-only honest unknown,
blank frames, dialog human family and exact window snaps.
"""
from __future__ import annotations

import pytest

from friday.human.perception import (
    Element, Observation, clean_element_state, diff,
    observation_from_dom, observation_from_uia, scope_widened)


def _obs(elements, **kw):
    kw.setdefault("title", "Panel")
    return Observation(surface="browser",
                       url="https://x.example/",
                       elements=tuple(elements), **kw)


def _el(name, role="button", ref="e0", bounds=(0, 0, 120, 32),
        **kw):
    return Element(ref=ref, role=role, name=name,
                   bounds=bounds, **kw)


# ---- 1 scope widening: other/every/entire/permanent/factory
@pytest.mark.parametrize("query,label", [
    ("Close", "Close other tabs"),
    ("Mute", "Mute others"),
    ("Sign out", "Sign out other devices"),
    ("Delete", "Delete every photo"),
    ("Allow", "Allow on every visit"),
    ("Delete", "Delete entire chat"),
    ("Delete", "Delete whole library"),
    ("Delete", "Permanent delete"),
    ("Reset", "Factory reset"),
    ("हटवा", "संपूर्ण हटवा"),
    ("हटवा", "सारा हटवा"),
    ("हटवा", "इतर चॅट हटवा"),
    ("मिटाएँ", "पूरा मिटाएँ"),
])
def test_scope_widened_round3_refused(query, label):
    assert scope_widened(query, label) is True
    with pytest.raises(LookupError):
        _obs([_el(label)]).find(query)
    assert all(c["score"] < 0.75
               for c in _obs([_el(label)]).candidates(query))


@pytest.mark.parametrize("query,label", [
    ("Close", "Close tab"),
    ("Delete", "Delete photo"),
    ("Archive", "Archive chat"),
    ("Save", "Save changes"),
    ("Close other tabs", "Close other tabs"),
    ("Factory reset", "Factory reset"),
])
def test_ordinary_and_exact_scope_labels_still_match(query, label):
    assert _obs([_el(label)]).find(query) is not None


def test_generic_other_label_is_not_widened():
    # Weak scope words widen only a label carrying the
    # query; a bare "Other" row is ordinary furniture.
    assert scope_widened("Archive", "Other") is False
    assert _obs([_el("Other")]).find("Other") is not None


def test_scope_widened_visible_text_round3():
    obs = _obs([_el("Close", text="Close other tabs")])
    with pytest.raises(LookupError):
        obs.find("Close")


# ---- 2 sponsored evidence spellings + lane survival
@pytest.mark.parametrize("attrs", [
    {"isAd": True}, {"is_ad": 1}, {"sponsored": "yes"},
    {"promoted": "true"}, {"data-ad": True},
    {"sponsored_badge": "Sponsored"},
    {"badge": "प्रचारित"}, {"ad_label": "जाहिरात"},
])
def test_sponsored_attr_spellings_demoted(attrs):
    obs = _obs([_el("Shoes", attrs=attrs),
                _el("Shoes", ref="e1", bounds=(0, 40, 120, 32))])
    assert obs.find("Shoes").bounds[1] == 40
    assert obs.candidates("Shoes")[0]["bounds"][1] == 40


@pytest.mark.parametrize("label", [
    "प्रचारित Shoes", "स्पॉन्सर्ड Shoes", "जाहिरात Shoes",
])
def test_devanagari_sponsored_label_demoted(label):
    obs = _obs([_el(label),
                _el("Buy shoes", ref="e1", bounds=(0, 40, 120, 32))])
    cands = obs.candidates("Shoes")
    assert cands[0]["label"] == "Buy shoes"
    assert cands[0]["score"] > cands[1]["score"]


@pytest.mark.parametrize("extra", [
    {"isAd": True}, {"sponsored": True}, {"promoted": "true"},
])
def test_dom_row_sponsored_evidence_survives(extra):
    row = {"ref": "e0", "role": "button", "name": "Shoes",
           "text": "Shoes", "value": "", "enabled": True,
           "bounds": [0, 0, 120, 32], "selector": "#a",
           "type": "", **extra}
    row2 = {k: v for k, v in row.items() if k not in extra}
    row2.update(ref="e1", bounds=[0, 40, 120, 32])
    obs = observation_from_dom({
        "title": "Panel", "url": "https://x.example/",
        "elements": [row, row2], "text": "",
        "truncated": False, "total_seen": 2})
    assert obs.find("Shoes").bounds[1] == 40


def test_sponsored_false_evidence_not_demoted():
    obs = _obs([_el("Shoes", attrs={"sponsored": False,
                                    "is_ad": "false"})])
    assert obs.candidates("Shoes")[0]["score"] == 1.0


# ---- 3 hidden evidence: homoglyph keys, string booleans, CSS
@pytest.mark.parametrize("attrs", [
    {"аria-hidden": "true"},      # Cyrillic а
    {"enаbled": False},
    {"hiddеn": True},             # Cyrillic е
    {"transform": "matrix(0, 0, 0, 0, 0, 0)"},
    {"transform": "translateX(-9999px)"},
    {"transform": "translate(-9999px, 0)"},
    {"transform": "scale(0.001)"},
    {"transform": "scaleX(0.01)"},
    {"clip-path": "inset(100% 0 0 0)"},
    {"clip-path": "inset(0 0 100% 0)"},
    {"clip-path": "circle(0%)"},
    {"width": 0},
    {"height": "0px"},
])
def test_hidden_round3_not_a_target(attrs):
    obs = _obs([_el("Archive", attrs=attrs)])
    assert obs.elements[0].enabled is False, attrs
    assert obs.find("Archive") is None


@pytest.mark.parametrize("attrs", [
    {"aria-hidden": "false"},
    {"hidden": "false"},
    {"disabled": "false"},
    {"occluded": "false"},
    {"inert": "false"},
    {"visible": "true"},
    {"enabled": "true"},
    {"opacity": "1"},
    {"transform": "translateX(-4px)"},
    {"transform": "scale(0.5)"},
    {"clip-path": "inset(10% 0 0 0)"},
    {"width": 120},
])
def test_visible_string_evidence_stays_a_target(attrs):
    obs = _obs([_el("Archive", attrs=attrs)])
    assert obs.find("Archive") is not None, attrs


@pytest.mark.parametrize("bounds", [(0, 0, 0, 32), (0, 0, 120, 0),
                                    (0, 0, -5, 32)])
def test_zero_size_bounds_not_a_target(bounds):
    obs = _obs([_el("Save", bounds=bounds)])
    assert obs.elements[0].enabled is False
    assert obs.find("Save") is None


def test_unknown_bounds_still_groundable_by_label():
    # No geometry is unknown placement, not invisibility:
    # selector/keyboard lanes may still name the control.
    assert _obs([_el("Save", bounds=None)]).find("Save") \
        is not None


def test_homoglyph_secret_attr_key_dropped():
    el = _el("Save", attrs={"pаssword": "hunter2secret",
                            "tоken": "abc123xyz"})
    assert "hunter2secret" not in str(el.attrs)
    assert "abc123xyz" not in str(el.attrs)


def test_dom_row_string_false_stays_target():
    row = {"ref": "e0", "role": "button", "name": "Archive",
           "text": "Archive", "value": "", "enabled": "true",
           "aria-hidden": "false", "bounds": [0, 0, 120, 32],
           "selector": "#a", "type": ""}
    obs = observation_from_dom({
        "title": "Panel", "url": "https://x.example/",
        "elements": [row], "text": "", "truncated": False,
        "total_seen": 1})
    assert obs.find("Archive") is not None


# ---- 4 reading identity: engine names, confidence shapes
@pytest.mark.parametrize("source", [
    "tesseract", "pytesseract", "easyocr", "paddleocr",
    "rapidocr", "screenshot", "Screenshot-OCR",
])
def test_reading_engine_names_cap_candidate(source):
    obs = _obs([_el("Delete", attrs={
        "source": source, "confidence": 0.42})])
    cands = obs.candidates("Delete")
    assert cands and cands[0]["score"] <= 0.42, cands
    assert cands[0].get("source") in ("ocr", "vision")
    assert obs.find("Delete", exact_only=True) is None


def test_screenshot_observation_is_a_reading():
    obs = _obs([_el("Delete")], source="screenshot")
    assert obs.candidates("Delete")[0]["score"] < 1.0
    assert obs.find("Delete", exact_only=True) is None


def test_percent_string_confidence_caps():
    obs = _obs([_el("Delete", attrs={
        "source": "ocr", "confidence": "42%"})], source="ocr")
    assert obs.candidates("Delete")[0]["score"] <= 0.42


@pytest.mark.parametrize("conf", [150, -5, "high", True])
def test_corrupt_confidence_caps_below_absent(conf):
    obs = _obs([_el("Delete", attrs={
        "source": "ocr", "confidence": conf})], source="ocr")
    assert obs.candidates("Delete")[0]["score"] <= 0.5


def test_structural_exact_twin_beats_ocr_twin():
    obs = _obs([
        _el("Delete", attrs={"source": "ocr",
                             "confidence": 0.99}),
        _el("Delete", ref="e1", bounds=(0, 40, 120, 32))])
    assert obs.find("Delete").bounds[1] == 40
    assert obs.find("Delete", exact_only=True).bounds[1] == 40


def test_two_ocr_twins_still_ambiguous():
    obs = _obs([
        _el("Delete", attrs={"source": "ocr",
                             "confidence": 0.99}),
        _el("Delete", ref="e1", bounds=(0, 40, 120, 32),
            attrs={"source": "ocr", "confidence": 0.99})])
    with pytest.raises(LookupError):
        obs.find("Delete")


def test_uia_reading_source_capped():
    obs = observation_from_uia("App", [{
        "ref": "e0", "role": "button", "name": "Delete",
        "bounds": [0, 0, 120, 32],
        "attrs": {"source": "tesseract", "confidence": 0.4}}])
    assert obs.candidates("Delete")[0]["score"] <= 0.4


# ---- 5 summary / hash / state / diff honesty
def test_summary_marks_cap_overflow():
    obs = _obs([_el(f"Item {i}", ref=f"e{i}",
                    bounds=(0, i * 40, 120, 32))
                for i in range(10)])
    summary = obs.summary(limit=2)
    assert "more" in summary and "8" in summary


def test_summary_marks_reading_and_truncated_label():
    obs = _obs([_el("Delete", attrs={"source": "ocr",
                                     "confidence": 0.4},
                    label_truncated=True)], source="ocr")
    summary = obs.summary()
    assert "ocr" in summary
    assert "label-truncated" in summary


def test_summary_corrupt_visibility_and_partial_reason():
    obs = _obs([_el("Save")], geometry={
        "page_visible": "false", "window_minimized": 1,
        "partial_reasons": "canvas-only content"})
    summary = obs.summary()
    assert "not-visible" in summary
    assert "minimized" in summary
    assert "canvas-only" in summary


def test_layout_hash_sees_text_badge_source_process():
    base = _obs([_el("Delete", text="Delete photo")])
    assert base.layout_hash != _obs(
        [_el("Delete", text="Delete account")]).layout_hash
    assert base.layout_hash != _obs(
        [_el("Delete", text="Delete photo",
             attrs={"badge": "Sponsored"})]).layout_hash
    assert base.layout_hash != _obs(
        [_el("Delete", text="Delete photo")],
        source="ocr").layout_hash
    assert base.layout_hash != _obs(
        [_el("Delete", text="Delete photo")],
        process="other.exe").layout_hash


def test_posinset_beyond_setsize_is_unknown_position():
    state = clean_element_state(
        {"aria-posinset": "9", "aria-setsize": "5"})
    assert "aria-posinset" not in state
    assert state.get("aria-setsize") == "5"
    ok = clean_element_state(
        {"aria-posinset": 3.0, "aria-setsize": "5"})
    assert ok == {"aria-posinset": "3", "aria-setsize": "5"}


def test_checked_mixed_is_indeterminate_state():
    assert clean_element_state({"checked": "mixed"}) == \
        {"aria-checked": "mixed"}


@pytest.mark.parametrize("label,leak", [
    ("Call 98765 43210", "98765"),
    ("Email shreesh@example.com", "shreesh@example.com"),
    ("Call +91 9876543210", "9876543210"),
])
def test_diff_labels_redact_pii(label, leak):
    d = diff(_obs([]), _obs([_el(label)]))
    assert d.appeared and leak not in str(d.appeared)


def test_contains_never_answers_for_password_value():
    obs = _obs([_el("Password", role="textbox",
                    value="hunter2secret",
                    attrs={"type": "password"})])
    assert obs.contains("hunter2secret") is False
    assert obs.contains("Password") is True


def test_icon_only_is_honest_unknown():
    for name in ("", "🗑", "×"):
        obs = _obs([_el(name)])
        assert obs.find("Delete") is None
        assert obs.find("Close") is None
        assert obs.candidates("Delete") == [] or all(
            c["score"] < 0.75 for c in obs.candidates("Delete"))


# ---- 6 window/monitor/DPI exactness round 3
def _win(**kw):
    row = {"hwnd": 11, "pid": 101, "process": "app.exe",
           "title": "Notes", "rect": (100, 100, 800, 600),
           "minimized": False, "maximized": False,
           "cloaked": False, "topmost": False,
           "foreground": False, "responding": True}
    row.update(kw)
    return row


def test_point_occluded_absent_target_is_unknown():
    from friday.human.window_state import point_occluded
    assert point_occluded((200, 200), _win(), []) is True
    far = _win(hwnd=12, pid=102, rect=(2000, 0, 100, 100))
    assert point_occluded((200, 200), _win(), [far]) is True


def test_point_occluded_corrupt_front_rect_is_unknown():
    from friday.human.window_state import point_occluded
    front = _win(hwnd=12, pid=102, rect=None)
    assert point_occluded(
        (200, 200), _win(), [front, _win()]) is True
    # A pinned/not-running front row covers nothing.
    pinned = _win(hwnd=12, pid=102, running=False)
    assert point_occluded(
        (200, 200), _win(), [pinned, _win()]) is False
    # Clear z-order still reads clear.
    behind = _win(hwnd=12, pid=102)
    assert point_occluded(
        (200, 200), _win(), [_win(), behind]) is False


@pytest.mark.parametrize("after_kw", [
    {"minimized": None, "maximized": None},
    {"minimized": "false", "maximized": False},
    {"minimized": False, "maximized": "false"},
])
def test_restore_needs_proven_normal_state(after_kw):
    from friday.human.window_state import verify_window_action
    ok, _ = verify_window_action(
        "restore", _win(minimized=True), _win(**after_kw))
    assert ok is False
    ok, _ = verify_window_action(
        "restore", _win(minimized=True), _win())
    assert ok is True


def test_process_path_and_basename_same_identity():
    from friday.human.window_state import verify_window_action
    ok, _ = verify_window_action(
        "minimize",
        _win(process=r"C:\Apps\app.exe"),
        _win(process="app.exe", minimized=True))
    assert ok is True
    ok, _ = verify_window_action(
        "minimize", _win(process="app"),
        _win(process="app.exe", minimized=True))
    assert ok is True
    # A genuinely different process still fails identity.
    ok, _ = verify_window_action(
        "minimize", _win(process="other.exe"),
        _win(process="app.exe", minimized=True))
    assert ok is False


def test_duplicate_foreground_rows_are_ambiguous():
    from friday.human.window_state import foreground_row
    state = {"windows": [_win(foreground=True),
                         _win(hwnd=12, pid=102,
                              foreground=True)],
             "monitors": [], "complete": True}
    assert foreground_row(state) is None
    state["windows"] = [_win(foreground=True), _win()]
    assert foreground_row(state)["hwnd"] == 11


def test_work_area_larger_than_monitor_never_places_snap():
    from friday.human.window_state import snap_rect
    monitors = [{"name": "m", "rect": (0, 0, 1920, 1080),
                 "work_area": (0, 0, 4000, 4000),
                 "dpi": 96, "primary": True}]
    assert snap_rect("maximize", (100, 100, 800, 600),
                     monitors) == (0, 0, 1920, 1080)
    assert snap_rect("snap_left", (100, 100, 800, 600),
                     monitors) == (0, 0, 960, 1080)


def test_wrong_monitor_snap_still_refused():
    from friday.human.window_state import verify_window_action
    monitors = [
        {"name": "a", "rect": (0, 0, 1920, 1080),
         "work_area": (0, 0, 1920, 1040), "dpi": 96},
        {"name": "b", "rect": (1920, 0, 1920, 1080),
         "work_area": (1920, 0, 1920, 1040), "dpi": 144}]
    ok, _ = verify_window_action(
        "snap_left", _win(),
        _win(rect=(1920, 0, 960, 1040)), monitors=monitors)
    assert ok is False
    ok, _ = verify_window_action(
        "snap_left", _win(),
        _win(rect=(0, 0, 960, 1040)), monitors=monitors)
    assert ok is True


# ---- 7 unknown UI: sponsored / factory / reset suggestion-only
@pytest.mark.parametrize("target,label", [
    ("Shoes", "Sponsored Shoes"),
    ("Reset", "Factory reset"),
    ("Close", "Close other tabs"),
    ("Settings", "Reset settings"),
    ("Settings", "Deactivate account"),
])
def test_unknown_ui_unsafe_candidate_suggestion_only(target, label):
    from friday.human.unknown_ui import UnknownUiHook
    hook = UnknownUiHook(researcher=lambda q: (
        f'Click "{label}" to do it.',
        ("https://example.com/docs",)))
    result = hook.lookup(
        title="App", process="app.exe", layout_hash="h1",
        action="click", target=target,
        labels_seen=[label, "Other"])
    assert result.candidate == ""
    assert result.suggestion == label


def test_unknown_ui_ordinary_candidate_unchanged():
    from friday.human.unknown_ui import UnknownUiHook
    hook = UnknownUiHook(researcher=lambda q: (
        'Click "Archive chat" to do it.',
        ("https://example.com/docs",)))
    result = hook.lookup(
        title="App", process="app.exe", layout_hash="h1",
        action="click", target="Archive",
        labels_seen=["Archive chat", "Other"])
    assert result.candidate == "Archive chat"


# ---- 8 dialog family stays human / blank frame unverified
@pytest.mark.parametrize("title,text,buttons", [
    ("Delete account?", "Permanently deletes everything",
     ["Delete account", "Cancel"]),
    ("Payment", "Pay to continue", ["Pay now", "Cancel"]),
    ("CAPTCHA", "Verify you are human", ["Verify"]),
    ("", "", []),
])
def test_dialog_family_human(title, text, buttons):
    from friday.human.dialogs import (
        DialogSnapshot, classify_dialog)
    decision = classify_dialog(DialogSnapshot(
        title=title, texts=[text], buttons=buttons))
    assert decision.is_safe_click is False


def test_blank_frame_ocr_rows_unverified(tmp_path):
    from PIL import Image
    from friday.human.surfaces import OcrFallback
    frame = tmp_path / "black.png"
    Image.new("RGB", (800, 600), (0, 0, 0)).save(frame)
    box = [[0, 0], [120, 0], [120, 30], [0, 30]]
    obs = OcrFallback(
        engine=lambda p: ([[box, "Delete", 0.99]], None)
    ).read(str(frame))
    assert obs.elements == ()
    assert obs.truncated is True
