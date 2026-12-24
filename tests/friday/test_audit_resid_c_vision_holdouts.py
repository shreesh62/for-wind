"""Audit residuals stream C (vision) holdouts.

Two defects, general form:
1. Soft-uncertainty was decided by string-prefix matching, so
   caller wording could spoof a soft proceed, and soft-proceed
   callers were not required to produce after-state proof.
2. Neighbour-field crops could carry secrets to a vision model
   whenever sensitive_bounds was not supplied.

Unseen labels/layouts throughout; traps are phrasing, layout and
provenance variations, not specific apps/titles.
"""
from __future__ import annotations

import ast
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from friday.human.vision_loop import Candidate, Expectation, Reason, ReasonCode, VisionClosedLoop, coerce_reasons, crop_region, mask_neighbour_regions, ocr_row_is_sensitive

WIN = (0, 0, 1000, 700)
ROW = (300, 300, 400, 48)          # target control
REGION = crop_region(WIN, ROW)     # (276, 234, 448, 180)
TARGET_GREEN = (20, 180, 60)
SECRET_RED = (255, 0, 0)


def scene_bytes(region=REGION, target=ROW):
    """Crop-sized frame: green target, red neighbour secret
    block above it, white elsewhere, dark neighbour stripes."""
    img = Image.new("RGB", (region[2], region[3]), (250, 250, 250))
    draw = ImageDraw.Draw(img)
    for x in range(0, region[2], 16):
        draw.rectangle([x, region[3] - 30, x + 7, region[3] - 1],
                       fill=(30, 30, 30))
    # Neighbour secret block (above target, inside crop).
    draw.rectangle([30, 8, 210, 34], fill=SECRET_RED)
    if target:
        tx, ty = target[0] - region[0], target[1] - region[1]
        draw.rectangle([tx, ty, tx + target[2] - 1,
                        ty + target[3] - 1], fill=TARGET_GREEN)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class Capture:
    def __init__(self, data=None, fail=False):
        self.data = data
        self.fail = fail
        self.regions = []

    def __call__(self, region):
        self.regions.append(tuple(region))
        if self.fail:
            raise RuntimeError("capture unavailable")
        return self.data if self.data is not None \
            else scene_bytes(tuple(region))


class Vision:
    def __init__(self, match=True, kind="button", label="Sign in"):
        self.calls = []
        self.prompts = []
        self.pixels = {}
        self.verdict = {"match": match, "observed_label": label,
                        "observed_kind": kind,
                        "modal_present": False,
                        "occluded": False, "confidence": 0.92,
                        "note": "synthetic"}

    def __call__(self, prompt, path):
        self.calls.append(path)
        self.prompts.append(prompt)
        with Image.open(path) as img:
            rgb = img.convert("RGB")
            w, h = rgb.size
            self.pixels = {
                "secret": rgb.getpixel((60, 20)),
                "target": rgb.getpixel((w // 2, h // 2 + 20)),
                "neighbour": rgb.getpixel((10, h - 12)),
                "size": (w, h),
            }
        return json.dumps(self.verdict)


def expect(**kw):
    base = dict(action="click", label="Sign in", kind="button",
                consequential=True, window_rect=WIN,
                target_bounds=ROW)
    base.update(kw)
    return Expectation(**base)


def cand(label="Sign in", **kw):
    base = dict(kind="button", bounds=ROW, highlighted=True)
    base.update(kw)
    return Candidate(label=label, **base)


def ocr_of(rows):
    return lambda path, region: list(rows)


# ------------------------------------------------- 1. typed reasons
SPOOF_STRINGS = [
    "highlight inferred from first-row position",
    "highlight inferred: same title also present as episode",
    "no highlighted candidate verified",
    "no highlighted candidate, but a modal covers it",
    "foreground state unknown for highlight activation",
    "structured scan was truncated",
    "candidate came from ocr, not structure",
    "candidate came from vision",
    "HIGHLIGHT_INFERRED",
    "highlight_inferred",
    "no_highlighted_candidate",
    "  highlight inferred from position",
    "Highlight Inferred From Position",
    "soft uncertainty",
    "structured soft-uncertainty",
    "same title also present as episode and chosen kind is "
    "unnamed",
]


@pytest.mark.parametrize("spoof", SPOOF_STRINGS)
def test_caller_string_never_soft_proceeds(spoof):
    # No capture, no readers: only a (spoofed) soft reason
    # could proceed.  Even with after_proof declared, a
    # string is hard uncertainty.
    vl = VisionClosedLoop(capture=None, vision=None, ocr=None)
    d = vl.verify_before(
        expect(after_proof=True), [cand()], foreground=True,
        uncertainty=(spoof,))
    assert not d.ok and not d.soft_proceed
    assert ReasonCode.CALLER_UNCERTAINTY in d.reason_codes


@pytest.mark.parametrize("spoof", SPOOF_STRINGS)
def test_caller_string_with_capture_no_reader_refuses(spoof):
    vl = VisionClosedLoop(capture=Capture(), vision=None,
                          ocr=None)
    d = vl.verify_before(
        expect(after_proof=True), [cand()], foreground=True,
        uncertainty=(spoof,))
    assert not d.ok


def test_reason_code_is_not_a_string():
    assert not issubclass(ReasonCode, str)
    assert ReasonCode.HIGHLIGHT_INFERRED != "highlight_inferred"
    assert "highlight_inferred" not in {
        ReasonCode.HIGHLIGHT_INFERRED}
    # A Reason whose code merely spells a soft value is hard.
    fake = Reason("highlight_inferred", "trap in disguise")
    assert not fake.is_soft
    assert coerce_reasons([fake])[0].code is \
        ReasonCode.CALLER_UNCERTAINTY
    assert coerce_reasons([12345])[0].code is \
        ReasonCode.CALLER_UNCERTAINTY
    assert coerce_reasons(["", "  ", None]) == []


def test_typed_soft_plus_string_trap_is_hard():
    vl = VisionClosedLoop(capture=None, vision=None)
    d = vl.verify_before(
        expect(after_proof=True), [cand()], foreground=True,
        uncertainty=(
            Reason(ReasonCode.HIGHLIGHT_INFERRED,
                   "highlight inferred from position"),
            "same title also present as episode"))
    assert not d.ok


def test_typed_soft_plus_hard_typed_is_hard():
    vl = VisionClosedLoop(capture=None, vision=None)
    d = vl.verify_before(
        expect(after_proof=True), [cand()], foreground=True,
        uncertainty=(
            Reason(ReasonCode.HIGHLIGHT_INFERRED, "inferred"),
            Reason(ReasonCode.SAME_TITLE_TRAP, "trap")))
    assert not d.ok
    assert ReasonCode.SAME_TITLE_TRAP in d.reason_codes


def test_typed_soft_with_after_proof_proceeds_marked():
    vl = VisionClosedLoop(capture=None, vision=None)
    d = vl.verify_before(
        expect(after_proof=True), [cand()], foreground=True,
        uncertainty=(Reason(
            ReasonCode.HIGHLIGHT_INFERRED,
            "highlight inferred from first-row position"),))
    assert d.ok and d.soft_proceed and d.requires_after_proof
    assert "after-state proof" in d.reason


def test_typed_soft_without_after_proof_refuses():
    vl = VisionClosedLoop(capture=None, vision=None)
    d = vl.verify_before(
        expect(after_proof=False), [cand()], foreground=True,
        uncertainty=(Reason(
            ReasonCode.HIGHLIGHT_INFERRED, "inferred"),))
    assert not d.ok and not d.soft_proceed
    assert "after-state proof" in d.reason


@pytest.mark.parametrize("kwargs,cands", [
    # no highlighted candidate (highlight activation)
    (dict(foreground=True), None),
    # foreground unknown for highlight activation
    (dict(foreground=None), "highlighted"),
    # truncated scan, unhighlighted exact candidate
    (dict(foreground=True, truncated=True), None),
    # candidate came from pixels
    (dict(foreground=True), "ocr"),
])
def test_internal_soft_reasons_need_after_proof(kwargs, cands):
    exp_kw = dict(needs_highlight=True) \
        if cands != "ocr" else {}
    if cands == "highlighted":
        candidates = [cand(highlighted=True)]
    elif cands == "ocr":
        candidates = [cand(source="ocr")]
    else:
        candidates = [cand(highlighted=False)]
    no_proof = VisionClosedLoop(capture=None, vision=None)
    d = no_proof.verify_before(
        expect(**exp_kw), candidates, **kwargs)
    assert not d.ok, d.reason
    with_proof = VisionClosedLoop(capture=None, vision=None)
    d = with_proof.verify_before(
        expect(after_proof=True, **exp_kw), candidates, **kwargs)
    assert d.ok and d.soft_proceed, d.reason
    assert all(c in {ReasonCode.NO_HIGHLIGHTED_CANDIDATE,
                     ReasonCode.FOREGROUND_UNKNOWN_HIGHLIGHT,
                     ReasonCode.SCAN_TRUNCATED,
                     ReasonCode.CANDIDATE_FROM_PIXELS}
               for c in d.reason_codes)


@pytest.mark.parametrize("kwargs,cands", [
    (dict(foreground=True, modal_present=True), [cand()]),
    (dict(foreground=True, occluded=True), [cand()]),
    (dict(foreground=True, loading=True), [cand()]),
    (dict(foreground=True),
     [cand(), cand(bounds=(300, 380, 400, 48))]),
])
def test_hard_reasons_never_soft_even_with_after_proof(
        kwargs, cands):
    vl = VisionClosedLoop(capture=None, vision=None)
    d = vl.verify_before(
        expect(after_proof=True), cands, **kwargs)
    assert not d.ok and not d.soft_proceed


def test_soft_capture_failure_still_needs_after_proof():
    vl = VisionClosedLoop(capture=Capture(fail=True),
                          vision=None)
    d = vl.verify_before(
        expect(needs_highlight=True), [cand(highlighted=False)],
        foreground=True)
    assert not d.ok
    vl = VisionClosedLoop(capture=Capture(fail=True),
                          vision=None)
    d = vl.verify_before(
        expect(needs_highlight=True, after_proof=True),
        [cand(highlighted=False)], foreground=True)
    assert d.ok and d.soft_proceed and d.captures == 1


def test_soft_ocr_inconclusive_no_vision_needs_after_proof():
    rows = [("unrelated neighbour text", (10, 10, 200, 20))]
    vl = VisionClosedLoop(capture=Capture(), vision=None,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(needs_highlight=True), [cand(highlighted=False)],
        foreground=True)
    assert not d.ok
    vl = VisionClosedLoop(capture=Capture(), vision=None,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(needs_highlight=True, after_proof=True),
        [cand(highlighted=False)], foreground=True)
    assert d.ok and d.soft_proceed


def test_sensitive_label_never_soft():
    vl = VisionClosedLoop(capture=None, vision=None)
    d = vl.verify_before(
        expect(label="Password", after_proof=True),
        [cand("Password")], foreground=True,
        uncertainty=(Reason(
            ReasonCode.HIGHLIGHT_INFERRED, "inferred"),))
    assert not d.ok


def test_assess_returns_typed_reasons():
    vl = VisionClosedLoop()
    state, reasons = vl.assess(
        expect(needs_highlight=True), [cand(highlighted=False)],
        foreground=None, uncertainty=("caller words",))
    assert state == "ambiguous"
    assert all(isinstance(r, Reason) for r in reasons)
    assert {r.code for r in reasons} == {
        ReasonCode.CALLER_UNCERTAINTY,
        ReasonCode.FOREGROUND_UNKNOWN_HIGHLIGHT,
        ReasonCode.NO_HIGHLIGHTED_CANDIDATE}
    assert "caller words" in str(reasons[0])


def test_no_prefix_matching_left_in_vision_loop():
    root = Path(__file__).resolve().parents[2]
    src = (root / "friday/human/vision_loop.py").read_text(
        encoding="utf-8")
    assert ".startswith(" not in src.split(
        "def verify_before")[1].split("def verify_after")[0]


# ------------------------------------------ caller audit (AST)
def _surface_tree():
    root = Path(__file__).resolve().parents[2]
    return ast.parse(
        (root / "friday/human/surfaces.py").read_text(
            encoding="utf-8"))


def test_every_consequential_click_control_declares_proof():
    """Soft-proceed audit: _click_control defaults to no
    after_proof; every consequential caller must declare the
    upstream end-state proof it actually performs (GSMTC
    identity, dialog/promo-gone scan, playback poll)."""
    tree = _surface_tree()
    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute)
                and func.attr == "_click_control"):
            continue
        kw = {k.arg: k.value for k in node.keywords}
        if isinstance(kw.get("consequential"), ast.Constant) \
                and kw["consequential"].value is True:
            checked += 1
            assert isinstance(kw.get("after_proof"),
                              ast.Constant) and \
                kw["after_proof"].value is True, \
                f"line {node.lineno}: consequential " \
                "_click_control without after_proof"
    assert checked >= 9


def test_every_gate_before_expectation_declares_proof():
    tree = _surface_tree()
    # Resolve `x = Expectation(...)` assignments so a gate
    # call passing a variable is audited at its construction.
    assigned = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and \
                isinstance(node.value, ast.Call) and \
                isinstance(node.value.func, ast.Name) and \
                node.value.func.id == "Expectation":
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assigned[target.id] = node.value
    checked = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute)
                and func.attr == "_vision_gate_before"):
            continue
        checked += 1
        expect_call = node.args[0]
        if isinstance(expect_call, ast.Name):
            expect_call = assigned[expect_call.id]
        kw = {k.arg for k in expect_call.keywords}
        assert "after_proof" in kw, \
            f"line {node.lineno}: gate-before Expectation " \
            "without after_proof declaration"
    assert checked >= 4


def test_media_uncertainty_is_typed_hard():
    from tests.friday.test_vision_closed_loop_holdouts import (
        FakeAudio, FakeWindow, surface_with_vision)
    surface = surface_with_vision(FakeWindow(), FakeAudio())
    ranked = [
        (150, 0, object(), False, "Copper Lane The Bells", "a"),
        (140, -1, object(), False,
         "Copper Lane The Bells Episode", "b"),
    ]
    out = surface._media_uncertainty(
        ranked, "Copper Lane The Bells",
        "Copper Lane by The Bells")
    assert len(out) == 1
    assert isinstance(out[0], Reason)
    assert out[0].code is ReasonCode.SAME_TITLE_TRAP
    assert not out[0].is_soft


# --------------------------------------- 2. neighbour privacy
# OCR rows in crop coords.  Target occupies y 66..114 in crop.
SECRET_LAYOUTS = [
    # label left, value right, same row above target
    [("Password", (30, 10, 110, 20)),
     ("hunter2value", (160, 10, 180, 20))],
    # label above, value below it
    [("Password", (30, 2, 110, 18)),
     ("hunter2value", (30, 24, 220, 20))],
    # value left, label right (mirrored layout)
    [("hunter2value", (30, 10, 180, 20)),
     ("Password", (300, 10, 110, 20))],
    # OTP label + code below target
    [("Verification code", (30, 130, 200, 20)),
     ("483920", (250, 130, 120, 20))],
    # bare code, no label
    [("483920", (30, 10, 120, 24))],
    # masked password dots
    [("••••••••••", (30, 10, 200, 20))],
    # API key token row
    [("sk-live-1234567890abcdef", (30, 10, 300, 20))],
    # long mixed token, unlabelled
    [("a1b2c3d4e5f6a7b8c9d0e1f2a3b4", (30, 10, 320, 20))],
    # card number
    [("4111 1111 1111 1111", (30, 10, 300, 20))],
    # PIN / CVV / passphrase / token labels with values
    [("PIN", (30, 10, 60, 20)), ("9753", (110, 10, 90, 20))],
    [("CVV2", (30, 10, 70, 20)), ("314", (120, 10, 70, 20))],
    [("Passphrase", (30, 10, 140, 20)),
     ("correct horse battery", (190, 10, 220, 20))],
    [("Access token", (30, 10, 150, 20)),
     ("tokvalue123", (190, 10, 180, 20))],
    # email neighbour (PII beside the control)
    [("someone@example.com", (30, 10, 260, 20))],
    # secret label inside the margin beside the target
    [("Password", (0, 70, 20, 20)),
     ("hunter2value", (30, 10, 180, 20))],
]


@pytest.mark.parametrize("rows", SECRET_LAYOUTS)
def test_secret_neighbour_never_reaches_vision_clear(rows):
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(), [cand(highlighted=False)], foreground=True,
        truncated=True)
    assert vision.calls, d.reason
    assert d.neighbours_masked
    # Secret block is blacked or pixelated beyond its colour;
    # target stays legible for the judge.
    assert vision.pixels["secret"] != SECRET_RED
    assert vision.pixels["target"] == TARGET_GREEN
    prompt = vision.prompts[0]
    for secret in ("hunter2value", "483920", "sk-live",
                   "4111", "9753", "someone@example.com",
                   "tokvalue123", "correct horse"):
        assert secret not in prompt


def test_neighbour_pixelated_even_without_ocr():
    # OCR unavailable/misses everything: default neighbour
    # exclusion still applies (QR/image/handwritten secrets).
    for ocr in (None, ocr_of([])):
        vision = Vision()
        vl = VisionClosedLoop(capture=Capture(), vision=vision,
                              ocr=ocr)
        d = vl.verify_before(
            expect(), [cand(highlighted=False)],
            foreground=True, truncated=True)
        assert vision.calls and d.neighbours_masked
        assert vision.pixels["secret"] != SECRET_RED
        assert vision.pixels["target"] == TARGET_GREEN


def test_neighbour_pixelated_when_ocr_raises():
    def boom(path, region):
        raise RuntimeError("ocr engine down")
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=boom)
    d = vl.verify_before(
        expect(), [cand(highlighted=False)], foreground=True,
        truncated=True)
    assert vision.calls and d.neighbours_masked
    assert vision.pixels["secret"] != SECRET_RED


@pytest.mark.parametrize("rows", [
    [("Password hunter2value", None)],
    [("483920", None)],
    [("Password", ("bad",))],
    [("api key sk-live-1234567890", (10, 10))],
    [("••••••••", None)],
])
def test_unlocatable_secret_row_withholds_vision(rows):
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(), [cand(highlighted=False)], foreground=True,
        truncated=True)
    assert vision.calls == []
    assert d.vision_withheld_privacy
    assert not d.ok  # OCR inconclusive -> refuse, fail closed
    assert "privacy" in d.reason


def test_withheld_vision_ocr_only_fallback_can_proceed():
    rows = [("Password", None),
            ("Sign in", (24, 66, 200, 24))]
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(), [cand(highlighted=False)], foreground=True,
        truncated=True)
    assert vision.calls == []
    assert d.ok and d.vision_withheld_privacy


def test_withheld_vision_ocr_modal_replans():
    rows = [("Password", None),
            ("Upgrade to Premium limited time offer",
             (30, 10, 340, 24))]
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(), [cand(highlighted=False)], foreground=True,
        truncated=True)
    assert vision.calls == []
    assert d.verdict == "replan" and d.modal_present


@pytest.mark.parametrize("exp_kw", [
    dict(target_bounds=None),                    # whole window
    dict(target_bounds=WIN),                     # target = window
    dict(target_bounds=(5000, 4000, 200, 40)),   # stale/outside
    dict(target_bounds=(300, 300, 950, 650)),    # covers crop
])
def test_no_clear_zone_withholds_vision(exp_kw):
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of([]))
    d = vl.verify_before(
        expect(**exp_kw), [cand(highlighted=False)],
        foreground=True, truncated=True)
    assert vision.calls == []
    assert d.vision_withheld_privacy and not d.ok


def test_no_clear_zone_ocr_only_after_state():
    rows = [("Sign in action completed", (30, 10, 300, 24))]
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    d = vl.verify_after(
        expect(target_bounds=None,
               after="the Sign in action completed"),
        structured_ok=None, structured_reason="read-back stale")
    assert vision.calls == []
    assert d.verdict == "verified"


def test_neighbours_safe_declaration_still_blacks_secret_rows():
    rows = [("Password", (30, 10, 110, 20)),
            ("hunter2value", (160, 10, 180, 20))]
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(neighbours_safe=True), [cand(highlighted=False)],
        foreground=True, truncated=True)
    assert vision.calls and d.ok
    # Declared-safe neighbours are visible in general, but an
    # OCR-detected secret row is blacked regardless.
    assert vision.pixels["secret"] == (0, 0, 0)
    assert "hunter2value" not in vision.prompts[0]


def test_sensitive_bounds_supplied_still_blacks_extra_secret():
    rows = [("OTP", (30, 130, 60, 20)),
            ("483920", (110, 130, 120, 20))]
    vision = Vision()
    region = REGION
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(sensitive_bounds=(
            (region[0] + 30, region[1] + 8, 180, 26),)),
        [cand(highlighted=False)], foreground=True,
        truncated=True)
    assert vision.calls and d.ok
    assert vision.pixels["secret"] == (0, 0, 0)
    assert "483920" not in vision.prompts[0]


def test_masking_failure_withholds_vision():
    vision = Vision()
    vl = VisionClosedLoop(
        capture=Capture(data=b"not an image at all"),
        vision=vision, ocr=ocr_of([]))
    d = vl.verify_before(
        expect(), [cand(highlighted=False)], foreground=True,
        truncated=True)
    assert vision.calls == []
    assert d.vision_withheld_privacy and not d.ok


def test_soft_proceed_unaffected_by_neighbour_secret():
    # No image leaves the process on soft proceed, so a
    # secret neighbour cannot leak; after-proof still required.
    vl = VisionClosedLoop(capture=None, vision=None)
    d = vl.verify_before(
        expect(needs_highlight=True, after_proof=True),
        [cand(highlighted=False)], foreground=True)
    assert d.ok and d.soft_proceed


def test_prompt_hint_keeps_target_drops_secrets():
    rows = [("Sign in", (24, 66, 200, 24)),
            ("Password hunter2value", (30, 10, 300, 20)),
            ("483920", (30, 130, 120, 20)),
            ("Neighbour Song Title Track", (30, 150, 300, 20))]
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    vl.verify_before(
        expect(), [cand(highlighted=False)], foreground=True,
        truncated=True)
    prompt = vision.prompts[0]
    assert "Sign in" in prompt
    assert "hunter2value" not in prompt
    assert "483920" not in prompt


@pytest.mark.parametrize("text,sensitive", [
    ("Password", True), ("Enter your PIN", True),
    ("483920", True), ("2026", True), ("••••••", True),
    ("sk-live-1234567890abcdef", True),
    ("someone@example.com", True),
    ("Sign in", False), ("Copper Lane Track", False),
    ("3:45", False), ("Premium", False),
    ("Next track", False),
])
def test_ocr_row_sensitive_shapes(text, sensitive):
    assert ocr_row_is_sensitive(text) is sensitive


def test_mask_neighbour_regions_direct(tmp_path):
    path = tmp_path / "crop.png"
    path.write_bytes(scene_bytes())
    assert mask_neighbour_regions(str(path), REGION, ROW, [])
    with Image.open(path) as img:
        rgb = img.convert("RGB")
        assert rgb.getpixel((60, 20)) != SECRET_RED
        assert rgb.getpixel((224, 90)) == TARGET_GREEN
    # No clear zone -> False (caller withholds).
    path.write_bytes(scene_bytes())
    assert not mask_neighbour_regions(
        str(path), REGION, None, [])
    assert not mask_neighbour_regions(
        str(path), REGION, WIN, [])


def test_cache_does_not_replay_across_privacy_shapes():
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of([]))
    args = dict(foreground=True, truncated=True)
    first = vl.verify_before(
        expect(neighbours_safe=True),
        [cand(highlighted=False)], **args)
    assert first.ok and len(vision.calls) == 1
    assert vision.pixels["secret"] == SECRET_RED
    # Same frame, no declaration: must re-consult masked,
    # not replay the unmasked verdict.
    second = vl.verify_before(
        expect(), [cand(highlighted=False)], **args)
    assert second.ok and len(vision.calls) == 2
    assert vision.pixels["secret"] != SECRET_RED


# --------------------------------- generic click integration
def _click_surface(vision=None, ocr=None, capture=None):
    from tests.friday.test_vision_closed_loop_holdouts import (
        FakeAudio, FakeWindow, surface_with_vision)
    window = FakeWindow()
    window.elements = []
    return surface_with_vision(
        window, FakeAudio(), vision=vision, ocr=ocr,
        capture=capture)


class _SeqOcr:
    def __init__(self, label_sets):
        self.label_sets = label_sets
        self.reads = 0

    def read(self, shot):
        labels = self.label_sets[
            min(self.reads, len(self.label_sets) - 1)]
        self.reads += 1
        return SimpleNamespace(elements=[
            SimpleNamespace(label=label,
                            bounds=(10, 10 + 30 * i, 320, 24))
            for i, label in enumerate(labels)])


def _send_element():
    from friday.human.perception import Element
    return Element(
        ref="o1", role="button", name="Send",
        bounds=(300, 300, 160, 44), attrs={"source": "ocr"})


def test_generic_soft_click_no_reader_refuses_before_click():
    from friday.human.surfaces import SurfaceUnavailable
    surface = _click_surface(vision=None, ocr=None)
    sent = []
    surface._pointer_clicker = lambda x, y: sent.append((x, y))
    with pytest.raises(SurfaceUnavailable):
        surface.click(_send_element())
    assert sent == []


def test_generic_soft_click_ocr_after_proof_succeeds():
    surface = _click_surface(
        vision=None,
        ocr=_SeqOcr([["unrelated neighbour"],
                     ["Send action completed"]]))
    sent = []
    surface._pointer_clicker = lambda x, y: sent.append((x, y))
    surface.click(_send_element())
    assert len(sent) == 1


def test_generic_soft_click_unverified_after_raises():
    from friday.human.surfaces import SurfaceUnavailable
    surface = _click_surface(
        vision=None, ocr=_SeqOcr([["unrelated neighbour"]]))
    sent = []
    surface._pointer_clicker = lambda x, y: sent.append((x, y))
    with pytest.raises(SurfaceUnavailable) as exc:
        surface.click(_send_element())
    assert "after-state proof" in str(exc.value)
    # Click happened; done is honestly not claimed.
    assert len(sent) == 1


def test_secret_row_bounds_outside_crop_withholds():
    # Provider returning screen coords instead of crop coords:
    # secret cannot be located in frame -> withhold, even on a
    # neighbours_safe declaration.
    rows = [("Password", (330, 310, 110, 20)),
            ("hunter2value", (460, 310, 180, 20))]
    vision = Vision()
    vl = VisionClosedLoop(capture=Capture(), vision=vision,
                          ocr=ocr_of(rows))
    d = vl.verify_before(
        expect(neighbours_safe=True), [cand(highlighted=False)],
        foreground=True, truncated=True)
    assert vision.calls == []
    assert d.vision_withheld_privacy and not d.ok


def test_dpi_scaled_frame_masking():
    # Capture at 2x the region size: clear zone and secret
    # boxes scale with the frame.
    big = Image.new("RGB", (REGION[2] * 2, REGION[3] * 2),
                    (250, 250, 250))
    draw = ImageDraw.Draw(big)
    draw.rectangle([60, 16, 420, 68], fill=SECRET_RED)
    tx, ty = (ROW[0] - REGION[0]) * 2, (ROW[1] - REGION[1]) * 2
    draw.rectangle([tx, ty, tx + ROW[2] * 2 - 1,
                    ty + ROW[3] * 2 - 1], fill=TARGET_GREEN)
    buf = io.BytesIO()
    big.save(buf, format="PNG")
    seen = {}

    def vision(prompt, path):
        with Image.open(path) as img:
            rgb = img.convert("RGB")
            seen["secret"] = rgb.getpixel((120, 40))
            seen["target"] = rgb.getpixel((448, 180))
        return json.dumps({"match": True,
                           "observed_label": "Sign in",
                           "observed_kind": "button",
                           "modal_present": False,
                           "occluded": False,
                           "confidence": 0.9, "note": ""})

    vl = VisionClosedLoop(
        capture=Capture(data=buf.getvalue()), vision=vision,
        ocr=ocr_of([("Password", (30, 10, 110, 20))]))
    d = vl.verify_before(
        expect(), [cand(highlighted=False)], foreground=True,
        truncated=True)
    assert d.ok and d.neighbours_masked
    assert seen["secret"] != SECRET_RED
    assert seen["target"] == TARGET_GREEN


def test_generic_soft_click_capture_failure_after_raises():
    from friday.human.surfaces import SurfaceUnavailable
    from tests.friday.test_vision_closed_loop_holdouts import (
        FakeVision, verdict)

    def bad_capture(region):
        raise RuntimeError("capture unavailable")

    surface = _click_surface(
        vision=FakeVision(verdict(kind="button", label="Send")),
        ocr=None, capture=bad_capture)
    sent = []
    surface._pointer_clicker = lambda x, y: sent.append((x, y))
    with pytest.raises(SurfaceUnavailable) as exc:
        surface.click(_send_element())
    assert "after-state proof" in str(exc.value)
    assert len(sent) == 1
