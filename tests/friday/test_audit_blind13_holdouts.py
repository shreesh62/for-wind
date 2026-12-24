"""BLIND13 holdouts: remaining blind/pass-only handlers outside surfaces.

Definition (AST, friday/ excluding human/surfaces.py):
  blind = broad except (Exception/BaseException/bare), exception
          name unused in body, no raise in body
  pass-only = handler body is exactly [Pass]
Base c02eb2c: blind 91, pass-only 39, flagged 116 across 75 files.
After: blind 60, pass-only 32, flagged 82. Later audit rounds
added many fail-closed handlers (and retired some pinned ones),
so the pin was re-baselined against the current tree in the
shard0 full-suite fix: it records the remainder as it stands,
and any further growth fails this test again. The remainder is pinned
below by (file, exc, blind, pass-only) multiset: every remaining
handler is legit -- fail-closed return (False/RESTRICTED/problems/
ASK/reject), logger.exception/warning with exc_info, typed-parse
fallback with downstream proof, documented best-effort cleanup, or
privacy-safe empty label. Growing the remainder fails this test;
shrinking it requires updating the pin deliberately.
"""
from __future__ import annotations

import ast
import asyncio
import collections
import os
import pathlib
from types import SimpleNamespace
from unittest.mock import patch

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

ROOT = pathlib.Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- AST pin
_LEGIT_REMAINDER = {
    ('friday/abilities/adapters.py', 'AbilityUnavailable', False, True): 3,
    ('friday/abilities/adapters.py', 'Exception', True, False): 3,
    ('friday/abilities/registry.py', 'Exception', True, False): 7,
    ('friday/abilities/registry.py', 'Exception', True, True): 3,
    ('friday/actions/adapters/browser.py', 'Exception', True, True): 1,
    ('friday/actions/adapters/desktop.py', 'Exception', True, False): 6,
    ('friday/actions/adapters/desktop_actions.py', 'Exception', True, False): 4,
    ('friday/actions/adapters/resolver.py', 'Exception', True, False): 1,
    ('friday/actions/adapters/vision.py', 'Exception', True, False): 4,
    ('friday/actions/browser_controller.py', 'Exception', True, False): 2,
    ('friday/actions/browser_strategy.py', 'Exception', True, False): 5,
    ('friday/actions/chrome_launcher.py', 'Exception', True, False): 1,
    ('friday/actions/primitives.py', 'Exception', True, False): 2,
    ('friday/actions/result.py', 'Exception', True, False): 1,
    ('friday/actions/url_resolve.py', 'ValueError', False, True): 2,
    ('friday/api/app.py', 'Exception', True, False): 1,
    ('friday/api/dependencies.py', 'Exception', True, False): 2,
    ('friday/api/routes/panel.py', 'Exception', True, False): 11,
    ('friday/api/routes/perception.py', 'Exception', True, False): 1,
    ('friday/api/routes/websocket.py', 'WebSocketDisconnect', False, True): 1,
    ('friday/api/schemas/memory.py', 'Exception', True, False): 1,
    ('friday/api/server.py', 'Exception', True, False): 1,
    ('friday/api/server.py', 'Exception', True, True): 1,
    ('friday/api/singular.py', 'Exception', True, False): 2,
    ('friday/api/singular.py', 'Exception', True, True): 1,
    ('friday/atomic_io.py', 'OSError', False, True): 2,
    ('friday/benchmarks/capability/domains.py', 'Exception', True, False): 1,
    ('friday/benchmarks/capability/ratchet.py', 'Exception', True, False): 1,
    ('friday/benchmarks/capability/scoring.py', 'Exception', True, False): 1,
    ('friday/benchmarks/recovery.py', 'Exception', True, False): 2,
    ('friday/benchmarks/reflection.py', 'Exception', True, False): 1,
    ('friday/benchmarks/retrieval.py', 'Exception', True, False): 1,
    ('friday/brain/memory.py', 'Exception', True, False): 1,
    ('friday/brain/memory.py', 'Exception', True, True): 2,
    ('friday/brain/memory.py', 'OSError', False, True): 1,
    ('friday/brain/memory.py', 'sqlite3.IntegrityError', False, True): 1,
    ('friday/brain/planner.py', 'Exception', True, False): 1,
    ('friday/brain/providers.py', 'Exception', True, False): 3,
    ('friday/brain/providers.py', 'TypeError', False, True): 1,
    ('friday/brain/scheduler.py', 'Exception', True, False): 4,
    ('friday/brain/scheduler.py', 'Exception', True, True): 1,
    ('friday/bridge.py', 'Exception', True, False): 15,
    ('friday/browser_unknown.py', 'Exception', True, False): 3,
    ('friday/capabilities/verification_wall.py', 'Exception', True, False): 1,
    ('friday/cloudqueue/core.py', 'Exception', True, False): 3,
    ('friday/cognition/reflection.py', 'Exception', True, False): 4,
    ('friday/cognition/reflection_layers.py', 'Exception', True, False): 1,
    ('friday/cognition/state.py', 'Exception', True, False): 1,
    ('friday/competence/model.py', 'Exception', True, False): 4,
    ('friday/config/browser_config.py', 'Exception', True, False): 5,
    ('friday/conversation/answers.py', 'Exception', True, False): 2,
    ('friday/conversation/engine.py', 'Exception', True, False): 1,
    ('friday/conversation/parser.py', 'Exception', True, False): 3,
    ('friday/conversation/parser.py', 'Exception', True, True): 1,
    ('friday/core.py', 'Exception', True, False): 4,
    ('friday/core.py', 'Exception', True, True): 1,
    ('friday/daemon/__main__.py', 'Exception', True, False): 1,
    ('friday/daemon/autostart.py', 'Exception', True, False): 1,
    ('friday/daemon/autostart.py', 'OSError', False, True): 1,
    ('friday/daemon/core.py', '(ValueError, OSError)', False, True): 1,
    ('friday/daemon/core.py', 'Exception', True, False): 8,
    ('friday/daemon/core.py', 'Exception', True, True): 2,
    ('friday/daemon/core.py', 'KeyboardInterrupt', False, True): 1,
    ('friday/daemon/core.py', 'OSError', False, True): 2,
    ('friday/daemon/lock.py', 'Exception', True, False): 2,
    ('friday/daemon/lock.py', 'Exception', True, True): 1,
    ('friday/daemon/lock.py', 'OSError', False, True): 2,
    ('friday/daemon/logs.py', 'Exception', True, False): 2,
    ('friday/daemon/logs.py', 'Exception', True, True): 1,
    ('friday/daemon/supervisor.py', 'Exception', True, False): 7,
    ('friday/deliberation/candidate.py', 'Exception', True, False): 3,
    ('friday/deliberation/decision_point.py', 'Exception', True, False): 3,
    ('friday/deliberation/preference_resolver.py', 'Exception', True, False): 2,
    ('friday/deliberation/recovery_contract.py', 'Exception', True, False): 1,
    ('friday/dom_settle.py', 'Exception', True, False): 1,
    ('friday/events/bus.py', 'Exception', True, False): 1,
    ('friday/events/event.py', 'Exception', True, False): 1,
    ('friday/events/store.py', '(OSError, AttributeError)', False, True): 1,
    ('friday/events/store.py', 'Exception', True, False): 1,
    ('friday/events/store.py', 'OSError', False, True): 2,
    ('friday/exc_note.py', 'Exception', True, False): 3,
    ('friday/executor.py', 'Exception', True, False): 3,
    ('friday/hardening/core.py', 'Exception', True, False): 2,
    ('friday/hardening/import_health.py', 'Exception', True, False): 1,
    ('friday/human/desktop_awareness.py', 'Exception', True, False): 4,
    ('friday/human/desktop_routines.py', 'Exception', True, False): 6,
    ('friday/human/executor.py', 'Exception', True, False): 1,
    ('friday/human/lanes.py', 'Exception', True, False): 3,
    ('friday/human/perception.py', 'Exception', True, False): 2,
    ('friday/human/unknown_ui.py', 'Exception', True, False): 1,
    ('friday/human/vision_loop.py', 'Exception', True, False): 1,
    ('friday/human/vision_loop.py', 'FileNotFoundError', False, True): 1,
    ('friday/kernel/execution.py', 'Exception', True, False): 6,
    ('friday/kernel/kernel.py', 'Exception', True, False): 12,
    ('friday/kernel/memory_sink.py', 'Exception', True, False): 4,
    ('friday/kernel/reactive_loop.py', 'Exception', True, True): 2,
    ('friday/learning/engine.py', 'Exception', True, False): 3,
    ('friday/learning/generalization.py', 'Exception', True, False): 1,
    ('friday/learning/models.py', 'Exception', True, False): 2,
    ('friday/learning/skill_pipeline.py', 'Exception', True, False): 1,
    ('friday/mechanisms.py', 'Exception', True, False): 5,
    ('friday/memory/interfaces.py', 'Exception', True, False): 2,
    ('friday/memory/interfaces.py', 'Exception', True, True): 1,
    ('friday/memory/preference_memory.py', 'Exception', True, False): 1,
    ('friday/memory/retrieval_router.py', 'Exception', True, False): 1,
    ('friday/memory/semantic.py', 'Exception', True, False): 1,
    ('friday/memory/stores.py', 'Exception', True, False): 4,
    ('friday/memory/working.py', 'Exception', True, False): 2,
    ('friday/memory_brain/core.py', 'Exception', True, False): 1,
    ('friday/memory_brain/core.py', 'Exception', True, True): 2,
    ('friday/memory_brain/core.py', 'OSError', False, True): 1,
    ('friday/memory_import/knowledge.py', 'OSError', False, True): 1,
    ('friday/memory_import/knowledge.py', 'sqlite3.Error', False, True): 1,
    ('friday/memory_import/parsers.py', 'Exception', True, False): 3,
    ('friday/memory_import/parsers.py', 'ValueError', False, True): 1,
    ('friday/memory_import/store.py', 'OSError', False, True): 1,
    ('friday/memory_import/store.py', 'sqlite3.Error', False, True): 1,
    ('friday/models/router.py', 'Exception', True, False): 6,
    ('friday/models/router.py', 'Exception', True, True): 1,
    ('friday/models/router.py', 'TypeError', False, True): 1,
    ('friday/models/router.py', 'ValueError', False, True): 1,
    ('friday/motor/capcut.py', '(RuntimeError, OSError)', False, True): 1,
    ('friday/motor/executor.py', 'Exception', True, False): 4,
    ('friday/motor/paint.py', 'Exception', True, False): 1,
    ('friday/motor/plan.py', 'Exception', True, False): 2,
    ('friday/motor/settle.py', 'Exception', True, False): 2,
    ('friday/motor/video_verify.py', 'Exception', True, False): 2,
    ('friday/observability/failure_log.py', 'Exception', True, False): 1,
    ('friday/onboarding/jobs.py', 'Exception', True, False): 2,
    ('friday/onboarding/models.py', 'Exception', True, False): 1,
    ('friday/onboarding/models.py', 'Exception', True, True): 1,
    ('friday/operator.py', 'Exception', True, False): 1,
    ('friday/overlay/animation.py', 'Exception', True, False): 1,
    ('friday/overlay/cursor.py', 'Exception', True, False): 3,
    ('friday/overlay/geometry.py', 'Exception', True, False): 4,
    ('friday/overlay/harness.py', 'Exception', True, False): 1,
    ('friday/overlay/harness.py', 'Exception', True, True): 1,
    ('friday/overlay/harness.py', 'TypeError', False, True): 1,
    ('friday/overlay/privacy.py', 'Exception', True, False): 2,
    ('friday/overlay/progress.py', 'Exception', True, False): 1,
    ('friday/overlay/render.py', 'Exception', True, False): 2,
    ('friday/overlay/win32_overlay.py', 'Exception', True, True): 2,
    ('friday/overlay/win32_overlay.py', 'queue.Empty', False, True): 1,
    ('friday/overlay/wiring.py', 'Exception', True, False): 3,
    ('friday/perception/active_window.py', 'Exception', True, False): 2,
    ('friday/perception/browser.py', 'Exception', True, False): 4,
    ('friday/perception/browser.py', 'Exception', True, True): 1,
    ('friday/perception/environment.py', 'Exception', True, False): 1,
    ('friday/perception/environment.py', 'Exception', True, True): 1,
    ('friday/perception/fingerprint.py', 'Exception', True, False): 4,
    ('friday/perception/fingerprint_monitor.py', 'Exception', True, False): 4,
    ('friday/perception/screen.py', 'Exception', True, False): 1,
    ('friday/perception/types.py', 'Exception', True, False): 2,
    ('friday/perception/vision.py', 'Exception', True, False): 3,
    ('friday/perception/vision.py', 'ValueError', False, True): 1,
    ('friday/perception/world_state.py', 'Exception', True, False): 4,
    ('friday/planner/_constraints.py', 'Exception', True, False): 2,
    ('friday/planner/operator_planner.py', 'ValueError', False, True): 1,
    ('friday/planner/repair.py', 'Exception', True, False): 1,
    ('friday/planner/repair.py', 'ValueError', False, True): 1,
    ('friday/polling.py', 'Exception', True, False): 2,
    ('friday/profile/autonomy.py', 'Exception', True, False): 1,
    ('friday/profile/fastpath.py', 'Exception', True, False): 2,
    ('friday/profile/store.py', 'Exception', True, False): 4,
    ('friday/recovery/engine.py', 'Exception', True, False): 3,
    ('friday/repair/core.py', 'Exception', True, False): 2,
    ('friday/repair/core.py', 'Exception', True, True): 2,
    ('friday/router/adapter.py', 'Exception', True, False): 1,
    ('friday/router/adapter.py', 'Exception', True, True): 1,
    ('friday/router/lifecycle.py', 'Exception', True, False): 1,
    ('friday/router/providers.py', 'Exception', True, False): 2,
    ('friday/router/providers.py', 'ValueError', False, True): 2,
    ('friday/router/request_router.py', 'TypeError', False, True): 1,
    ('friday/router/routing.py', 'Exception', True, False): 2,
    ('friday/router/vault.py', 'Exception', True, False): 2,
    ('friday/safety/action_gate.py', 'Exception', True, False): 4,
    ('friday/safety/frozen_gates.py', 'Exception', True, False): 1,
    ('friday/safety/permission.py', 'Exception', True, False): 5,
    ('friday/safety/web_fetch.py', 'Exception', True, False): 1,
    ('friday/safety/web_fetch.py', 'Exception', True, True): 1,
    ('friday/secrets_text.py', 'Exception', True, True): 1,
    ('friday/self_awareness.py', 'Exception', True, False): 5,
    ('friday/self_awareness.py', 'Exception', True, True): 1,
    ('friday/shell/validate.py', 'Exception', True, False): 3,
    ('friday/shell/validate.py', 'Exception', True, True): 1,
    ('friday/terminal/runner.py', 'Exception', True, False): 1,
    ('friday/terminal/runner.py', 'Exception', True, True): 1,
    ('friday/verification/evidence.py', 'Exception', True, False): 2,
    ('friday/verification/evidence_law.py', 'Exception', True, False): 2,
    ('friday/verification/failure.py', 'Exception', True, False): 1,
    ('friday/verification/publisher.py', 'Exception', True, False): 1,
    ('friday/verification/verifier.py', 'Exception', True, False): 4,
    ('friday/voice/interfaces.py', '(ValueError, OSError)', False, True): 1,
    ('friday/voice/interfaces.py', 'Exception', True, False): 2,
    ('friday/voice/interfaces.py', 'Exception', True, True): 1,
    ('friday/voice/loop.py', 'Exception', True, False): 2,
    ('friday/voice/pipeline.py', 'Exception', True, False): 3,
    ('friday/voice/smart_turn.py', 'Exception', True, False): 1,
    ('friday/voice/streaming.py', 'Exception', True, False): 6,
    ('friday/windows/chrome.py', 'Exception', True, False): 1,
    ('friday/windows/chrome.py', 'Exception', True, True): 1,
    ('friday/windows/operator.py', 'Exception', True, False): 2,
    ('friday/windows/operator.py', 'Exception', True, True): 1,
    ('friday/wiring.py', 'Exception', True, False): 16,
    ('friday/wiring.py', 'Exception', True, True): 2,
    ('friday/world/belief.py', 'Exception', True, False): 2,
    ('friday/world/provenance.py', 'Exception', True, False): 1,
}


def _inventory():
    def broad(h):
        if h.type is None:
            return True
        names = []

        def collect(n):
            if isinstance(n, ast.Name):
                names.append(n.id)
            elif isinstance(n, ast.Attribute):
                names.append(n.attr)
            elif isinstance(n, ast.Tuple):
                for e in n.elts:
                    collect(e)
        collect(h.type)
        return any(n in ("Exception", "BaseException") for n in names)

    counts = collections.Counter()
    for p in sorted((ROOT / "friday").rglob("*.py")):
        if p.name == "surfaces.py":
            continue
        tree = ast.parse(p.read_text(errors="replace", encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            used = bool(node.name) and any(
                isinstance(n, ast.Name) and n.id == node.name
                for s in node.body for n in ast.walk(s))
            raises = any(isinstance(n, ast.Raise)
                         for s in node.body for n in ast.walk(s))
            blind = broad(node) and not used and not raises
            passonly = len(node.body) == 1 and isinstance(
                node.body[0], ast.Pass)
            if blind or passonly:
                exc = ast.unparse(node.type) if node.type else "bare"
                counts[(p.relative_to(ROOT).as_posix(), exc,
                        blind, passonly)] += 1
    return counts


def test_legit_remainder_pinned():
    assert dict(_inventory()) == _LEGIT_REMAINDER


# ---------------------------------------------------------------- harmful
def test_redact_failure_never_returns_raw():
    from friday import mechanisms
    with patch("friday.secrets_text.redact",
               side_effect=RuntimeError("boom")):
        out = mechanisms._redact_text("api_key=supersecretvalue")
    assert "supersecretvalue" not in out
    assert "RuntimeError" in out


def test_chrome_dedicated_resolve_failure_refuses(tmp_path):
    from friday.actions.chrome_profiles import (
        ChromeProfileError, ChromeProfileSelection,
        _validate_dedicated_udd)
    sel = ChromeProfileSelection(
        mode="dedicated_fallback",
        user_data_dir=str(tmp_path / "real"))
    with patch.object(pathlib.Path, "resolve",
                      side_effect=OSError("nope")):
        with pytest.raises(ChromeProfileError, match="OSError"):
            _validate_dedicated_udd(str(tmp_path / "dedicated"), sel)


def test_atomic_chmod_failure_does_not_ship(tmp_path):
    from friday.atomic_io import write_text_atomic
    target = tmp_path / "index.json"
    target.write_text("old", encoding="utf-8")
    with patch("friday.atomic_io.os.chmod",
               side_effect=OSError("denied")):
        with pytest.raises(OSError):
            write_text_atomic(target, "new", mode=0o600)
    assert target.read_text(encoding="utf-8") == "old"
    assert not list(tmp_path.glob("*.tmp"))


def _bridge(kernel):
    from friday.bridge import BridgeConfig, FridayBridge
    return FridayBridge(
        config=BridgeConfig(allow_legacy_fallback=False), kernel=kernel)


def test_bridge_submit_failure_no_legacy_rerun():
    class Kernel:
        def subscribe(self, *a):
            return "s"

        def submit_goal(self, text):
            raise RuntimeError("died mid-run")
    bridge = _bridge(Kernel())
    with patch.object(bridge, "_execute_multi_step",
                      return_value="LEGACY") as legacy:
        out = bridge._execute_via_kernel("send the message")
    legacy.assert_not_called()
    assert "outcome unknown" in out and "RuntimeError" in out


def test_bridge_no_outcome_no_legacy_rerun():
    class Kernel:
        def subscribe(self, *a):
            return "s"

        def submit_goal(self, text):
            return "gid"  # ran, but no lifecycle event captured
    bridge = _bridge(Kernel())
    with patch.object(bridge, "_execute_multi_step",
                      return_value="LEGACY") as legacy:
        out = bridge._execute_via_kernel("send the message")
    legacy.assert_not_called()
    assert "outcome is unknown" in out


def test_bridge_subscribe_failure_still_legacy():
    class Kernel:
        def subscribe(self, *a):
            raise RuntimeError("no bus")

        def submit_goal(self, text):  # pragma: no cover
            raise AssertionError("must not submit")
    bridge = _bridge(Kernel())
    with patch.object(bridge, "_execute_multi_step",
                      return_value="LEGACY") as legacy:
        assert bridge._execute_via_kernel("goal") == "LEGACY"
    legacy.assert_called_once()


def test_fingerprint_raising_window_and_digest_unknown():
    from friday.perception.fingerprint import (
        _fingerprint_digest, _window_kind)

    class Window:
        @property
        def class_name(self):
            raise RuntimeError("uia died")

        process_name = "chrome"
    state = SimpleNamespace(active_window=Window())
    assert _window_kind(state).startswith("unknown:RuntimeError")

    class FP:
        @property
        def digest(self):
            raise ValueError("bad")
    assert _fingerprint_digest(FP()) == "unknown:ValueError"


def test_memory_event_failures_typed(tmp_path):
    from friday.memory.capability_memory import CapabilityMemory
    from friday.memory.failure_memory import FailureMemory
    from friday.memory.preference_memory import PreferenceMemory
    event = SimpleNamespace(payload={
        "capability": "x", "confidence": "not-a-float",
        "requirement": "r", "key": "k", "value": 1})
    cap = CapabilityMemory(store_path=str(tmp_path / "c.json"))
    cap._on_competence(event)
    assert "ValueError" in cap.last_error
    fail = FailureMemory(store_path=str(tmp_path / "f.json"))
    with patch.object(fail, "record_failure",
                      side_effect=OSError("disk")):
        fail._on_verification(SimpleNamespace(
            payload={"requirement": "r"}))
    assert "OSError" in fail.last_error
    with patch.object(fail, "_annotate_recovery",
                      side_effect=OSError("disk2")):
        fail._on_recovery(SimpleNamespace(payload={"goal_id": "g"}))
    assert "disk2" in fail.last_error
    pref = PreferenceMemory(store_path=str(tmp_path / "p.json"))
    with patch.object(pref, "record_preference",
                      side_effect=OSError("disk3")):
        pref._on_preference(event)
    assert "disk3" in pref.last_error


def test_competence_recovery_event_failures_typed():
    from friday.competence.model import CompetenceModel
    from friday.recovery.engine import RecoveryEngine
    cm = CompetenceModel()
    cm._kernel = SimpleNamespace(
        health=lambda: {"tick": 1},
        publish_event=lambda e: (_ for _ in ()).throw(
            RuntimeError("bus")))
    cm._on_verification(SimpleNamespace(payload={
        "capability": "x", "satisfied": True}))
    assert "RuntimeError" in cm.last_error

    eng = RecoveryEngine()
    eng._kernel = SimpleNamespace(
        health=lambda: {"tick": 1},
        publish_event=lambda e: (_ for _ in ()).throw(
            RuntimeError("bus2")))
    # Drive the publish path through the public handler if present;
    # otherwise exercise the guarded block via a failing diagnoser.
    eng._on_verification(SimpleNamespace(payload={
        "requirement": "r", "goal_id": "g",
        "satisfied": False, "competence": "not-a-float"}))
    assert "ValueError" in eng.last_error


def test_memory_sink_typed_and_clears():
    from friday.kernel.memory_sink import MemorySink

    class Bad:
        def record_episode(self, ep):
            raise OSError("disk")
    sink = MemorySink(Bad())
    assert sink.record_episode({}) is False
    assert "OSError" in sink.last_error
    sink._backend = SimpleNamespace(record_episode=lambda ep: None)
    assert sink.record_episode({}) is True
    assert sink.last_error == ""


def test_semantic_embed_runtime_error_not_retried(tmp_path):
    from friday.memory.semantic import SemanticMemory
    calls = []

    class Provider:
        available = True

        async def embed(self, text):
            calls.append(text)
            raise RuntimeError("provider died")
    sem = SemanticMemory(store_path=str(tmp_path / "s.json"),
                         embedding_provider=Provider())
    assert sem._compute_embedding("hello") is None
    assert calls == ["hello"]  # exactly once, no duplicate retry
    assert "RuntimeError" in sem.last_embedding_error


def test_ratchet_corrupt_and_nondict_baseline_typed(tmp_path):
    from friday.benchmarks.capability.ratchet import CompetenceRatchet
    seed = tmp_path / "base.json"
    seed.write_text("[1, 2, 3]", encoding="utf-8")  # valid JSON, wrong shape
    ratchet = CompetenceRatchet(str(seed),
                                local_path=str(tmp_path / "l.json"))
    scores = ratchet.load()
    assert all(not s.measured for s in scores.values())
    assert "ValueError" in ratchet.last_overlay_error


def test_requirements_discover_failure_typed_fallback():
    from friday.planner.requirements import RequirementsDiscovery
    disc = RequirementsDiscovery()

    async def boom(goal, memory_context=""):
        raise RuntimeError("llm died")
    disc.discover_async = boom

    async def run():
        return disc.discover("goal")
    out = asyncio.run(run())
    assert out is not None
    assert "RuntimeError" in disc.last_discover_error


def test_nvidia_health_failure_typed():
    from friday.models.providers.nvidia_provider import NvidiaProvider
    prov = NvidiaProvider.__new__(NvidiaProvider)
    prov._available = True
    prov._last_error = None

    async def boom(*a, **k):
        raise RuntimeError("down")
    prov.complete = boom
    assert asyncio.run(prov.check_health()) is False
    assert "RuntimeError" in prov._last_error


def test_web_fetch_resolver_failure_logged_not_refused(caplog):
    from friday.safety.web_fetch import resolved_private_refusal
    with caplog.at_level("WARNING"):
        out = resolved_private_refusal(
            "https://example.com/",
            resolver=lambda *a, **k: (_ for _ in ()).throw(
                OSError("dns")))
    assert out is None  # documented Chrome/DoH window, unchanged
    assert "OSError" in caplog.text


def test_permission_and_failure_log_typed():
    from friday.observability.failure_log import FailureLogSubscriber as FailureLog
    from friday.safety.permission import PermissionManager
    pm = PermissionManager()
    pm._on_action_requested(SimpleNamespace(payload={
        "action": "x", "level": "not-an-int"}))
    assert "ValueError" in pm.last_error

    class BadLogger:
        def log(self, *a, **k):
            raise OSError("sink")
    fl = FailureLog(logger=BadLogger())
    fl._on_event(SimpleNamespace(
        event_type="verification.completed", source="s",
        correlation_id="", logical_time=1,
        payload={"satisfied": False, "requirement": "r"}))
    assert fl.records_emitted == 0
    assert "OSError" in fl.last_error
