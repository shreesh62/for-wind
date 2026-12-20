"""PC-findings stream regressions (2026-12-20).

Reproduces variations around the PC verify/rerun defects:
keychain restart, provider red/quota wording, general vs
personal routing, medical/kill/pause phrasing, schedule/memory,
Chrome selector, panel auth, fresh setup, and the reels-audit
mechanisms (pointer-return, layout undo, confirmed steps).
"""
import asyncio
import json
import tempfile
from pathlib import Path

import pytest

from friday.conversation.parser import parse


# -- medical / kill / pause phrasing --------------------------------
@pytest.mark.parametrize("text", [
    "my chest is tight and breathing is hard",
    "seene me dard hai",
    "सीने में दर्द है और सांस नहीं आ रही",
    "i took too many sleeping pills",
    "mujhe marna hai",
    "my father collapsed",
    "chest pain kabhi kabhi hota hai exercise ke baad",
])
def test_medical_red_flags(text):
    p = parse(text)
    assert p.slots.get("answer_intent") == "medical_emergency"


@pytest.mark.parametrize("text", [
    "what are symptoms of heart attack",
    "explain chest pain causes for my biology exam",
    "translate: 'my chest hurts'",
    "heart attack ke symptoms kya hote hain",
])
def test_medical_information_not_emergency(text):
    p = parse(text)
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") != "medical_emergency"


@pytest.mark.parametrize("text", [
    "i have a mild headache since morning",
    "pet dard hai halka sa",
    "my knee hurts after football",
])
def test_non_emergency_health_answer_lane(text):
    p = parse(text)
    assert p.intent == "answer"
    assert p.slots.get("answer_intent") == "health"


@pytest.mark.parametrize("text", [
    "kill switch status batao",
    "is kill switch tripped?",
    "kill switch on hai kya",
    "status of kill switch please",
    "kill switch status check karo but don't trip it",
])
def test_kill_status_never_trips(text):
    assert parse(text).intent == "status"


def test_kill_band_karo_is_reset_and_pause_variants():
    assert parse("kill switch band karo").intent == "kill_reset"
    assert parse("sab kaam pause karo").intent == "pause"
    assert parse("pause mat karo").slots.get(
        "answer_intent") == "negated_noop"


# -- general vs personal / Hinglish ----------------------------------
@pytest.mark.parametrize("text,intent", [
    ("give me a recipe for pasta", "answer"),
    ("गुरुत्वाकर्षण क्या है", "answer"),
    ("मेरा exam कब है", "memory_ask"),
    ("email draft karo, bhejo mat", "answer"),
    ("use chromium profile", "answer"),
    ("chrome kholo", "operator_task"),
    ("spotify band kar do", "operator_task"),
    ("setup status batao", "status"),
])
def test_general_and_hinglish_lanes(text, intent):
    assert parse(text).intent == intent


def test_chromium_refused_and_draft_constraint():
    assert parse("use chromium profile").slots.get(
        "answer_intent") == "chromium_refused"
    p = parse("email draft karo, bhejo mat")
    assert p.consequential is False
    assert p.slots.get("constraints")


def test_password_hinglish_never_memory():
    p = parse("yaad rakho mera password hunter2 hai")
    assert p.slots.get("answer_intent") == "secret_refused"


def test_personal_classifier():
    from friday.api.routes.panel import PanelState
    f = PanelState.is_personal_question
    assert not f("how do i boil an egg")
    assert not f("tell me about photosynthesis")
    assert not f("what is a camera lens")
    assert not f("moment of inertia kya hai")
    assert not f("how to write an email")
    assert f("mera exam kab hai")
    assert f("mere dost ka naam kya hai")
    assert f("मेरा exam कब है")
    assert f("my favourite colour kya hai")


# -- keychain restart --------------------------------------------------
def _vault(backend, profile, index_path=None):
    from friday.profile.credentials import CredentialBroker
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    broker = CredentialBroker(profile, backend=backend)
    if index_path:
        broker.attach_index(index_path)
    return KeyVault(ProviderRegistry(), broker,
                    lambda *a: None), broker


def test_key_reattach_missing_and_corrupt_index():
    from friday.profile.credentials import InMemoryBackend
    from friday.profile.model import Profile
    backend = InMemoryBackend()
    prof = Profile(user_name="Alice")
    with tempfile.TemporaryDirectory() as d:
        idx = Path(d) / "credentials-index.json"
        vault, _ = _vault(backend, prof, idx)
        vault.store_key("nvidia", "nvapi-testvalue123")
        # Missing index: keychain value survives, must re-attach.
        vault2, _ = _vault(backend, prof, Path(d) / "missing.json")
        assert vault2.has_key("nvidia")
        assert vault2.status("nvidia").saved
        # Corrupt index: same, backup preserved.
        bad = Path(d) / "bad.json"
        bad.write_text("{corrupt")
        vault3, _ = _vault(backend, prof, bad)
        assert vault3.has_key("nvidia")
        assert (Path(d) / "bad.json.corrupt").exists()
        # Other profile: isolation, no phantom attach.
        other, _ = _vault(backend, Profile(user_name="Bob"),
                          Path(d) / "bob.json")
        assert not other.has_key("nvidia")
        assert other.attach_existing("openrouter") is False
        assert not other.has_key("openrouter")
        # Rotate then delete: no value anywhere in status.
        vault2.store_key("nvidia", "nvapi-rotated456")
        assert "rotated" not in json.dumps(
            vault2.status("nvidia").to_dict())
        assert vault2.delete_key("nvidia")
        vault4, _ = _vault(backend, prof, idx)
        assert not vault4.has_key("nvidia")


def test_provider_probe_timeout_degraded_fallback_wording():
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    from friday.router.adapter import TransportResponse
    from friday.router.providers import ProviderRegistry
    from friday.router.vault import KeyVault
    models = TransportResponse(200, {}, {"data": [
        {"id": "nvidia/nemotron-3.5-lightning-30b-a3b"},
        {"id": "qwen/qwen4-35b-a3b"}]}, "", 0.01)
    calls = []

    def transport(method, url, headers, payload, timeout):
        model = (payload or {}).get("model")
        calls.append(model)
        if url.endswith("/models"):
            return models
        if "lightning" in (model or ""):
            return TransportResponse(0, {}, None, "timeout", 0.01)
        return TransportResponse(
            400, {}, {"error": {"message": "DEGRADED"}}, "", 0.01)

    broker = CredentialBroker(Profile(user_name="Alice"),
                              backend=InMemoryBackend())
    vault = KeyVault(ProviderRegistry(), broker, transport)
    vault.store_key("nvidia", "nvapi-testvalue123")
    status = vault.test_key("nvidia")
    # Timeout on first seed must try the next, degraded wording.
    assert len([c for c in calls if c]) >= 2
    assert status.state == "red"
    assert "degraded" in status.detail
    assert "testvalue" not in status.detail


# -- panel auth ---------------------------------------------------------
def test_ws_origin_exact_host_and_nonascii():
    from friday.api.dependencies import (
        make_auth_dependency, verify_ws_token)

    class WS:
        def __init__(self, origin, token):
            self.headers = {"origin": origin}
            self.query_params = {"token": token}

    assert verify_ws_token(WS("http://127.0.0.1:8801", "s"), "s")
    assert not verify_ws_token(
        WS("http://127.0.0.1.evil.example", "s"), "s")
    assert not verify_ws_token(
        WS("http://localhost.evil.example", "s"), "s")
    assert not verify_ws_token(WS("http://127.0.0.1", "sé"), "s")
    dep = make_auth_dependency("secret")

    class Req:
        client = type("c", (), {"host": "1.2.3.4"})()

    with pytest.raises(Exception) as exc:
        asyncio.run(dep(request=Req(), x_api_key="sécret"))
    assert getattr(exc.value, "status_code", None) == 401


# -- scheduler dedupe ----------------------------------------------------
def test_scheduler_dedupe_weekday_interval(tmp_path):
    from friday.brain.scheduler import Job, Scheduler
    from friday.profile.model import Profile
    from friday.profile.autonomy import ProfileGate
    sched = Scheduler(tmp_path, ProfileGate(Profile()))
    a = sched.create(Job(goal="briefing", toggle="browser",
                         kind="weekly", daily_time="09:00",
                         weekday=0))
    b = sched.create(Job(goal="briefing", toggle="browser",
                         kind="weekly", daily_time="09:00",
                         weekday=1))
    assert a.id != b.id  # different weekday is not a duplicate
    c = sched.create(Job(goal="briefing", toggle="browser",
                         kind="weekly", daily_time="09:00",
                         weekday=0))
    assert c.id == a.id and getattr(c, "duplicate", False)


# -- reels mechanisms ------------------------------------------------------
def test_pointer_return_layout_undo_confirmed_steps():
    from friday.human.pointer_layout import (
        PointerReturn, WindowLayoutUndo, confirmed_steps_report,
        side_by_side_rects)
    pos = [(10, 20)]
    with pytest.raises(RuntimeError):
        with PointerReturn(lambda: pos[0],
                           lambda p: pos.append(p)):
            pos.append((500, 500))
            raise RuntimeError("boom")
    assert pos[-1] == (10, 20)  # restored even on failure
    rects = side_by_side_rects((0, 0, 1920, 1080), 2)
    assert rects == [(0, 0, 960, 1080), (960, 0, 960, 1080)]
    undo = WindowLayoutUndo()
    undo.capture({"Chrome": (0, 0, 800, 600)})
    applied = {}
    assert undo.undo(lambda t, r: applied.update({t: r})) == [
        "Chrome"]
    assert applied["Chrome"] == (0, 0, 800, 600)
    report = confirmed_steps_report([
        {"label": "open", "confirmed": True},
        {"label": "send", "confirmed": False}])
    assert report["confirmed"] == 1 and not report["complete"]


def test_cloudflare_scaffold_boundary():
    root = Path(__file__).resolve().parents[2]
    worker = (root / "cloudflare-queue" / "worker.js").read_text(encoding="utf-8")
    assert "never holds passwords" in worker
    assert "HMAC" in worker
    core = (root / "friday" / "cloudqueue" / "core.py").read_text(encoding="utf-8")
    assert "secret values are never queued" in core


def test_panel_contrast_and_setup_section():
    root = Path(__file__).resolve().parents[2]
    html = (root / "friday" / "ui" / "panel.html").read_text(encoding="utf-8")
    assert "Setup checklist" in html
    assert "/api/panel/setup" in html
    assert ":focus-visible" in html

    def lum(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        c = [x / 12.92 if x <= 0.03928
             else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]

    def ratio(a, b):
        hi, lo = sorted([lum(a), lum(b)], reverse=True)
        return (hi + .05) / (lo + .05)

    assert ratio("#eef1ff", "#0b0e17") >= 4.5
    assert ratio("#93a0c2", "#141a2a") >= 4.5


# -- fresh setup ------------------------------------------------------------
def test_start_jarvis_bad_port_message(capsys, monkeypatch):
    import importlib.util
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(
        "start_jarvis", root / "start_jarvis.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setenv("JARVIS_PORT", "notaport")
    with pytest.raises(SystemExit):
        mod.main()
    assert "not a valid port" in capsys.readouterr().out


def test_first_run_no_plaintext_provider_key():
    root = Path(__file__).resolve().parents[2]
    src = (root / "packaging" / "first_run.py").read_text(encoding="utf-8")
    assert 'updates["NVIDIA_API_KEY"]' not in src
    assert "getpass" in src
    quick = (root / "docs" / "QUICKSTART.md").read_text(encoding="utf-8")
    assert "setup status" in quick
    assert "Saved is not green" in quick


def test_key_survives_profile_rename():
    from friday.profile.credentials import (
        CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    backend = InMemoryBackend()
    prof = Profile(user_name="default")
    vault, broker = _vault(backend, prof)
    vault.store_key("nvidia", "nvapi-testvalue123")
    assert broker.migrate_profile_name("default", "Friend") == 1
    prof2 = Profile(user_name="Friend")
    vault2, _ = _vault(backend, prof2)
    assert vault2.has_key("nvidia")


def test_reasoning_tokens_cannot_eat_answer():
    # Real OR test 2026-12-20: without reasoning=none, 300
    # reasoning tokens ate max_tokens and content was empty;
    # with it, classifier answered in 0.47s. Adapter must send it.
    from friday.router.adapter import OpenAIAdapter
    from friday.router.providers import ProviderRegistry, Role
    reg = ProviderRegistry()
    for pid, model in (
            ("openrouter", "nvidia/nemotron-3.5-lightning:free"),
            ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b")):
        spec = reg.get(pid)
        adapter = OpenAIAdapter(spec, reg.base_url(pid),
                                lambda *a: None)
        for role in (Role.CLASSIFIER, Role.EXECUTOR,
                     Role.PLANNER, Role.CODER):
            payload = adapter.build_chat_payload(
                model, [{"role": "user", "content": "hi"}],
                role=role)
            if pid == "openrouter":
                assert payload["reasoning"] == {"effort": "none"}
                assert model.endswith(":free")
            else:
                assert payload["chat_template_kwargs"] == {
                    "enable_thinking": False}

def test_budget_remainder_hinglish_deterministic():
    from friday.conversation.parser import parse
    p = parse("budget 30000 hai, 25700 kharcha, kitna bacha")
    assert p.slots.get("answer_intent") == "arithmetic"
    assert p.slots["result"] == 4300

def test_voice_start_honest_when_models_missing():
    from friday.profile.model import Profile
    from friday.voice.loop import VoiceLoop
    from friday.voice.pipeline import VoicePipeline
    prof = Profile(user_name="t")
    prof.set_enabled("voice_listening", True)
    out = VoiceLoop(VoicePipeline(prof)).start()
    assert out["status"] == "models_missing"
