"""Suite37 fix lane C holdouts (2026-12-29).

Root cause: ConversationEngine._remember saves pending clarify
state on every engine command, and _save_pending rewrote
pending-conversation.json unconditionally -- two fsyncs
(~16ms measured) even when the serialized state was byte
identical to what was already durable. Status/time questions
paid it on every command (isolated p50 ~25ms vs ~3ms for the
desktop open-app lane that bypasses the engine), so under
8-shard load the least-contended batch p95 crossed the 100ms
budget (104.5ms). The fix skips only the rewrite when the
external-change check reports the file unchanged AND the new
serialized bytes hash to the last loaded/saved hash. These
holdouts pin both halves: no rewrite when unchanged, and
every external-change behaviour (merge, quarantine,
recreate, our-state-wins) still firing on the next save.
Dry-run, voice off, synthetic profile only.
"""
import json
import os
import time
from types import SimpleNamespace

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")


def _engine(tmp_path):
    from friday.conversation.engine import ConversationEngine
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless",
                      language="hinglish")
    panel = SimpleNamespace(
        profile=profile, gate=ProfileGate(profile),
        operator=None, kill=SimpleNamespace(tripped=False),
        paused=False, profile_dir=tmp_path,
        surface_status="attached",
        memory=SimpleNamespace(
            add_event=lambda *a, **k: None))
    return ConversationEngine(panel)


def _seed(tmp_path, session="chat", question="which?"):
    data = {session: {
        "kind": "clarify", "question": question,
        "created": time.time(), "intent": "answer",
        "slots": {}, "needs": ["goal"], "ambiguous": "",
        "raw": "hi"}}
    path = tmp_path / "pending-conversation.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _count_writes(monkeypatch):
    import friday.atomic_io as atomic_io
    calls = []
    real = atomic_io.write_text_atomic

    def counting(path, text, **kwargs):
        calls.append(str(path))
        return real(path, text, **kwargs)

    monkeypatch.setattr(atomic_io, "write_text_atomic", counting)
    return calls


def test_unchanged_pending_save_does_not_rewrite(
        tmp_path, monkeypatch):
    path = _seed(tmp_path)
    engine = _engine(tmp_path)
    assert "chat" in engine._pending
    calls = _count_writes(monkeypatch)
    before = path.stat()
    for _ in range(5):
        engine._save_pending()
    assert calls == []
    after = path.stat()
    assert (after.st_ino, after.st_mtime_ns) == \
        (before.st_ino, before.st_mtime_ns)
    assert json.loads(path.read_text(
        encoding="utf-8"))["chat"]["question"] == "which?"


def test_empty_pending_first_save_creates_then_skips(
        tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    path = tmp_path / "pending-conversation.json"
    assert not path.exists()
    calls = _count_writes(monkeypatch)
    engine._save_pending()
    assert json.loads(path.read_text(encoding="utf-8")) == {}
    assert len(calls) == 1
    engine._save_pending()
    engine._save_pending()
    assert len(calls) == 1  # unchanged: no further fsyncs


def test_changed_pending_still_writes(tmp_path, monkeypatch):
    from friday.conversation.engine import Pending
    from friday.conversation.parser import Parsed
    engine = _engine(tmp_path)
    engine._save_pending()
    calls = _count_writes(monkeypatch)
    engine._pending["chat"] = Pending(
        "clarify", Parsed("answer", raw="hi"),
        "kaunsa wala?", created=time.time())
    engine._save_pending()
    assert len(calls) == 1
    saved = json.loads((tmp_path / "pending-conversation.json")
                       .read_text(encoding="utf-8"))
    assert saved["chat"]["question"] == "kaunsa wala?"
    # Clearing it is a change too, and writes again.
    del engine._pending["chat"]
    engine._save_pending()
    assert len(calls) == 2
    assert json.loads((tmp_path / "pending-conversation.json")
                      .read_text(encoding="utf-8")) == {}


def test_external_corruption_after_unchanged_saves_quarantined(
        tmp_path):
    path = _seed(tmp_path)
    engine = _engine(tmp_path)
    engine._save_pending()  # unchanged: skipped rewrite
    blob = '{"other": BROKEN-ONLY-COPY'
    path.write_text(blob, encoding="utf-8")
    engine._save_pending()
    kept = tmp_path / engine.pending_quarantined
    assert kept.read_text(encoding="utf-8") == blob
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["chat"]["question"] == "which?"
    assert "chat" in engine._pending


def test_external_valid_merge_after_unchanged_saves(tmp_path):
    path = _seed(tmp_path)
    engine = _engine(tmp_path)
    engine._save_pending()
    external = json.loads(path.read_text(encoding="utf-8"))
    external["dusra"] = {
        "kind": "clarify", "question": "bahar wala?",
        "created": time.time(), "intent": "answer",
        "slots": {}, "needs": ["goal"], "ambiguous": "",
        "raw": "yo"}
    path.write_text(json.dumps(external), encoding="utf-8")
    engine._save_pending()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["chat"]["question"] == "which?"
    assert saved["dusra"]["question"] == "bahar wala?"
    assert "dusra" in engine._pending


def test_external_delete_recreated_on_next_save(tmp_path):
    path = _seed(tmp_path)
    engine = _engine(tmp_path)
    engine._save_pending()
    path.unlink()
    engine._save_pending()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["chat"]["question"] == "which?"


def test_external_removal_of_known_session_our_state_wins(
        tmp_path):
    # Another process rewrites the file without the session
    # this process still holds: the save must restore our
    # state, not skip because our bytes match the old hash.
    path = _seed(tmp_path)
    engine = _engine(tmp_path)
    engine._save_pending()
    path.write_text("{}", encoding="utf-8")
    engine._save_pending()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["chat"]["question"] == "which?"


# Unseen status/time phrasings (EN/Hinglish/Hindi/Marathi),
# none of them the harness or earlier holdout defaults.
STATUS_HOLDOUTS = [
    "jarvis status kya hai",
    "kitne baje hain abhi",
    "current time please",
    "time kya hua hai",
    "जर्विस स्टेटस बताओ",
    "अभी समय क्या है",
    "जर्विस स्टेटस सांग",
    "आत्ता किती वाजले",
]


def test_status_holdout_phrasings_route_and_budget():
    from friday.benchmarks.first_action import (
        DECISION_BUDGETS_MS, bench_panel_path)
    entry = bench_panel_path(
        "status_question", reps=8, batches=4,
        phrasings=STATUS_HOLDOUTS)
    assert entry["invalid_samples"] == 0, entry["routes"]
    assert entry["decision_verdict"]["ok"], (
        entry["decision"], DECISION_BUDGETS_MS["status_question"])
    assert entry["first_progress_verdict"]["ok"], \
        entry["first_progress"]
    for route in entry["routes"]:
        assert route.split("/")[1] in ("status", "answer"), route
