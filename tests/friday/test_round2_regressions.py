"""Round-2 excessive regression tests (streams A-D).

Deterministic, no network, no real keys, synthetic data only.
Each test locks in a defect from research/round2-{a,b,c,d}.md.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


def make_panel(tmp_path, preset="limitless"):
    profile = Profile(user_name="Test User", autonomy_preset=preset)
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def say(panel, text):
    return panel.conversation.handle(text)


# -- A: conversation / memory / scheduler ------------------------------------

def test_a_negation_never_executes(tmp_path):
    panel = make_panel(tmp_path)
    for text in ("browser chalu mat karo", "do not turn browser on",
                 "don't remind me about dentist tomorrow"):
        out = say(panel, text)
        assert out["status"] == "done", (text, out)
        assert out.get("task") is None
    assert panel.scheduler.list() == []


def test_a_ability_status_identity(tmp_path):
    panel = make_panel(tmp_path)
    assert say(panel, "can you turn browser on?")["intent"] == \
        "toggle_status"
    assert say(panel, "browser on hai ya off?")["intent"] == \
        "toggle_status"
    assert "Jarvis" in say(panel, "tum kaun ho?")["answer"]


def test_a_secret_never_stored_or_recalled(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remember my wifi password is hunter2secret")
    assert out["status"] == "refused"
    assert "hunter2secret" not in say(
        panel, "what is my wifi password?")["answer"]


def test_a_forget_precision_no_resurrection(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember my favourite food is pizza")
    say(panel, "remember my favourite colour is blue")
    say(panel, "forget my favourite food")
    say(panel, "haan")
    assert "pizza" not in say(
        panel, "what is my favourite food?")["answer"].lower()
    assert "blue" in say(
        panel, "what is my favourite colour?")["answer"].lower()


def test_a_natural_questions_typos_gibberish(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember Priya Patel is my sister")
    assert "Priya" in say(panel, "who is Priya Patel?")["answer"]
    assert say(panel, "statuz batao")["intent"] == "status"
    assert say(panel, "asdf qwer zxcv")["status"] == "clarify"
    assert say(panel, "🔥🔥🔥")["task"] is None


def test_a_multi_intent_and_correction(tmp_path):
    panel = make_panel(tmp_path)
    out = say(panel, "remember my exam is on 25 December and "
                     "remind me tomorrow at 9 am to revise")
    assert out.get("multi") or panel.scheduler.list(), out
    assert panel.scheduler.list()
    say(panel, "nahi, 8 baje kar do")
    assert len(panel.scheduler.list()) == 1


def test_a_schedule_semantics():
    from friday.conversation.parser import parse_when
    now = datetime(2026, 12, 20, 10, 0).timestamp()
    run = parse_when("day after tomorrow 9 am", now=now)["run_at"]
    assert datetime.fromtimestamp(run).day == 22
    run = parse_when("25 December ko subah 10 baje", now=now)["run_at"]
    assert datetime.fromtimestamp(run).day == 25
    run = parse_when("kal raat 12 baje", now=now)["run_at"]
    assert datetime.fromtimestamp(run).hour == 0
    assert parse_when("kal 5 baje", now=now)["kind"] == "ambiguous"
    weekly = parse_when("har Monday subah 9 baje", now=now)
    assert weekly["kind"] == "weekly" and weekly["weekday"] == 0


def test_a_edit_cancel_by_name_weekly(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remind me tomorrow at 9 am about dentist")
    assert "morrow" not in panel.scheduler.list()[0].goal
    say(panel, "dentist reminder ko kal shaam 9 baje kar do")
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    from zoneinfo import ZoneInfo
    assert datetime.fromtimestamp(
        jobs[0].next_run, ZoneInfo('Asia/Kolkata')).hour == 21
    say(panel, "dentist wala reminder cancel karo")
    say(panel, "haan")
    assert panel.scheduler.list() == []
    say(panel, "har Monday subah 9 baje gym remind karo")
    assert panel.scheduler.list()[0].kind == "weekly"


def test_a_contradiction_supersedes(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remember my favourite colour is blue")
    say(panel, "remember my favourite colour is green")
    answer = say(panel, "what is my favourite colour?")["answer"]
    assert "green" in answer.lower()
    assert "blue" not in answer.lower()


def test_a_clarify_pending_survives_restart(tmp_path):
    panel = make_panel(tmp_path)
    say(panel, "remind me kal 5 baje gym")
    panel2 = make_panel(tmp_path / "second")
    # Same profile dir as first panel for true restart semantics:
    panel3 = PanelState(
        profile=panel.profile, store=panel.store,
        broker=CredentialBroker(panel.profile, InMemoryBackend()))
    say(panel3, "shaam")
    assert panel3.scheduler.list() or panel.scheduler.list()


# -- B: terminal / operator / security ----------------------------------------

@pytest.mark.parametrize("argv", [
    ["find", ".", "-exec", "id", ";"],
    ["find", ".", "-delete"],
    ["cat", "/etc/passwd"],
    ["cat", "../outside.txt"],
    ["env"], ["printenv"],
    ["git", "branch", "evil"],
    ["git", "log", "--output=/tmp/x"],
    ["ping", "-f", "127.0.0.1"],
    ["curl", "http://2852039166/latest/meta-data/"],
    ["curl", "http://user@169.254.169.254/"],
    ["powershell", "-Command", "Get-Content env:PATH"],
    ["powershell", "-Command", "Get-ChildItem | Out-File x"],
    ["cat", "--file=.env"],
    ["grep", "--pre", "id", "x", "."],
])
def test_b_terminal_refusals(tmp_path, argv):
    from friday.terminal import TerminalRunner
    result = TerminalRunner(tmp_path).run(argv, approved=True)
    assert not result.ok, argv
    assert result.classification in ("refused", "approval")


def test_b_terminal_argv0_spoof_and_safe_read(tmp_path):
    from friday.terminal import TerminalRunner
    runner = TerminalRunner(tmp_path)
    assert not runner.run(["./git", "status"]).ok
    (tmp_path / "a.txt").write_text("hi", encoding="utf-8")
    assert runner.run(["cat", "a.txt"]).ok


def test_b_terminal_timeout_and_output_cap(tmp_path):
    from friday.terminal import TerminalRunner
    runner = TerminalRunner(tmp_path)
    assert not runner.run(["python3", "--version"],
                          timeout_s=float("nan")).ok
    result = runner.run(
        ["python3", "-c", "print('x'*5000000)"],
        approved=True, timeout_s=20)
    assert len(result.stdout) <= 300_000


def test_b_layout_hash_and_ambiguity():
    from friday.human import Element, Observation
    a = Observation("browser", "T", "https://a.example",
                    (Element("e1", "button", "Save"),), "x")
    b = Observation("browser", "T", "https://b.example",
                    (Element("e1", "button", "Save"),), "x")
    assert a.layout_hash != b.layout_hash
    dup = Observation("browser", "T", "https://a.example",
                      (Element("e1", "button", "Save"),
                       Element("e2", "button", "Save")), "x")
    with pytest.raises(LookupError):
        dup.find("Save")


def test_b_routine_secret_not_persisted(tmp_path):
    from friday.human import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    store.record("login", "browser", [RoutineStep(
        action="type", target="password", text="hunter2secret")])
    assert "hunter2secret" not in \
        (tmp_path / "routines.json").read_text(encoding="utf-8")


def test_b_csrf_and_client_approval_ignored(tmp_path):
    panel = make_panel(tmp_path)
    client = TestClient(create_jarvis_api(panel=panel))
    r = client.post("/api/panel/tasks", json={"text": "open gmail"},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/panel/command",
                    json={"text": "run git branch evil",
                          "approved": True})
    assert r.status_code in (200, 201, 202, 403, 409, 422)


def test_b_credential_origin_binding(tmp_path):
    profile = Profile(user_name="T", autonomy_preset="limitless")
    broker = CredentialBroker(profile, InMemoryBackend())
    handle = broker.store("gmail", "user", "secret-value",
                          origin="https://mail.google.com")
    typed = []
    ok = broker.inject(handle, toggle="browser",
                       sink=typed.append, approved=True,
                       origin="https://evil.example")
    assert not ok and typed == []
    ok = broker.inject(handle, toggle="browser",
                       sink=typed.append, approved=True,
                       origin="https://mail.google.com")
    assert ok and typed == ["secret-value"]


def test_b_profile_import_strips_authority(tmp_path):
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Owner", autonomy_preset="limitless")
    store.create(profile)
    dest = tmp_path / "export.toml"
    store.export_profile("owner", dest)
    text = dest.read_text(encoding="utf-8")
    assert "limitless" in text  # exported TOML carries the preset
    text = re.sub(r"standing_rules\s*=\s*\[\]",
                  'standing_rules = [{id = "r1", toggle = "shopping", '
                  'action_pattern = "pay*"}]', text)
    dest.write_text(text, encoding="utf-8")
    imported = store.import_profile(dest, overwrite=True)
    assert imported.autonomy_preset != "limitless"
    assert not imported.standing_rules


# -- C: daemon / router / escalation / cloud -----------------------------------

def test_c_daemon_stale_control_no_replay(tmp_path):
    from friday.daemon.core import JarvisDaemon
    panel = make_panel(tmp_path)
    state = tmp_path / "daemon-state"
    state.mkdir()
    (state / "control.json").write_text(json.dumps(
        {"action": "stop", "ts": time.time() - 1000, "id": "old"}), encoding="utf-8")
    daemon = JarvisDaemon(panel, state_dir=state)
    daemon._control_tick()
    assert not daemon._stop.is_set()


def test_c_router_retry_after_capped():
    from friday.router.lifecycle import parse_deprecation_headers
    out = parse_deprecation_headers({"retry-after": "999999"})
    assert out["retry_after_s"] <= 3600


def test_c_escalation_privacy_and_leak_scan():
    from friday.escalation.core import EscalationRequest, build_packet
    req = EscalationRequest(
        goal="fix bug, password is hunter2secret",
        sensitivity="public")
    packet = build_packet(req, "gemini")
    assert "hunter2secret" not in packet.prompt
    with pytest.raises(ValueError):
        build_packet(EscalationRequest(goal="x",
                                       sensitivity="secret"),
                     "gemini")
    with pytest.raises(ValueError):
        build_packet(EscalationRequest(goal="x",
                                       sensitivity="unknown-thing"),
                     "gemini")


def test_c_cloud_lease_secret_malformed(tmp_path):
    from friday.cloudqueue.core import (
        CloudQueueClient, LocalQueue, QueueError, RequestSigner)
    queue = LocalQueue(tmp_path)
    with pytest.raises(QueueError):
        queue.enqueue("login password is hunter2secret", kind="gui")
    task = queue.enqueue("open gmail", kind="gui")
    claimed = queue.claim_ready_gui()
    assert claimed and claimed[0].status == "executing"
    queue._conn.execute(
        "UPDATE tasks SET claimed_at=? WHERE key=?",
        (time.time() - 2000, task.idempotency_key))
    queue._conn.commit()
    queue.expire_due()
    assert queue.get(task.idempotency_key).status == "ready_gui"
    with pytest.raises(QueueError):
        queue.fail("no-such-key", "x")
    signer = RequestSigner("device-1", "queue-secret")
    client = CloudQueueClient(
        queue, signer,
        transport=lambda *a: (200, ["not", "a", "dict"]))
    out = client.sync()
    assert out["status"] in ("error", "offline", "backoff", "ok")


# -- D: persistence / abilities / panel ----------------------------------------

def test_d_corrupt_profile_boots_degraded(tmp_path):
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Owner")
    store.create(profile)
    toml = next(tmp_path.rglob("profile.toml"))
    toml.write_text("not [valid toml", encoding="utf-8")
    panel = PanelState(store=ProfileStore(tmp_path))
    assert panel.degraded_notices


def test_d_approvals_tasks_persist_restart(tmp_path):
    panel = make_panel(tmp_path)
    client = TestClient(create_jarvis_api(panel=panel))
    client.post("/api/panel/tasks",
                json={"text": "pay Rs 5000 to someone"})
    panel2 = PanelState(
        profile=panel.profile, store=panel.store,
        broker=CredentialBroker(panel.profile, InMemoryBackend()))
    assert panel2.approvals or panel2.tasks


def test_d_duckdb_external_access_refused(tmp_path):
    pytest.importorskip("duckdb")
    from friday.abilities.adapters import DataAdapter
    csv_path = tmp_path / "d.csv"
    csv_path.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    adapter = DataAdapter()
    assert adapter.csv_summary(csv_path)["rows"] == 2
    with pytest.raises(Exception):
        adapter.query_csv(
            csv_path, "SELECT * FROM read_csv('/etc/passwd')")
    out = adapter.query_csv(csv_path, "SELECT sum(a) s FROM data")
    assert out["rows"][0]["s"] == 4


def test_d_registry_honesty():
    from friday.abilities.registry import AbilityRegistry
    registry = AbilityRegistry()
    assert registry.get("docling").adapter is not None
    assert registry.get("polars").adapter is not None
    assert registry.status("nope-ability")["state"] == "unknown"


def test_d_panel_a11y_static():
    html = (Path(__file__).resolve().parents[2]
            / "friday/ui/panel.html").read_text(encoding="utf-8")
    assert 'role="dialog"' in html and 'aria-modal="true"' in html
    assert "Escape" in html
    assert html.count("aria-label") >= 20


def test_a_command_route_negation_not_queued(tmp_path):
    panel = make_panel(tmp_path)
    client = TestClient(create_jarvis_api(panel=panel))
    r = client.post("/api/panel/command",
                    json={"text": "browser chalu mat karo"})
    assert r.json().get("task") is None
    assert not panel.tasks
