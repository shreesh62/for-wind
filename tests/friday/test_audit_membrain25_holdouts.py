"""Audit membrain25 holdouts: memory storage/retrieval defects.

Each test pins a general mechanism (validation, atomicity,
forget propagation, migration, erasure), not a phrase/person.
Most fail on base ea7a03f.
"""
import sqlite3
import stat
import time

import pytest

from friday.brain.memory import ProfileMemory
from friday.memory_brain.core import MemoryBrain, cosine, embed, tokenize
from friday.memory_brain.embeddings import HttpEmbedder, HttpReranker


def brain(tmp_path, **kw):
    return MemoryBrain(tmp_path / "brain", **kw)


def prof(tmp_path):
    return ProfileMemory(tmp_path / "profile")


# ---------------------------------------------------------- validation
def test_confidence_cannot_out_trust_via_out_of_range(tmp_path):
    b = brain(tmp_path)
    b.remember("city is Pune", subject="me", predicate="city",
               confidence=1.0, source="user")
    out = b.remember("city is Mumbai", subject="me",
                     predicate="city", confidence=100,
                     source="inferred")
    assert out["superseded"] == []
    assert b.recall("city")["items"][0]["text"] == "city is Pune"


def test_remember_rejects_nonfinite_times_and_ttl(tmp_path):
    b = brain(tmp_path)
    for kw in ({"ttl_s": float("nan")}, {"ttl_s": float("inf")},
               {"ts": float("inf")}, {"ts": "now"},
               {"valid_from": float("nan")},
               {"trigger_at": True}):
        with pytest.raises(ValueError):
            b.remember("alpha beta gamma", **kw)
    assert b.counts()["by_tier_domain"] == {}


def test_remember_type_confusion_and_modality(tmp_path):
    b = brain(tmp_path)
    # str/bool importance+confidence fall back, never crash
    out = b.remember("alpha beta gamma", importance="high",
                     confidence=True)
    assert out["status"] == "active"
    with pytest.raises(ValueError):
        b.remember("delta epsilon", modality="Hypothetical-ish")
    out = b.remember("delta epsilon zeta", modality=" Hypothetical ")
    assert out["modality"] == "hypothetical"
    assert b.recall("delta epsilon")["items"] == []
    with pytest.raises(ValueError):
        b.remember(123)
    with pytest.raises(ValueError):
        b.remember("eta theta", subject="x" * 501)


def test_secret_in_any_stored_field_rejected(tmp_path):
    b = brain(tmp_path)
    out = b.remember("nu xi omicron",
                     provenance="password: hunter2secret")
    assert out["status"] == "rejected"
    assert b.recall("nu xi")["items"] == []


def test_consent_string_false_never_enables(tmp_path):
    b = brain(tmp_path, consent={"gmail": "false"})
    assert b.consent["gmail"] is False
    b.sync_consent({"memory.domain_whatsapp": "false"})
    assert b.consent["whatsapp"] is False
    b.sync_consent({"memory.domain_whatsapp": True})
    assert b.consent["whatsapp"] is True
    with pytest.raises(ValueError):
        b.set_consent("gmail", "yes")


def test_surrogates_do_not_crash_writes(tmp_path):
    b = brain(tmp_path)
    assert b.remember("alpha \ud800 beta")["status"] == "active"
    p = prof(tmp_path)
    assert p.add_fact("alpha \ud800 beta")
    assert p.search("alpha")


def test_cosine_type_and_overflow_safety():
    assert cosine([1e308], [1e308]) == pytest.approx(1.0)
    assert cosine("12", [1, 2]) == 0.0
    assert cosine([True], [1]) == 0.0
    assert cosine([1, 0], [1]) == 0.0  # dim mismatch, not partial
    assert cosine([float("nan")], [1]) == 0.0
    assert tokenize(123) == []
    assert len(embed("word " * 100000)) == 96


# ---------------------------------------------------------- atomicity
def test_failed_write_does_not_persist_partial_supersession(tmp_path):
    b = brain(tmp_path)
    b.remember("city is Pune", subject="me", predicate="city")
    b._conn.execute(
        "CREATE TRIGGER boom BEFORE INSERT ON brain_items "
        "WHEN NEW.text LIKE '%Mumbai%' "
        "BEGIN SELECT RAISE(ABORT,'boom'); END")
    b._conn.commit()
    with pytest.raises(sqlite3.Error):
        b.remember("city is Mumbai", subject="me", predicate="city")
    b.set_consent("work", True)  # unrelated later commit
    rows = b._conn.execute(
        "SELECT text,status FROM brain_items").fetchall()
    assert rows == [("city is Pune", "active")]


def test_working_copy_superseded_and_failed_insert(tmp_path):
    b = brain(tmp_path)
    b.remember_working("favourite colour blue", subject="me",
                       predicate="colour")
    b.remember("favourite colour green", subject="me",
               predicate="colour")
    texts = [i["text"] for i in b.recall("favourite colour")["items"]]
    assert texts == ["favourite colour green"]


def test_duplicate_reconfirms_expired_item(tmp_path):
    b = brain(tmp_path)
    b.remember("dupfact alpha", ttl_s=10, ts=1000)
    assert b.recall("dupfact")["items"] == []
    out = b.remember("dupfact alpha")
    assert out["status"] == "duplicate"
    assert [i["text"] for i in b.recall("dupfact")["items"]] == \
        ["dupfact alpha"]


def test_future_valid_from_not_recalled_yet(tmp_path):
    b = brain(tmp_path)
    b.remember("futurefact alpha",
               valid_from=time.time() + 10 ** 7)
    assert b.recall("futurefact")["items"] == []


def test_corrupt_rows_do_not_crash_recall_or_supersede(tmp_path):
    b = brain(tmp_path)
    b.remember("corruptfact alpha", subject="me", predicate="x")
    b._conn.execute(
        "UPDATE brain_items SET subject=NULL, confidence=NULL, "
        "ts='soon', vector='{\"a\":1}'")
    b._conn.commit()
    assert b.recall("corruptfact")["items"]
    out = b.remember("corruptfact beta", subject="me",
                     predicate="x")
    assert out["status"] in ("active", "contested")


def test_recall_input_validation(tmp_path):
    b = brain(tmp_path)
    b.remember("alpha beta gamma")
    assert b.recall("alpha", domains="personal")["items"]
    with pytest.raises(ValueError):
        b.recall("alpha", limit=float("nan"))
    with pytest.raises(ValueError):
        b.recall("alpha", since=float("inf"))
    with pytest.raises(ValueError):
        b.recall(123)
    # huge query is bounded, not a stall/crash
    assert b.recall(" ".join(f"tok{i}" for i in range(20000)))[
        "items"] == []


def test_pack_nan_budget_rejected(tmp_path):
    b = brain(tmp_path)
    b.remember("packfact alpha beta")
    with pytest.raises(ValueError):
        b.pack_context("packfact", token_budget=float("nan"))
    packed = b.pack_context("packfact", min_score=float("nan"))
    assert packed["packed"]  # falls back to default gate


# ---------------------------------------------------------- forget
def test_forget_purges_pending_core_proposal(tmp_path):
    b = brain(tmp_path)
    b.remember("secretplan alpha beta")
    prop = b.propose_core_block("notes", "secretplan alpha beta core")
    out = b.forget(contains="secretplan")
    assert out["deleted"] == 1 and out["tombstoned"] is True
    assert b.decide_core_block(prop["id"], approved=True)[
        "status"] == "not_found"
    assert b.core_context()["blocks"] == []


def test_forget_erases_bytes(tmp_path):
    b = brain(tmp_path)
    b.remember("uniqueforgettoken67890 alpha beta")
    assert b.forget(contains="uniqueforgettoken67890")["deleted"] == 1
    data = b"".join(f.read_bytes()
                    for f in (tmp_path / "brain").iterdir()
                    if f.is_file())
    assert b"uniqueforgettoken67890" not in data


def test_forget_no_match_claims_no_tombstone(tmp_path):
    b = brain(tmp_path)
    out = b.forget(contains="zzzqqq")
    assert out["deleted"] == 0 and out["tombstoned"] is False


def test_forget_purges_orphan_graph_copies(tmp_path):
    b = brain(tmp_path)
    b._conn.execute(
        "INSERT INTO graph_edges VALUES('e1','me','likes','',"
        "'orphanfact alpha',NULL,NULL,0,NULL,0,NULL,'fact')")
    b._conn.commit()
    b.forget(contains="orphanfact")
    assert b.graph_as_of("me") == []


def test_propose_core_block_rejects_secret(tmp_path):
    b = brain(tmp_path)
    out = b.propose_core_block("n", "password: hunter2secret")
    assert out["status"] == "rejected"
    assert b._conn.execute(
        "SELECT count(*) FROM core_block_proposals"
    ).fetchone()[0] == 0


def test_decide_core_legacy_secret_not_claimed_approved(tmp_path):
    b = brain(tmp_path)
    b._conn.execute(
        "INSERT INTO core_block_proposals VALUES"
        "('p1','n','','password: hunter2secret','pending',0,NULL)")
    b._conn.commit()
    out = b.decide_core_block("p1", approved=True)
    assert out["status"] == "rejected"
    status = b._conn.execute(
        "SELECT status FROM core_block_proposals WHERE id='p1'"
    ).fetchone()[0]
    assert status == "rejected"
    assert b.core_context()["blocks"] == []


def test_decide_consolidation_corrupt_diff_not_approved(tmp_path):
    b = brain(tmp_path)
    b.remember("alpha beta gamma")
    out = b.propose_consolidation()
    b._conn.execute(
        "UPDATE consolidation_diffs SET diff_json='{bad' WHERE id=?",
        (out["id"],))
    b._conn.commit()
    result = b.decide_consolidation(out["id"], approved=True)
    assert result["status"] == "corrupt_diff"
    b.set_consent("work", True)  # unrelated commit must not flip it
    status = b._conn.execute(
        "SELECT status FROM consolidation_diffs WHERE id=?",
        (out["id"],)).fetchone()[0]
    assert status == "pending"


# ---------------------------------------------------------- freshness
def test_revalidation_reopens_and_rejected_replacement_stays(tmp_path):
    b = brain(tmp_path)
    item = b.remember("stalefact alpha", ttl_s=1, ts=1000)
    assert len(b.revalidation_queue()) == 1
    out = b.revalidate(item["id"], confirmed=False,
                       new_text="password: hunter2secret")
    assert out["status"] == "rejected"
    assert len(b.revalidation_queue()) == 1  # still queued


def test_revalidate_non_active_not_resurrected(tmp_path):
    b = brain(tmp_path)
    item = b.remember("histfact alpha", ttl_s=10, ts=1000)
    assert b.revalidate(item["id"], confirmed=False)["status"] == \
        "expired"
    out = b.revalidate(item["id"], confirmed=True)
    assert out["status"] == "not_active"
    # ...but point-in-time recall still sees it was true then
    assert [i["text"] for i in
            b.recall("histfact", as_of=1005)["items"]] == \
        ["histfact alpha"]


def test_consent_off_hides_queue_due_and_graph(tmp_path):
    b = brain(tmp_path)
    b.remember("gmailfact alpha", subject="me", predicate="x",
               ttl_s=1, ts=1000)
    b.remember("duefact alpha", tier="prospective", trigger_at=1)
    b.set_consent("personal", False)
    assert b.revalidation_queue() == []
    assert b.due_prospective() == []
    assert b.graph_as_of("me") == []


def test_consolidate_negative_cap_and_cluster_survivor(tmp_path):
    b = brain(tmp_path)
    for i in range(3):
        b.remember(f"episodic fact {i} alpha", tier="episodic")
    with pytest.raises(ValueError):
        b.consolidate(episodic_cap=-1)
    assert b.counts()["by_tier_domain"]


def test_reembed_deleted_row_not_counted(tmp_path):
    b = brain(tmp_path)
    item = b.remember("reembedfact alpha")

    class Embedder:
        name = "fake-embed"

        def embed(self, text):
            b._conn.execute("DELETE FROM brain_items WHERE id=?",
                            (item["id"],))
            b._conn.commit()
            return [1.0, 0.0]

    b.attach_embedder(Embedder())
    out = b.reembed_batch(limit=10 ** 9)
    assert out["reembedded"] == 0 and out["failed"] == 1


def test_extract_bounds_and_redacted_skipped(tmp_path):
    b = brain(tmp_path)
    out = b.extract_add_only(" ".join(
        f"Sentence number {i} is here." for i in range(300)))
    assert out["truncated_sentences"] >= 100
    assert all("hunter2" not in s.get("text", "")
               for s in out["skipped"])


# ---------------------------------------------------------- migration
def test_legacy_brain_schema_migrates_not_quarantined(tmp_path):
    d = tmp_path / "brain"
    d.mkdir()
    conn = sqlite3.connect(d / "memory_brain.db")
    conn.execute(
        "CREATE TABLE brain_items(id TEXT PRIMARY KEY, tier TEXT, "
        "domain TEXT, text TEXT, ts REAL)")
    conn.execute(
        "INSERT INTO brain_items VALUES"
        "('a','semantic','personal','legacybrain alpha',1)")
    conn.commit()
    conn.close()
    b = MemoryBrain(d)
    assert not b.quarantined
    assert b.remember("newfact alpha beta")["status"] == "active"
    assert b._conn.execute(
        "SELECT text FROM brain_items WHERE id='a'"
    ).fetchone()[0] == "legacybrain alpha"


def test_legacy_profile_schema_migrates(tmp_path):
    d = tmp_path / "profile"
    (d / "memory").mkdir(parents=True)
    conn = sqlite3.connect(d / "memory" / "memory.db")
    conn.execute(
        "CREATE TABLE facts(id TEXT PRIMARY KEY, ts REAL, "
        "text TEXT, source TEXT)")
    conn.execute(
        "INSERT INTO facts VALUES('a',1,'legacyfact alpha','user')")
    conn.commit()
    conn.close()
    p = ProfileMemory(d)
    assert not p.quarantined
    assert p.add_fact("newfact alpha beta")
    assert p.add_fact("legacyfact alpha") is None  # dedupe backfilled
    assert p.search("legacyfact")


def test_db_files_are_private(tmp_path):
    import os as _os
    if _os.name == "nt":
        pytest.skip("POSIX mode bits inapplicable on Windows; "
                    "profile-dir ACL governs there")
    brain(tmp_path)
    mode = stat.S_IMODE((tmp_path / "brain" /
                         "memory_brain.db").stat().st_mode)
    assert mode & 0o077 == 0
    p = prof(tmp_path)
    mode = stat.S_IMODE(p.path.stat().st_mode)
    assert mode & 0o077 == 0


# ---------------------------------------------------------- profile
def test_profile_orphan_fts_not_resurrected(tmp_path):
    p = prof(tmp_path)
    ref = p.add_fact("orphanfact alpha beta")
    p._conn.execute("DELETE FROM facts WHERE id=?", (ref,))
    p._conn.commit()
    assert p.search("orphanfact") == []


def test_profile_delete_erases_bytes(tmp_path):
    p = prof(tmp_path)
    ref = p.add_fact("uniqueforgettoken12345 alpha")
    assert p.delete("fact", ref) is True
    data = b"".join(f.read_bytes() for f in p.dir.iterdir()
                    if f.is_file())
    assert b"uniqueforgettoken12345" not in data


def test_profile_validation_and_limits(tmp_path):
    p = prof(tmp_path)
    p.add_fact("limitfact alpha")
    with pytest.raises(ValueError):
        p.list_items("bogus")
    assert len(p.list_items("fact", limit=-1)) == 0
    with pytest.raises(ValueError):
        p.add_event("x" * 20001)
    with pytest.raises(ValueError):
        p.add_fact("alpha beta", confidence="high",
                   ts=float("nan"))
    with pytest.raises(ValueError):
        p.set_preference("password", "hunter2secret")
    with pytest.raises(ValueError):
        p.update("fact", "whatever", "x" * 2001)
    with pytest.raises(ValueError):
        p.search("limitfact", limit=float("inf"))


def test_profile_consolidate_llm_prompt_redacts_and_bounds(tmp_path):
    p = prof(tmp_path)
    p.add_event("ordinary event alpha")
    p._conn.execute(
        "UPDATE events SET text='password: hunter2secret event'")
    p._conn.commit()
    seen = []
    out = p.consolidate(
        llm=lambda prompt: seen.append(prompt)
        or "FACT: alpha beta gamma")
    assert "hunter2secret" not in seen[0]
    assert out["facts"] == 1
    # garbage reply type: retry later, events not marked
    p.add_event("another event beta")
    out = p.consolidate(llm=lambda prompt: 123)
    assert out["status"] == "llm_empty_retry_later"


def test_profile_consolidate_poison_event_skips(tmp_path):
    p = prof(tmp_path)
    p.add_event("remember that " + "x" * 3000)
    out = p.consolidate()
    assert out["events"] == 1 and out.get("skipped") == 1
    assert p.consolidate()["events"] == 0  # not wedged


def test_profile_corrupt_row_search(tmp_path):
    p = prof(tmp_path)
    p.add_fact("corruptsearch alpha")
    p._conn.execute("UPDATE facts SET text=NULL")
    p._conn.commit()
    assert p.search("corruptsearch") == []


# ---------------------------------------------------------- embeddings
def test_embedder_url_credentials_and_types_rejected():
    with pytest.raises(ValueError):
        HttpEmbedder("http://user:pass@127.0.0.1:11434", "m")
    with pytest.raises(ValueError):
        HttpEmbedder("http://127.0.0.1:11434/?x=1", "m")
    with pytest.raises(ValueError):
        HttpEmbedder(123, "m")
    with pytest.raises(ValueError):
        HttpEmbedder("http://127.0.0.1:11434", "")
    with pytest.raises(ValueError):
        HttpReranker("http://user:pass@127.0.0.1:11434", "m")


