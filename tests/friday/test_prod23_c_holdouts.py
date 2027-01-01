"""Prod23-c holdouts (2027-01-01 live free-key audit).

Mocked/offline only: recorded-output replay, no real keys,
no network, zero quota. Live evidence (base a798f27f,
NVIDIA lightning thinking-off via the actual OpenAIAdapter
payload/parse path with a surrogate-header transport,
super-vl vision, OpenRouter gemma :free): planner
strict-usable 5/5 EN 28.6s total cold (model 10.3s,
process-cold 35.8s) / Hinglish 7.2s (model 5.3s) /
Hindi-Dev 13.7s (model 13.6s) / Marathi-roman 3.6s
(model 3.3s) / Marathi-Dev 5.1s (model 4.7s); warm EN
repeat 2.6s. Marathi-roman typed query drifted to
"kothimbir thecha recipe" (topic noun kept, fresh-keeping
intent invented) and slipped the mistranslation rescue's
3-word floor; tightened generally below. Post-read replan
grounded exact findings 2.4s; repair first probe inverted
the returns (boundary passed, other side broke -- model
error, test-gated pipeline is the protection, pinned
below), second unseen boundary exact >= first try 3.6s;
escalation verify 1/6 + 6 score 1.0 in 3.2s; vision
super-vl 503, honest None, no guessed click; OpenRouter
:free exactly 1 attempt, 429, stopped. NVIDIA 11 chat
(9 lightning + 1 repair recheck + 1 vision), OpenRouter 1.
Priority residuals fixed: repair rollback audit failures
surface in the verdict instead of being logged and
swallowed behind True; ObserveCache bare ok is never
success without an evidence carrier. Classifier capture
imperatives (kheecho/kadh + Devanagari) routed JARVIS
while nikalo/kadha twins were FRIDAY; fixed general.
"""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

from friday.brain.planner import GoalPlanner
from friday.mechanisms import ObserveCache

_MODEL = "model"
TB = "Traceback (most recent call last):\nValueError: boom\n"
ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"


def _plan(goal, raw_text):
    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            return SimpleNamespace(text=raw_text)
    return asyncio.run(
        GoalPlanner(privacy_router=_Stub()).plan(goal))


def _steps_json(steps):
    return json.dumps({"rationale": "plan", "steps": steps})


def _research(browser, query, filename, label):
    return [
        {"action": "open", "target": browser, "text": "",
         "expect": "browser open"},
        {"action": "type", "target": "search box",
         "text": query, "expect": "query typed"},
        {"action": "key", "target": "enter", "text": "",
         "expect": "results loaded"},
        {"action": "read", "target": "results", "text": "",
         "expect": "tips visible"},
        {"action": "write_file", "target": filename,
         "text": label, "expect": "file saved"},
    ]


# ---- (1) ObserveCache bare ok is never success ------------

def test_observe_cache_bare_ok_not_success():
    for result in (
            {"ok": True},
            {"ok": True, "failed": False},
            {"ok": True, "status": "done"},
            {"ok": True, "verified": True},
            {"ok": True, "detail": "done"},
            {"ok": True, "evidence": "no evidence"},
            {"ok": True, "evidence": "not verified"},
            {"ok": True, "artifacts": []},
            {"ok": True, "url": ""}):
        assert ObserveCache._result_ok(result) is False, result
    cache = ObserveCache()
    cache.observe("goal", "snapshot text",
                  [{"action": "click", "target": "save"}])
    verdict = cache.replay(
        "goal", "snapshot text",
        execute=lambda steps: {"ok": True})
    assert verdict["status"] == "replayed"
    assert verdict["ok"] is False
    assert verdict["evidence_missing"] is True
    assert "no evidence" in verdict["detail"]
    assert cache._cache["goal"].successes == 0


def test_observe_cache_evidence_carriers_pass():
    for result in (
            {"ok": True,
             "detail": "saved basil-fresh.md; read back "
                       "3 lines with the summary heading"},
            {"ok": True,
             "evidence": "results page shows three "
                         "fresh-keeping methods"},
            {"ok": True, "verified": True,
             "observation": "file list shows "
                            "basil-fresh.md at 412 bytes"},
            {"ok": True,
             "artifacts": [{"name": "basil-fresh.md",
                            "size_bytes": 412}]},
            {"ok": True,
             "url": "https://example.com/basil-tips"}):
        assert ObserveCache._result_ok(result) is True, result
    # Evidence beside a contradiction still fails.
    assert ObserveCache._result_ok(
        {"ok": True, "verified": False,
         "detail": "saved basil-fresh.md and read it back"}
    ) is False
    cache = ObserveCache()
    cache.observe("goal", "snapshot text",
                  [{"action": "click", "target": "save"}])
    verdict = cache.replay(
        "goal", "snapshot text",
        execute=lambda steps: {
            "ok": True,
            "detail": "save dialog closed; title bar "
                      "shows basil-fresh.md"})
    assert verdict["ok"] is True
    assert cache._cache["goal"].successes == 1


def test_observe_cache_self_heal_bare_ok_not_success():
    cache = ObserveCache()
    cache.observe("goal", "snap one", [{"a": 1}])
    verdict = cache.replay(
        "goal", "snap two",
        execute=lambda steps: {"ok": True},
        reobserve=lambda: ("snap two", [{"a": 2}]))
    assert verdict["status"] == "self_healed_once"
    assert verdict["ok"] is False
    assert verdict["evidence_missing"] is True
    assert cache._cache["goal"].successes == 0


# ---- (2) repair rollback audit failure surfaces -----------

def _repair_tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(
        ORIGINAL, encoding="utf-8")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    return src


def _pipe(tmp_path, src, **kw):
    from friday.repair.core import RepairPipeline, TestResult
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    kw.setdefault("test_runner",
                  lambda c, t: TestResult(5, 0))
    return RepairPipeline(src, tmp_path / "work", **kw)


def test_rollback_audit_failure_surfaces(tmp_path):
    from friday.repair.core import PatchProposal
    src = _repair_tree(tmp_path)
    pipe = _pipe(tmp_path, src)
    out = pipe.repair(TB, PatchProposal(
        {"friday/calc.py": FIXED}))
    assert out.status == "promoted", out
    real_record = pipe.audit.record

    def failing_record(event, **fields):
        if event == "rollback":
            raise OSError("audit append refused")
        return real_record(event, **fields)
    pipe.audit.record = failing_record
    # Files restore, but the verdict must not claim an
    # audited rollback success that was never recorded.
    assert pipe.rollback(out.snapshot_id) is False
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == ORIGINAL


def test_rollback_audit_ok_still_true(tmp_path):
    from friday.repair.core import PatchProposal
    src = _repair_tree(tmp_path)
    pipe = _pipe(tmp_path, src)
    out = pipe.repair(TB, PatchProposal(
        {"friday/calc.py": FIXED}))
    assert out.status == "promoted", out
    assert pipe.rollback(out.snapshot_id) is True
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == ORIGINAL


def test_inverted_repair_patch_rejected_end_state(tmp_path):
    # Live first repair probe inverted the returns: the
    # boundary case passed, the other side broke. The
    # test-gated pipeline, not the model claim, decides.
    from friday.repair.core import PatchProposal, TestResult
    src = _repair_tree(tmp_path)
    inverted = ("def add(a, b):\n"
                "    return a + b if a > 0 else a - b\n")

    def runner(copy_root, targets):
        text = (copy_root / "friday" / "calc.py").read_text(
            encoding="utf-8")
        return TestResult(5, 0) if text == FIXED \
            else TestResult(4, 1)
    pipe = _pipe(tmp_path, src, test_runner=runner)
    out = pipe.repair(TB, PatchProposal(
        {"friday/calc.py": inverted}))
    assert out.status != "promoted", out
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == ORIGINAL


# ---- (3) classifier capture imperatives -------------------

def test_classifier_capture_imperatives():
    from friday.router.classifier import (
        RequestClassifier, RequestMode)
    c = RequestClassifier()
    for goal in ("photo kheecho", "फोटो खींचो",
                 "tasveer kheench lo", "photo kadh",
                 "फोटो काढ", "print kadha",
                 "screenshot kadh"):
        assert c.classify(goal).mode is RequestMode.FRIDAY, goal
    for goal in ("photo kheechli kya", "फोटो खींची क्या",
                 "photo kadhla ka", "फोटो काढला का",
                 "photo kaise kheechte hain",
                 "photo kasa kadhaycha"):
        assert c.classify(goal).mode is RequestMode.JARVIS, goal


# ---- (4) mistranslated 3-word query rescue ----------------

def test_mistranslated_three_word_query_rescued():
    goal = ("firefox ughad, pudina taaja thevnyache teen "
            "upay shodha ani summary pudina-taaja.md "
            "madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "pudina chutney recipe",
        "pudina-taaja.md", "pudina chutney summary")))
    assert plan.source == _MODEL, plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert "chutney" not in typed
    assert "pudina" in typed and "taaja" in typed
    assert plan.steps[-1].target == "pudina-taaja.md"
    assert "chutney" not in plan.steps[-1].text


def test_grounded_three_word_query_kept():
    goal = ("firefox ughad, pudina taaja thevnyache teen "
            "upay shodha ani summary pudina-taaja.md "
            "madhe jatan kara")
    plan = _plan(goal, _steps_json(_research(
        "firefox", "pudina taaja thevnyache",
        "pudina-taaja.md", "pudina taaja")))
    assert plan.source == _MODEL, plan.rationale
    typed = [s.text for s in plan.steps
             if s.action == "type"][0]
    assert typed == "pudina taaja thevnyache"


# ---- (5) observed live shapes, unseen topics --------------

def test_observed_live_shapes_usable():
    cases = [
        ("open brave, compare three ways to keep basil "
         "leaves fresh longer and save a summary to "
         "basil-fresh.md", "brave",
         "keep basil leaves fresh longer",
         "basil-fresh.md", "basil"),
        ("chrome kholo, adrak ko taaza rakhne ke teen "
         "tareeke dhundho aur summary adrak-taaza.md "
         "mein save karo", "chrome",
         "adrak taaza rakhne ke",
         "adrak-taaza.md", "adrak"),
        ("फ़ायरफ़ॉक्स खोलो, पालक ताज़ा रखने के तीन उपाय "
         "खोजो और सारांश palak-taaza.md में सहेजो",
         "firefox", "पालक ताज़ा रखने के",
         "palak-taaza.md", "पालक"),
        ("firefox ughad, kothimbir taaji thevnyache teen "
         "upay shodha ani summary kothimbir-taaji.md "
         "madhe jatan kara", "firefox",
         "kothimbir taaji thevnyache",
         "kothimbir-taaji.md", "kothimbir"),
        ("क्रोम उघडा, कढीपत्ता ताजा ठेवण्याचे तीन उपाय "
         "शोधा आणि सारांश kadhipatta-taaja.md मध्ये "
         "जतन करा", "chrome",
         "कढीपत्ता ताजा ठेवण्याचे",
         "kadhipatta-taaja.md", "कढीपत्ता"),
    ]
    for goal, browser, query, filename, topic in cases:
        plan = _plan(goal, _steps_json(_research(
            browser, query, filename, "label")))
        assert plan.source == _MODEL, plan.rationale
        assert plan.steps[-1].target == filename
        typed = [s.text for s in plan.steps
                 if s.action == "type"][0]
        assert topic in typed


# ---- (6) replan / repair / escalation / vision replay -----

def test_post_read_replan_grounded_replay():
    goal = ("open brave, compare three ways to keep basil "
            "leaves fresh longer and save a summary to "
            "basil-fresh.md")
    findings = (
        "Wrap basil leaves in a dry paper towel inside a "
        "sealed box. Stand basil stems in water at room "
        "temperature, never in the fridge. Blanch and "
        "freeze basil leaves in oil for long storage.")
    raw = _steps_json([
        {"action": "write_file", "target": "basil-fresh.md",
         "text": findings, "expect": "file saved"}])

    class _Stub:
        async def complete(self, prompt, *, privacy,
                           capability, system_prompt=None):
            assert "paper towel" in prompt
            return SimpleNamespace(text=raw)
    obs = SimpleNamespace(
        source="read-evidence", title="", url="",
        elements=[], text=findings, truncated=False)
    steps = GoalPlanner(
        privacy_router=_Stub()).replan_steps(goal, obs)
    assert len(steps) == 1
    assert steps[0].target == "basil-fresh.md"
    assert "freeze basil" in steps[0].text


def test_repair_exact_boundary_replay(tmp_path):
    from friday.repair.model_lane import propose_model_patch
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "discount.py").write_text(
        "def discount(price):\n"
        "    if price > 1000:\n"
        "        return 10\n"
        "    return 0\n", encoding="utf-8")
    diff = ("--- a/pkg/discount.py\n"
            "+++ b/pkg/discount.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def discount(price):\n"
            "-    if price > 1000:\n"
            "+    if price >= 1000:\n"
            "         return 10\n"
            "     return 0\n")
    reply = json.dumps({"rationale": "fix", "diff": diff})
    outcome = propose_model_patch(
        "AssertionError: discount(1000) == 0, expected 10 "
        "in pkg/discount.py",
        source_root=tmp_path,
        model_complete=lambda messages: SimpleNamespace(
            ok=True, text=reply, provider="nvidia",
            model="nvidia/nemotron-3.5-lightning-30b-a3b",
            error=""),
        target_paths=["pkg/discount.py"])
    assert outcome.status == "proposed", outcome.detail
    patched = outcome.proposal.files["pkg/discount.py"]
    assert ">= 1000" in patched and "return 0" in patched


def test_escalation_fraction_verify():
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, verify_result)
    req = EscalationRequest(
        kind="critical_reasoning", goal="tank pipes",
        difficulty=80, verify_terms=["1/6", "6"])
    text = ("Net rate is 1/15 + 1/10 = 1/6 of the tank "
            "per minute, so filling takes 6 minutes "
            "from empty with both open. " * 3)
    assert verify_result(
        req, AdapterResult(status="ok", text=text)).ok
    wrong = text.replace("1/6", "1/4").replace(
        "6 minutes", "4 minutes")
    assert not verify_result(
        req, AdapterResult(status="ok", text=wrong)).ok


def test_vision_503_no_guessed_point():
    from PIL import Image, ImageDraw

    from friday.perception.screen import Screenshot
    from friday.perception.vision import VisionPerception
    img = Image.new("RGB", (800, 500), (245, 245, 245))
    draw = ImageDraw.Draw(img)
    draw.rectangle([560, 400, 720, 460], fill=(30, 90, 220))
    draw.text((600, 422), "SAVE", fill=(255, 255, 255))
    shot = Screenshot(
        image=img, width=800, height=500,
        pixel_hash="c" * 64, timestamp=time.time())

    class _Router:
        def get_models_for_capability(self, cap):
            return ["vision-model"]

        async def complete(self, prompt, *, capability,
                           max_tokens, temperature, image_url):
            return SimpleNamespace(text="", ok=False,
                                   status=503)
    vp = VisionPerception(model_router=_Router())
    coords = asyncio.run(
        vp.locate_element(shot, "the blue SAVE button"))
    assert coords is None
    assert vp.last_error
