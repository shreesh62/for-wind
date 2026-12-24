"""Audit-fixes45 humanconvo holdouts: glued secrets, contradictory
success, unknown/truncated inventory, duplicate/mutation residuals.
Fakes only, no network/PC."""
import math

SECRET = "sk-" + "a" * 40
GLUED = "label" + SECRET


def _obs(labels, trunc=False, title="App"):
    from friday.human.perception import Element, Observation
    return Observation(
        surface="desktop", title=title,
        elements=tuple(Element(ref=f"e{i}", name=l)
                       for i, l in enumerate(labels)),
        truncated=trunc, total_seen=999 if trunc else len(labels))


# ------------------------------------------------ glued secret shapes
def test_redact_cap_glued_secret_and_cap_boundary():
    from friday.human.executor import TaskResult, _redact_cap
    assert SECRET not in _redact_cap(GLUED, 500)
    assert SECRET[:12] not in _redact_cap("x" * 54 + SECRET, 64)
    assert SECRET not in str(TaskResult(GLUED, True).to_dict())


def test_status_keys_and_surfaces_never_carry_secret():
    from friday.human.background import (BackgroundCapability,
                                         BackgroundSession)
    from friday.human.lanes import LaneRouter
    assert SECRET not in str(
        BackgroundCapability(SECRET, "yes", GLUED).to_dict())
    session = BackgroundSession()
    assert session.begin(SECRET, GLUED)
    assert SECRET not in str(session.status())
    router = LaneRouter()
    assert router.register_background(SECRET, GLUED)
    router.guard.violations.append(
        {"app": SECRET, "changed": [SECRET], "detail": GLUED})
    router.guard.capability[SECRET] = "ok"
    assert SECRET not in str(router.status_view())


def test_routine_and_parsed_serialisation_glued_secret_free():
    from friday.conversation.parser import Parsed
    from friday.human.routines import Routine, RoutineStep
    routine = Routine(SECRET, "browser",
                      [RoutineStep("type", GLUED, text=GLUED)])
    assert SECRET not in str(routine.to_dict())
    parsed = Parsed("answer", slots={"note": GLUED},
                    needs=[SECRET], ambiguous=GLUED,
                    language=SECRET)
    assert SECRET not in str(parsed.to_dict())


def test_element_dialog_vision_labels_glued_secret_free():
    from friday.human.dialogs import DialogSnapshot
    from friday.human.perception import Element
    from friday.human.vision_loop import Decision
    assert SECRET not in str(Element(
        ref="e0", name=GLUED).to_dict())
    assert SECRET not in str(DialogSnapshot(
        title=GLUED, texts=[GLUED], buttons=[GLUED]).to_dict())
    assert SECRET not in Decision(
        "refuse", reason=GLUED, evidence=GLUED,
        observed_label=GLUED).reason


def test_pending_question_and_summary_secret_free():
    from friday.conversation.engine import Pending
    from friday.conversation.parser import Parsed
    pending = Pending("confirm", Parsed("send"), GLUED,
                      summary=GLUED, action=lambda: {})
    assert SECRET not in pending.question
    assert SECRET not in pending.summary


# ------------------------------------------------ contradictory success
def test_decision_ok_explicit_failure_beside_approved():
    from friday.conversation.engine import ConversationEngine
    for result in (
            {"ok": "false", "status": "approved"},
            {"ok": True, "status": "approved", "error": "failed"},
            {"status": "approved", "success": False},
            {"status": "approved", "verified": "false"},
            {"status": "denied", "error": "boom"},
            {"status": "approved",
             "approval": {"status": "denied"}}):
        decision = "deny" if result["status"] == "denied" \
            else "approve"
        assert ConversationEngine._decision_ok(
            result, decision) is False, result
    assert ConversationEngine._decision_ok(
        {"ok": True, "status": "approved"}, "approve") is True


def test_task_result_failed_or_truncated_steps_not_ok():
    from friday.human.executor import StepResult, TaskResult
    from friday.human.routines import RoutineStep
    failed = TaskResult(
        "g", True, status="done",
        steps=[StepResult(RoutineStep("click"), False)])
    assert failed.to_dict()["ok"] is False
    corrupt = TaskResult("g", True, status="done", steps=["junk"])
    assert corrupt.to_dict()["ok"] is False
    many = TaskResult(
        "g", True, status="done",
        steps=[StepResult(RoutineStep("click"), True)] * 501)
    assert many.to_dict()["ok"] is False
    optional = TaskResult(
        "g", True, status="done",
        steps=[StepResult(RoutineStep("click", optional=True),
                          False)])
    assert optional.to_dict()["ok"] is True  # pinned optional skip


def test_gate_corrupt_needs_approval_or_error_not_allowed():
    from friday.human.executor import _gate_allowed

    class Corrupt:
        allowed = True
        needs_approval = "true"
    assert _gate_allowed(Corrupt()) is False

    class Errored:
        allowed = True
        needs_approval = False
        error = "denied"
    assert _gate_allowed(Errored()) is False


def test_lane_decision_contradictory_combo_not_background():
    from friday.human.lanes import LaneDecision
    assert LaneDecision(
        "background", "failed", "x").to_dict()["lane"] \
        != "background"
    assert LaneDecision(
        "refused", "ok", "x").to_dict()["status"] != "ok"
    assert LaneDecision(
        "background", "discarded_tab", "x").lane == "background"


def test_vision_decision_corrupt_modal_not_ok():
    from friday.human.vision_loop import Decision
    for name, value in (("modal_present", "true"),
                        ("occluded", 1), ("blank", "false")):
        decision = Decision("proceed")
        setattr(decision, name, value)
        assert decision.ok is False, name
    assert Decision("proceed").ok is True


def test_verify_explicit_failure_beside_evidence():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    before, after = _obs(["A"]), _obs(["B"])
    assert HumanOperator._verify(
        RoutineStep("click", "x"), before, after,
        "evidence: clicked; error: failed")[0] is False
    assert HumanOperator._verify(
        RoutineStep("read", ""), before, after,
        "error: failed to read")[0] is False
    assert HumanOperator._verify(
        RoutineStep("media", "play", expect="playing"),
        before, after,
        "evidence: playback playing; error: failed")[0] is False
    assert HumanOperator._verify(
        RoutineStep("volume", "set", text="50"),
        before, after,
        "evidence: volume 50; error: failed")[0] is False


# ------------------------------------------------ unknown / truncated
def test_perception_mutated_flags_not_exact():
    obs = _obs(["Send"])
    object.__setattr__(obs.elements[0], "enabled", "false")
    assert obs.find("Send") is None
    obs2 = _obs(["Send"])
    object.__setattr__(obs2.elements[0], "label_truncated", "true")
    assert obs2.find("Send", exact_only=True) is None
    assert all(c["score"] < 1.0 for c in obs2.candidates("Send"))


def test_perception_fuzzy_duplicate_tie_ambiguous():
    obs = _obs(["Send message", "Send message"])
    try:
        obs.find("Send mesage", fuzzy=True)
        raise AssertionError("duplicate fuzzy target guessed")
    except LookupError:
        pass


def test_dom_uia_corrupt_rows_and_hidden_truncated():
    from friday.human.perception import (observation_from_dom,
                                         observation_from_uia)
    dom = observation_from_dom({
        "elements": [{"ref": "e0", "name": "A", "enabled": True},
                     "junk", 123],
        "truncated": False, "total_seen": 1,
        "text_truncated": False})
    assert dom.truncated is True
    hidden = observation_from_dom({
        "elements": [{"ref": "e0", "name": "Hidden",
                      "enabled": True, "visible": False}],
        "truncated": False, "total_seen": 1,
        "text_truncated": False})
    assert hidden.find("Hidden") is None
    uia = observation_from_uia(
        "t", [{"ref": "e0", "name": "A"}, "junk"],
        truncated=False, total_seen=1)
    assert uia.truncated is True


def test_dom_corrupt_dpr_geometry_unknown():
    from friday.human.perception import observation_from_dom
    obs = observation_from_dom({
        "elements": [], "truncated": False, "total_seen": 0,
        "text_truncated": False,
        "geometry": {"device_pixel_ratio": "bad",
                     "page_visible": True,
                     "viewport_css": [100, 100],
                     "scroll_css": [0, 0], "screen_x": 0,
                     "screen_y": 0, "outer_w": 100,
                     "outer_h": 100}})
    assert obs.geometry.get("geometry_error")
    assert obs.geometry.get("page_visible") is False
    assert "content_origin_screen" not in obs.geometry


def test_content_hash_and_diff_mutation_honest():
    from friday.human.perception import (Observation,
                                         ObservationDiff, diff)
    a = Observation(surface="d", title="A",
                    text="x" * 5000 + "one")
    b = Observation(surface="d", title="A",
                    text="x" * 5000 + "two")
    assert a.content_hash != b.content_hash
    mutated = ObservationDiff()
    object.__setattr__(mutated, "title_changed", "false")
    assert mutated.changed is False
    before, after = _obs(["A"]), _obs(["B"])
    object.__setattr__(after, "truncated", "false")
    assert diff(before, after).truncated is True


def test_inventory_complete_corrupt_flag_unknown():
    from friday.human.executor import HumanOperator
    obs = _obs(["A"])
    object.__setattr__(obs, "truncated", "false")
    assert HumanOperator._inventory_complete(obs) is False


def test_dialog_ocr_unknown_inventory_truncated():
    from friday.human.dialogs import (dialog_from_ocr_elements,
                                      safe_dismiss_button)
    from friday.human.perception import Element
    elements = [
        Element(ref="e0", name="Error happened", role="text"),
        Element(ref="e1", name="OK", role="button",
                label_truncated=True)]
    snap = dialog_from_ocr_elements(elements)
    assert snap is not None and snap.truncated is True
    snap2 = dialog_from_ocr_elements(elements[:1] + [
        Element(ref="e1", name="OK", role="button"), "junk"])
    assert snap2 is not None and snap2.truncated is True
    assert safe_dismiss_button(["Dismiss", "Dismiss"]) == ""


def test_desktop_inventory_overlong_identity_truncated():
    from friday.human.desktop_awareness import (Inventory,
                                               awareness_evidence,
                                               snapshot_diff)
    inv = Inventory(windows=[{
        "hwnd": 1, "pid": 2, "process": "a.exe",
        "title": "T" + "x" * 2000}])
    assert inv.truncated is True
    inv.truncated = "false"
    assert snapshot_diff(None, inv)["unknown"] is True
    evidence = awareness_evidence(
        inventory=1, modals=0, dismissed=0, stale_closed=0,
        preserved=0, diff={"new": 0, "gone": 0, "unknown": True})
    assert "diff=unknown" in evidence
    assert "diff=+0/-0" not in evidence


# ------------------------------------------------ deterministic lanes
def test_parser_do_not_hyphen_and_fullwidth_negated():
    from friday.conversation.parser import parse
    for text in ("do-not send hi to jasleen on whatsapp",
                 "ｄｏ ｎｏｔ send hi to jasleen on whatsapp"):
        parsed = parse(text)
        assert parsed.slots.get("answer_intent") == \
            "negated_noop", text


def test_parser_glued_secret_remember_refused():
    from friday.conversation.parser import parse
    parsed = parse("remember x" + SECRET)
    assert parsed.slots.get("answer_intent") == "secret_refused"
    assert SECRET not in str(parsed.to_dict())


def test_engine_glued_secret_refused_before_dispatch():
    from friday.conversation.engine import ConversationEngine

    class Panel:
        profile_dir = None
        kill = type("K", (), {"tripped": False})()
    engine = ConversationEngine(Panel())
    out = engine.handle("what is x" + SECRET)
    assert out["intent"] == "secret_refused"
    assert SECRET not in str(out)


def test_geometry_nan_huge_still_refused():
    from friday.human.perception import Element
    for bounds in ((0, 0, math.nan, 10), (0, 0, 10 ** 30, 10),
                   (0, 0, -5, 10)):
        assert Element(ref="e", name="A",
                       bounds=bounds).bounds is None
