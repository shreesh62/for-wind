"""Residuals lane B holdouts: recall speed at 3k memories
(exact results, cache invalidation) and deep-memory
export/import surfacing (core blocks + graph, panel route
+ UI), with secret/tombstone/consent/TTL gates.
Fakes/tmp only; voice off, T21 gated, no real API calls."""
import json
import os
import statistics
import time
from pathlib import Path

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
ROOT = Path(__file__).resolve().parents[2]
NOW = 1_800_000_000.0


def _brain(tmp_path, name="p"):
    from friday.memory_brain.core import MemoryBrain
    return MemoryBrain(tmp_path / name, clock=lambda: NOW)


# ---------------------------------------------------------- recall
_TOPICS = [
    "electronics robotics project esp32 sensor circuit",
    "college physics mathematics exam study notes",
    "cricket match batting bowling stadium",
    "music keyboard song production melody",
    "family dinner home mother father sister",
    "train travel station platform ticket journey",
    "library book reading author chapter",
    "garden plants watering sunlight soil",
    "computer software coding python debugging",
    "camera photography film editing scene",
    "health doctor appointment medicine exercise",
    "money budget shopping market price"]
_PEOPLE = ["Aarav", "Meera", "Rohan", "Priya", "Kabir", "Anaya",
           "Vikram", "Sneha", "Arjun", "Divya", "Nikhil",
           "Kavya", "Rahul", "Isha", "Manav", "Tara"]


def _bulk_brain(tmp_path, n=3200):
    """3k+ live memories inserted in bulk (remember() would
    take ~40s); rows/FTS/graph shaped exactly as remember
    writes them."""
    from friday.memory_brain.core import (
        _item_digest, embed)
    mb = _brain(tmp_path, "bulk")
    items, fts, edges, entities, episodes, brain_edges = \
        [], [], [], [], [], []
    for i in range(n):
        topic = _TOPICS[i % len(_TOPICS)]
        person = _PEOPLE[i % len(_PEOPLE)]
        code = "".join(chr(97 + (i // 26 ** k) % 26)
                       for k in range(4))
        text = (f"{person} discussed {topic} in session "
                f"{code} weekly plan note reference "
                f"marker{code} entry{code}")
        domain = ["personal", "friends", "knowledge",
                  "work"][i % 4]
        tier = ["semantic", "episodic", "people",
                "procedural"][i % 4]
        ts = NOW - (n - i) * 1300
        item_id = f"item{i:05d}"
        items.append((
            item_id, tier, domain, person, f"note{i}", text,
            ts, 0.3 + (i % 70) / 100, 0.9, "user",
            "bulk fixture", person.lower(), "", "active",
            None,
            _item_digest(domain, person.lower(), person,
                         f"note{i}", text),
            json.dumps(embed(f"{person} note{i} {text}")),
            "hashing-v1-fallback", ts, None, ts, None, None,
            None, None, "fact"))
        fts.append((item_id, f"{person} note{i} {text}"))
        edges.append((f"edge{i}", person.lower(), f"note{i}",
                      "", text, item_id, f"ep{i}", ts, None,
                      ts, None, "fact"))
        episodes.append((f"ep{i}", "user", text[:200], ts, ts))
        brain_edges.append((person.lower(), person.lower(),
                            f"note{i}", 1.0))
    for person in _PEOPLE:
        entities.append((person.lower(), person, "person",
                         "[]", NOW))
    with mb._lock:
        mb._conn.executemany(
            "INSERT INTO brain_items VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            items)
        mb._conn.executemany(
            "INSERT INTO brain_fts VALUES (?,?)", fts)
        mb._conn.executemany(
            "INSERT INTO graph_edges VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?)", edges)
        mb._conn.executemany(
            "INSERT INTO graph_episodes VALUES (?,?,?,?,?)",
            episodes)
        mb._conn.executemany(
            "INSERT OR IGNORE INTO graph_entities VALUES "
            "(?,?,?,?,?)", entities)
        mb._conn.executemany(
            "INSERT OR IGNORE INTO brain_edges VALUES "
            "(?,?,?,?)", brain_edges)
        mb._conn.commit()
    return mb


def test_recall_3k_varied_queries_fast_and_stable(tmp_path):
    mb = _bulk_brain(tmp_path)
    assert mb.counts()["by_tier_domain"]
    # Warm caches with one query, then varied unseen combos.
    mb.recall("electronics robotics project esp32")
    queries = [f"{_PEOPLE[i % 16]} {_TOPICS[i % 12]} session"
               for i in range(30)]
    queries += ["session reference marker",
                "quantum telescope astronomy unrelated",
                "Meera college physics exam"]
    times, first = [], {}
    for q in queries:
        started = time.perf_counter()
        out = mb.recall(q, limit=10)
        times.append((time.perf_counter() - started) * 1000)
        first[q] = [(i["id"], i["score"]) for i in out["items"]]
        assert out["candidates_considered"] >= 300
    # Residual was ~250ms at 3k under load; varied-query
    # median must sit well under it (generous bound for a
    # loaded shared VM, measured ~25-90ms in-lane).
    assert statistics.median(times) < 250, times
    # Repeated recall is bit-identical (caches never change
    # ranking or scores).
    for q in queries:
        out = mb.recall(q, limit=10)
        assert [(i["id"], i["score"])
                for i in out["items"]] == first[q]


def test_recall_caches_invalidate_on_write_and_forget(tmp_path):
    mb = _brain(tmp_path)
    mb.remember("Aarav keeps the blue notebook",
                explicit=True)
    assert mb.recall("blue notebook")["items"]
    # New write must appear despite channel/row/PPR caches.
    mb.remember("Zoya keeps the violet telescope",
                explicit=True)
    hits = [i["text"] for i in
            mb.recall("violet telescope")["items"]]
    assert any("Zoya" in t for t in hits)
    # Forget must disappear despite caches.
    mb.forget(exact_text="Zoya keeps the violet telescope")
    hits = [i["text"] for i in
            mb.recall("violet telescope")["items"]]
    assert not any("Zoya" in t for t in hits)
    # A write from another connection (data_version bump)
    # must not be hidden by the caches either.
    import sqlite3
    other = sqlite3.connect(
        str(tmp_path / "p" / "memory_brain.db"))
    from friday.memory_brain.core import _item_digest, embed
    text = "Kabir keeps the amber compass"
    other.execute(
        "INSERT INTO brain_items (id,tier,domain,subject,"
        "predicate,text,ts,importance,confidence,source,"
        "provenance,person_id,thread,status,hash,vector,"
        "embedder,valid_from,learned_at,modality) VALUES "
        "('ext1','semantic','personal','Kabir','keeps',?,"
        "?,0.9,0.9,'user','', 'kabir','','active',?,?,"
        "'hashing-v1-fallback',?,?,'fact')",
        (text, NOW,
         _item_digest("personal", "kabir", "Kabir", "keeps",
                      text),
         json.dumps(embed(f"Kabir keeps {text}")), NOW, NOW))
    other.execute("INSERT INTO brain_fts VALUES (?,?)",
                  ("ext1", f"Kabir keeps {text}"))
    other.commit()
    other.close()
    hits = [i["text"] for i in
            mb.recall("amber compass")["items"]]
    assert any("Kabir" in t for t in hits)


def test_recall_secret_verdict_cache_tracks_row_changes(tmp_path):
    mb = _brain(tmp_path)
    mb.remember("Meera keeps the spare house key",
                explicit=True)
    assert mb.recall("spare house key")["items"]
    # Row edited into a secret behind the brain's back: the
    # cached clean verdict must not leak it.
    with mb._lock:
        mb._conn.execute(
            "UPDATE brain_items SET "
            "text='password is hunter2secret spare house key'")
        mb._conn.execute(
            "UPDATE brain_fts SET "
            "text='password is hunter2secret spare house key'")
        mb._conn.commit()
    assert not mb.recall("spare house key")["items"]


def test_sparse_cosine_precomputed_norms_bit_identical():
    from friday.memory_brain.core import (
        _sparse_cosine, _sparse_embed_tokens, _sparse_norm)
    a = _sparse_embed_tokens(["electronics", "robotics"])
    b = _sparse_embed_tokens(["robotics", "circuit", "esp32"])
    assert _sparse_cosine(a, b, _sparse_norm(a),
                          _sparse_norm(b)) == \
        _sparse_cosine(a, b)


# ------------------------------------------------- export / import
def _seeded(tmp_path, name="src"):
    mb = _brain(tmp_path, name)
    mb.remember("Meera keeps the spare house key in Nashik",
                tier="people", domain="friends",
                subject="Meera", predicate="keeps",
                person_id="meera", explicit=True)
    mb.remember("Train to Nashik leaves from platform four",
                tier="semantic", subject="train",
                predicate="leaves", explicit=True)
    mb.apply_core_block(
        "human", "Prefers concise answers and tea in the "
                 "morning", approved=True)
    return mb


def test_export_import_roundtrip_core_and_graph(tmp_path):
    src = _seeded(tmp_path)
    snap = src.export_items()
    assert snap["version"] == 2 and snap["count"] == 2
    assert snap["core_block_count"] == 1
    assert snap["graph_edge_count"] == 2
    assert snap["graph"]["entities"]
    assert snap["graph"]["episodes"]
    assert snap["graph"]["brain_edges"]
    # Wipe -> import restores the same final state.
    dst = _brain(tmp_path, "dst")
    out = dst.import_items(snap)
    assert out["imported"] == 2
    assert out["core_blocks"]["imported"] == 1
    assert out["graph"]["edges_imported"] == 2
    assert [i["text"] for i in
            dst.recall("who keeps spare house key")["items"]] == \
        ["Meera keeps the spare house key in Nashik"]
    assert dst.core_context()["blocks"][0]["text"] == \
        "Prefers concise answers and tea in the morning"
    graph = dst.graph_as_of("meera")
    assert len(graph) == 1
    assert graph[0]["fact"] == \
        "Meera keeps the spare house key in Nashik"
    # Re-import is duplicate everywhere, no doubled graph.
    again = dst.import_items(snap)
    assert again["duplicate"] == 2
    assert again["core_blocks"]["duplicate"] == 1
    assert again["graph"]["edges_duplicate"] == 2
    assert len(dst.graph_as_of("meera")) == 1


def test_export_never_carries_secret_anywhere(tmp_path):
    mb = _seeded(tmp_path)
    with mb._lock:
        mb._conn.execute(
            "INSERT INTO core_blocks VALUES "
            "('evil','password is hunter2secret',?,1)", (NOW,))
        item_id = mb._conn.execute(
            "SELECT id FROM brain_items WHERE subject='Meera'"
        ).fetchone()[0]
        mb._conn.execute(
            "INSERT INTO graph_edges VALUES "
            "('e1','meera','keeps','',"
            "'password is hunter2secret',?,NULL,?,NULL,?,NULL,"
            "'fact')", (item_id, NOW, NOW))
        mb._conn.commit()
    snap = mb.export_items()
    assert "hunter2secret" not in json.dumps(snap)
    assert snap["dropped_secret"] >= 2


def test_import_tombstone_takes_item_edge_and_core(tmp_path):
    src = _seeded(tmp_path)
    snap = src.export_items()
    dst = _brain(tmp_path, "dst")
    dst.import_items(snap)
    dst.forget(
        exact_text="Meera keeps the spare house key in Nashik")
    out = dst.import_items(snap)
    assert out["refused"] >= 1
    assert out["graph"]["edges_refused"] >= 1
    assert not dst.graph_as_of("meera")
    assert not [i for i in
                dst.recall("spare house key")["items"]
                if "Meera" in i["text"]]
    # Core block swept by a forget stays gone on re-import,
    # until an approved apply explicitly re-adds it.
    dst.forget(contains="tea")
    assert not dst.core_context()["blocks"]
    out = dst.import_items(snap)
    assert out["core_blocks"]["refused"] == 1
    assert not dst.core_context()["blocks"]
    dst.apply_core_block(
        "human", "Prefers concise answers and tea in the "
                 "morning", approved=True)
    assert dst.core_context()["blocks"]


def test_export_consent_off_graph_does_not_leak(tmp_path):
    mb = _seeded(tmp_path)
    mb.set_consent("friends", False)
    snap = mb.export_items()
    assert "Meera" not in json.dumps(snap)
    assert snap["count"] == 1  # only the train item
    # Import into a consent-off profile refuses item + edge.
    dst = _brain(tmp_path, "dst")
    dst.set_consent("friends", False)
    full = _seeded(tmp_path, "full").export_items()
    out = dst.import_items(full)
    assert out["graph"]["edges_refused"] >= 1
    assert not dst.graph_as_of("meera")


def test_import_evil_snapshot_gates(tmp_path):
    mb = _brain(tmp_path)
    mb.apply_core_block("human", "Curated truth stays",
                        approved=True)
    evil = {
        "format": "jarvis-memory-export", "version": 2,
        "items": [{
            "key": "k1", "text": "Library card renews in March",
            "tier": "semantic", "domain": "personal",
            "subject": "library", "predicate": "renews"}],
        "core_blocks": [
            {"name": "human", "text": "Overwrite curated truth"},
            {"name": "evil",
             "text": "password is hunter2secret"}],
        "graph": {
            "entities": [{"id": "ghost", "name": "Ghost"}],
            "episodes": [{"id": "ghostep", "source": "x",
                          "summary": "unreferenced summary"}],
            "edges": [
                {"source_entity": "library",
                 "relation": "renews", "target_entity": "",
                 "fact": "password is hunter2secret",
                 "item_key": "k1"},
                {"source_entity": "ghost", "relation": "haunts",
                 "target_entity": "",
                 "fact": "Ghost haunts the library",
                 "item_key": "missing"}],
            "brain_edges": [
                {"a": "ghost", "b": "library",
                 "relation": "haunts", "weight": 1.0}]}}
    out = mb.import_items(evil)
    assert out["imported"] == 1
    assert out["core_blocks"]["refused"] == 2
    assert mb.core_context()["blocks"][0]["text"] == \
        "Curated truth stays"
    assert out["graph"]["edges_imported"] == 0
    assert out["graph"]["edges_refused"] == 2
    assert out["graph"]["entities_imported"] == 0
    assert out["graph"]["episodes_imported"] == 0
    assert "hunter2secret" not in json.dumps(
        mb.export_items())


def test_import_v1_snapshot_still_works(tmp_path):
    mb = _brain(tmp_path)
    out = mb.import_items({
        "format": "jarvis-memory-export", "version": 1,
        "items": [{"text": "Old snapshot fact about monsoon",
                   "tier": "semantic", "domain": "personal"}]})
    assert out["imported"] == 1
    assert out["core_blocks"]["imported"] == 0
    assert out["graph"]["edges_imported"] == 0


# ---------------------------------------------------------- panel
def test_panel_memory_export_import_route_and_ui(tmp_path):
    from fastapi.testclient import TestClient
    from friday.api.app import create_jarvis_api
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    panel = PanelState(profile=Profile(user_name="T"),
                       store=ProfileStore(tmp_path))
    panel.memory_brain.remember(
        "Meera keeps the spare house key", explicit=True)
    panel.memory_brain.apply_core_block(
        "human", "Prefers concise answers", approved=True)
    app = create_jarvis_api(panel=panel, api_key="testkey123")
    client = TestClient(app, raise_server_exceptions=False)
    headers = {"X-API-Key": "testkey123"}
    assert client.get(
        "/api/panel/memory-brain/export").status_code in (
            401, 403)
    resp = client.get("/api/panel/memory-brain/export",
                      headers=headers)
    assert resp.status_code == 200, resp.text
    snap = resp.json()["export"]
    assert snap["format"] == "jarvis-memory-export"
    assert snap["count"] >= 1
    assert snap["core_block_count"] == 1
    assert snap["graph_edge_count"] >= 1
    resp = client.post("/api/panel/memory-brain/import",
                       headers=headers,
                       json={"snapshot": snap})
    assert resp.status_code == 200, resp.text
    assert resp.json()["import"]["duplicate"] >= 1
    resp = client.post("/api/panel/memory-brain/import",
                       headers=headers,
                       json={"snapshot": {"format": "nope",
                                          "items": []}})
    assert resp.status_code == 422
    # A >1 MB snapshot body is legitimate for this route
    # (malformed entries keep the import itself cheap).
    big = {"format": "jarvis-memory-export", "items": [
        {"text": 42, "pad": "x" * 300} for _ in range(4000)]}
    resp = client.post("/api/panel/memory-brain/import",
                       headers=headers, json={"snapshot": big})
    assert resp.status_code == 200, resp.text[:200]
    assert resp.json()["import"]["malformed"] == 4000
    # UI affordance is wired to the routes.
    html = (ROOT / "friday" / "ui" / "panel.html").read_text(
        encoding="utf-8")
    for needle in ('id="memoryExport"', 'id="memoryImport"',
                   'id="memoryImportFile"',
                   "/api/panel/memory-brain/export",
                   "/api/panel/memory-brain/import"):
        assert needle in html, needle
