"""Overnight tests8 holdouts: unseen variants of shard fixes.

VM/fakes only; no browser/PC/network/secrets. Voice off,
T21 gated (nothing here touches either).
"""
import asyncio


def test_vision_text_match_sees_through_format_and_spacing():
    from friday.actions.adapters.vision import VisionAdapter
    match = VisionAdapter._text_matches
    assert match("Play", "Pl\u200bay now") is True
    assert match("Pl\u200bay", "Play now") is True
    assert match("Play now", "Play\u00a0now") is True
    assert match("Play now", "Play   now") is True
    assert match("Play", "Playlists") is False
    assert match("Play", "Replay now") is False
    assert match("\u200b", "Play") is False


def test_vision_scroll_bad_geometry_is_pre_dispatch_refusal():
    from friday.actions.adapters.vision import VisionAdapter
    from friday.perception.priority import ResolvedElement
    from friday.perception.types import PerceptionSource
    bad = ResolvedElement(
        text="X", source=PerceptionSource.OCR, priority=30,
        confidence=0.9, clickable=False,
        bbox=(float("nan"), 0, 10, 10), raw_element=None)
    result = asyncio.run(VisionAdapter().scroll("down", 3, bad))
    assert result.is_success is False
    assert result.error == (
        "element geometry unknown: refusing to dispatch")
    assert result.error_category == "adapter_failed"
    # Nothing was sent: no landed-unknown / do-not-retry.
    assert result.metadata == {}
    assert result.repair_hints == [
        "re_observe", "re_resolve_target"]


def test_cognitive_focus_clear_and_spaced_id_identity():
    from types import SimpleNamespace as NS
    from friday.cognition.state import CognitiveStateManager
    mgr = CognitiveStateManager()
    mgr.set_focus("goal-1")
    assert mgr.snapshot().cognitive_load == 1.0
    mgr.set_focus(None)
    snap = mgr.snapshot()
    assert (snap.focus, snap.attention,
            snap.cognitive_load) == (None, 0.0, 0.0)
    mgr.set_focus("x" * 600)
    snap = mgr.snapshot()
    assert (snap.focus, snap.attention,
            snap.cognitive_load) == (None, 0.0, 0.0)
    # Spaced id is the same goal: terminal event clears it.
    mgr.set_focus(" goal-1 ")
    assert mgr.snapshot().focus == "goal-1"
    mgr._on_goal_state_changed(NS(payload={
        "state": "completed", "goal_id": "goal-1"}))
    snap = mgr.snapshot()
    assert (snap.focus, snap.active_goal,
            snap.cognitive_load) == (None, None, 0.0)


def test_file_mutation_folder_into_descendant_refused(tmp_path):
    import pytest
    from friday.human.file_mutation import (
        FileMutationError, mutate_file)
    home = tmp_path
    src = home / "Documents" / "proj"
    (src / "sub").mkdir(parents=True)
    (src / "a.txt").write_text("hi", encoding="utf-8")
    for op in ("copy", "move", "rename"):
        with pytest.raises(FileMutationError, match="subfolder"):
            mutate_file(op, "Documents/proj",
                        "Documents/proj/sub/inner", home=home)
    # Nothing created, source intact.
    assert sorted(p.name for p in src.iterdir()) == ["a.txt", "sub"]
    assert list((src / "sub").iterdir()) == []


def test_competence_spaced_key_and_int_event_id_dedupe():
    from types import SimpleNamespace as NS
    from friday.competence.model import CompetenceModel
    model = CompetenceModel()
    model.record_outcome((" cap ", " env"), success=True, tick=1)
    model.record_outcome(("cap", "env"), success=True, tick=2)
    assert list(model.graph()) == [("cap", "env")]
    assert model.graph()[("cap", "env")].record.attempts == 2

    class Kernel:
        def __init__(self):
            self.subs = {}

        def subscribe(self, topic, handler):
            self.subs[topic] = handler

        def health(self):
            return {"tick": 5}

        def publish_event(self, event):
            return True
    kernel = Kernel()
    model2 = CompetenceModel()
    model2.attach(kernel)
    for _ in range(2):
        kernel.subs["verification.completed"](NS(
            id=123, payload={"capability": "cap",
                             "environment": "env",
                             "satisfied": True}))
    assert model2.graph()[("cap", "env")].record.attempts == 1


def test_llm_parse_duplicate_keys_and_trailing_junk_flagged():
    from friday.planner.llm_decomposer import LLMDecomposer
    llm = LLMDecomposer()
    steps = llm._parse_response(
        '[{"capability":"send_message",'
        '"capability":"generate_text","target":"x",'
        '"description":"z"}]')
    assert steps == [] and llm._parse_truncated is True
    steps = llm._parse_response(
        '[{"capability":"generate_text","target":"x [y]",'
        '"description":"z"}] note ]')
    assert steps == [] and llm._parse_truncated is True


def test_pay_attention_is_not_a_payment_goal():
    from friday.planner._constraints import categories_in
    from friday.planner.llm_decomposer import LLMDecomposer
    assert "payment" not in categories_in(
        "pay attention and research laptops")
    assert "payment" in categories_in("pay the invoice")
    steps = LLMDecomposer()._fallback_decompose(
        "pay attention and research laptops").steps
    assert [s.capability for s in steps] == [
        "search_web", "extract_web_content", "verify_result"]


# --- batch4: interrupt probe + reflection benchmark honesty ---

def test_interrupt_probe_corrupt_log_shapes_do_not_crash(tmp_path):
    from scripts.kernel_validation.probes.interrupt_resume import (
        InterruptResumeProbe, _invoke_with_goal_id, _read_event_types)
    log = tmp_path / "e.jsonl"
    log.write_text(
        '{"event_type": "goal.created", "payload": "corrupt"}\n'
        '[1, 2]\n"str"\n{"event_type": "goal.completed"}\n',
        encoding="utf-8")
    assert _read_event_types(log) == [
        "goal.created", "goal.completed"]
    assert InterruptResumeProbe._goal_id_from_log(log) == ""
    log.write_text(
        '[1]\n{"event_type": "goal.created",'
        ' "payload": {"goal_id": 123}}\n', encoding="utf-8")
    assert InterruptResumeProbe._goal_id_from_log(log) == "123"
    # Failure-shaped returns are refusals, not suspension success.
    for bad in (False, 0, "false", "refused", {"ok": False},
                {"done": False}, {"status": "failed"},
                {"state": "partial"}, {"errors": ["boom"]}):
        ok, why = _invoke_with_goal_id(lambda g, _b=bad: _b, "g1")
        assert ok is False and why, bad
    for good in (True, None, "g1", {"ok": True},
                 {"status": "suspended"}):
        assert _invoke_with_goal_id(
            lambda g, _g=good: _g, "g1") == (True, ""), good


def test_reflection_metrics_markdown_and_rate_honesty():
    from friday.benchmarks.reflection import (
        ReflectionBenchmark, ReflectionMetrics, ReflectionSample)
    assert ReflectionBenchmark().run().to_dict() == {
        "total_scenarios": 4, "true_positives": 3,
        "false_positives": 0, "false_negatives": 0,
        "exact_match": 4, "precision": 1.0, "recall": 1.0,
        "exact_match_rate": 1.0,
        "by_type_emitted": {"reflection.longterm": 1,
                            "reflection.skill": 1,
                            "reflection.architectural": 1}}
    assert ReflectionBenchmark(scenarios=()).run().to_dict() == {
        "total_scenarios": 0, "true_positives": 0,
        "false_positives": 0, "false_negatives": 0,
        "exact_match": 0, "precision": 0.0, "recall": 0.0,
        "exact_match_rate": 0.0, "by_type_emitted": {}}
    sample = ReflectionSample(
        "cap", "env", float("inf"), float("nan"), "yes")
    assert (sample.prediction_error, sample.calibration,
            sample.verified) == (1.0, 1.0, False)
    metrics = ReflectionMetrics(
        total_scenarios=2, exact_match=5,
        by_type_emitted={"a|b\nc": 3, "reflection.skill": 2})
    # Over-total exact_match is corrupt: unmeasured (0) in
    # rate, dict and markdown alike, never clamped perfect.
    assert metrics.exact_match_rate == 0.0
    assert metrics.to_dict()["exact_match"] == 0
    assert metrics.to_dict()["by_type_emitted"] == {
        "a b c": 3, "reflection.skill": 2}
    assert "| a b c | 3 |" in metrics.to_markdown()
    assert "0/2 (0.0000)" in metrics.to_markdown()


# --- batch5: browser strategy / planner constraints / smoke script ---

def test_login_signals_word_boundary_not_substring():
    from friday.actions.browser_strategy import (
        goal_needs_user_session)
    for goal in ("open admin panel", "border collie photos",
                 "cartoon videos", "recorder app",
                 "research laptops", "postal codes"):
        assert goal_needs_user_session(goal) is False, goal
    for goal in ("send dms to jasleen", "check my cart",
                 "open gmail", "check emails", "my feed",
                 "post a photo", "upload file"):
        assert goal_needs_user_session(goal) is True, goal


def test_dedicated_fallback_never_substituted_for_session_goal(
        monkeypatch):
    import friday.config.browser_config as bc
    from types import SimpleNamespace as NS
    from friday.actions.browser_strategy import (
        BrowserMode, resolve_browser_strategy)
    monkeypatch.setattr(
        bc, "resolve_browser_choice",
        lambda settings=None, explicit_dedicated_fallback=False: NS(
            display_name="Real", label="real",
            profile_directory="Profile 1", user_data_dir="/tmp/ud",
            is_dedicated_fallback=False, configured_missing=False))
    strategy = resolve_browser_strategy(
        "check my gmail inbox",
        cdp_reachable_fn=lambda p: False,
        chrome_running_fn=lambda p: True,
        cdp_enabled_fn=lambda: True,
        explicit_dedicated_fallback=True)
    assert strategy.mode is BrowserMode.DESKTOP_CONTROL
    assert strategy.needs_user_session is True
    assert strategy.is_dedicated_fallback is False
    strategy = resolve_browser_strategy(
        "research laptops",
        cdp_reachable_fn=lambda p: False,
        chrome_running_fn=lambda p: True,
        cdp_enabled_fn=lambda: True,
        explicit_dedicated_fallback=True)
    assert strategy.mode is BrowserMode.CDP_DEDICATED
    assert strategy.is_dedicated_fallback is True


def test_constraints_fullwidth_idiom_and_error_compounds():
    from friday.planner._constraints import (
        categories_in, explicit_failure, has_word,
        prohibited_categories)
    fullwidth_delete = "\uff44\uff45\uff4c\uff45\uff54\uff45"
    assert categories_in(fullwidth_delete + " account") == {"delete"}
    assert prohibited_categories(
        "do not " + fullwidth_delete + " account") == {"delete"}
    assert has_word(fullwidth_delete + " it", ["delete"]) is True
    assert categories_in(
        "pay close attention and research laptops") == set()
    assert categories_in(
        "pay full attention, compare phones") == set()
    assert categories_in("pay the invoice") == {"payment"}
    for status in ("done_with_errors", "success_with_errors",
                   "completed_with_failures"):
        assert explicit_failure({"status": status}) is True, status
    for status in ("error_free", "no_error", "without_errors",
                   "completed_with_warnings", "done"):
        assert explicit_failure({"status": status}) is False, status


def test_crazy_smoke_script_redacts_and_guards_status():
    # Static only: importing/running the live script is out of
    # scope (real browser/models). The report path must redact
    # responses and tolerate non-object status sections.
    from pathlib import Path
    source = (Path(__file__).resolve().parents[2]
              / "scripts" / "crazy_smoke_test.py").read_text(
                  encoding="utf-8")
    assert "from friday.secrets_text import redact" in source
    assert 'response_text = "[withheld]"' in source
    assert "isinstance(_mem, dict)" in source
    assert "isinstance(_model, dict)" in source
