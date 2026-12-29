"""Domain B wiring holdouts: panel memory edit/delete must
propagate to the mirrored memory brain (exact, never a
substring sweep), a duplicate panel add backfills/un-forgets
the brain copy, and a cloud-queue enqueue pushes immediately
instead of waiting for the idle maintenance tick."""
import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_friday_api
from friday.api.routes.panel import PanelState
from friday.profile import Profile, ProfileStore


@pytest.fixture()
def panel_client(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Tester")
    store.create(profile)
    panel = PanelState(profile=profile, store=store)
    return panel, TestClient(create_friday_api(panel=panel))


def _brain_texts(panel, query):
    return [i["text"] for i in
            panel.memory_brain.recall(query)["items"]]


def test_panel_fact_edit_forgets_old_brain_copy(panel_client):
    panel, c = panel_client
    fid = c.post("/api/panel/memory", json={
        "kind": "fact", "text": "my city is Pune"}).json()["id"]
    # Neighbour: a longer, different fact containing the old
    # text as a substring must survive the exact forget.
    panel.memory_brain.remember(
        "my city is Pune and my office is in Hinjewadi",
        tier="semantic", domain="personal", source="user")
    r = c.put(f"/api/panel/memory/fact/{fid}",
              json={"text": "my city is Nashik"})
    assert r.status_code == 200
    assert r.json()["brain"]["forgotten"]["deleted"] == 1
    texts = _brain_texts(panel, "city")
    assert "my city is Pune" not in texts
    assert "my city is Nashik" in texts
    assert any("Hinjewadi" in t for t in texts)


def test_panel_fact_delete_forgets_brain_copy(panel_client):
    panel, c = panel_client
    fid = c.post("/api/panel/memory", json={
        "kind": "fact", "text": "my dog is named Bruno"}
        ).json()["id"]
    panel.memory_brain.remember(
        "my dog is named Bruno and he is five",
        tier="semantic", domain="personal", source="user")
    r = c.delete(f"/api/panel/memory/fact/{fid}")
    assert r.status_code == 200
    assert r.json()["brain"]["deleted"] == 1
    assert r.json()["brain"]["tombstoned"] is True
    texts = _brain_texts(panel, "Bruno")
    assert "my dog is named Bruno" not in texts
    assert any("he is five" in t for t in texts)
    # Second delete is a clean 404, not a fabricated forget.
    assert c.delete(
        f"/api/panel/memory/fact/{fid}").status_code == 404


def test_duplicate_panel_add_backfills_brain(panel_client):
    panel, c = panel_client
    c.post("/api/panel/memory", json={
        "kind": "fact", "text": "my favourite food is misal"})
    # Brain copy lost/forgotten while the profile fact stays.
    panel.memory_brain.forget(
        exact_text="my favourite food is misal")
    assert _brain_texts(panel, "misal") == []
    # An import-source duplicate must not lift the tombstone.
    r = c.post("/api/panel/memory", json={
        "kind": "fact", "text": "my favourite food is misal",
        "source": "import"})
    assert r.json()["duplicate"] is True
    assert r.json()["brain"]["status"] == "tombstoned"
    assert _brain_texts(panel, "misal") == []
    # The user's own panel re-add is the explicit un-forget.
    r = c.post("/api/panel/memory", json={
        "kind": "fact", "text": "My favourite food is misal",
        "source": "user"})
    assert r.json()["duplicate"] is True
    assert _brain_texts(panel, "misal") == [
        "My favourite food is misal"]


def test_get_item_kinds_and_missing(panel_client):
    panel, c = panel_client
    fid = c.post("/api/panel/memory", json={
        "kind": "fact", "text": "alpha fact"}).json()["id"]
    item = panel.memory.get_item("fact", fid)
    assert item["text"] == "alpha fact" and item["id"] == fid
    assert panel.memory.get_item("event", fid) is None
    assert panel.memory.get_item("fact", "nope") is None
    assert panel.memory.get_item("fact", "") is None
    c.post("/api/panel/memory", json={
        "kind": "preference", "text": "theme=dark"})
    pref = panel.memory.get_item("preference", "theme")
    assert pref["text"] == "theme: dark"


class _FakeCloud:
    """Sync that marks queued_local rows queued_cloud, like
    a successful Worker push."""

    def __init__(self, panel):
        self.panel = panel
        self.calls = 0

    def sync(self):
        self.calls += 1
        pushed = 0
        for task in self.panel.cloud_queue.list():
            if task.status == "queued_local" and \
                    self.panel.cloud_queue._set(
                        task.idempotency_key,
                        _expected=("queued_local",),
                        status="queued_cloud"):
                pushed += 1
        return {"status": "ok", "pushed": pushed, "pulled": 0}


def test_queue_create_pushes_immediately(panel_client):
    panel, c = panel_client
    panel.cloud_client = _FakeCloud(panel)
    r = c.post("/api/panel/queue", json={
        "goal": "research trains", "kind": "research",
        "idempotency_key": "push1"})
    assert r.status_code == 200
    assert panel.cloud_client.calls == 1
    assert r.json()["sync"]["status"] == "ok"
    assert r.json()["task"]["status"] == "queued_cloud"
    # Duplicate idempotency key: same task, no second row.
    r = c.post("/api/panel/queue", json={
        "goal": "research trains", "kind": "research",
        "idempotency_key": "push1"})
    assert r.status_code == 200
    assert len(panel.cloud_queue.list()) == 1
    # Conflict still 409 through the threadpool lane.
    r = c.post("/api/panel/queue", json={
        "goal": "different goal", "kind": "research",
        "idempotency_key": "push1"})
    assert r.status_code == 409


def test_queue_create_blocked_and_unconfigured(panel_client):
    panel, c = panel_client
    # Not configured: honest local-only, task still queued.
    panel.cloud_client = None
    r = c.post("/api/panel/queue", json={
        "goal": "local only", "kind": "gui",
        "idempotency_key": "local1"})
    assert r.json()["sync"]["status"] == "not_configured"
    assert r.json()["task"]["status"] == "queued_local"
    # Kill tripped: no cloud egress, task stays local.
    panel.cloud_client = _FakeCloud(panel)
    panel.kill.trip()
    r = c.post("/api/panel/queue", json={
        "goal": "never pushed", "kind": "gui",
        "idempotency_key": "blocked1"})
    assert r.json()["sync"]["status"] == "blocked"
    assert r.json()["task"]["status"] == "queued_local"
    assert panel.cloud_client.calls == 0


def test_people_merge_confirm_route(panel_client):
    panel, c = panel_client
    pk = panel.people_knowledge
    with pk._lock:
        pk._person("Asha", "whatsapp")
        pk._person("Asha", "instagram")
        pk._conn.commit()
    suggestions = pk.people()["merge_suggestions"]
    assert len(suggestions) == 1
    sid = suggestions[0]["id"]
    # Unknown suggestion is a clean 404.
    assert c.post(
        "/api/panel/people/merge/nope/confirm").status_code == 404
    r = c.post(f"/api/panel/people/merge/{sid}/confirm")
    assert r.status_code == 200
    assert r.json()["people"]["merge_suggestions"] == []
    names = [p["name"] for p in r.json()["people"]["people"]]
    assert names.count("Asha") == 1
    # Re-confirming a settled suggestion is not a fake merge.
    assert c.post(
        f"/api/panel/people/merge/{sid}/confirm").status_code == 404


def test_people_exclude_chat_deny_lane(panel_client):
    panel, c = panel_client
    panel.kill.trip()
    # Merge (memory write) is blocked under kill...
    assert c.post(
        "/api/panel/people/merge/x/confirm").status_code == 409
    # ...but excluding a chat (privacy deny lane) still works.
    r = c.post("/api/panel/people/exclude-chat", json={
        "platform": "whatsapp", "title": "Family Group"})
    assert r.status_code == 200
    row = panel.people_knowledge._conn.execute(
        "SELECT excluded FROM chats WHERE platform='whatsapp' "
        "AND title='Family Group'").fetchone()
    assert row[0] == 1
    r = c.post("/api/panel/people/exclude-chat", json={
        "platform": "whatsapp", "title": "  "})
    assert r.status_code == 422
