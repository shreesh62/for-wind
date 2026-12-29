"""Audit-fixes47 HUMAN holdouts: vision-loop consequential gating
residuals (ambiguity/modal/occlusion/low-confidence/unknown flags
must not click blind, after-proof decides, no fabricated done),
plus executor gate / confirmed-steps / perception / dialogs /
fast-DM contradictory-evidence residuals.  Fakes only."""
from __future__ import annotations

import io
import json
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from friday.human.vision_loop import (
    Candidate, Expectation, FrameCapture, Reason,
    ReasonCode, VisionClosedLoop, is_consequential_label,
    is_sensitive_label, parse_vision_verdict)

WIN = (0, 0, 800, 600)
ROW = (100, 100, 160, 40)


def _frame_bytes(blank=False):
    img = Image.new("RGB", (640, 360), (0, 0, 0))
    if not blank:
        px = img.load()
        for x in range(640):
            for y in range(360):
                px[x, y] = (255, 255, 255) \
                    if (x // 16 + y // 16) % 2 else (0, 0, 0)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _expect(**kw):
    base = dict(action="click", label="Delete account",
                kind="button", consequential=True,
                window_rect=WIN, target_bounds=ROW,
                neighbours_safe=True)
    base.update(kw)
    return Expectation(**base)


def _dup_cands(label="Delete account"):
    return [Candidate(label=label, kind="button", bounds=ROW),
            Candidate(label=label, kind="button",
                      bounds=(300, 100, 160, 40))]


def _loop(vision=None, ocr=None, capture=None):
    return VisionClosedLoop(
        capture=capture or (lambda region: _frame_bytes()),
        ocr=ocr, vision=vision)


def _verdict(**over):
    v = {"match": True, "observed_label": "Delete account",
         "observed_kind": "button", "modal_present": False,
         "occluded": False, "confidence": 0.9, "note": ""}
    v.update(over)
    return json.dumps(v)


# -- structured assessment -------------------------------------------

def test_truncated_exact_candidate_not_conclusive():
    loop = VisionClosedLoop()
    exp = Expectation(action="play", label="Yellow", kind="track")
    state, reasons = loop.assess(
        exp, [Candidate(label="Yellow", kind="track",
                        highlighted=True, truncated_label=True)],
        foreground=True, occluded=False, modal_present=False)
    assert state == "ambiguous" and reasons


def test_mutated_truncated_flag_corrupt_not_conclusive():
    loop = VisionClosedLoop()
    exp = Expectation(action="play", label="Yellow", kind="track")
    cand = Candidate(label="Yellow", kind="track",
                     highlighted=True)
    object.__setattr__(cand, "truncated_label", "yes")
    state, reasons = loop.assess(
        exp, [cand], foreground=True,
        occluded=False, modal_present=False)
    assert state == "ambiguous"
    assert [r.detail for r in reasons] == [
        "candidate truncation flag corrupt"]


def test_empty_label_consequential_candidate_not_conclusive():
    loop = VisionClosedLoop()
    exp = Expectation(action="click", label="", kind="")
    state, reasons = loop.assess(
        exp, [Candidate(label="Delete account", bounds=ROW)],
        foreground=True, occluded=False, modal_present=False)
    assert state == "ambiguous"
    assert [r.detail for r in reasons] == [
        "consequential candidate without a named target "
        "label"]
    d = loop.verify_before(
        exp, [Candidate(label="Delete account", bounds=ROW)],
        foreground=True, occluded=False, modal_present=False)
    assert not d.ok


def test_homoglyph_duplicate_candidate_ambiguous():
    loop = VisionClosedLoop()
    exp = Expectation(action="click", label="Send", kind="button")
    state, _ = loop.assess(
        exp, [Candidate(label="Send", kind="button", bounds=ROW),
              Candidate(label="Sеnd", kind="button",
                        bounds=(300, 100, 160, 40))],
        foreground=True, occluded=False, modal_present=False)
    assert state == "ambiguous"


@pytest.mark.parametrize("label", [
    "Dеlete", "Ｄｅｌｅｔｅ", "Del\u200bete", "Sign up",
    "Create account", "Donate now", "Activate subscription",
    "Register now", "Enroll now", "Charge card",
    "Redeem code", "Claim offer", "Vote now",
])
def test_consequential_label_shapes(label):
    assert is_consequential_label(label), label


@pytest.mark.parametrize("label", [
    "pass-word", "pass_word", "pаssword", "Ｐａｓｓｗｏｒｄ",
])
def test_sensitive_label_shapes(label):
    assert is_sensitive_label(label), label


def test_ordinary_labels_still_not_consequential():
    for label in ("Play", "Next track", "Save draft", "Cart",
                  "Book", "Search", "Settings", "Morning Pages"):
        assert not is_consequential_label(label), label


# -- vision verdict ----------------------------------------------------

@pytest.mark.parametrize("extra", [
    {"status": "pending"}, {"status": "incomplete"},
    {"status": "not ok"}, {"status": "timed_out"},
    {"status": 123}, {"verified": False}, {"done": False},
    {"visible": False}, {"allowed": False},
    {"approved": False}, {"foreground": False},
    {"denied": True}, {"blocked": True}, {"failed": True},
])
def test_parse_verdict_contradictory_beside_match(extra):
    raw = {"match": True, "confidence": 0.9}
    raw.update(extra)
    assert parse_vision_verdict(raw) == {}


def test_vision_missing_flags_or_identity_not_proceed():
    for raw in (
            {"match": True, "confidence": 0.9},
            {"match": True, "confidence": 0.9,
             "observed_label": "Delete account",
             "observed_kind": "button"},
            {"match": True, "confidence": 0.9,
             "modal_present": False, "occluded": False,
             "observed_kind": "button"},
            {"match": True, "confidence": 0.9,
             "modal_present": False, "occluded": False,
             "observed_label": "Delete account"}):
        loop = _loop(vision=lambda p, path, r=raw: json.dumps(r))
        d = loop.verify_before(_expect(), _dup_cands(),
                               foreground=True, occluded=False,
                               modal_present=False)
        assert d.verdict != "proceed" and not d.ok, raw


def test_vision_complete_verdict_still_proceeds():
    loop = _loop(vision=lambda p, path: _verdict())
    d = loop.verify_before(_expect(), _dup_cands(),
                           foreground=True, occluded=False,
                           modal_present=False)
    assert d.verdict == "proceed" and d.ok


def test_vision_contradictory_status_not_proceed():
    loop = _loop(vision=lambda p, path: _verdict(
        status="pending"))
    d = loop.verify_before(_expect(), _dup_cands(),
                           foreground=True, occluded=False,
                           modal_present=False)
    assert not d.ok


# -- OCR fusion ---------------------------------------------------------

@pytest.mark.parametrize("rows", [
    [("Delete account", (10, 10, 120, 20))]
    + [("x", (0, 0, 5, 5))] * 1005,                     # truncated
    [("Delete account", (10, 10, 120, 20)), 12345],     # malformed
    [{"text": "Delete account", "bounds": (10, 10, 120, 20),
      "confidence": 0.05}],                             # low conf
    [{"text": "Delete account", "bounds": (10, 10, 120, 20),
      "error": "failed"}],                              # error row
    [{"text": "Delete account", "bounds": (10, 10, 120, 20),
      "confidence": "high"}],                           # corrupt conf
])
def test_ocr_incomplete_inventory_never_confirms(rows):
    loop = _loop(ocr=lambda path, region: rows)
    d = loop.verify_before(_expect(), _dup_cands(),
                           foreground=True, occluded=False,
                           modal_present=False)
    assert d.verdict != "proceed" and not d.ok


def test_ocr_complete_inventory_still_confirms():
    loop = _loop(ocr=lambda path, region: [
        ("Delete account", (10, 10, 120, 20))])
    d = loop.verify_before(_expect(), _dup_cands(),
                           foreground=True, occluded=False,
                           modal_present=False)
    assert d.verdict == "proceed" and d.ok


def test_ocr_after_state_word_required():
    loop = VisionClosedLoop()
    exp = Expectation(action="pay", label="Payment",
                      after="payment completed successfully")
    assert loop._judge_ocr(exp, "after", ["Payment"], []) is None


def test_blank_claim_not_trusted(tmp_path):
    path = tmp_path / "frame.png"
    path.write_bytes(_frame_bytes(blank=True))

    def capture(region):
        return FrameCapture(path=str(path), region=region,
                            blank=False, _owned=True)

    loop = _loop(capture=capture, ocr=lambda p, r: [
        ("Delete account", (10, 10, 120, 20))])
    d = loop.verify_before(_expect(), _dup_cands(),
                           foreground=True, occluded=False,
                           modal_present=False)
    assert d.verdict != "proceed" and not d.ok


def test_dismiss_modal_proceed_is_ok():
    exp = _expect(action="dismiss", label="Close")
    loop = _loop(ocr=lambda path, region: [
        ("Close", (10, 10, 80, 20)),
        ("Premium offer", (10, 60, 160, 20))])
    d = loop.verify_before(
        exp, [Candidate(label="Close", kind="button", bounds=ROW),
              Candidate(label="Close", kind="button",
                        bounds=(300, 100, 160, 40))],
        foreground=True, occluded=False, modal_present=True)
    assert d.verdict == "proceed" and d.ok


# -- secret straddling caps ---------------------------------------------

def test_secret_straddling_caps_not_leaked():
    secret = "sk-" + "A" * 40
    label = "x" * 480 + secret
    exp = _expect(label=label)
    prompts = []

    def vision(prompt, path):
        prompts.append(prompt)
        return _verdict(match=False,
                        observed_label="other")

    loop = _loop(vision=vision)
    loop.verify_before(exp, _dup_cands(label), foreground=True,
                       occluded=False, modal_present=False)
    assert prompts and "sk-AAA" not in prompts[0]
    assert "sk-AAA" not in loop._evidence(exp, "check")
    from friday.human.vision_loop import _reason_text
    reason = Reason(ReasonCode.CALLER_UNCERTAINTY,
                    "y" * 980 + secret)
    assert "sk-AAA" not in _reason_text([reason])


# -- after state ----------------------------------------------------------

def test_verify_after_failure_reason_not_verified():
    loop = VisionClosedLoop()
    exp = Expectation(action="play", label="Yellow", kind="track")
    for kwargs in (
            dict(structured_ok=True,
                 structured_reason="playback failed: not found"),
            dict(structured_ok=True, structured_reason=123),
            dict(structured_ok=True, observed_label=123),
            dict(structured_ok=True, observed_kind=123)):
        d = loop.verify_after(exp, **kwargs)
        assert d.verdict != "verified" and not d.ok, kwargs


def test_verify_after_clean_structured_still_verified():
    loop = VisionClosedLoop()
    exp = Expectation(action="play", label="Yellow", kind="track")
    d = loop.verify_after(
        exp, structured_ok=True,
        structured_reason="structured end state matches play; "
                          "no error dialog",
        observed_label="Yellow", observed_kind="track")
    assert d.verdict == "verified" and d.ok


# -- neighbouring human modules -------------------------------------------

def test_perception_truncated_exact_and_homoglyph_duplicate():
    from friday.human.perception import Element, Observation
    obs = Observation(surface="desktop", elements=(
        Element(ref="e1", role="button",
                name="Delete account now",
                label_truncated=True),))
    assert obs.find("Delete account now") is None
    obs2 = Observation(surface="desktop", elements=(
        Element(ref="e1", role="button", name="Send"),
        Element(ref="e2", role="button", name="Sеnd")))
    with pytest.raises(LookupError):
        obs2.find("Send", exact_only=True)


def test_executor_gate_contradictory_not_allowed():
    from friday.human.executor import _gate_allowed
    clean = NS(allowed=True, needs_approval=False, error="",
               status="", reason="allowed by standing rule")
    assert _gate_allowed(clean) is True
    for extra in ({"status": "pending"},
                  {"status": "incomplete"},
                  {"status": 123},
                  {"approved": False},
                  {"verified": False},
                  {"denied": True},
                  {"blocked": True},
                  {"reason": "denied by standing rule"}):
        decision = NS(allowed=True, needs_approval=False,
                      error="", status="", reason="ok")
        for key, value in extra.items():
            setattr(decision, key, value)
        assert _gate_allowed(decision) is False, extra


def test_dialogs_unicode_button_shapes():
    from friday.human.dialogs import (
        DialogSnapshot, classify_dialog, is_purchase_cta,
        safe_dismiss_button)
    assert safe_dismiss_button(["Ｃｌｏｓｅ"]) == "close"
    assert safe_dismiss_button(["Clo\u200bse"]) == "close"
    assert is_purchase_cta("Buу now") is True
    snap = DialogSnapshot(
        title="Premium offer",
        texts=["Upgrade to premium, limited time offer"],
        buttons=["Ｂｕｙ now", "Ｃｌｏｓｅ"])
    decision = classify_dialog(snap, goal="play a song")
    assert decision.action == "click"
    assert decision.button == "close"


