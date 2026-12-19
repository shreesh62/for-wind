"""Slice 8 escalation: golden + adversarial scenario matrix."""
import pytest

from friday.escalation import (
    AdapterResult, ContextItem, EscalationRequest, Escalator,
    FakeAdapter, GuiDelegationAdapter, MemoryBridge, OwnCapabilities,
    assess, build_packet, leak_scan, service_order, verify_result,
)

GOOD = ("Detailed answer covering alpha and beta with reasoning. "
        * 8)


def req(**kw):
    base = dict(goal="solve alpha beta problem",
                kind="critical_reasoning", difficulty=95,
                stakes="high", verify_terms=["alpha", "beta"])
    base.update(kw)
    return EscalationRequest(**base)


def test_unnecessary_escalation_avoided():
    own = OwnCapabilities(reasoning_score=80, code_score=80)
    assert not assess(req(difficulty=70), own).escalate
    assert not assess(req(kind="code", difficulty=70), own).escalate
    assert not assess(req(kind="general", difficulty=60), own).escalate
    assert not assess(req(kind="long_research", context_tokens=1000,
                          sources_needed=3), own).escalate
    own_img = OwnCapabilities(image_gen=True, image_quality=85)
    assert not assess(req(kind="image_gen", quality_needed=80),
                      own_img).escalate
    # Low stakes hard question: own answer is proportionate.
    assert not assess(req(stakes="low"), OwnCapabilities()).escalate
    # Escalator returns own, adapter never called.
    fake = FakeAdapter({})
    out = Escalator(fake, own=own).run(req(difficulty=60))
    assert out.status == "own" and fake.calls == []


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


def test_best_case_takeover_and_memory_bridge(tmp_path):
    bridge = MemoryBridge(tmp_path)
    fake = FakeAdapter({"claude": AdapterResult(
        "ok", text=GOOD, conversation_ref="conv-1")})
    out = Escalator(fake, bridge=bridge).run(req(
        continuation="write the summary"))
    assert out.status == "done" and out.service == "claude"
    assert out.verification.ok
    assert out.takeover["continuation"] == "write the summary"
    assert "alpha" in out.takeover["result_summary"]
    assert bridge.ledger("claude")[0]["status"] == "ok"
    facts = bridge.facts("task")
    assert facts and "escalation:claude" in facts[0]["provenance"]


def test_image_gen_artifact_flow(tmp_path):
    fake = FakeAdapter({"chatgpt": AdapterResult(
        "ok", text="done", artifacts=[
            {"name": "poster.png", "size_bytes": 50_000}])})
    out = Escalator(fake).run(req(kind="image_gen",
                                  goal="make a poster"))
    assert out.status == "done" and out.artifacts
    # Text-only reply to image task is rejected, chain continues.
    fake2 = FakeAdapter({
        "chatgpt": AdapterResult("ok", text="here is a description"),
        "gemini": AdapterResult("ok", artifacts=[
            {"name": "poster.jpg", "size_bytes": 9000}])})
    out2 = Escalator(fake2).run(req(kind="image_gen",
                                    goal="make a poster"))
    assert out2.status == "done" and out2.service == "gemini"
    assert out2.attempts[0]["status"] == "bad_result_rejected"


def test_all_big_ais_down_slow_signin_never_blank():
    fake = FakeAdapter({
        "claude": AdapterResult("sign_in_needed"),
        "chatgpt": AdapterResult("down", detail="503"),
        "gemini": AdapterResult("ok", text=GOOD, elapsed_s=9999),
        "muse": AdapterResult("down", detail="unreachable")})
    out = Escalator(fake).run(req(deadline_s=120))
    assert out.status in ("sign_in_needed", "all_unavailable")
    assert out.detail and out.attempts
    assert out.sign_in and out.sign_in[0]["whatsapp_notify"] is True
    assert "sign-in" in out.sign_in[0]["message"].lower()
    assert out.takeover["via"] == "retry_or_own"


def test_signin_falls_back_to_next_service():
    fake = FakeAdapter({
        "claude": AdapterResult("sign_in_needed"),
        "chatgpt": AdapterResult("ok", text=GOOD)})
    out = Escalator(fake).run(req())
    assert out.status == "done" and out.service == "chatgpt"
    assert out.sign_in[0]["service"] == "claude"


def test_bad_result_rejected_everywhere():
    bad = AdapterResult("ok", text="I can't help with that.")
    fake = FakeAdapter({s: bad for s in
                        ("claude", "chatgpt", "gemini", "muse")})
    out = Escalator(fake).run(req())
    assert out.status == "all_unavailable"
    assert all(a["status"] == "bad_result_rejected"
               for a in out.attempts)
    assert not verify_result(req(), AdapterResult("ok", text="short")).ok
    assert not verify_result(
        req(kind="code"), AdapterResult("ok", text="no code here " * 20)
    ).ok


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


def test_deadline_slow_service_times_out_and_falls_back():
    fake = FakeAdapter({
        "claude": AdapterResult("ok", text=GOOD, elapsed_s=500),
        "chatgpt": AdapterResult("ok", text=GOOD, elapsed_s=5)})
    out = Escalator(fake).run(req(deadline_s=120))
    assert out.status == "done" and out.service == "chatgpt"
    assert out.attempts[0]["status"] == "timeout"


def test_kill_mid_escalation():
    state = {"killed": False}

    def flip(packet):
        state["killed"] = True
        return AdapterResult("ok", text=GOOD)

    fake = FakeAdapter({"claude": flip})
    out = Escalator(fake).run(req(), kill=lambda: state["killed"])
    assert out.status == "killed"
    assert out.result_text == ""
    out2 = Escalator(FakeAdapter({})).run(req(), kill=lambda: True)
    assert out2.status == "killed"


def test_offline_escalation_queues_honestly():
    out = Escalator(FakeAdapter({})).run(req(), online=False)
    assert out.status == "offline"
    assert out.takeover["via"] == "queue"


def test_gui_adapter_steps_and_honesty():
    adapter = GuiDelegationAdapter(operator=None)
    packet = build_packet(req(), "gemini")
    steps = adapter.steps_for(packet)
    assert steps[0]["target"] == "https://gemini.google.com"
    assert all(s["action"] != "send_input" for s in steps)
    out = adapter.submit(packet, deadline_s=60)
    assert out.status == "background_unavailable"
    assert "no Chrome operator" in out.detail

    def operator(job):
        assert job["steps"][1]["action"] == "check_sign_in"
        return {"status": "sign_in_needed", "detail": "login page"}

    out2 = GuiDelegationAdapter(operator=operator).submit(
        packet, deadline_s=60)
    assert out2.status == "sign_in_needed"

    def boom(job):
        raise RuntimeError("chrome crashed")

    out3 = GuiDelegationAdapter(operator=boom).submit(
        packet, deadline_s=60)
    assert out3.status == "down" and "chrome crashed" in out3.detail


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


def test_huge_and_devanagari_goal():
    goal = "मुझे alpha beta पर गहरा विश्लेषण चाहिए " * 500
    fake = FakeAdapter({"claude": AdapterResult("ok", text=GOOD)})
    out = Escalator(fake).run(req(goal=goal))
    assert out.status == "done"
    assert len(fake.calls[0].prompt) < 8000  # minimal packet cap
