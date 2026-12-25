"""Overnight crazy117 holdouts: perception/OCR/vision round 2.

Unseen shapes probed at base f41aa2e2.  Gaps: the visible
text could scope-widen an exact aria name ("Delete" /
"Delete account") and still exact-match at candidate score
1.0; OCR/vision source spellings ("OCR", "screenshot_ocr",
an ocr-sourced observation with unmarked elements) claimed
exact identity; a sponsored badge riding in text/attrs was
not demoted; Hindi/Marathi scope words (सर्व/सभी/खाते) were
invisible to the [a-z] tokeniser; summary hid disabled and
truncated state; diff missed toast-in-text, element-text,
role and duplicate-geometry changes; enabled=false in attrs
stayed a target; sr-only invisible-text techniques (clip,
scale(0), transparent colour, 0px font) stayed targets;
OCR rows with tiny/negative/huge/rotated geometry became
clickable labels and a blank/corrupt real frame's fabricated
rows were trusted; a fully transparent frame read non-blank;
unknown-UI research could candidate a scope-widened control
("Archive" -> "Archive all chats"), including from cache.
Neighbours pin what must keep working: ordinary qualified
labels, narrowing aria context, organic exact twins,
below-fold rows, Devanagari exact labels, real text frames.
"""
from __future__ import annotations

import pytest

from friday.human.perception import (
    DOM_SNAPSHOT_JS, Element, Observation, diff,
    observation_from_dom, scope_widened)


def _obs(elements, **kw):
    kw.setdefault("title", "Panel")
    return Observation(surface="browser",
                       url="https://x.example/",
                       elements=tuple(elements), **kw)


def _el(name, role="button", ref="e0", bounds=(0, 0, 120, 32),
        **kw):
    return Element(ref=ref, role=role, name=name,
                   bounds=bounds, **kw)


# ---- 1 aria name vs visible text: scope never widens either way
@pytest.mark.parametrize("name,text,query", [
    ("Delete", "Delete account", "Delete"),
    ("Delete", "Delete all", "Delete"),
    ("Archive", "Archive all chats", "Archive"),
    ("Mute", "Mute everyone", "Mute"),
    ("Delete item", "Delete all", "Delete"),
    ("Close", "Close account", "Close"),
])
def test_visible_text_scope_widening_refuses(name, text, query):
    obs = _obs([_el(name, text=text)])
    with pytest.raises(LookupError):
        obs.find(query)
    cands = obs.candidates(query)
    assert all(c["score"] < 0.75 for c in cands), cands


@pytest.mark.parametrize("name,text,query", [
    ("Delete photo", "Delete", "Delete"),   # aria narrows
    ("Close dialog", "×", "Close dialog"),  # icon glyph
    ("Save changes", "Save", "Save"),
    ("Archive chat", "Archive", "Archive"),
])
def test_narrowing_aria_context_still_matches(name, text, query):
    obs = _obs([_el(name, text=text)])
    assert obs.find(query) is not None


def test_dom_js_names_from_svg_aria_and_hidden_labelledby():
    assert "svg[aria-label]" in DOM_SNAPSHOT_JS
    assert "textContent" in DOM_SNAPSHOT_JS
    # Ancestor opacity/clip hides the whole subtree.
    assert "parentElement" in DOM_SNAPSHOT_JS
    assert "clipPath" in DOM_SNAPSHOT_JS


# ---- 2 OCR/vision reading identity: spelling never exact
@pytest.mark.parametrize("source", [
    "ocr", "OCR", " ocr ", "Vision", "screenshot_ocr",
    "uia+ocr", "vision-grounding",
])
def test_reading_source_spellings_cap_candidate(source):
    obs = _obs([_el("Delete", attrs={
        "source": source, "confidence": 0.42})])
    cands = obs.candidates("Delete")
    assert cands and cands[0]["score"] <= 0.42, cands
    assert cands[0].get("source") in ("ocr", "vision")


def test_ocr_observation_unmarked_elements_are_readings():
    obs = _obs([_el("Delete")], source="ocr")
    cands = obs.candidates("Delete")
    assert cands and cands[0]["score"] < 1.0
    assert cands[0].get("source") == "ocr"
    # Mixed uia+ocr: unmarked element is structure, stays exact.
    obs = _obs([_el("Delete")], source="uia+ocr")
    assert obs.candidates("Delete")[0]["score"] == 1.0


@pytest.mark.parametrize("conf,cap", [
    ("0.42", 0.42), (42, 0.42), (0.31, 0.31),
])
def test_ocr_confidence_shapes_cap(conf, cap):
    obs = _obs([_el("Delete", attrs={
        "source": "ocr", "confidence": conf})], source="ocr")
    assert obs.candidates("Delete")[0]["score"] <= cap


def test_ocr_exact_label_is_not_exact_identity():
    obs = _obs([_el("jasleen", attrs={
        "source": "ocr", "confidence": 0.99})], source="ocr")
    assert obs.find("jasleen", exact_only=True) is None
    # Ordinary grounding may still use the reading.
    assert obs.find("jasleen") is not None
    obs = _obs([_el("jasleen")], source="vision")
    assert obs.find("jasleen", exact_only=True) is None


def test_rotated_reading_caps_candidate():
    obs = _obs([_el("Delete", attrs={
        "source": "ocr", "confidence": 0.99,
        "rotated": True})], source="ocr")
    assert obs.candidates("Delete")[0]["score"] <= 0.65


# ---- 3 sponsored/badge demotion wherever the badge rides
def test_sponsored_badge_in_text_demoted_and_organic_wins():
    obs = _obs([
        _el("Shoes", text="Sponsored"),
        _el("Shoes", ref="e1", bounds=(0, 40, 120, 32))])
    cands = obs.candidates("Shoes")
    assert cands[0]["score"] == 1.0
    assert cands[1]["score"] < 1.0
    assert obs.find("Shoes").bounds[1] == 40


def test_sponsored_badge_attr_demoted():
    obs = _obs([
        _el("Shoes", attrs={"badge": "Sponsored"}),
        _el("Shoes", ref="e1", bounds=(0, 40, 120, 32))])
    assert obs.find("Shoes").bounds[1] == 40
    cands = obs.candidates("Shoes")
    assert cands[0]["bounds"][1] == 40


def test_ad_badge_label_demoted_below_organic():
    obs = _obs([
        _el("Ad Shoes"),
        _el("Buy shoes", ref="e1", bounds=(0, 40, 120, 32))])
    cands = obs.candidates("Shoes")
    assert cands[0]["label"] == "Buy shoes"


def test_sponsored_query_itself_not_demoted():
    obs = _obs([_el("Sponsored Shoes")])
    assert obs.candidates("Sponsored Shoes")[0]["score"] == 1.0


# ---- 4 Hindi/Marathi scope + sponsored words
@pytest.mark.parametrize("query,label", [
    ("हटवा", "सर्व हटवा"),
    ("मिटाएँ", "सभी मिटाएँ"),
    ("हटवा", "खाते हटवा"),
    ("मिटाएँ", "खाता मिटाएँ"),
    ("पाठवा", "सगळ्यांना पाठवा"),
])
def test_devanagari_scope_widened_refused(query, label):
    assert scope_widened(query, label) is True
    obs = _obs([_el(label)])
    with pytest.raises(LookupError):
        obs.find(query)


def test_devanagari_exact_and_qualified_still_match():
    obs = _obs([_el("सर्व हटवा")])
    assert obs.find("सर्व हटवा") is not None
    obs = _obs([_el("फोटो हटवा")])
    assert obs.find("हटवा") is not None


def test_devanagari_sponsored_demoted():
    obs = _obs([
        _el("प्रायोजित Shoes"),
        _el("Buy shoes", ref="e1", bounds=(0, 40, 120, 32))])
    assert obs.candidates("Shoes")[0]["label"] == "Buy shoes"


# ---- 5 hidden/disabled evidence shapes
@pytest.mark.parametrize("attrs", [
    {"enabled": False},
    {"enabled": "false"},
    {"isEnabled": False},
    {"clickable": False},
    {"display": 123},
    {"visibility": "banana"},
    {"clip": "rect(0 0 0 0)"},
    {"clip-path": "inset(100%)"},
    {"transform": "scale(0)"},
    {"transform": "scaleX(0)"},
    {"font-size": "0px"},
    {"color": "transparent"},
    {"color": "rgba(0, 0, 0, 0)"},
    {"text-indent": "-9999px"},
])
def test_invisible_or_disabled_attrs_not_a_target(attrs):
    obs = _obs([_el("Archive", attrs=attrs)])
    assert obs.elements[0].enabled is False, attrs
    assert obs.find("Archive") is None


@pytest.mark.parametrize("attrs", [
    {"enabled": True},
    {"transform": "scale(1)"},
    {"transform": "translateX(4px)"},
    {"font-size": "14px"},
    {"color": "rgb(0, 0, 0)"},
    {"visibility": "visible"},
    {"display": "flex"},
    {"clip-path": "inset(0)"},
])
def test_visible_attrs_stay_a_target(attrs):
    obs = _obs([_el("Archive", attrs=attrs)])
    assert obs.find("Archive") is not None, attrs


# ---- 6 summary honesty: disabled / truncated / not visible
def test_summary_marks_disabled_and_truncated():
    obs = _obs([_el("Delete", enabled=False),
                _el("Save", ref="e1", bounds=(0, 40, 120, 32))],
               truncated=True, total_seen=9)
    summary = obs.summary()
    assert "truncated" in summary
    delete_line = [ln for ln in summary.splitlines()
                   if "Delete" in ln][0]
    assert "disabled" in delete_line
    save_line = [ln for ln in summary.splitlines()
                 if "Save" in ln][0]
    assert "disabled" not in save_line


def test_summary_marks_hidden_page():
    obs = _obs([_el("Save")],
               geometry={"page_visible": False})
    assert "not-visible" in obs.summary()


# ---- 7 diff: toast text, element text, role, duplicates
def test_diff_toast_in_page_text_is_change():
    before = _obs([_el("Save")], text="Home")
    after = _obs([_el("Save")], text="Home Saved successfully")
    d = diff(before, after)
    assert d.content_changed is True
    assert d.changed is True


def test_diff_element_text_change_is_change():
    before = _obs([_el("Delete", text="Delete photo")])
    after = _obs([_el("Delete", text="Delete account")])
    d = diff(before, after)
    assert d.text_changed
    assert d.changed is True


def test_diff_role_change_is_change():
    before = _obs([_el("Save")])
    after = _obs([_el("Save", role="link")])
    d = diff(before, after)
    assert d.role_changed
    assert d.changed is True


def test_diff_duplicate_enabled_flip_and_geometry_ambiguous():
    before = _obs([_el("Delete"),
                   _el("Delete", ref="e1",
                       bounds=(0, 40, 120, 32))])
    # Which duplicate moved is ambiguous: geometry stays
    # unreported for duplicate labels (pinned semantics).
    after = _obs([_el("Delete"),
                  _el("Delete", ref="e1",
                      bounds=(0, 400, 120, 32))])
    assert not diff(before, after).moved
    # Enabled multiset is pairing-independent fact.
    after = _obs([_el("Delete"),
                  _el("Delete", ref="e1",
                      bounds=(0, 40, 120, 32), enabled=False)])
    assert diff(before, after).enabled_changed


def test_diff_identical_is_no_change():
    before = _obs([_el("Save", text="Save")], text="Home")
    after = _obs([_el("Save", text="Save")], text="Home")
    assert diff(before, after).changed is False


def test_diff_layout_only_is_not_content_change():
    before = _obs([_el("Save")], text="Home")
    after = _obs([_el("Save", bounds=(0, 90, 120, 32))],
                 text="Home")
    d = diff(before, after)
    assert d.moved and d.content_changed is False
    assert not d.appeared and not d.text_changed


# ---- 8 OCR fallback geometry + frame honesty
def _ocr_read(rows, path="shot.png"):
    from friday.human.surfaces import OcrFallback
    return OcrFallback(
        engine=lambda p: (rows, None)).read(path)


def _box(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


@pytest.mark.parametrize("box", [
    _box(0, 0, 60, 2),          # tiny height: unreadable
    _box(0, 0, 2, 30),          # tiny width
    _box(-500, -500, 100, 30),  # negative origin: fabricated
    _box(0, 0, 10000, 5000),    # whole-screen "label"
    _box(0, 0, 120, 2000),      # implausible height
])
def test_ocr_implausible_geometry_dropped(box):
    obs = _ocr_read([[box, "Delete", 0.99]])
    assert obs.elements == ()
    assert obs.find("Delete") is None


def test_ocr_rotated_box_marked_and_capped():
    diamond = [[50, 0], [100, 50], [50, 100], [0, 50]]
    obs = _ocr_read([[diamond, "Delete", 0.99]])
    assert obs.elements
    assert obs.elements[0].attrs.get("rotated") is True
    assert obs.candidates("Delete")[0]["score"] <= 0.65


def test_ocr_vertical_text_marked_rotated():
    obs = _ocr_read([[_box(0, 0, 30, 200), "Delete", 0.99]])
    assert obs.elements[0].attrs.get("rotated") is True


def test_ocr_ordinary_row_unchanged():
    obs = _ocr_read([[_box(10, 10, 120, 30), "Archive", 0.97]])
    assert obs.find("Archive") is not None
    assert not obs.elements[0].attrs.get("rotated")


def test_ocr_blank_real_frame_rows_not_trusted(tmp_path):
    from PIL import Image
    frame = tmp_path / "blank.png"
    Image.new("RGB", (800, 600), (0, 0, 0)).save(frame)
    obs = _ocr_read([[_box(0, 0, 120, 30), "Delete", 0.99]],
                    path=str(frame))
    assert obs.elements == ()
    assert obs.truncated is True  # blank proves no absence


def test_ocr_corrupt_real_frame_refused(tmp_path):
    from friday.errors import SurfaceUnavailable
    frame = tmp_path / "corrupt.png"
    frame.write_bytes(b"not an image at all, really")
    with pytest.raises(SurfaceUnavailable):
        _ocr_read([[_box(0, 0, 120, 30), "Delete", 0.99]],
                  path=str(frame))


def test_ocr_text_frame_rows_trusted(tmp_path):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (800, 600), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    for i in range(8):
        draw.rectangle([50, 50 + i * 40, 450, 64 + i * 40],
                       fill=(0, 0, 0))
    frame = tmp_path / "text.png"
    img.save(frame)
    obs = _ocr_read([[_box(50, 50, 120, 30), "Archive", 0.97]],
                    path=str(frame))
    assert obs.find("Archive") is not None


def test_ocr_secret_row_redacted_in_summary():
    obs = _ocr_read([[_box(0, 0, 220, 30),
                      "Your OTP is 482913", 0.99]])
    assert "482913" not in obs.summary()
    assert "482913" not in str(obs.candidates("Your"))


# ---- 9 screenshot blank assessment: alpha is invisible
def test_assess_blank_transparent_pattern_is_blank(tmp_path):
    from PIL import Image, ImageDraw
    from friday.human.vision_loop import assess_blank
    img = Image.new("RGBA", (800, 600), (0, 0, 0, 0))
    ImageDraw.Draw(img).rectangle(
        [100, 100, 700, 500], fill=(255, 255, 255, 0))
    path = tmp_path / "transparent.png"
    img.save(path)
    assert assess_blank(str(path)) is True


def test_assess_blank_opaque_text_not_blank(tmp_path):
    from PIL import Image, ImageDraw
    from friday.human.vision_loop import assess_blank
    img = Image.new("RGBA", (800, 600), (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)
    for i in range(8):
        draw.rectangle([50, 50 + i * 40, 450, 64 + i * 40],
                       fill=(0, 0, 0, 255))
    path = tmp_path / "opaque.png"
    img.save(path)
    assert assess_blank(str(path)) is False


def test_assess_blank_corrupt_is_unknown(tmp_path):
    from friday.human.vision_loop import assess_blank
    path = tmp_path / "corrupt.png"
    path.write_bytes(b"\x89PNG not really")
    assert assess_blank(str(path)) is None


# ---- 10 unknown UI: docs never widen scope, cache included
@pytest.mark.parametrize("target,label", [
    ("Archive", "Archive all chats"),
    ("Mute", "Mute everyone"),
    ("Close", "Close account"),
    ("हटवा", "सर्व हटवा"),
])
def test_unknown_ui_scope_widened_not_candidate(target, label):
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


def test_unknown_ui_ordinary_candidate_still_works():
    from friday.human.unknown_ui import UnknownUiHook
    hook = UnknownUiHook(researcher=lambda q: (
        'Click "Archive chat" to do it.',
        ("https://example.com/docs",)))
    result = hook.lookup(
        title="App", process="app.exe", layout_hash="h1",
        action="click", target="Archive",
        labels_seen=["Archive chat", "Other"])
    assert result.candidate == "Archive chat"


def test_unknown_ui_cached_widened_candidate_revalidated():
    from friday.human.unknown_ui import UnknownUiHook
    hook = UnknownUiHook(researcher=lambda q: (
        'Click "Archive all chats" to do it.',
        ("https://example.com/docs",)))
    first = hook.lookup(
        title="App", process="app.exe", layout_hash="h1",
        action="click", target="Archive",
        labels_seen=["Archive all chats", "Other"])
    second = hook.lookup(
        title="App", process="app.exe", layout_hash="h1",
        action="click", target="Archive",
        labels_seen=["Archive all chats", "Other"])
    assert first.candidate == ""
    assert second.candidate == ""
    assert second.from_cache is True


def test_unknown_ui_canvas_no_labels_suggestion_only():
    from friday.human.unknown_ui import UnknownUiHook
    hook = UnknownUiHook(researcher=lambda q: (
        'Click "Play" to start.',
        ("https://example.com/docs",)))
    result = hook.lookup(
        title="Game", process="game.exe", layout_hash="h9",
        action="click", target="Start", labels_seen=[])
    assert result.candidate == ""
    assert result.suggestion == "Play"


# ---- 11 DOM row badge/source evidence survives the lane
def test_dom_row_badge_and_source_survive():
    row = {"ref": "e0", "role": "button", "name": "Shoes",
           "text": "Shoes", "value": "", "enabled": True,
           "bounds": [0, 0, 120, 32], "selector": "#a",
           "type": "", "badge": "Sponsored"}
    row2 = dict(row, ref="e1", bounds=[0, 40, 120, 32])
    del row2["badge"]
    obs = observation_from_dom({
        "title": "Panel", "url": "https://x.example/",
        "elements": [row, row2], "text": "",
        "truncated": False, "total_seen": 2})
    assert obs.find("Shoes").bounds[1] == 40
