"""Overnight tests7 holdouts: general production fixes found by
literal line-by-line review of 383-409 line files. Each test is a
holdout shape, not the exact probe that found the bug."""

import pytest


def test_vault_honours_jarvis_dry_run_alias(monkeypatch):
    from friday.safety.vault import SecretVault, _is_dry_run

    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    for spelling in ("1", "true", "yes", "on", " 1 ",
                     "\ufeff1", "\u200btrue"):
        monkeypatch.setenv("JARVIS_DRY_RUN", spelling)
        assert _is_dry_run() is True, spelling
        assert SecretVault()._backend == "memory"
    monkeypatch.setenv("JARVIS_DRY_RUN", "0")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "yes")
    assert _is_dry_run() is True
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    assert _is_dry_run() is False


def _vision_world(text, confidence=0.9):
    from friday.perception.types import BoundingBox, OCRRegion
    from friday.perception.world_state import WorldState

    region = OCRRegion(
        text=text,
        bbox=BoundingBox(x=10, y=10, width=50, height=20),
        confidence=confidence)
    world = WorldState(timestamp=0.0)
    world.ocr_regions = [region]
    return world, region


@pytest.mark.parametrize("region_text,expected", [
    ("Playlists", False),   # substring of a different control
    ("Replay", False),
    ("Play now", True),     # word-boundary label
    ("Play", True),
    ("play", True),
    ("▶ Play", True),
])
def test_vision_ocr_identity_is_word_boundary(region_text, expected):
    from friday.actions.adapters.vision import VisionAdapter
    from friday.actions.target import Target

    adapter = VisionAdapter()
    world, _ = _vision_world(region_text)
    assert adapter.can_handle(
        Target(text="Play"), world) is expected
    element = adapter.resolve_element(Target(text="Play"), world)
    if expected:
        assert element is not None
        assert element.text == region_text
        assert element.confidence == 0.9
        assert element.bbox == (10, 10, 50, 20)
    else:
        assert element is None


def test_vision_missing_confidence_never_crashes():
    from friday.actions.adapters.vision import VisionAdapter
    from friday.actions.target import Target

    world, region = _vision_world("Play")
    del region.confidence
    element = VisionAdapter().resolve_element(
        Target(text="Play"), world)
    assert element is not None
    assert element.text == "Play"
    assert element.confidence == 0.0


@pytest.mark.parametrize("text,recipient,message", [
    ("send a message to mom saying hi", "mom", "hi"),
    ("send a text to dad saying running late", "dad",
     "running late"),
    ("send an email to mom about the meeting", "mom",
     "the meeting"),
    ("send a dm to om saying hello there", "om", "hello there"),
    ("call mom saying hi", "mom", "hi"),
    ("ring dad saying call me back", "dad", "call me back"),
    ("send hello to mom", "mom", "hello"),
])
def test_goal_parser_recipient_is_never_the_message_phrase(
        text, recipient, message):
    from friday.planner.goal_parser import GoalIntent, GoalParser

    goal = GoalParser().parse(text)
    assert goal.intent is GoalIntent.COMMUNICATE
    assert goal.target == recipient
    assert goal.get_param("recipient") == recipient
    assert goal.get_param("message") == message


def test_goal_parser_prohibition_rides_on_parent():
    from friday.planner.goal_parser import GoalParser

    goal = GoalParser().parse(
        "open chrome and do not send anything")
    assert goal.constraints == {
        "prohibition": "do not send anything"}
    assert [g.intent.value for g in goal.sub_goals] == [
        "navigate", "unknown"]
    clean = GoalParser().parse("open chrome and search for cats")
    assert clean.constraints == {}


def test_goal_hostile_constraint_key_never_raises():
    from friday.planner.goal_parser import Goal, GoalIntent

    class Bad:
        def __str__(self):
            raise RuntimeError("boom")

    goal = Goal(raw_text="x", intent=GoalIntent.UNKNOWN,
                constraints={Bad(): "v", "ok": "1", 7: "n"})
    assert goal.constraints == {"ok": "1"}


def test_goal_collections_capped_while_scanning():
    from friday.planner.goal_parser import (
        Goal, GoalIntent, GoalParameter)

    params = [GoalParameter(name=f"p{i}", value="v")
              for i in range(5000)]
    goal = Goal(raw_text="x", intent=GoalIntent.UNKNOWN,
                parameters=params)
    assert len(goal.parameters) == 50
    assert goal.parameters[0].name == "p0"
    assert goal.parameters[-1].name == "p49"
    # Tuple parameters survive mutation and stay readable.
    goal.parameters = tuple(goal.parameters)
    assert goal.get_param("p3") == "v"
    assert goal.get_param("missing") is None


def test_privacy_safe_text_limit_zero_is_empty():
    from friday.overlay.privacy import safe_text

    assert safe_text("hello world", limit=0) == ""
    assert safe_text("hello world", limit=1) == "…"
    assert safe_text("", limit=0) == ""


def test_failure_memory_clear_forgets_dedupe(tmp_path):
    from types import SimpleNamespace

    from friday.memory.failure_memory import FailureMemory

    memory = FailureMemory(
        store_path=str(tmp_path / "failures.json"))
    event = SimpleNamespace(
        id="evt-1",
        payload={"requirement": "do thing", "satisfied": False})
    memory._on_verification(event)
    assert memory.failure_count() == 1
    memory._on_verification(event)  # duplicate delivery
    assert memory.failure_count() == 1
    memory.clear()
    assert memory.failure_count() == 0
    memory._on_verification(event)  # redelivery after clear
    assert memory.failure_count() == 1
    assert memory.has_failed_before("do thing") is True


def test_failure_record_secret_fields_never_persist(tmp_path):
    from friday.memory.failure_memory import (
        FailureMemory, FailureRecord)

    record = FailureRecord(
        requirement="password is hunter2secret",
        message="token=abc123secret")
    assert record.requirement == "[redacted]"
    assert record.message == "[redacted]"
    entry = record.to_memory_entry()
    assert "hunter2secret" not in entry.content
    assert "abc123secret" not in str(entry.metadata)

    memory = FailureMemory(
        store_path=str(tmp_path / "failures.json"))
    memory.record_failure(
        requirement="password is hunter2secret")
    assert memory.failure_count() == 1
    assert memory.has_failed_before(
        "password is hunter2secret") is True
    assert memory.recall()[0].requirement == "[redacted]"


def test_failure_record_hostile_and_negative_timestamp():
    import time

    from friday.memory.failure_memory import FailureRecord

    class Bad:
        def __str__(self):
            raise RuntimeError("boom")

    assert FailureRecord(requirement=Bad()).requirement == ""
    before = time.time()
    record = FailureRecord(requirement="x", timestamp=-5)
    assert before <= record.timestamp <= time.time()


def test_event_store_directory_path_typed_refusal(tmp_path):
    # suite68-a: prod31-a superseded refuse-forever for
    # the kernel event log (ledger shape; audit/toast
    # still fail closed). A folder where the log belongs
    # is quarantined aside exactly once, contents
    # preserved, with a notice, and the log restarts at
    # its own path instead of wedging every boot. The
    # typed "not a regular file" refusal still stands
    # when the heal cannot land
    # (test_suite68_fix_a_holdouts); an invalid event is
    # still refused before any state is touched.
    from friday.events.event import make_event
    from friday.events.store import EventStore

    log_dir = tmp_path / "events.jsonl"
    log_dir.mkdir()
    (log_dir / "inner.txt").write_text(
        "preserved", encoding="utf-8")
    store = EventStore(str(log_dir))
    assert "not a regular file" in store.last_recovery
    assert list(store.replay()) == []
    with pytest.raises(TypeError):
        store.append(object())
    store.append(make_event("x.y", "s", 1))
    assert [e.event_type for e in store.replay()] == ["x.y"]
    cp = store.checkpoint({}, 1)
    assert store.load_checkpoint(cp) == ({}, 1)
    kept = list(tmp_path.glob("events.jsonl.corrupt-*"))
    assert len(kept) == 1
    assert (kept[0] / "inner.txt").read_text(
        encoding="utf-8") == "preserved"
    assert EventStore(str(log_dir)).last_recovery == ""
    assert len(list(tmp_path.glob(
        "events.jsonl.corrupt-*"))) == 1


def test_constraints_word_scan_and_float_spelling_bounded():
    from friday.planner._constraints import (
        as_finite_float, has_word)

    assert has_word("please email mom", ["email"]) is True
    assert has_word("please email mom", "email") is True
    assert has_word("profile of sender", ["file", "send"]) is False
    # Huge word iterable: bounded scan, still finds early word.
    assert has_word(
        "email mom",
        ["email"] + ["x" * 5000] * 100000) is True
    assert has_word("email mom", ["x" * 5000] * 100000) is False
    assert as_finite_float("1_000") is None
    assert as_finite_float("1 000") is None
    assert as_finite_float(" 2.5 ") == 2.5
    assert as_finite_float("inf") is None
    assert as_finite_float(10 ** 400) is None
