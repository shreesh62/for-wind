"""prod-final-a holdouts: production final-output audit.

Reproduced live first (subprocess server, fresh profile):
backup excluded brain.db/router.db as "contents carry a
credential value" with no credentials set, because their
SQLite DDL ("tokens INTEGER", "tokens_out INTEGER",
"token TEXT PRIMARY KEY") tripped contains_secret, so
scheduler jobs/notifications were lost on restore.  And a
corrupt routines.json silently started empty with the next
save overwriting the only copy, unlike every other store.

Synthetic tmp data only; fake values; no PC/network/voice.
"""
from __future__ import annotations

import json
import sqlite3
import zipfile

import pytest

from friday.hardening.core import backup_profile, restore_profile
from friday.human.routines import RoutineStep, RoutineStore
from friday.profile import Profile, ProfileStore
from friday.secrets_text import contains_secret, redact


# ------------------------------------------------- DDL is not a value
@pytest.mark.parametrize("text", [
    "tokens INTEGER",
    "tokens_out BIGINT",
    "tokens_in REAL",
    "token TEXT PRIMARY KEY",
    "session_token TEXT",
    "api_key VARCHAR(64)",
    "password NVARCHAR(128)",
    "secret DECIMAL(10,2)",
    "CREATE TABLE usage (day TEXT, tokens INTEGER DEFAULT 0, "
    "tokens_out INTEGER, token TEXT PRIMARY KEY)",
    "CREATE TABLE t (password VARCHAR(255))",
])
def test_schema_ddl_is_not_a_credential(text):
    assert contains_secret(text) is False
    assert redact(text) == text


@pytest.mark.parametrize("text", [
    "token: abcdefgh12345678",
    "tokens 12345678",
    "tokens_out=12345",
    "token_out abcdefgh1234",
    "my password is hunter2secret",
    "password varchar(hunter2)",
    "api_key = abcdefgh12345678",
])
def test_real_values_still_secret_after_ddl_fix(text):
    assert contains_secret(text) is True


def test_backup_keeps_scheduler_and_router_dbs(tmp_path):
    store = ProfileStore(tmp_path / "root")
    store.create(Profile(user_name="Backer"))
    folder = store.profile_dir("Backer")
    brain = sqlite3.connect(folder / "brain.db")
    brain.execute(
        "CREATE TABLE quota_usage (day TEXT, provider TEXT, "
        "requests INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0, "
        "PRIMARY KEY(day, provider))")
    brain.execute(
        "CREATE TABLE jobs (id TEXT, goal TEXT, status TEXT)")
    brain.execute("INSERT INTO jobs VALUES ('j1','briefing','active')")
    brain.commit()
    brain.close()
    router = sqlite3.connect(folder / "router.db")
    router.execute(
        "CREATE TABLE router_usage (ts REAL, ok INTEGER, "
        "counted INTEGER, tokens_in INTEGER, "
        "tokens_out INTEGER)")
    router.commit()
    router.close()

    dest = tmp_path / "backup.zip"
    result = backup_profile(folder, dest)
    with zipfile.ZipFile(dest) as zf:
        names = set(zf.namelist())
    assert "brain.db" in names
    assert "router.db" in names
    excluded = {e["path"] for e in result["excluded"]}
    assert "brain.db" not in excluded
    assert "router.db" not in excluded

    out = restore_profile(dest, tmp_path / "fresh")
    restored = tmp_path / "fresh" / out["folder"] / "brain.db"
    conn = sqlite3.connect(f"file:{restored}?mode=ro", uri=True)
    try:
        assert conn.execute(
            "SELECT goal FROM jobs").fetchall() == [("briefing",)]
    finally:
        conn.close()


def test_backup_still_excludes_db_carrying_real_secret(tmp_path):
    store = ProfileStore(tmp_path / "root")
    store.create(Profile(user_name="Leaker"))
    folder = store.profile_dir("Leaker")
    conn = sqlite3.connect(folder / "brain.db")
    conn.execute("CREATE TABLE notes (body TEXT)")
    conn.execute("INSERT INTO notes VALUES (?)",
                 ("the token: abcdefgh12345678",))
    conn.commit()
    conn.close()
    dest = tmp_path / "backup.zip"
    result = backup_profile(folder, dest)
    with zipfile.ZipFile(dest) as zf:
        assert "brain.db" not in zf.namelist()
    assert "brain.db" in {e["path"] for e in result["excluded"]}


# ------------------------------------------- corrupt routines store
def _record(store, goal="open calendar app"):
    return store.record(
        goal, "files",
        [RoutineStep(action="open", target="calendar")])


@pytest.mark.parametrize("payload", ["{not json", '["x"]', '"x"', ""])
def test_corrupt_routines_quarantined_not_overwritten(
        tmp_path, payload):
    (tmp_path / "routines.json").write_text(
        payload, encoding="utf-8")
    store = RoutineStore(tmp_path)
    assert store.list() == []
    assert "corrupt" in store.load_error
    assert store.quarantined
    kept = tmp_path / store.quarantined
    assert kept.read_text(encoding="utf-8") == payload
    # Recovery: new routines save to a fresh file, the
    # quarantined copy survives, and a reload sees them.
    _record(store)
    assert kept.read_text(encoding="utf-8") == payload
    assert [r.goal_key for r in RoutineStore(tmp_path).list()] == [
        "open calendar app"]


def test_mixed_routines_salvage_is_reported(tmp_path):
    store = RoutineStore(tmp_path)
    _record(store, "open notes app")
    raw = json.loads(
        (tmp_path / "routines.json").read_text(encoding="utf-8"))
    raw["broken entry"] = {"nope": 1}
    (tmp_path / "routines.json").write_text(
        json.dumps(raw), encoding="utf-8")
    reloaded = RoutineStore(tmp_path)
    assert [r.goal_key for r in reloaded.list()] == [
        "open notes app"]
    assert "dropped" in reloaded.load_error
    assert reloaded.quarantined == ""


def test_routines_quarantine_failure_refuses_overwrite(
        tmp_path, monkeypatch):
    (tmp_path / "routines.json").write_text(
        "{not json", encoding="utf-8")

    def _boom(src, dst):
        raise OSError("sharing violation")

    monkeypatch.setattr(
        "friday.atomic_io.replace_atomic", _boom)
    store = RoutineStore(tmp_path)
    assert "refusing to overwrite" in store.load_error
    with pytest.raises(OSError):
        _record(store)
    # The corrupt file is still exactly as found.
    assert (tmp_path / "routines.json").read_text(
        encoding="utf-8") == "{not json"


def test_clean_routines_have_no_load_error(tmp_path):
    store = RoutineStore(tmp_path)
    assert store.load_error == ""
    _record(store)
    assert RoutineStore(tmp_path).load_error == ""
