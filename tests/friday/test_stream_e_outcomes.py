"""Stream E hard outcome tests: wiring proven by end state.

Not "no error": each test drives the production composition
(PanelState + ConversationEngine + daemon/operator/router fakes)
and asserts the real-world outcome changed -- memory persisted
across restart then forgotten, a scheduled job fired and notified,
an operator task opened the page and was verified, a DM draft was
typed but not sent until exact confirm (and an existing draft was
not overwritten), terminal output came back, cloud sync notified,
kill switch stopped the legacy lane from calling the bridge.
"""
import time
from types import SimpleNamespace

from friday.api.routes.panel import PanelState
from friday.conversation import ConversationEngine
from friday.human.perception import Element, Observation
from friday.profile import Profile, ProfileStore


def make_panel(tmp_path, surface=None, preset="balanced"):
    profile = Profile(user_name="E", autonomy_preset=preset)
    panel = PanelState(profile=profile,
                       store=ProfileStore(tmp_path),
                       surface=surface)
    if panel.operator is not None:
        panel.operator.pace = 0
    panel.save()  # onboarding persists profile + active pointer
    return panel


class FakeWeb:
    """Minimal browser surface with observable state changes."""
    name = "browser"

    def __init__(self):
        self.url = "about:blank"
        self.values = {}
        self.actions = []
        self.sent = []
        self.people = ("jasleen", "jasleen.k")

    def observe(self):
        if self.url.endswith("/direct/inbox/"):
            q = self.values.get("Search", "")
            els = [Element("s", "textbox", "Search",
                           value=q)] + [
                Element(f"p{i}", "button", p)
                for i, p in enumerate(self.people) if q in p]
            return Observation("browser", "Direct", self.url,
                               tuple(els), "Messages Search",
                               source="fake")
        if "/direct/t/" in self.url:
            draft = self.values.get("Message...", "")
            els = [Element("c", "textbox", "Message...",
                           value=draft),
                   Element("send", "button", "Send")] + [
                Element(f"m{i}", "text", m)
                for i, m in enumerate(self.sent)]
            return Observation(
                "browser", "Chat", self.url, tuple(els),
                " ".join([draft] + self.sent), source="fake")
        text = f"page at {self.url} example domain"
        return Observation("browser", "Page", self.url, (), text,
                           source="fake")

    def open(self, target):
        self.actions.append(("open", target))
        self.url = target

    def click(self, element):
        self.actions.append(("click", element.label))
        if element.label in self.people:
            self.url = ("https://www.instagram.com/direct/t/"
                        f"{element.label}/")
        elif element.label == "Send":
            self.sent.append(self.values.get("Message...", ""))
            self.values["Message..."] = ""

    def type_text(self, element, text):
        self.actions.append(("type", element.label, text))
        self.values[element.name] = text

    def press_key(self, key):
        self.actions.append(("key", key))

    def scroll(self, direction="down", amount=3):
        pass

    def screenshot(self):
        return "fake-shot"


def test_memory_outcome_persists_restart_then_forgotten(tmp_path):
    panel = make_panel(tmp_path)
    engine = ConversationEngine(panel)
    out = engine.handle("remember my exam is on Friday",
                        session="o")
    assert "Friday" in out["answer"]
    # Restart: fresh PanelState over same profile store.
    panel2 = PanelState(store=ProfileStore(tmp_path))
    engine2 = ConversationEngine(panel2)
    out = engine2.handle("what do you remember about exam",
                         session="o")
    assert "Friday" in out["answer"], out
    out = engine2.handle("show my memories", session="o")
    assert "Friday" in out["answer"], out
    engine2.handle("forget everything", session="o")
    out = engine2.handle("yes", session="o")
    assert out["deleted"] == 6
    out = engine2.handle("what do you remember about exam",
                         session="o")
    assert "Friday" not in out["answer"], out
    assert panel2.memory.list_items("fact") == []


def test_schedule_outcome_job_fires_and_notifies(tmp_path):
    panel = make_panel(tmp_path)
    engine = ConversationEngine(panel)
    out = engine.handle("remind me in 1 minute briefing",
                        session="o")
    assert out["intent"] == "schedule_create", out
    jobs = panel.scheduler.list()
    assert len(jobs) == 1
    # Force due and run through daemon scheduler tick.
    panel.scheduler._conn.execute(
        "UPDATE jobs SET next_run=?", (time.time() - 1,))
    panel.scheduler._conn.commit()
    panel.daemon._scheduler_tick()
    notes = panel.scheduler.notifications()
    assert len(notes) == 1, "fired job must notify"
    assert panel.scheduler.list(
        include_done=True)[0].last_status == "done"


def test_operator_task_outcome_page_opened_verified(tmp_path):
    site = FakeWeb()
    panel = make_panel(tmp_path, surface=site, preset="limitless")
    # Conversation submit path wired by PanelState itself.
    out = panel.conversation.handle(
        "open example.com", session="o")
    # Task runs on a thread; wait for terminal state.
    deadline = time.time() + 20
    task = None
    while time.time() < deadline:
        tasks = list(panel.tasks.values())
        if tasks and tasks[0].status in (
                "done", "error", "unverified", "denied", "killed"):
            task = tasks[0]
            break
        time.sleep(0.1)
    assert task is not None, out
    assert ("open", "https://example.com") in site.actions, \
        site.actions
    assert task.status == "done", (task.status, task.result,
                                   task.evidence)
    # Curator recorded the outcome in memory.
    events = panel.memory.list_items("event", limit=20)
    assert any("example" in e["text"].lower() for e in events)


def test_dm_outcome_draft_then_confirm_sends_exact(tmp_path):
    site = FakeWeb()
    panel = make_panel(tmp_path, surface=site, preset="limitless")
    engine = panel.conversation
    out = engine.handle(
        "message jasleen on instagram saying hi there",
        session="o")
    assert "jasleen" in out["answer"]
    # Speculative draft may type, but nothing sent pre-confirm.
    deadline = time.time() + 20
    while time.time() < deadline and \
            site.values.get("Message...") != "hi there":
        time.sleep(0.1)
    assert site.sent == []
    assert site.values.get("Message...") == "hi there", \
        site.actions
    out = engine.handle("yes", session="o")
    assert site.sent == ["hi there"], (out, site.actions)
    assert "/direct/t/jasleen/" in site.url


def test_dm_existing_draft_not_overwritten(tmp_path):
    site = FakeWeb()
    site.url = "https://www.instagram.com/direct/t/jasleen/"
    site.values["Message..."] = "my unsent draft"
    panel = make_panel(tmp_path, surface=site, preset="limitless")
    from friday.human.fast_dm import build_dm_plan
    plan = build_dm_plan("instagram", "jasleen", "new message")
    result = panel.operator.run(
        "dm draft", plan.toggle,
        [plan.pre_confirm_steps[-1]])
    assert not result.ok
    assert site.values["Message..."] == "my unsent draft"


def test_terminal_outcome_real_output(tmp_path):
    panel = make_panel(tmp_path, preset="limitless")
    out = panel.conversation.handle(
        "terminal: echo stream-e-outcome", session="o")
    assert "stream-e-outcome" in out["answer"], out


def test_cloud_sync_outcome_claims_ready_task(tmp_path):
    panel = make_panel(tmp_path)
    # Pin presence: this pins cloud-sync wiring, not the
    # host's CPU/battery/psutil state (unknown presence
    # correctly defers maintenance; that gate is pinned
    # in the daemon holdouts).
    from friday.router.buddy import Presence
    panel.daemon.presence_probe = lambda: Presence()
    panel.cloud_queue.enqueue("open gmail", kind="gui")
    panel.cloud_queue._conn.execute(
        "UPDATE tasks SET status='ready_gui'")
    panel.cloud_queue._conn.commit()
    panel.cloud_client = SimpleNamespace(
        sync=lambda: {"status": "ok", "pulled": 1})
    panel.daemon._maintenance_tick()
    cloud = panel.daemon.maintenance_state["last"]["done"]["cloud"]
    assert cloud["sync"] == {"status": "ok", "pulled": 1}
    assert len(cloud["claimed"]) == 1, cloud
    # Queued/running/waiting panel work is NOT done: the
    # queue row stays executing with the panel task id
    # persisted (deep-gaps B), never completed early and
    # never reclaimed into a duplicate submit.
    row = panel.cloud_queue.list()[0]
    assert row.status == "executing"
    assert row.panel_task_id
    # When the panel task reaches a terminal state, the
    # next maintenance tick settles the queue row.
    panel.tasks[row.panel_task_id].status = "done"
    panel.tasks[row.panel_task_id].result = "opened, verified"
    panel.daemon._maintenance_tick()
    assert panel.cloud_queue.list()[0].status == "done"


def test_kill_outcome_legacy_bridge_never_called(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api

    panel = make_panel(tmp_path)
    panel.kill.trip()
    calls = []
    bridge = SimpleNamespace(
        process=lambda **kw: calls.append(kw))
    app = create_jarvis_api(bridge=bridge, panel=panel,
                            api_key="test-key")
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.post(
        "/api/command", json={"text": "open chrome"},
        headers={"X-API-Key": "test-key"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "kill" in resp.json()["error"]
    assert calls == []


def test_model_answer_outcome_via_router_adapter(tmp_path):
    panel = make_panel(tmp_path)
    panel.router_adapter.complete_text = lambda *a, **k: \
        SimpleNamespace(ok=True, text="42 is the answer",
                        detail="")
    panel.conversation.model_answer = \
        lambda text: panel._model_answer(text)
    out = panel.conversation.handle(
        "what is the meaning of everything?", session="o")
    assert "42" in out["answer"], out
