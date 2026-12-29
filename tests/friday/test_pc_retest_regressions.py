"""PC retest 2026-12-20: NVIDIA green, voice mono-shape, budget."""
from friday.conversation.parser import parse
from friday.voice.interfaces import LiveKitWakeDetector


def test_budget_me_se_gaya_is_arithmetic():
    p = parse("budget 30000 me se 25700 gaya to kitna bacha")
    assert p.intent == "answer"
    assert p.slots["answer_intent"] == "arithmetic"
    assert p.slots["result"] == 4300


def test_wake_predict_gets_mono_float32():
    seen = {}

    class M:
        def predict(self, audio):
            seen["shape"] = getattr(audio, "shape", None)
            seen["dtype"] = str(getattr(audio, "dtype", ""))
            if seen["shape"] in (None, ()):
                raise ValueError(
                    "expected mono audio (one channel), got shape ()")
            return {"hey_jarvis": 0.9}

    wake = LiveKitWakeDetector(model=M())
    assert wake.score(b"\x00\x00" * 512) == 0.9
    assert seen["shape"] == (512,)
    assert "float32" in seen["dtype"]


def test_provider_green_persists_across_restart(tmp_path):
    import json as _json
    import time as _time
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    backend = InMemoryBackend()
    prof = Profile(user_name="Alice")
    state = tmp_path / "provider-status.json"
    broker = CredentialBroker(prof, backend=backend)
    v1 = KeyVault(ProviderRegistry(), broker, lambda *a: None,
                  state_path=state)
    v1.store_key("nvidia", "nvapi-testvalue123")
    # Green recorded for THIS key survives restart (a new
    # key would clear it: untested key, no inherited green).
    state.write_text(_json.dumps({"nvidia": {
        "state": "green", "detail": "working",
        "checked_at": _time.time(), "models_seen": 33}}), encoding="utf-8")
    v2 = KeyVault(ProviderRegistry(),
                  CredentialBroker(prof, backend=backend),
                  lambda *a: None, state_path=state)
    assert v2.status("nvidia").state == "green"
    assert "testvalue" not in state.read_text(encoding="utf-8")
