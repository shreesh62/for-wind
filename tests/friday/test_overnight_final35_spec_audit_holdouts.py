"""final35 spec-audit holdouts: capability readiness must be
derived from actual wiring + settings, never a hard-coded lane
label or a toggle alone when wiring says otherwise."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def _panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (CredentialBroker, InMemoryBackend,
                                Profile, ProfileStore)
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def _ready(panel):
    from friday.self_awareness import capability_registry
    reg = capability_registry(panel.profile, [], False,
                              panel.wiring_status())
    return {c["id"]: c["ready"] for c in reg["capabilities"]}


def test_escalation_not_ready_without_any_vendor_cli(tmp_path):
    panel = _panel(tmp_path)
    panel.escalator.adapter.available = lambda service: False
    wiring = panel.wiring_status()
    assert wiring["escalation_ready"] is False
    assert _ready(panel)["escalation"] is False


def test_escalation_not_ready_when_setting_off(tmp_path):
    panel = _panel(tmp_path)
    panel.escalator.adapter.available = lambda service: True
    panel.profile.settings = {"escalation.enabled": False}
    assert panel.wiring_status()["escalation_ready"] is False
    assert _ready(panel)["escalation"] is False
    panel.profile.settings = {"escalation.enabled": True}
    assert panel.wiring_status()["escalation_ready"] is True
    assert _ready(panel)["escalation"] is True


def test_escalation_adapter_error_is_not_ready(tmp_path):
    panel = _panel(tmp_path)

    def boom(service):
        raise RuntimeError("which failed")
    panel.escalator.adapter.available = boom
    assert panel.wiring_status()["escalation_ready"] is False


def test_repair_not_ready_when_setting_off(tmp_path):
    panel = _panel(tmp_path)
    assert panel.wiring_status()["repair"] is True
    panel.profile.settings = {"repair.enabled": False}
    assert panel.wiring_status()["repair"] is False
    assert _ready(panel)["self_repair"] is False


def test_schedule_and_memory_ready_from_actual_objects(tmp_path):
    panel = _panel(tmp_path)
    wiring = panel.wiring_status()
    assert wiring["schedule_ready"] is True
    assert wiring["memory_ready"] is True
    panel.scheduler = None
    panel.memory = None
    wiring = panel.wiring_status()
    assert wiring["schedule_ready"] is False
    assert wiring["memory_ready"] is False
    ready = _ready(panel)
    assert ready["schedule"] is False
    assert ready["memory"] is False


def test_voice_capability_needs_toggle_and_models():
    from friday.self_awareness import capability_registry

    class Profile:
        assistant_name = "Jarvis"
        user_name = "x"

        def __init__(self, voice):
            self.voice = voice

        def is_enabled(self, toggle):
            return self.voice if toggle == "voice_listening" else True

    for voice, expected in ((False, False), (True, True)):
        reg = capability_registry(
            Profile(voice), [], False, {"voice_ready": True})
        ready = {c["id"]: c["ready"] for c in reg["capabilities"]}
        assert ready["voice"] is expected
