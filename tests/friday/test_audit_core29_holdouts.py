"""Audit core29 holdouts: core/wiring/events/io/secrets hardening.

Every test here fails on base cd655bb.  Fakes/tmp only, no network.
"""
import json
import math
import os
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest


# --------------------------------------------------------------- __init__
def test_jarvis_env_wins_over_friday_env():
    env = dict(os.environ, JARVIS_CORE29="jarvis-val",
               FRIDAY_CORE29="friday-val")
    out = subprocess.run(
        [sys.executable, "-c",
         "import friday, os; print(os.environ['FRIDAY_CORE29'])"],
        env=env, capture_output=True, text=True, timeout=30, encoding="utf-8")
    assert out.stdout.strip() == "jarvis-val"


# --------------------------------------------------------------- lazy proxy
def test_lazy_pending_attr_readable_without_loading():
    from friday._lazy_pyautogui import _LazyPyAutoGUI
    proxy = _LazyPyAutoGUI()
    proxy.PAUSE = 0.5
    assert proxy.PAUSE == 0.5
    assert object.__getattribute__(proxy, "_mod") is None


def test_lazy_private_assignment_cannot_hijack_module_slot():
    from friday._lazy_pyautogui import _LazyPyAutoGUI
    proxy = _LazyPyAutoGUI()
    with pytest.raises(AttributeError):
        proxy._mod = object()


# --------------------------------------------------------------- placeholders
@pytest.mark.parametrize("value", [
    "' change-me '", "xxxx-xxxx-xxxx", "0000-0000",
    "sk-or-v1-xxxx", "your-api-key-here", "nvapi-XXXX1234",
    "insert-your-key-here",
])
def test_placeholder_variants_never_read_as_real(value):
    from friday.placeholder_keys import is_placeholder_key, real_key_or_empty
    assert is_placeholder_key(value) is True
    assert real_key_or_empty(value) == ""


# --------------------------------------------------------------- secrets_text
def test_quoted_multiword_password_redacted():
    from friday.secrets_text import contains_secret, redact
    text = 'password is "correct horse battery" ok'
    assert contains_secret(text) is True
    out = redact(text)
    assert "correct" not in out and "horse" not in out
    assert "battery" not in out


def test_url_userinfo_password_redacted():
    from friday.secrets_text import contains_secret, redact
    text = "see https://alice:s3cr3tpass99@example.com/x done"
    assert contains_secret(text) is True
    assert "s3cr3tpass99" not in redact(text)


@pytest.mark.parametrize("token", [
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
    "AIzaSy" + "A1234567890abcdefghijklmnopqrstu",
    "gho_1234567890abcdefghij",
])
def test_bare_credential_shapes_detected(token):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(f"value {token} end") is True
    assert token not in redact(f"value {token} end")


def test_camelcase_secret_keys_redacted_in_obj():
    from friday.secrets_text import payload_has_secret, redact_obj
    obj = {"accessToken": "abc123xyz789", "privateKey": "zzz123456",
           "sessionId": "sess123456", "note": "hello"}
    out = redact_obj(obj)
    assert out["accessToken"] == "[redacted]"
    assert out["privateKey"] == "[redacted]"
    assert out["sessionId"] == "[redacted]"
    assert out["note"] == "hello"
    assert payload_has_secret(obj) is True


def test_redact_obj_cycle_and_set_do_not_leak_or_crash():
    from friday.secrets_text import redact_obj
    obj = {"items": {"password is hunter2xyz"}}
    obj["self"] = obj
    out = redact_obj(obj)
    assert "hunter2xyz" not in repr(out)


# --------------------------------------------------------------- exc_note
def test_exc_note_url_userinfo_and_bad_limit():
    from friday.exc_note import exc_note
    note = exc_note(RuntimeError(
        "failed https://alice:s3cr3tpass99@example.com/x"))
    assert "s3cr3tpass99" not in note
    # Never raises, whatever limit a corrupt caller passes.
    assert exc_note(RuntimeError("boom"), limit="5")
    assert exc_note(RuntimeError("boom"), limit=float("nan"))
    assert exc_note(RuntimeError("boom"), limit=True)


def test_exc_note_dynamic_type_name_cannot_leak():
    from friday.exc_note import exc_note
    exc_type = type("password is hunter2xyz", (Exception,), {})
    assert "hunter2xyz" not in exc_note(exc_type("boom"))


# --------------------------------------------------------------- browser_unknown
def test_last_error_redacts_secrets():
    from friday.browser_unknown import last_error_of

    class Obj:
        last_error = "password is hunter2xyz at https://a:s3cr3t99@h/x"
    out = last_error_of(Obj())
    assert "hunter2xyz" not in out and "s3cr3t99" not in out


def test_measured_viewport_subpixel_is_not_zero_measured():
    from friday.browser_unknown import measured_viewport
    width, height, err = measured_viewport({"width": 0.5, "height": 10})
    assert width is None and err


def test_result_notes_corrupt_unknown_flags_surface():
    from friday.browser_unknown import landed_unknown, result_notes
    result = {"ok": True, "changed_unknown": "true",
              "partial": "yes", "settled": "false"}
    assert result_notes(result)
    assert landed_unknown(result) is True


def test_empty_unknown_raising_links_supported_is_unknown():
    from friday.browser_unknown import empty_unknown

    class Obj:
        @property
        def links_supported(self):
            raise RuntimeError("boom")
    assert empty_unknown(Obj(), [], "links")


# --------------------------------------------------------------- bounded_io
def test_tail_lines_exact_boundary_keeps_complete_line(tmp_path):
    from friday.bounded_io import tail_lines
    path = tmp_path / "log.txt"
    path.write_bytes(b"aaaa\nbbbb\ncccc\n")
    assert tail_lines(path, 2, max_bytes=10) == ["bbbb", "cccc"]


@pytest.mark.parametrize("bad", [-1, 0, True, 1.5, float("nan")])
def test_iter_lines_capped_rejects_bad_cap(tmp_path, bad):
    from friday.bounded_io import iter_lines_capped
    path = tmp_path / "log.txt"
    path.write_text("a\nb\n", encoding="utf-8")
    with pytest.raises(ValueError):
        list(iter_lines_capped(path, bad))


@pytest.mark.parametrize("bad", [True, 1.5, float("inf"), "10"])
def test_read_caps_reject_non_int(tmp_path, bad):
    from friday.bounded_io import read_bytes_capped, read_prefix
    path = tmp_path / "f.bin"
    path.write_bytes(b"hello")
    with pytest.raises(ValueError):
        read_bytes_capped(path, bad)
    with pytest.raises(ValueError):
        read_prefix(path, bad)


# --------------------------------------------------------------- atomic_io
def test_write_text_atomic_fsyncs_and_validates_mode(tmp_path):
    import friday.atomic_io as atomic
    path = tmp_path / "state.txt"
    with patch.object(atomic.os, "fsync", wraps=os.fsync) as fsync:
        atomic.write_text_atomic(path, "hi")
    assert fsync.called
    with pytest.raises(ValueError):
        atomic.write_text_atomic(path, "hi", mode=True)
    assert path.read_text(encoding="utf-8") == "hi"


def test_replace_atomic_infinite_timeout_is_not_an_hour(tmp_path):
    import friday.atomic_io as atomic
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("x", encoding="utf-8")
    calls = []

    def always_transient(a, b):
        calls.append(1)
        exc = PermissionError("held")
        exc.winerror = 32
        raise exc

    with patch.object(atomic, "_os_replace", always_transient), \
            patch.object(atomic, "_sleep", lambda s: None), \
            patch.object(atomic.time, "monotonic",
                         side_effect=[0.0] + [100.0] * 50):
        with pytest.raises(PermissionError):
            atomic.replace_atomic(src, dst, timeout_s=float("inf"))
    assert calls


# --------------------------------------------------------------- polling
def test_bounded_seconds_huge_and_corrupt_bounds():
    from friday.polling import bounded_seconds
    assert math.isfinite(bounded_seconds(10 ** 400, default=1.0))
    assert math.isfinite(bounded_seconds(
        float("inf"), default=1.0, maximum=float("inf")))
    assert math.isfinite(bounded_seconds(
        float("nan"), default=float("nan")))


def test_poll_until_strict_bool_met_and_cancelled():
    from friday.polling import poll_until
    with pytest.raises(TypeError):
        poll_until(lambda: ("false", 1), timeout_s=0)
    with pytest.raises(TypeError):
        poll_until(lambda: (True, 1), timeout_s=1,
                   cancelled=lambda: "false")


def test_stability_accept_strict_bool():
    from friday.stability import wait_for_stable
    outcome = wait_for_stable(
        lambda: "sig", timeout_s=0.2, interval_s=0.01,
        stable_samples=2, accept=lambda v: "false")
    assert outcome.stable is False
    assert outcome.signature_errors >= 1


# --------------------------------------------------------------- bounded_async
def test_run_async_bounded_preserves_inner_timeout():
    from friday.bounded_async import run_async_bounded

    async def raiser():
        raise TimeoutError("inner provider timeout detail")
    with pytest.raises(TimeoutError, match="inner provider"):
        run_async_bounded(raiser, timeout=5)


def test_run_async_bounded_nan_default_is_sanitised():
    from friday.bounded_async import run_async_bounded

    async def ok():
        return 42
    assert run_async_bounded(
        ok, timeout=float("nan"), default_timeout=float("nan")) == 42


# --------------------------------------------------------------- events
def test_frozen_dict_ior_and_reinit_cannot_mutate():
    from friday.events.event import FrozenDict
    frozen = FrozenDict({"a": 1})
    with pytest.raises(TypeError):
        frozen |= {"b": 2}
    with pytest.raises(TypeError):
        frozen.__init__({"c": 3})
    assert dict(frozen) == {"a": 1}


def test_event_signature_not_transplantable_across_boundaries():
    from friday.events.event import Event, make_event
    event = make_event("c", "s", 1, {"x": 1})
    assert event.verify() is True
    forged = Event(
        id=event.id[:-1], logical_time=1, wall_time=event.wall_time,
        event_type=event.id[-1] + "c", source="s",
        payload=event.payload, correlation_id=event.correlation_id,
        parent_id=None, signature=event.signature)
    assert forged.verify() is False
    # Source is part of the signed contents now.
    tampered = Event(
        id=event.id, logical_time=1, wall_time=event.wall_time,
        event_type="c", source="other", payload=event.payload,
        correlation_id=event.correlation_id, parent_id=None,
        signature=event.signature)
    assert tampered.verify() is False


def test_event_from_dict_rejects_corrupt_fields():
    from friday.events.event import Event
    base = {"id": "x", "logical_time": 1, "wall_time": 1.0,
            "event_type": "t", "source": "s", "payload": {}}
    for patch_dict in ({"logical_time": True},
                       {"logical_time": 1.9},
                       {"wall_time": float("nan")},
                       {"payload": [1, 2]},
                       {"id": 7}):
        with pytest.raises((ValueError, TypeError)):
            Event.from_dict({**base, **patch_dict})


def test_event_bus_validates_subscriptions():
    from friday.events.bus import EventBus
    bus = EventBus()
    with pytest.raises(TypeError):
        bus.subscribe("x.*", "not-callable")
    with pytest.raises(TypeError):
        bus.subscribe(123, lambda event: None)
    with pytest.raises(ValueError):
        bus.subscribe("", lambda event: None)


def test_event_store_checkpoint_validates_state_and_time(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "events.jsonl"))
    with pytest.raises(ValueError):
        store.checkpoint(["not", "a", "dict"], 5)
    with pytest.raises(ValueError):
        store.checkpoint({}, True)


def test_event_store_replay_duplicate_above_threshold_yields_once(tmp_path):
    from friday.events.event import Event, make_event
    from friday.events.store import EventStore
    path = tmp_path / "events.jsonl"
    store = EventStore(str(path))
    first = make_event("t", "s", 3, {})
    store.append(first)
    dup = Event(id=first.id, logical_time=10, wall_time=1.0,
                event_type="t", source="s", payload=first.payload,
                correlation_id="", parent_id=None, signature="")
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(dup.to_dict()) + "\n")
    assert [e.logical_time for e in store.replay(5)] == [10]


# --------------------------------------------------------------- sqlite_guard
def test_quarantine_artifacts_strict_limit(tmp_path):
    from friday.sqlite_guard import quarantine_artifacts
    (tmp_path / "a.corrupt-1.db").write_text("x", encoding="utf-8")
    (tmp_path / "b.corrupt-2.db").write_text("x", encoding="utf-8")
    assert quarantine_artifacts(tmp_path, limit=True) == []
    assert quarantine_artifacts(tmp_path, limit=1.9) == []
    assert len(quarantine_artifacts(tmp_path, limit=1)) == 1


def test_quarantine_refuses_symlinked_db(tmp_path):
    from friday.sqlite_guard import quarantine_db_files
    target = tmp_path / "real.db"
    target.write_bytes(b"not sqlite at all, corrupt bytes here")
    link = tmp_path / "link.db"
    link.symlink_to(target)
    assert quarantine_db_files(link) == "unmovable"
    assert link.is_symlink() and target.exists()


# --------------------------------------------------------------- core
def _engine(config):
    import friday.core as core
    engine = object.__new__(core.FridayEngine)
    engine._config = core.FridayEngine._sanitise_config(config) \
        if hasattr(core.FridayEngine, "_sanitise_config") else config
    engine._browser_unknown = None
    engine._browser_dropped_elements = 0
    return engine


def test_core_corrupt_allow_unverified_is_not_success():
    from friday.core import EngineConfig
    from friday.verification.verifier import VerificationVerdict
    engine = _engine(EngineConfig(allow_unverified_success="false"))

    class State:
        state_hash = "h"
    engine.perceive = lambda: State()
    verdict = MagicMock()
    verdict.verdict = VerificationVerdict.UNVERIFIED
    verdict.evidence = {}
    verdict.reason = "meh"
    verdict.repair_hints = []
    engine._verifier = MagicMock()
    engine._verifier.verify.return_value = verdict
    result = engine.execute_verified(lambda: 1, "click", "x")
    assert result.is_success is False


def test_core_action_error_and_raw_result_redacted():
    from friday.core import EngineConfig
    engine = _engine(EngineConfig())

    def boom():
        raise RuntimeError("password is hunter2xyz")
    result = engine.execute_verified(
        boom, "click", "x", skip_perception=True)
    assert "hunter2xyz" not in (result.error or "")
    result2 = engine.execute_verified(
        lambda: "password is hunter2xyz", "click", "x",
        skip_perception=True)
    assert "hunter2xyz" not in repr(result2.metadata)


def test_core_skip_perception_strict_bool_and_repair_cap():
    from friday.core import EngineConfig
    engine = _engine(EngineConfig(max_repair_attempts=10 ** 9))

    class State:
        state_hash = "h"
    engine.perceive = lambda: State()
    from friday.verification.verifier import VerificationVerdict
    verdict = MagicMock()
    verdict.verdict = VerificationVerdict.VERIFIED
    verdict.evidence = {}
    engine._verifier = MagicMock()
    engine._verifier.verify.return_value = verdict
    result = engine.execute_verified(
        lambda: 1, "click", "x", skip_perception="false")
    assert "perception skipped" not in result.message
    assert engine._config.max_repair_attempts <= 10


# --------------------------------------------------------------- wiring
class _Desk:
    def __init__(self):
        self.opened = []

    def open(self, target, argument=""):
        self.opened.append((target, argument))
        return "opened"

    def set_volume(self, value):
        return value


@pytest.mark.parametrize("target", [
    "evil.exe", "javascript:alert(1)", r"\\server\share\file",
    "evil.exe.", r"C:\docs\file.txt:hidden",
])
def test_composite_open_with_argument_still_validates(target):
    from friday.wiring import CompositeSurface
    desk = _Desk()
    surface = CompositeSurface(browser=None, desktop=desk)
    with pytest.raises(RuntimeError):
        surface.open(target, argument="x")
    assert desk.opened == []


def test_composite_ads_and_trailing_dot_exe_refused():
    from friday.wiring import CompositeSurface
    surface = CompositeSurface(browser=None, desktop=_Desk())
    with pytest.raises(RuntimeError):
        surface._for(r"C:\docs\file.txt:hidden")
    with pytest.raises(RuntimeError):
        surface._for("evil.exe.")


def test_volume_control_nonfinite_refused():
    from friday.wiring import CompositeSurface
    surface = CompositeSurface(browser=None, desktop=_Desk())
    with pytest.raises((ValueError, RuntimeError)):
        surface.volume_control("set", "nan")
    with pytest.raises((ValueError, RuntimeError)):
        surface.volume_control("set", "inf")


def test_cloud_queue_enabled_strict_bool():
    from friday.wiring import make_cloud_client
    panel = MagicMock()
    panel.profile.settings = {
        "cloud.queue_enabled": "false",
        "cloud.queue_url": "https://example.com"}
    assert make_cloud_client(panel) is None
    panel.broker.inject.assert_not_called()


def test_detected_models_corrupt_status_not_ready():
    from friday.wiring import _detected_models
    _detected, ready = _detected_models(
        {"status": "garbage", "detected": {"local-ollama": ["m"]}})
    assert ready is False


def test_lifecycle_enabled_and_saved_strict_bool():
    from friday.wiring import LifecyclePoller
    service = MagicMock()
    service.providers_view.return_value = [
        {"id": "p1", "key": {"saved": "false"}}]
    poller = LifecyclePoller(service, enabled_fn=lambda: "false")
    assert poller.poll_once(now=10 ** 9)["status"] == "disabled"
    poller2 = LifecyclePoller(service)
    assert poller2.due_providers(now=10 ** 9) == []


def test_lifecycle_due_missing_id_does_not_crash():
    from friday.wiring import LifecyclePoller
    service = MagicMock()
    service.providers_view.return_value = [
        {"key": {"saved": True}}, "junk", {"id": 7, "key": {"saved": True}}]
    assert LifecyclePoller(service).due_providers(now=10 ** 9) == []


def test_register_local_models_does_not_drain_unbounded_generator():
    from friday.wiring import _register_local_models
    consumed = [0]

    def gen():
        for i in range(100000):
            consumed[0] += 1
            yield f"model-{i}"
    specs = _register_local_models(MagicMock(), "local-ollama", gen())
    assert len(specs) == 256
    assert consumed[0] <= 4096


def test_router_vision_max_dim_sanitised():
    from friday.wiring import RouterVisionProvider
    for bad in (float("nan"), -5, 0, True, 10 ** 9):
        provider = RouterVisionProvider(lambda: None, max_dim=bad)
        assert 16 <= provider._max_dim <= 4096


def test_make_surface_extension_lane_strict_bool():
    from friday.wiring import make_surface
    result = make_surface(
        {"browser.extension_lane": "false"}, platform="linux")
    assert result.status["extension_lane_enabled"] is False
