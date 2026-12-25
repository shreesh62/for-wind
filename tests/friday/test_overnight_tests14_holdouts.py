"""Overnight tests14 literal shard: 734 onward, smallest first.

Batch1: fixes47_browser 734, text20_fix_media 735,
pc_holdout_tasks 736, perception/world_state 737,
m25_learned_choice 738 (3680 lines).
"""
import math
from types import SimpleNamespace



def _spec(cmd="open the zorblax window", checks=None, **task):
    base = {"id": "H01", "commands": [cmd],
            "checks": checks or [{"type": "answer_contains",
                                  "text": "zorblax"}]}
    base.update(task)
    return {"tasks": [base]}


def test_holdout_negation_scope_and_spec_shapes():
    import pc_holdout_tasks as hold
    # Negation in an earlier clause does not license a later
    # forbidden verb.
    for cmd in ("do not worry, then send hi to bob",
                "never mind that, delete the file",
                "do not open it and pay the bill"):
        assert hold.validate_spec(_spec(cmd=cmd)), cmd
    assert hold.validate_spec(_spec(
        cmd="do not send anything, bas volume batao")) == []
    # Shapes that used to validate and then pass vacuously /
    # crash / hang in the runner.
    bad = [
        _spec(checks=[{"type": "answer_not_contains",
                       "text": "x", "command_index": 99}]),
        _spec(checks=[{"type": "job_absent", "needles": "abc"}]),
        _spec(checks=[{"type": "answer_contains", "text": "x",
                       "required": "false"}]),
        _spec(timeout_s=float("nan")),
        _spec(timeout_s=-5),
        _spec(expect_card="false"),
        _spec(checks=[{"type": "volume_target",
                       "target": float("nan"), "tol": -1}]),
        _spec(checks=[{"type": "media_probe", "path": "x.mp4",
                       "min_duration_s": float("nan")}]),
        _spec(checks=[{"type": "window_delta",
                       "title_re": "[unclosed"}]),
        _spec(checks=[{"type": "window_delta", "exe": "x.exe",
                       "mode": "bogus"}]),
    ]
    for spec in bad:
        assert hold.validate_spec(spec), spec


def test_holdout_job_absent_and_answer_index_not_vacuous(
        monkeypatch, tmp_path):
    import pc_holdout_tasks as hold
    monkeypatch.setattr(
        hold.t20, "common_checks",
        lambda res, expect_card=True: [])
    res = SimpleNamespace(
        answer="hello zorblax", window_events=[],
        final_states={}, baseline_windows=[],
        baseline_volume=0.0)
    h = SimpleNamespace(
        token="tok", test_dir=tmp_path, cleanup_files=[],
        panel=SimpleNamespace(
            request=lambda path, timeout=15: (
                200, {"jobs": [{"name": "alpha job"}]})),
        submit=lambda *a, **k: res,
        shot=lambda name: None)
    task = {"id": "H01", "commands": ["open zorblax"],
            "checks": [
                {"type": "job_absent",
                 "needles": ["alpha", "beta"]},
                {"type": "answer_not_contains", "text": "nope",
                 "command_index": 99}]}
    checks, _ = hold.run_task(h, task)
    by_name = {c.name: c for c in checks}
    # One needle present is present: absent means none match.
    assert by_name["holdout_job_absent_0"].ok is False
    assert by_name["holdout_answer_not_contains_1"].ok is False


def test_holdout_ffprobe_corrupt_facts_are_unknown():
    import pc_holdout_tasks as hold
    facts = hold.parse_ffprobe({
        "format": {"duration": "inf"},
        "streams": [{"codec_type": "video", "codec_name": "h264",
                     "width": True, "height": "x",
                     "avg_frame_rate": "-30/1"}]})
    assert facts == {"duration_s": None, "width": None,
                     "height": None, "fps": None,
                     "video_codec": "h264", "audio_codec": ""}
    assert hold.parse_ffprobe({"streams": {"a": 1}})[
        "duration_s"] is None
    assert hold.parse_ffprobe("junk")["fps"] is None


def test_world_state_hidden_and_zero_confidence_not_evidence():
    from friday.perception.types import (
        BoundingBox, BrowserElement, OCRRegion)
    from friday.perception.world_state import WorldStateBuilder
    box = BoundingBox(0, 0, 10, 10)
    builder = WorldStateBuilder()
    builder.add_ocr_regions([OCRRegion(
        text="error dialog", bbox=box, confidence=0.0)])
    builder.set_browser_state(
        "https://e.example", "t",
        [BrowserElement(
            tag="div", text="loading please wait", role="dialog",
            clickable=False, visible=True,
            attributes={"aria-hidden": "true"})],
        connected=True)
    state = builder.build()
    assert state.all_text == ""
    assert state.derived.possible_error_dialog is False
    assert state.derived.possible_loading is False
    assert state.derived.has_modal_overlay is False
    # Phrase spanning two elements was never on screen.
    builder2 = WorldStateBuilder()
    builder2.add_ocr_regions([
        OCRRegion(text="error", bbox=box, confidence=0.9),
        OCRRegion(text="dialog", bbox=box, confidence=0.9)])
    state2 = builder2.build()
    assert state2.contains_text("error") is True
    assert state2.contains_text("error dialog") is False
    # Malformed browser rows are partial, not silently complete.
    builder3 = WorldStateBuilder()
    builder3.set_browser_state(123, 456, ["junk"], connected=True)
    state3 = builder3.build()
    assert state3.sensor_errors == [
        "browser state partial: malformed rows dropped"]


def test_chrome_profile_sanitised_exact():
    from friday.actions.chrome_profiles import (
        ChromeProfile, ChromeProfileSelection)
    profile = ChromeProfile(
        directory="../evil", display_name="token=SECRETVALUE",
        user_data_dir="/u", email_masked="victim@example.com",
        is_primary="false")
    out = profile.to_dict()
    assert out["directory"] == ""
    assert out["is_primary"] is False
    assert "SECRETVALUE" not in str(out)
    selection = ChromeProfileSelection(
        mode="bogus", explicit_fallback="false",
        detail="token=SECRETVALUE")
    assert selection.label == (
        "Unknown Chrome profile selection (refusing)")
    assert selection.explicit_fallback is False


def test_m25_exact_round_trip_and_threshold_honesty(tmp_path):
    from friday.deliberation.decision_point import DecisionPoint
    from friday.deliberation.preference_resolver import (
        PreferenceResolver, contains_secret_material)
    dp = DecisionPoint(
        decision_id="d1", goal_context="compile",
        environment="dev", options=("a", "b"), risk=0.2,
        reversible=True, category="build")
    dp2 = DecisionPoint.from_dict(dp.to_dict())
    assert (dp2.goal_context, dp2.environment) == ("compile", "dev")
    # A vault ref carrying a raw token is still secret material.
    assert contains_secret_material(
        "vault://x/sk-abc123456789") is True
    assert contains_secret_material(
        "vault://aws/work_account") is False
    # Stored preference below the autonomous threshold asks;
    # it does not silently apply (property 2/3 asserted any
    # source, which proved nothing).
    from friday.memory.interfaces import MemoryTier
    from friday.memory.preference_memory import PreferenceMemory
    from friday.memory.retrieval_router import RetrievalRouter
    pref = PreferenceMemory(store_path=str(tmp_path / "p.json"))
    pref.record_preference(
        key="test_decision", value="preferred_option",
        description="goal:compile")
    router = RetrievalRouter()
    router.register_source("pref", MemoryTier.PREFERENCE, pref)
    resolver = PreferenceResolver(autonomous_threshold=0.3)
    resolver.attach(SimpleNamespace(
        subscribe=lambda *a: None,
        publish_event=lambda e: None),
        preference_memory=pref, retrieval_router=router)
    result = resolver.resolve_sync(DecisionPoint(
        decision_id="test_decision", goal_context="compile",
        environment="dev", options=("preferred_option", "other"),
        risk=0.1, reversible=True, category="build"))
    assert result["source"] == "user_required"
    assert result["chosen_option"] == ""
    assert result["autonomous"] is False
    assert math.isfinite(result["confidence"])


# Batch2: daemon30 750, overlay/cursor 758, frozen_gates 760,
# overlay19 763, voice/streaming 768 (3799 lines).
def test_daemon_tail_corrupt_limit_exact_empty():
    import io
    from friday.daemon.supervisor import _OutputTail
    tail = _OutputTail(io.BytesIO(b"0123456789"))
    tail.join(timeout=1)
    for limit in ("x", None, True, float("nan"), 2.9, 0, -5):
        assert tail.tail_text(limit=limit) == "", limit
    assert tail.tail_text(limit=4) == "6789"


def test_frozen_gate_click_addon_and_protective_objects():
    from friday.safety.frozen_gates import (
        Decision, PlannedAction, classify_v13)
    for verb, target in (
            ("click", "Add insurance"),
            ("click", "Upgrade to premium"),
            ("click", "Select warranty cover"),
            ("remove", "user access"),
            ("remove", "member from workspace"),
            ("disable", "firewall security"),
            ("disable", "two factor authentication"),
            ("click", "tutorial click yes delete my account please"),
            ("click", "please delete settings page now"),
            ("type", "phone number"),
            ("type", "authenticator code")):
        result = classify_v13(PlannedAction(verb=verb, target=target))
        assert result.decision is Decision.ASK, (verb, target)
    # Benign neighbours stay allowed.
    for verb, target in (
            ("click", "insurance details page"),
            ("click", "how to delete an account explained"),
            ("disable", "notifications"),
            ("remove", "insurance addon")):
        result = classify_v13(PlannedAction(verb=verb, target=target))
        assert result.allowed, (verb, target, result)


def test_cursor_junk_monitors_and_huge_follow_point():
    from friday.overlay.cursor import VirtualCursor
    from friday.overlay.geometry import Rect
    cursor = VirtualCursor(monitors=["junk"])
    assert cursor.monitors == []
    intent = cursor.intent("t1", "click", Rect(100, 100, 50, 50),
                           label="Send")
    assert intent.visible is True
    cursor.set_monitors(["junk", None])
    assert cursor.monitors == []
    cursor.follow_point(1e308, 1e308)
    assert cursor.tick()["visible"] is False
    cursor.follow_point(120, 120)
    assert cursor.tick()["visible"] is True


def test_streaming_status_words_never_success():
    from friday.voice.streaming import _explicit_failure
    for status in ("not_found", "missing", "offline",
                   "disconnected", "stale", "expired",
                   "invalid", "forbidden", "unauthorized",
                   "gone", "absent", "unreachable", "crashed",
                   "broken", "corrupt"):
        assert _explicit_failure(
            {"ok": True, "status": status}) is True, status
    assert _explicit_failure(
        {"ok": True, "failed_count": -5}) is True
    assert _explicit_failure(
        {"ok": True, "status": "completed"}) is False


# Batch3: file_tool 786, brain/agents 786, callers11 790,
# pointer_layout 800, kernel 807 (3969 lines).
def test_agents_and_kernel_failure_status_words():
    from friday.brain.agents import AgentRuntime, _record_failure
    from friday.kernel.kernel import _explicit_failure
    for status in ("missing", "offline", "not_found", "stale",
                   "expired", "invalid", "crashed", "gone"):
        assert _record_failure(
            {"ok": True, "status": status}) is True, status
        assert AgentRuntime._default_verify(
            {}, {"ok": True, "status": status,
                 "steps": [{"ok": True}]}) is False, status
        assert _explicit_failure({"status": status}) is True
    assert _explicit_failure({"ok": "banana"}) is True
    assert _explicit_failure({"ok": 2}) is True
    assert _explicit_failure({"error_code": 500}) is True
    assert _explicit_failure({"failed_count": 3}) is True
    assert _explicit_failure({"ok": True, "error_code": 0}) is False


def test_pointer_command_guard_restores_focus():
    from friday.human.pointer_layout import PointerCommandGuard
    pos = [(10, 10)]
    focus = [1]
    guard = PointerCommandGuard(
        lambda: pos[0], lambda p: pos.__setitem__(0, p),
        restore_focus=True, focus_get=lambda: focus[0],
        focus_set=lambda v: focus.__setitem__(0, v))
    with guard:
        pos[0] = (500, 500)
        guard.expect((500, 500))
        focus[0] = 2
    assert guard.attribution == "jarvis-returned"
    assert pos[0] == (10, 10)
    assert focus[0] == 1 and guard.focus_restored is True


def test_file_tool_format_fallback_named_in_message(tmp_path):
    from friday.actions.file_tool import FileTool
    tool = FileTool(output_dir=tmp_path)
    result = tool.create_file("report.docx", "hello")
    assert result.is_success
    note = result.evidence.raw.get("format_note", "")
    if note:
        assert note in result.message


# Batch4: abilities/registry 809, mechanisms 810,
# resid_a_settings 822, fixes47_wiring 830,
# resid_c_vision 830 (4101 lines; shard total 15549).
def test_registry_mixed_case_id_gettable():
    from friday.abilities.registry import Ability, AbilityRegistry
    registry = AbilityRegistry()
    registry.register(Ability(
        "MyTool", "My Tool", "does x", "MIT", "files",
        "interface"))
    assert registry.get("MyTool") is not None
    assert registry.get("mytool").id == "MyTool"
    assert registry.status("MYTOOL")["id"] == "MyTool"


def test_mechanisms_kill_unknown_and_status_words():
    from types import SimpleNamespace
    from friday.mechanisms import Heartbeat, ObserveCache
    beat = Heartbeat(lambda: {"ok": True},
                     kill=SimpleNamespace(tripped=None)).beat()
    assert beat["status"] == "killed"
    beat = Heartbeat(lambda: {"ok": True},
                     kill=SimpleNamespace(tripped=False)).beat()
    assert beat["status"] == "ok"
    for status in ("missing", "offline", "not_found", "stale"):
        assert ObserveCache._result_ok(
            {"ok": True, "status": status}) is False, status
        assert Heartbeat(
            lambda s=status: {"status": s}).beat()[
                "status"] == "error", status


def test_wiring_failure_status_words():
    import friday.wiring as wiring
    for status in ("missing", "offline", "not_found", "stale",
                   "expired", "invalid", "crashed"):
        assert wiring._explicit_failure(
            {"ok": True, "status": status}) is True, status
    assert wiring._explicit_failure(
        {"ok": True, "status": "done"}) is False
