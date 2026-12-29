"""Overnight dedup36 holdouts (2026-12-25, VM-only).

General guards for the duplicate helper-family unification:
one verdict family in the leaf ``friday.verdict`` (canon /
claim / flag / record-failure / explicit-failure / is-finite)
with lane differences as parameters, and one secret-key
judgement in ``friday.secrets_text`` for the seven lanes that
shared a shape.  Old homes keep their private names, so
existing imports keep working; genuinely divergent copies
(motor/coords bounded _is_finite, actions/result and
secrets_text's own _is_secret_key) stay separate on purpose.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _defs(name):
    out = []
    for path in sorted((ROOT / "friday").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8",
                                        errors="ignore"))
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and \
                    node.name == name:
                out.append(path.relative_to(ROOT).as_posix())
    return out


def test_verdict_family_defined_once_in_leaf():
    assert _defs("canon") == ["friday/verdict.py"]
    assert _defs("claim_ok") == ["friday/verdict.py"]
    assert _defs("flag_set") == ["friday/verdict.py"]
    assert _defs("record_failure") == ["friday/verdict.py"]
    # planner/_constraints has its own public explicit_failure
    # (different contract, not one of the four copies).
    assert _defs("explicit_failure") == [
        "friday/planner/_constraints.py", "friday/verdict.py"]
    assert _defs("is_finite") == ["friday/verdict.py"]
    # The private copies are gone except the wrappers that
    # pass a lane parameter (agents/scheduler/service record
    # failure, service claim/flag, overlay/streaming explicit
    # failure, the six secret-key wrappers and the two
    # genuinely divergent secret-key algorithms).
    assert _defs("_canon") == []
    assert _defs("_claim_ok") == ["friday/router/service.py"]
    assert _defs("_flag_set") == ["friday/router/service.py"]
    assert _defs("_record_failure") == [
        "friday/brain/agents.py", "friday/brain/scheduler.py",
        "friday/router/service.py"]
    assert _defs("_explicit_failure") == [
        "friday/actions/primitives.py", "friday/cognition/reflection.py",
        "friday/cognition/reflection_layers.py",
        "friday/competence/model.py", "friday/core.py",
        "friday/daemon/core.py", "friday/daemon/supervisor.py",
        "friday/escalation/core.py", "friday/kernel/execution.py",
        "friday/kernel/kernel.py", "friday/learning/engine.py",
        "friday/overlay/wiring.py",
        "friday/voice/streaming.py", "friday/wiring.py"]
    # motor/coords keeps its bounded, bool-excluding variant.
    assert _defs("_is_finite") == ["friday/motor/coords.py"]
    assert _defs("_is_secret_key") == [
        "friday/actions/result.py",
        "friday/conversation/answers.py",
        "friday/daemon/logs.py",
        "friday/deliberation/candidate.py",
        "friday/deliberation/decision_point.py",
        "friday/escalation/core.py",
        "friday/secrets_text.py",
        "friday/verification/failure.py"]


def test_verdict_leaf_has_no_friday_imports():
    tree = ast.parse((ROOT / "friday" / "verdict.py").read_text(
        encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("friday")
                       for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("friday")


def test_old_homes_reexport_same_objects():
    from friday import verdict
    from friday.brain import planner, scheduler
    from friday.motor import executor
    from friday.router import service, vault
    from friday.voice import pipeline

    assert planner._canon is verdict.canon
    assert planner._record_failure is verdict.record_failure
    assert vault._claim_ok is verdict.claim_ok
    assert vault._flag_set is verdict.flag_set
    assert executor._explicit_failure is verdict.explicit_failure
    assert executor.explicit_failure is verdict.explicit_failure
    assert pipeline._explicit_failure is verdict.explicit_failure
    assert planner._FAILURE_STATUSES == verdict.FAILURE_STATUSES
    assert service._FAILURE_STATUSES == \
        verdict.SERVICE_FAILURE_STATUSES
    # Wrappers keep their lane semantics.
    assert scheduler._record_failure(
        {"ok": True, "result": {"ok": False}})
    assert not planner._record_failure(
        {"ok": True, "result": {"ok": False}})
    assert service._claim_ok("succeeded")
    assert not planner._claim_ok("succeeded")
    assert not service._flag_set("no_errors")
    assert planner._flag_set("no_errors")
    assert service._record_failure({"status": "awaiting_human"})
    assert not planner._record_failure(
        {"status": "awaiting_human"})


def test_explicit_failure_lane_differences_kept():
    from friday.motor.executor import _explicit_failure as motor
    from friday.overlay.wiring import _explicit_failure as overlay
    from friday.voice.pipeline import _explicit_failure as pipe
    from friday.voice.streaming import _explicit_failure as stream

    # Overlay: human-lane words/keys, clear error text is clean.
    assert overlay("awaiting_human")
    assert not motor("awaiting_human")
    assert overlay({"needs_human": True})
    assert not pipe({"needs_human": True})
    assert not overlay({"error": "no_error"})
    assert motor({"error": "no_error"})
    # Streaming: absence words, negative counts are corrupt.
    assert stream("offline")
    assert not motor("offline")
    assert stream({"failed_count": -1})
    assert not motor({"failed_count": -1})
    # Shared contract unchanged.
    for fn in (motor, overlay, pipe, stream):
        assert fn(False) and fn(0) and fn("failed")
        assert not fn(None) and not fn(True) and not fn("ok")
        assert fn({"ok": True, "error": "boom"})


def test_is_finite_shared_and_coords_variant_kept():
    from friday import verdict
    from friday.benchmarks.speed import _is_finite as speed_finite
    from friday.motor.coords import _is_finite as coords_finite
    from friday.world.belief import _is_finite as belief_finite

    assert speed_finite is verdict.is_finite
    assert belief_finite is verdict.is_finite
    assert verdict.is_finite(1.5)
    assert not verdict.is_finite(float("nan"))
    assert not verdict.is_finite(float("inf"))
    assert not verdict.is_finite(10 ** 400)
    assert not verdict.is_finite("1")
    # Coords variant: bool excluded and magnitude bounded.
    assert coords_finite is not verdict.is_finite
    assert not coords_finite(True)
    assert not coords_finite(20_000_000)
    assert coords_finite(100)


def test_secret_key_lane_differences_kept():
    from friday.conversation.answers import (
        _is_secret_key as answers_key)
    from friday.daemon.logs import _is_secret_key as logs_key
    from friday.deliberation.candidate import (
        _is_secret_key as candidate_key)
    # The preference lane's detector moved with
    # contains_secret_material into decision_point (suite37);
    # its material-key judgement keeps the old preference
    # parts tuple and non-string verdict.
    from friday.deliberation.decision_point import (
        _is_secret_material_key as preference_key)
    from friday.verification.failure import (
        _is_secret_key as failure_key)

    for fn in (candidate_key, preference_key, failure_key,
               answers_key, logs_key):
        assert fn("accessToken")
        assert fn("my_password_value")
        assert not fn("username")
    # Metadata names stay usable in the label lanes; the
    # parts lanes fail closed on any token-bearing name.
    assert not answers_key("token_count")
    assert not logs_key("token_count")
    assert candidate_key("token_count")
    # Non-string verdict differs by lane.
    assert candidate_key(None) is True
    assert preference_key(None) is False
    # Verification's shorter strong/parts tuples.
    assert candidate_key("bearer_token")
    assert answers_key("authValue")
    # Logs-only credential compounds.
    assert logs_key("verification_code")
    assert logs_key("database_url")
    assert not answers_key("database_url")
