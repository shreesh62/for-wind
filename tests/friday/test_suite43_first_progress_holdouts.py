"""Suite43 first-progress holdouts (2026-12-30).

Suite43 shard7: test_panel_first_action_budgets_holdouts
[reminder] first_progress batch_p95 53.055ms vs the 50ms
budget under 8-shard load (mean 39.7, max 153.8), while
isolated batch_p95 was ~1-8ms.  Root cause: the panel
/command route full-parsed the command inside
_acquire_command_slot (control-intent check) BEFORE the
progress card was created in the sync body, so first
observable progress waited on the parse -- ~6ms isolated
for a schedule phrasing whose minute varies per rep
(parse-memo miss), vs <1ms for open/status paths.  The
card is now created at route intake, before the slot
parse, for every command; budgets/batches/verdict are
unchanged.  Unseen phrasings only; dry-run, voice off,
synthetic profile, nothing sent or executed on a surface.
"""
from __future__ import annotations

import os

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")

import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.benchmarks.first_action import (
    DECISION_BUDGETS_MS, FIRST_PROGRESS_BUDGET_MS,
    bench_panel_path)
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)

# Unseen reminder phrasings (EN/Hinglish/Marathi/Devanagari),
# minute varies per rep so the parse memo cannot hide cost.
UNSEEN_REMINDERS = [
    "please remind me tomorrow at 7:{i:02d} am to feed the cat",
    "kal subah 7:{i:02d} baje mujhe uthana please",
    "udya sakali 7:{i:02d} vajta mala uthav",
    "कल सुबह 7 बजे बिल्ली को खाना देने की याद दिलाना",
]


@pytest.fixture(autouse=True)
def _local_auth(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _panel_client(tmp_path):
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    app = create_jarvis_api(api_key="", panel=panel)
    return panel, app, TestClient(
        app, raise_server_exceptions=False)


def test_unseen_reminder_first_progress_budget():
    entry = bench_panel_path(
        "reminder", reps=8, batches=16,
        phrasings=UNSEEN_REMINDERS)
    assert entry["invalid_samples"] == 0, entry["routes"]
    assert entry["first_progress"]["n"] == 128
    assert entry["first_progress_verdict"]["ok"], (
        entry["first_progress"], FIRST_PROGRESS_BUDGET_MS)
    assert entry["decision_verdict"]["ok"], (
        entry["decision"], DECISION_BUDGETS_MS["reminder"])


def test_progress_event_precedes_first_parse(tmp_path, monkeypatch):
    # Deterministic ordering, not a timing race: when the
    # slot bound runs its control-intent parse, the intake
    # progress event must already have been emitted.
    from friday.conversation import parser as parser_mod
    panel, _app, client = _panel_client(tmp_path)
    events = []
    panel.progress.add_listener(lambda e: events.append(e.kind))
    seen_at_parse = []
    real_parse = parser_mod.parse

    def recording_parse(*args, **kwargs):
        seen_at_parse.append(len(events))
        return real_parse(*args, **kwargs)

    monkeypatch.setattr(parser_mod, "parse", recording_parse)
    try:
        with client as c:
            r = c.post("/api/panel/command", json={
                "text": "please remind me tomorrow at 7:13 am "
                        "to feed the cat"})
        assert r.status_code == 200, r.text
        assert r.json().get("intent") == "schedule_create"
        assert seen_at_parse, "slot parse never ran"
        assert seen_at_parse[0] >= 1, seen_at_parse
        assert events[0] == "task_queued"
    finally:
        panel.close()


def test_busy_slot_terminalises_intake_card(tmp_path):
    # A busy/409 command gets an intake card (first
    # progress), but it must not sit in planning forever:
    # it terminalises denied with the busy reason, and a
    # safety control still bypasses the drained slots.
    panel, app, client = _panel_client(tmp_path)
    slots = app.state.ctx.command_slots
    acquired = 0
    while slots.acquire(blocking=False):
        acquired += 1
    assert acquired == 8
    try:
        with client as c:
            r = c.post("/api/panel/command", json={
                "text": "kal subah 7:13 baje mujhe uthana please"})
            assert r.status_code == 409, r.text
            assert r.json() == {
                "detail": "busy: too many commands in flight; "
                          "try again shortly"}
            snap = panel.progress.snapshot()
            assert snap["denied"] >= 1, snap
            assert snap["running"] == 0, snap
            assert snap["active"] == 0, snap
            r = c.post("/api/panel/command",
                       json={"text": "kill"})
            assert r.status_code == 200, r.text
    finally:
        for _ in range(acquired):
            slots.release()
        panel.close()


def test_empty_command_creates_no_card(tmp_path):
    panel, _app, client = _panel_client(tmp_path)
    try:
        before = panel.progress.snapshot()["total"]
        with client as c:
            r = c.post("/api/panel/command",
                       json={"text": "   "})
        assert r.status_code == 422, r.text
        assert panel.progress.snapshot()["total"] == before
    finally:
        panel.close()


def test_secret_command_card_never_carries_secret(tmp_path):
    # The intake card is created before the secret scan;
    # its goal must still be the redacted safe form.
    panel, _app, client = _panel_client(tmp_path)
    secret = "hunter2secretvalue"
    try:
        with client as c:
            r = c.post("/api/panel/command", json={
                "text": f"my password is {secret}"})
        assert r.status_code == 200, r.text
        assert secret not in r.text
        assert secret not in str(panel.progress.snapshot())
    finally:
        panel.close()
