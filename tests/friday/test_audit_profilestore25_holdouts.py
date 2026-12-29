"""Profilestore25 holdouts: profile/import storage defects.

VM-only, tmp dirs, fake data. Each test pins a failure mode
that existed on base ea7a03f: unloadable profiles written
claiming success, wrong-person load, locked DB quarantined,
parser crashes/data loss on real export shapes, forgotten
people resurrecting, partial imports committing later.
"""
import io
import json
import os
import sqlite3
import stat
import zipfile
from pathlib import Path

import pytest

from friday.memory_import.knowledge import PeopleKnowledge
from friday.memory_import.observer import ObservationCaps, plan_observation
from friday.memory_import.parsers import (
    CanonicalConversation, CanonicalMessage, ParseResult, parse_bytes,
    parse_chatgpt, parse_claude, parse_gemini_activity,
    parse_whatsapp_txt,
)
from friday.memory_import.store import MemoryImportStore
from friday.profile.model import Profile
from friday.profile.registry import (
    SettingSpec, SettingsRegistry, migrate_settings,
)
from friday.profile.store import ProfileStore, dumps_toml
from friday.sqlite_guard import open_resilient, quarantine_if_corrupt


# ---------------------------------------------------------- profile model
def test_empty_identity_never_validates():
    assert Profile(user_name="").validate() == [
        "user_name must not be empty"]
    assert Profile(user_name="   ").validate() == [
        "user_name must not be empty",
        "user_name contains invalid characters"]


def test_toggle_level_type_and_range_validated():
    for bad in (99, -1, 2.9, True, "2"):
        p = Profile(user_name="A", toggle_levels={"browser": bad})
        assert p.validate() == [
            "toggle browser level must be an integer 0..3"], bad
    with pytest.raises(ValueError, match="toggle level"):
        Profile(user_name="A").set_level("browser", True)


def test_nan_setting_never_validates_or_serialises():
    p = Profile(user_name="A", settings={"voice.speed": float("nan")})
    assert p.validate() == [
        "settings numbers must be finite (no NaN/inf)"]
    with pytest.raises(ValueError, match="non-finite"):
        dumps_toml({"x": float("inf")})


def test_future_schema_refused_not_partially_loaded():
    with pytest.raises(ValueError, match="schema_version 99"):
        Profile.from_dict({"schema_version": 99,
                           "identity": {"user_name": "A"}})
    with pytest.raises(ValueError, match="schema_version 0"):
        Profile.from_dict({"schema_version": 0,
                           "identity": {"user_name": "A"}})


def test_corrupt_field_types_raise_valueerror_not_attributeerror():
    for bad in ({"identity": "x"},
                {"identity": {"user_name": "A"},
                 "autonomy": {"toggles": [1]}},
                {"identity": {"user_name": "A"}, "settings": "x"},
                {"identity": {"user_name": "A"},
                 "standing_rules": {"toggle": "files"}}):
        with pytest.raises(ValueError, match="profile"):
            Profile.from_dict(bad)


def test_flat_legacy_identity_migrates():
    assert Profile.from_dict({"user_name": "Flat"}).user_name == "Flat"


def test_toml_keys_not_mangled_and_nested_lists_roundtrip():
    import tomllib
    data = {"s": {"a]b": {"x": 1}, "ab": {"y": 2}},
            "items": [{"x": {"y": 1}}, 2]}
    assert tomllib.loads(dumps_toml(data)) == data


# ---------------------------------------------------------- profile store
def test_load_never_returns_different_person(tmp_path):
    store = ProfileStore(tmp_path)
    store.create(Profile(user_name="A B"))
    with pytest.raises(FileNotFoundError):
        store.load("A")


def test_bom_profile_loads(tmp_path):
    folder = tmp_path / "a"
    folder.mkdir()
    (folder / "profile.toml").write_bytes(
        b'\xef\xbb\xbf[identity]\nuser_name = "A"\n')
    assert ProfileStore(tmp_path).load("a").user_name == "A"


def test_identity_not_a_table_is_valueerror(tmp_path):
    folder = tmp_path / "a"
    folder.mkdir()
    (folder / "profile.toml").write_text('identity = "x"\n', encoding="utf-8")
    with pytest.raises(ValueError):
        ProfileStore(tmp_path).load("a")


def test_import_strips_consent_and_onboarded_claims(tmp_path):
    src = tmp_path / "imp.toml"
    src.write_text(
        '[identity]\nuser_name = "Imp"\n[settings]\n'
        'onboarded = true\n'
        '"people.gui_observation_risk_accepted" = true\n'
        '"memory.domain_gmail" = true\n'
        '"files.workspace_roots" = "/etc"\n'
        '"brain.personal_provider" = "gemini"\n'
        '"voice.speed" = 1.5\n', encoding="utf-8")
    prof = ProfileStore(tmp_path / "root").import_profile(src)
    assert prof.settings == {"voice.speed": 1.5}


def test_import_oversized_and_bom(tmp_path):
    big = tmp_path / "big.toml"
    big.write_bytes(b"# pad\n" * 300_000)
    with pytest.raises(ValueError):
        ProfileStore(tmp_path / "r1").import_profile(big)
    bom = tmp_path / "bom.toml"
    bom.write_bytes(b'\xef\xbb\xbf[identity]\nuser_name = "Bom"\n')
    assert ProfileStore(tmp_path / "r2").import_profile(
        bom).user_name == "Bom"


def test_export_refuses_live_profile_and_redacts_values(tmp_path):
    store = ProfileStore(tmp_path / "root")
    p = Profile(user_name="Exporter",
                settings={"voice.voice": "sk-live-1234567890abcdef"})
    store.create(p)
    with pytest.raises(ValueError):
        store.export_profile(
            "Exporter", store.profile_dir("Exporter") / "profile.toml")
    dest = store.export_profile("Exporter", tmp_path / "out.toml")
    assert '"voice.voice" = "[redacted-key]"' in \
        dest.read_text(encoding="utf-8")
    if os.name == "posix":
        assert stat.S_IMODE(dest.stat().st_mode) == 0o600


# ---------------------------------------------------------- registry
def test_migration_never_overrides_explicit_opt_out():
    migrated, _ = migrate_settings({
        "background.dedicated_chrome_enabled": True,
        "browser.allow_dedicated_fallback": False})
    assert migrated["browser.allow_dedicated_fallback"] is False
    assert "browser.chrome_profile_mode" not in migrated


def test_secret_default_not_in_json_schema():
    reg = SettingsRegistry()
    reg.register(SettingSpec("x.key", "str", "placeholder", "d",
                             secret=True))
    assert reg.json_schema()["settings"][0]["default"] is None
    with pytest.raises(ValueError):
        reg.resolve([("x.key", "v")])


# ---------------------------------------------------------- sqlite guard
def test_locked_healthy_db_not_quarantined(tmp_path):
    db = tmp_path / "y.db"
    holder = sqlite3.connect(db)
    holder.execute("create table t(a)")
    holder.commit()
    holder.execute("BEGIN EXCLUSIVE")
    holder.execute("insert into t values(1)")
    try:
        assert quarantine_if_corrupt(db) is None
        assert db.exists()

        def init(conn):
            conn.execute("PRAGMA busy_timeout=100")
            conn.execute("create table if not exists u(b)")
        conn, quarantined, _eff = open_resilient(db, init)
        conn.close()
        assert db.exists()
        assert not list(tmp_path.glob("*.corrupt-*"))
    finally:
        holder.rollback()
        holder.close()


def test_corrupt_db_still_quarantined(tmp_path):
    db = tmp_path / "bad.db"
    db.write_bytes(b"definitely not sqlite, honestly")
    dest = quarantine_if_corrupt(db)
    assert Path(dest).name.startswith("bad.corrupt-")
    assert Path(dest).suffix == ".db" and Path(dest).exists()
    assert not db.exists()


# ---------------------------------------------------------- parsers
def test_bom_and_utf16_exports_sniffed():
    bom = b'\xef\xbb\xbf[{"mapping":{},"id":"c","title":"t"}]'
    assert parse_bytes(bom, "conversations.json").source == "chatgpt"
    wa = "01/02/2024, 10:00 - Sam: hello there friend"
    assert parse_bytes(wa.encode("utf-16"), "chat.txt").source == \
        "whatsapp"


def test_pretty_json_not_shredded_as_jsonl():
    payload = json.dumps(
        {"turns": [{"role": "user",
                    "content": "hello world this is a turn"}]},
        indent=0).encode()
    assert parse_bytes(payload, "x.json").source == "muse"
    jsonl = (b'{"role":"user","content":"hello world one"}\n'
             b'{"role":"user","content":"hello world two"}')
    assert parse_bytes(jsonl, "x.txt").source == "generic"


def test_deep_json_quarantined_not_crash():
    result = parse_bytes(b"[" * 100_000 + b"]" * 100_000, "x.json")
    assert result.source == "unknown"
    assert len(result.quarantined) == 1
    assert result.quarantined[0].startswith(
        "x.json: invalid JSON (RecursionError:")


def test_chatgpt_cycle_and_bad_types():
    conv = {"id": "c", "title": "t", "current_node": "a",
            "mapping": {
                "a": {"parent": "b", "message": {
                    "id": "1", "create_time": "soon",
                    "author": {"role": "user"},
                    "content": {"parts": ["hi there"]}}},
                "b": {"parent": "a", "message": {
                    "id": "2", "author": "nope", "content": "yo"}}}}
    msgs = parse_chatgpt([conv]).conversations[0].messages
    assert [(m.role, m.text, m.ts) for m in msgs] == [
        ("other", "yo", 0.0), ("user", "hi there", 0.0)]


def test_claude_unknown_sender_and_empty_ids():
    result = parse_claude([
        {"name": "a", "chat_messages": [
            {"sender": "system", "content": [
                {"type": "text", "text": "system note here"}]}]},
        {"name": "b", "chat_messages": []}])
    ids = [c.provider_conv_id for c in result.conversations]
    assert ids == ["46a11d537c2d1209", "2e77397e80c6f159"]
    msg = result.conversations[0].messages[0]
    assert msg.role == "other"
    assert msg.memory_bearing is False


def test_gemini_non_dict_json_response():
    result = parse_gemini_activity([{
        "title": "Prompted hello there friend",
        "time": "2024-01-01T00:00:00Z",
        "userInteractions": [{"response": "[1, 2]"}]}])
    assert result.message_count == 1
    assert [(m.role, m.text) for c in result.conversations
            for m in c.messages] == [
        ("user", "hello there friend")]


def test_whatsapp_seconds_left_and_us_dates():
    r = parse_whatsapp_txt(
        "01/02/2024, 10:00:30 - Sam: I left early today\n"
        "01/02/2024, 10:01:00 - Sam: second message here")
    texts = [m.text for m in r.conversations[0].messages]
    assert texts == ["I left early today", "second message here"]
    us = parse_whatsapp_txt(
        "01/13/2024, 10:00 AM - Sam: us format message\n"
        "01/02/2024, 10:01 AM - Sam: jan second here")
    stamps = [m.ts for m in us.conversations[0].messages]
    # Jan 2 before Jan 13, exactly 11 days apart.
    assert stamps[0] - stamps[1] == 11 * 86400 - 60


def test_whatsapp_zip_title_from_filename():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("WhatsApp Chat with Sam.txt",
                   "01/02/2024, 10:00 - Sam: hello there friend\n")
        z.writestr("notes.txt", "attachment")
    result = parse_bytes(buf.getvalue(), "chat.zip")
    assert result.conversations[0].title == "Sam"
    assert result.skipped == [
        "notes.txt: attachment, not imported as text"]


def test_system_role_never_memory_bearing():
    result = parse_bytes(
        b'{"turns":[{"role":"system","content":"remember that '
        b'the code is open"}]}', "manifest.json")
    msg = result.conversations[0].messages[0]
    assert msg.role == "system"
    assert msg.memory_bearing is False


# ---------------------------------------------------------- import store
def _parsed(conv_id, msgs):
    return ParseResult("generic", "fp",
                       [CanonicalConversation(conv_id, "T", msgs)])


def test_failed_import_rolls_back(tmp_path):
    store = MemoryImportStore(tmp_path)
    # Force a failure after the first
    # insert via a message whose text_hash explodes.
    class Boom(CanonicalMessage):
        @property
        def text_hash(self):
            raise RuntimeError("boom")
    bad = _parsed("c1", [
        CanonicalMessage("m0", "user", "first fine message", 1000),
        Boom("m1", "user", "second explodes", 1001)])
    with pytest.raises(RuntimeError):
        store.import_parsed(bad)
    assert store.counts()["messages"] == 0
    store.import_parsed(_parsed("c2", [CanonicalMessage(
        "m2", "user", "later fine message", 2000)]))
    assert store.counts()["messages"] == 1


def test_search_negative_limit_not_unlimited(tmp_path):
    store = MemoryImportStore(tmp_path)
    store.import_parsed(_parsed("c", [
        CanonicalMessage(f"m{i}", "user", f"zebra message {i}",
                         1000 + i) for i in range(5)]))
    assert store.search("zebra", limit=-1) == []
    assert len(store.search("zebra", limit=2)) == 2


# ---------------------------------------------------------- knowledge
def _conv(title="Chat", sender="Sam", text="hello secret plan",
          msg_id="m1"):
    return CanonicalConversation(title.lower(), title, [
        CanonicalMessage(msg_id, "other", text, 1000, sender=sender),
        CanonicalMessage("m2", "other", "hi there friend", 1001,
                         sender="Me")], kind="dm")


def test_forgotten_person_not_resurrected(tmp_path):
    pk = PeopleKnowledge(tmp_path, self_name="Me")
    pk.import_conversation(_conv(), "whatsapp", consent=True)
    pk.forget(person="Sam")
    pk.import_conversation(_conv(), "whatsapp", consent=True)
    names = [p["name"] for p in pk.people()["people"]]
    assert names == ["Me"]


def test_exclude_chat_case_insensitive(tmp_path):
    pk = PeopleKnowledge(tmp_path, self_name="Me")
    pk.import_conversation(_conv(), "whatsapp", consent=True)
    pk.exclude_chat("whatsapp", "chat")
    out = pk.import_conversation(
        _conv(sender="Jo", msg_id="m9"), "whatsapp", consent=True)
    assert out["status"] == "excluded"


def test_told_whom_limit_and_forget_noop(tmp_path):
    pk = PeopleKnowledge(tmp_path, self_name="Me")
    pk.import_conversation(_conv(), "whatsapp", consent=True)
    assert pk.told_whom(limit=0) == []
    assert pk.told_whom(limit=-3) == []
    noop = pk.forget()
    assert noop["deleted"] == 0 and noop["tombstoned"] is False


def test_edited_people_message_updates_claim(tmp_path):
    pk = PeopleKnowledge(tmp_path, self_name="Me")
    pk.import_conversation(_conv(text="the plan is alpha"),
                           "whatsapp", consent=True)
    pk.import_conversation(_conv(text="the plan is beta"),
                           "whatsapp", consent=True)
    claims = [r["claim"] for r in pk.told_whom(person="Sam")
              if r["speaker"] == "Sam"]
    assert claims == ["the plan is beta"]


def test_forget_platform_tombstones_reimport(tmp_path):
    pk = PeopleKnowledge(tmp_path, self_name="Me")
    pk.import_conversation(_conv(), "whatsapp", consent=True)
    pk.forget(platform="whatsapp")
    out = pk.import_conversation(_conv(), "whatsapp", consent=True)
    assert out["imported"] == 0


# ---------------------------------------------------------- observer
def test_observer_caps_and_surface_fail_closed():
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True, changed_chats=["a", "b", "c"],
        caps=ObservationCaps(max_chats_per_run=-1))
    assert plan.allowed is False
    assert plan.refusals == [
        "invalid observation cap: max_chats_per_run"]
    assert plan.steps == []
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True, surface_state="something_new")
    assert plan.allowed is False
    assert plan.refusals == [
        "surface paused: something_new; stop and ask the "
        "user, never retry-loop against a warning"]
    assert plan.steps == []
    plan = plan_observation(
        messaging_enabled=True, learning_enabled=True,
        risk_accepted=True, changed_chats=["A", "a", " B "],
        excluded_chats=["b"])
    chats = [s.get("chat") for s in plan.steps if s.get("chat")]
    assert chats == ["A"]
