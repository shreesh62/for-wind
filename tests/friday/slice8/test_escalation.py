"""Slice 8 escalation: golden + adversarial scenario matrix."""
import pytest

from friday.escalation import AdapterResult, ContextItem, EscalationRequest, Escalator, MemoryBridge, OwnCapabilities, assess, build_packet, leak_scan, service_order, verify_result

GOOD = ("Detailed answer covering alpha and beta with reasoning. "
        * 8)


def req(**kw):
    base = dict(goal="solve alpha beta problem",
                kind="critical_reasoning", difficulty=95,
                stakes="high", verify_terms=["alpha", "beta"])
    base.update(kw)
    return EscalationRequest(**base)


def test_escalation_only_on_real_gap():
    own = OwnCapabilities()
    assert assess(req(kind="image_gen"), own).impossible_locally
    assert assess(req(kind="video_gen"), own).escalate
    assert assess(req(), own).escalate
    assert assess(req(kind="code", difficulty=95), own).escalate
    assert assess(req(kind="long_research",
                      context_tokens=500_000), own).escalate
    assert assess(req(kind="long_research", sources_needed=40),
                  own).escalate
    assert "guess" in assess(req(), own).reason
    with pytest.raises(ValueError):
        assess(req(kind="teleport"), own)


def test_privacy_packet_minimal_and_leak_free():
    request = req(context=[
        ContextItem("public brief", "alpha beta public facts",
                    "public", 0.9),
        ContextItem("diary", "my private diary entry", "personal", 0.8),
        ContextItem("vault", "password=hunter2secret", "secret", 1.0),
        ContextItem("note", "contact me at person@example.com or "
                    "call 9876543210, key sk-abcdefgh12345678",
                    "public", 0.7),
    ])
    packet = build_packet(request, "claude")
    assert "hunter2secret" not in packet.prompt
    assert "diary" not in packet.prompt
    assert "person@example.com" not in packet.prompt
    assert "9876543210" not in packet.prompt
    assert "sk-abcdefgh" not in packet.prompt
    assert leak_scan(packet.prompt) == []
    assert any("secret" in d for d in packet.dropped)
    assert any("personal" in d for d in packet.dropped)
    # Personal allowed by toggle, secrets still never.
    packet2 = build_packet(request, "claude", allow_personal=True)
    assert "diary entry" in packet2.prompt
    assert "hunter2secret" not in packet2.prompt
    assert leak_scan("password is hunter2") != []


def test_service_order_strength_and_health():
    assert service_order("code")[0] == "claude"
    assert service_order("video_gen")[0] == "gemini"
    order = service_order("code", health={"claude": "down"})
    assert order[0] != "claude" and order[-1] == "claude"


def test_memory_bridge_contradiction_and_sync(tmp_path):
    bridge = MemoryBridge(tmp_path)
    bridge.add_fact("user", "lives in", "Cityville",
                    source="user", provenance="curated")
    out = bridge.add_fact("user", "lives in", "Townsville",
                          source="big-ai:claude",
                          provenance="escalation")
    assert out["status"] == "contested"
    facts = bridge.facts("user")
    assert {f["status"] for f in facts} == {"contested"}
    keep = [f for f in facts if f["value"] == "Cityville"][0]["id"]
    assert bridge.resolve_contradiction("user", "lives in", keep)
    assert bridge.shared_context("Cityville")
    assert not bridge.shared_context("Townsville")
    exported = bridge.export_sync()
    other = MemoryBridge(tmp_path / "other")
    first = other.import_sync(exported)
    second = other.import_sync(exported)
    assert first["added"] >= 1 and second["duplicates"] >= 1
    assert other.forget_fact(other.facts("user")[0]["id"])


