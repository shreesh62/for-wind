"""Blind12 holdouts: unknown != clean/empty/success outside surfaces.py.

Unseen variations of the harmful blind/pass-only handlers fixed in
this round. No app/site/task-specific behaviour.
"""
from types import SimpleNamespace as NS

import pytest


# --- core: perception failure is not unverified success ------------
def test_core_after_perception_failure_not_success_no_retry():
    from friday.core import FridayEngine
    engine = FridayEngine()
    calls = [0]

    def perceive():
        calls[0] += 1
        if calls[0] == 1:
            return NS()  # truthy before-state
        raise RuntimeError("camera gone")

    engine.perceive = perceive
    ran = []
    result = engine.execute_verified(
        action_fn=lambda: ran.append(1), action_type="send",
        target="x")
    assert ran == [1]
    assert result.is_success is False
    assert result.metadata["do_not_retry"] is True
    assert result.error == "perception_unavailable:RuntimeError"
    assert result.error_category == "outcome_unknown"


def test_core_repair_never_reruns_unknown_outcome():
    from friday.core import EngineConfig, FridayEngine
    engine = FridayEngine(
        config=EngineConfig(max_repair_attempts=3))
    calls = [0]

    def perceive():
        calls[0] += 1
        if calls[0] % 2 == 1:
            return NS()
        raise ValueError("blind")

    engine.perceive = perceive
    ran = []
    result = engine.execute_with_repair(
        action_fn=lambda: ran.append(1), action_type="pay",
        repair_fn=lambda r: None)
    assert ran == [1]  # landed once, never duplicated
    assert result.metadata["do_not_retry"] is True


def test_core_semantic_coverage_unknown_not_zero():
    from friday.core import FridayEngine
    engine = FridayEngine()
    engine.perceive = lambda: NS(
        to_summary=lambda: {}, browser_connected=False)
    engine._resolver = NS(
        get_perception_quality=lambda s: (_ for _ in ()).throw(
            RuntimeError("x")))
    summary = engine.perceive_as_dict()
    assert summary["semantic_coverage"] is None
    assert summary["semantic_coverage_error"] == "RuntimeError"


# --- redaction / privacy fail closed --------------------------------
def test_redact_failure_never_returns_raw(monkeypatch):
    import friday.secrets_text as st
    from friday.brain.agents import _redact, _redact_obj
    monkeypatch.setattr(
        st, "redact",
        lambda t: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(
        st, "redact_obj",
        lambda o: (_ for _ in ()).throw(RuntimeError("boom")))
    assert "hunter2" not in _redact("pw hunter2")
    assert _redact_obj({"pw": "hunter2"}) == {
        "redaction_unavailable": "RuntimeError"}


def test_privacy_unknown_host_allows_nothing(monkeypatch):
    from friday.router.providers import ProviderRegistry, Sensitivity
    reg = ProviderRegistry(settings={})
    pid = next(iter(reg._providers))
    monkeypatch.setattr(
        reg, "base_url",
        lambda p: (_ for _ in ()).throw(ValueError("guard")))
    for sens in Sensitivity:
        assert reg.privacy_allows(pid, sens) is False


# --- delivery unknown outcomes --------------------------------------
def _delivery(**kw):
    from friday.actions.delivery import (
        DeliveryChannel, DeliveryGate, DeliveryRequest)
    gate = DeliveryGate(**kw)
    return gate.deliver(
        DeliveryRequest(channel=DeliveryChannel.EMAIL,
                        recipient="a@b.c", body="hi"),
        auto_confirm=True)


def test_delivery_verify_failure_is_unknown_not_unverified():
    def boom(req):
        raise RuntimeError("sent-folder unreadable")
    result = _delivery(send_fn=lambda r: True, verify_fn=boom)
    assert result.sent is False
    assert result.reason == (
        "send issued but delivery unknown: verification "
        "failed (RuntimeError); do not resend blindly")


def test_delivery_send_raise_is_unknown():
    def boom(req):
        raise ConnectionError("dropped after submit")
    result = _delivery(send_fn=boom)
    assert result.sent is False
    assert result.reason == (
        "send outcome unknown (ConnectionError: dropped "
        "after submit); do not resend blindly")


# --- fingerprint unknown != empty -----------------------------------
def test_fingerprint_partial_iteration_not_empty():
    from friday.perception.fingerprint import (
        compute_fingerprint, compute_ui_fingerprint)

    def gen():
        yield NS(control_type="button", enabled=True)
        raise RuntimeError("iterator died")

    world = NS(ui_elements=gen(), active_window=None,
               screenshot_hash="")
    partial = compute_fingerprint(world, platform="p")
    whole = compute_fingerprint(
        NS(ui_elements=[NS(control_type="button", enabled=True)],
           active_window=None, screenshot_hash=""), platform="p")
    assert partial.digest != whole.digest
    assert compute_ui_fingerprint(
        NS(ui_elements=[NS(control_type="button",
                           enabled=NS())])) != ""


def test_fingerprint_enabled_raising_not_interactive_proof():
    from friday.perception.fingerprint import compute_ui_fingerprint

    class El:
        control_type = "button"

        @property
        def enabled(self):
            raise RuntimeError("x")

    unknown = compute_ui_fingerprint(NS(ui_elements=[El()]))
    enabled = compute_ui_fingerprint(NS(ui_elements=[
        NS(control_type="button", enabled=True)]))
    assert unknown and unknown != enabled


def test_fingerprint_monitor_tick_monotonic_and_last_error():
    from friday.perception.fingerprint_monitor import _next_tick

    class BadKernel:
        def health(self):
            raise RuntimeError("x")

    a, b = _next_tick(BadKernel()), _next_tick(BadKernel())
    assert b == a + 1


# --- web_fetch --------------------------------------------------------
def test_web_fetch_corrupt_flush_not_complete_body():
    import zlib
    from friday.safety.web_fetch import FetchError, _CappedDecoder
    dec = _CappedDecoder("gzip", 1024)
    comp = zlib.compressobj(wbits=31)
    data = comp.compress(b"hello") + comp.flush()
    assert dec.feed(data[:5]) is True
    dec._obj = NS(flush=lambda room: (_ for _ in ()).throw(
        zlib.error("corrupt tail")))
    with pytest.raises(FetchError, match="compressed body ended early"):
        dec.finish()


def test_web_fetch_malformed_resolution_refused():
    from friday.safety.web_fetch import resolved_private_refusal
    refusal = resolved_private_refusal(
        "https://example.com/",
        resolver=lambda *a, **k: [(2, 1, 6, "", None)])
    assert refusal == (
        "example.com resolved to a malformed address; "
        "refusing navigation")


def test_web_fetch_no_retry_after_request_sent(monkeypatch):
    from friday.safety import web_fetch as wf
    attempts = []

    class Sock:
        def close(self):
            pass

    def connect(addr, timeout=None):
        attempts.append(addr)
        return Sock()

    class Conn:
        def __init__(self, *a, **k):
            self.sock = None

        def request(self, *a, **k):
            raise ConnectionError("dropped after send")

    monkeypatch.setattr(wf.http.client, "HTTPConnection", Conn)
    with pytest.raises(wf.FetchError, match="not retrying"):
        wf._single_hop(
            "POST", "http://example.com/submit", {}, b"x",
            timeout=1, max_bytes=100, allow_loopback=False,
            resolver=lambda host, port, proto=None: [
                (2, 1, 6, "", ("93.184.216.34", port)),
                (2, 1, 6, "", ("93.184.216.35", port))],
            socket_factory=connect, ssl_context_factory=None,
            deadline=__import__("time").monotonic() + 10)
    assert len(attempts) == 1  # POST never duplicated


# --- chrome / windows unknown ---------------------------------------
def test_chrome_probe_failure_named(monkeypatch, tmp_path):
    # Prod3-d: the probe runs through run_bounded (absolute
    # PATH resolution, scrubbed env), so the failure is
    # injected at Popen, with a real absolute probe binary.
    import os
    import subprocess

    from friday.actions import chrome_launcher as cl
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("pgrep", "tasklist.exe"):
        tool = bindir / name
        tool.write_text("#!/bin/sh\n", encoding="utf-8")
        tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir))
    # Hermetic on Windows too: the resolver rightly prefers
    # System32\\tasklist.exe over PATH, so point SYSTEMROOT
    # at an empty fake root and the planted PATH tool is the
    # one that must resolve (in whatever case it is spelled).
    fake_root = tmp_path / "Windows"
    fake_root.mkdir()
    monkeypatch.setenv("SYSTEMROOT", str(fake_root))
    monkeypatch.setenv("WINDIR", str(fake_root))
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-" + "A" * 40)
    seen = {}

    def boom(argv, **kwargs):
        seen["argv"] = argv
        seen.update(kwargs)
        raise OSError("no ps")

    monkeypatch.setattr(subprocess, "Popen", boom)
    cl.last_chrome_probe_error = ""
    assert cl.chrome_running_without_debug(None) is False
    assert cl.last_chrome_probe_error == "OSError"
    assert os.path.isabs(seen["argv"][0])
    assert os.path.dirname(seen["argv"][0]).casefold() == \
        str(bindir).casefold()
    assert os.path.basename(seen["argv"][0]).casefold() in (
        "pgrep", "tasklist.exe")
    assert "NVIDIA_API_KEY" not in seen["env"]


def test_list_windows_failure_named(monkeypatch):
    from friday.actions import system as sysmod
    actions = sysmod.SystemActions.__new__(sysmod.SystemActions)
    monkeypatch.setattr(
        sysmod, "pyautogui",
        NS(getAllWindows=lambda: (_ for _ in ()).throw(
            RuntimeError("x"))))
    assert actions.list_windows() == []
    assert actions.last_list_windows_error == "RuntimeError"


# --- onboarding / bridge / escalation stale state --------------------
def test_onboarding_unknown_state_not_queued_zero(tmp_path):
    from friday.onboarding.jobs import DownloadManager
    from friday.onboarding.models import ModelSpec
    spec = ModelSpec(id="m", role="r", filename="m.bin",
                     url="https://x/m", licence="mit",
                     approx_bytes=100)
    mgr = DownloadManager(tmp_path)
    entry = mgr._entry(
        NS(state=lambda s: (_ for _ in ()).throw(
            OSError("disk"))), spec)
    assert entry["status"] == "unknown"
    assert entry["percent"] is None
    assert entry["detail"] == "install state unknown (OSError)"


def test_bridge_settings_failure_not_stale_snapshot():
    from friday.bridge import FridayBridge
    bridge = FridayBridge.__new__(FridayBridge)
    bridge._settings_snapshot = {"toggle": True}
    bridge._settings_provider = lambda: (_ for _ in ()).throw(
        RuntimeError("profile unreadable"))
    assert bridge._profile_settings is None
    assert bridge.last_settings_error == "RuntimeError"


def test_escalation_refresh_failure_not_stale_capabilities():
    from friday.escalation.core import Escalator, OwnCapabilities
    esc = Escalator(
        adapter=None,
        own=OwnCapabilities(local_available=True,
                            cloud_available=True),
        capabilities_provider=lambda: (_ for _ in ()).throw(
            RuntimeError("x")))
    own = esc.refresh_own()
    assert own.any_available is False
    assert esc.last_refresh_error == "RuntimeError"


# --- kernel / verification -------------------------------------------
def test_kernel_checkpoint_unknown_not_empty():
    from friday.kernel.kernel import CognitiveKernel
    bad = NS(checkpoint=lambda: (_ for _ in ()).throw(
        RuntimeError("x")),
        health=lambda: (_ for _ in ()).throw(ValueError("y")))
    assert CognitiveKernel._safe_runtime_checkpoint(bad) == {
        "__checkpoint_error__": "RuntimeError"}
    assert CognitiveKernel._safe_runtime_health(bad)[
        "error_type"] == "ValueError"


def test_publisher_summary_unknown_and_publish_error():
    from friday.verification.publisher import (
        VerificationEventPublisher, _summarize_evidence)

    class BadEvidence:
        @property
        def artifacts(self):
            raise RuntimeError("x")

    summary = _summarize_evidence(BadEvidence())
    assert summary["artifact_count"] is None
    assert summary["summary_error"] == "RuntimeError"
    pub = VerificationEventPublisher(kernel=NS(
        health=lambda: {"tick": 1},
        publish_event=lambda e: (_ for _ in ()).throw(
            RuntimeError("bus down"))))
    assert pub.publish_verdict(
        goal_id="g", requirement="r", satisfied=True) is False
    assert pub.last_publish_error == "RuntimeError"


# --- hardening / doctor / self-awareness ------------------------------
def test_drill_facts_failure_not_ready(tmp_path):
    from friday.hardening.core import HardeningController
    ctl = HardeningController(
        tmp_path,
        drill_facts_fn=lambda: (_ for _ in ()).throw(
            RuntimeError("x")))
    result = ctl.run_offline_drill()
    assert result["status"] == "unknown"
    assert result["offline"] is None


def test_self_awareness_memory_failure_not_no_facts():
    from friday.self_awareness import decide
    memory = NS(list_items=lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("db")))
    decision = decide("what do you remember about me",
                      memory=memory)
    assert decision.mode == "answer"
    assert decision.intent == "memory_self"
    assert decision.answer == (
        "I could not read my stored facts just now "
        "(RuntimeError), so I do not know whether any are "
        "saved.")


# --- tracking / router / timezones ------------------------------------


def test_scheduler_invalid_timezone_raises():
    from friday.brain.scheduler import _next_daily
    with pytest.raises(ValueError, match="unknown timezone"):
        _next_daily("09:00", 0, "Not/AZone")


def test_conversation_invalid_timezone_defaults_ist_not_utc():
    from friday.conversation.parser import tzinfo_for
    tz = tzinfo_for("Not/AZone")
    assert str(tz) == "Asia/Kolkata"


# --- credentials / forget ---------------------------------------------
def test_vault_failure_named_env_fallback(monkeypatch):
    from friday.models import credentials as cred
    monkeypatch.setenv("BLIND12_KEY", "env-value")
    bad = NS(get=lambda k: (_ for _ in ()).throw(
        RuntimeError("keyring")))
    assert cred.resolve_secret("BLIND12_KEY", vault=bad) == \
        "env-value"
    assert cred.last_vault_error == "RuntimeError"


def test_abilities_version_probe_unknown(monkeypatch):
    from friday.abilities.registry import AbilityRegistry
    import importlib.metadata as md
    monkeypatch.setattr(
        md, "version",
        lambda d: (_ for _ in ()).throw(RuntimeError("x")))
    assert AbilityRegistry._dist_version("anything") == \
        "unknown:RuntimeError"
