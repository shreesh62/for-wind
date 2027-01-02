"""prod27-a holdouts: boot/scheduler/memory/offline audit.

Next ring after prod26 (BOM-less UTF-32, surrogates),
reproduced on af1bf65a first:
(1) profile.toml with lone-CR or mixed line endings read
    as corrupt (tomllib accepts only LF/CRLF) while every
    JSON/JSONL state file tolerated all three endings:
    boot quarantined/reset a valid profile, and doctor
    additionally read it as plain UTF-8, so even the
    UTF-16 profile the panel salvages read corrupt there.
(2) routines.json was the one state loader still parsing
    duplicate JSON keys last-wins silently: a merge/
    restore duplicate could resurrect an invalidated
    routine or swap its steps with no notice. The chain
    head anchor had the same hole for count/head pairs.
(3) TaskLedger/AuditTrail record() appended onto a
    duplicated/forked/swapped chain and reported success
    whenever the head anchor was absent (restored chain
    file only) or named a prefix before the damage,
    leaving verify() False forever.

Plus unseen restart shapes: CR/mixed endings across
toast/credentials/inbox/memory/event log, torn last
lines, duplicate rows, scheduler clock skew and
hard-kill attempt journal, real panel+kernel offline
boot exactly-once.

Synthetic tmp data only; voice off, no PC, no sends,
no secrets.
"""
from __future__ import annotations

import json

import pytest


@pytest.fixture(autouse=True)
def _local_env(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_NO_SURFACE", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("REMOTE_API_KEY", raising=False)


def _endings(raw: bytes, kind: str) -> bytes:
    text = raw.decode()
    if kind == "crlf":
        return text.replace("\n", "\r\n").encode()
    if kind == "cr":
        return text.replace("\n", "\r").encode()
    out = []
    for i, ch in enumerate(text):
        if ch == "\n":
            out.append(("\r\n", "\r", "\n")[i % 3])
        else:
            out.append(ch)
    return "".join(out).encode()


def _saved_profile(tmp_path, kind="lf"):
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / kind
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    toml = store.profile_dir("Hal") / "profile.toml"
    if kind != "lf":
        toml.write_bytes(_endings(toml.read_bytes(), kind))
    return root, toml


@pytest.mark.parametrize("kind", ["crlf", "cr", "mixed"])
def test_profile_any_line_endings_load(tmp_path, kind):
    from friday.profile.store import ProfileStore
    root, _toml = _saved_profile(tmp_path, kind)
    for _boot in (1, 2):
        loaded = ProfileStore(root).load("Hal")
        assert loaded.user_name == "Hal"
        assert loaded.autonomy_preset == "limitless"


def test_profile_utf16_cr_endings_load_and_import(tmp_path):
    from friday.profile.store import ProfileStore
    root, toml = _saved_profile(tmp_path, "cr")
    toml.write_bytes(
        toml.read_bytes().decode().encode("utf-16"))
    assert ProfileStore(root).load("Hal").user_name == "Hal"
    # Import path shares the salvage; authority still
    # downgraded exactly as a plain import.
    src = tmp_path / "import.toml"
    src.write_bytes(_endings(toml.read_bytes()
                             .decode("utf-16").encode(), "mixed"))
    imported = ProfileStore(
        tmp_path / "fresh").import_profile(src)
    assert imported.user_name == "Hal"
    assert imported.autonomy_preset != "limitless"


def test_toml_cr_salvage_keeps_string_semantics():
    from friday.bounded_io import loads_state_toml
    data = loads_state_toml(
        b'[identity]\ruser_name = "Hal"\r'
        b'note = "a\\rb"\r'
        b'multi = """one\rtwo\r\nthree"""\r')
    assert data["identity"]["user_name"] == "Hal"
    assert data["identity"]["note"] == "a\rb"  # escaped CR kept
    assert data["identity"]["multi"] == "one\ntwo\nthree"
    # A literal CR inside a single-line string was invalid
    # TOML before and stays invalid, not silently joined.
    with pytest.raises(Exception):
        loads_state_toml(b'x = "a\rb"\r')
    with pytest.raises(Exception):
        loads_state_toml(b"[identity]\ruser_name = \"Ha")


@pytest.mark.parametrize("kind", ["cr", "mixed", "utf16-cr"])
def test_doctor_and_backup_see_salvaged_profile(tmp_path, kind):
    from friday.hardening.core import _stripped_profile_toml
    from friday.hardening.doctor import _profile_facts
    root, toml = _saved_profile(
        tmp_path, "cr" if kind == "utf16-cr" else kind)
    if kind == "utf16-cr":
        toml.write_bytes(
            toml.read_bytes().decode().encode("utf-16"))
    facts = _profile_facts(toml.parent)
    assert facts.get("toggles"), facts
    assert not [n for n in facts.get(
        "install", {}).get("degraded_notices", [])
        if "profile.toml" in n], facts
    stripped, name = _stripped_profile_toml(toml.parent)
    assert name == "Hal" and stripped


def _routine_store_with_two(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    store = RoutineStore(tmp_path)
    store.record("open mail", "browser",
                 [RoutineStep(action="click", target="inbox")])
    store.record("open news", "browser",
                 [RoutineStep(action="click", target="news")])
    return store


def test_routines_duplicate_keys_drop_only_poisoned(tmp_path):
    from friday.human.routines import RoutineStore
    store = _routine_store_with_two(tmp_path / "seed")
    data = json.loads(store.path.read_bytes())
    mail = json.dumps(data["open mail"])
    # Resurrection shape: invalidated first, duplicate
    # "valid":true last -- last-wins replayed it silently.
    poisoned = mail[:-1] + ', "valid": true}'
    poisoned = poisoned.replace('"valid": true',
                                '"valid": false', 1)
    text = ('{"open mail": ' + poisoned
            + ', "open news": ' + json.dumps(data["open news"])
            + '}')
    folder = tmp_path / "dup-inner"
    folder.mkdir()
    (folder / "routines.json").write_text(text, encoding="utf-8")
    loaded = RoutineStore(folder)
    assert [r.goal_key for r in loaded.list()] == ["open news"]
    assert "1 corrupt routine entry was dropped" \
        in loaded.load_error
    # Top-level duplicate goal key: ambiguous, dropped;
    # the sibling survives and no quarantine happens.
    text = ('{"open mail": ' + mail + ', "open mail": ' + mail
            + ', "open news": ' + json.dumps(data["open news"])
            + '}')
    folder = tmp_path / "dup-top"
    folder.mkdir()
    (folder / "routines.json").write_text(text, encoding="utf-8")
    loaded = RoutineStore(folder)
    assert [r.goal_key for r in loaded.list()] == ["open news"]
    assert loaded.load_error
    assert not list(folder.glob("routines.json.corrupt-*"))
    # Nested duplicate inside a step drops that routine.
    step_dup = mail.replace(
        '"target": "inbox"',
        '"target": "inbox", "target": "elsewhere"')
    assert step_dup != mail
    folder = tmp_path / "dup-step"
    folder.mkdir()
    (folder / "routines.json").write_text(
        '{"open mail": ' + step_dup + '}',
        encoding="utf-8")
    loaded = RoutineStore(folder)
    assert loaded.list() == [] and loaded.load_error


def test_routines_cr_endings_and_clean_resave(tmp_path):
    from friday.human.routines import RoutineStep, RoutineStore
    store = _routine_store_with_two(tmp_path)
    store.path.write_bytes(
        _endings(store.path.read_bytes(), "mixed"))
    loaded = RoutineStore(tmp_path)
    assert len(loaded.list()) == 2 and not loaded.load_error
    loaded.record("open maps", "browser",
                  [RoutineStep(action="click", target="maps")])
    again = RoutineStore(tmp_path)
    assert len(again.list()) == 3 and not again.load_error


def _ledger_with(tmp_path, rows=3):
    from friday.mechanisms import TaskLedger
    path = tmp_path / "ledger.jsonl"
    ledger = TaskLedger(path)
    for i in range(rows):
        ledger.record(f"t{i}", "done", f"row {i}")
    return path, ledger


def _audit_with(tmp_path, rows=3):
    from friday.repair.core import AuditTrail
    path = tmp_path / "audit.jsonl"
    trail = AuditTrail(path)
    for i in range(rows):
        trail.record(f"event-{i}")
    return path, trail


def _lines(path):
    return path.read_bytes().splitlines(keepends=True)


@pytest.mark.parametrize("shape", [
    "dup-tail-no-anchor", "dup-middle-anchor-prefix",
    "swapped-anchor-prefix", "tampered-middle"])
def test_ledger_broken_chain_append_refuses_kept(tmp_path, shape):
    from friday.mechanisms import TaskLedger
    path, _ledger = _ledger_with(tmp_path)
    lines = _lines(path)
    anchor = tmp_path / "ledger.jsonl.head.json"
    if shape == "dup-tail-no-anchor":
        path.write_bytes(b"".join(lines + lines[-1:]))
        anchor.unlink()
    elif shape == "dup-middle-anchor-prefix":
        path.write_bytes(b"".join(
            lines[:2] + lines[1:2] + lines[2:]))
        # Anchor rewound to the prefix before the damage
        # (crash-before-anchor-update shape).
        head = json.loads(lines[0])["hash"]
        from friday.atomic_io import write_chain_anchor
        write_chain_anchor(path, 1, head)
    elif shape == "swapped-anchor-prefix":
        path.write_bytes(b"".join(
            [lines[0], lines[2], lines[1]]))
        from friday.atomic_io import write_chain_anchor
        write_chain_anchor(
            path, 1, json.loads(lines[0])["hash"])
    else:
        row = json.loads(lines[1])
        row["detail"] = "tampered"
        lines[1] = (json.dumps(row) + "\n").encode()
        path.write_bytes(b"".join(lines))
        from friday.atomic_io import write_chain_anchor
        write_chain_anchor(
            path, 1, json.loads(lines[0])["hash"])
    before = path.read_bytes()
    ledger = TaskLedger(path)
    assert ledger.verify() is False
    with pytest.raises(ValueError):
        ledger.record("after", "done", "must not land")
    assert path.read_bytes() == before


@pytest.mark.parametrize("shape", [
    "dup-tail-no-anchor", "swapped-anchor-prefix",
    "tampered-middle"])
def test_audit_broken_chain_append_refuses_kept(tmp_path, shape):
    from friday.repair.core import AuditTrail
    path, _trail = _audit_with(tmp_path)
    lines = _lines(path)
    anchor = tmp_path / "audit.jsonl.head.json"
    if shape == "dup-tail-no-anchor":
        path.write_bytes(b"".join(lines + lines[-1:]))
        anchor.unlink()
    elif shape == "swapped-anchor-prefix":
        path.write_bytes(b"".join(
            [lines[0], lines[2], lines[1]]))
        from friday.atomic_io import write_chain_anchor
        write_chain_anchor(
            path, 1, json.loads(lines[0])["hash"])
    else:
        row = json.loads(lines[1])
        row["event"] = "tampered"
        lines[1] = (json.dumps(row) + "\n").encode()
        path.write_bytes(b"".join(lines))
        from friday.atomic_io import write_chain_anchor
        write_chain_anchor(
            path, 1, json.loads(lines[0])["hash"])
    before = path.read_bytes()
    trail = AuditTrail(path)
    assert trail.verify() is False
    with pytest.raises(ValueError):
        trail.record("after")
    assert path.read_bytes() == before


def test_chain_anchor_duplicate_keys_refused(tmp_path):
    from friday.atomic_io import read_chain_anchor
    from friday.mechanisms import TaskLedger
    path, _ledger = _ledger_with(tmp_path, rows=1)
    head = json.loads(_lines(path)[0])["hash"]
    anchor = tmp_path / "ledger.jsonl.head.json"
    # Two count/head pairs: last-wins blessed count 1
    # while the first pair named a different chain.
    anchor.write_text(
        '{"count": 99, "head": "deadbeef", '
        f'"count": 1, "head": "{head}"}}',
        encoding="utf-8")
    assert read_chain_anchor(path) is False
    before = path.read_bytes()
    with pytest.raises(ValueError):
        TaskLedger(path).record("after", "done", "x")
    assert path.read_bytes() == before


@pytest.mark.parametrize("kind", ["crlf", "cr", "mixed"])
def test_chains_any_endings_append_and_verify(tmp_path, kind):
    from friday.mechanisms import TaskLedger
    from friday.repair.core import AuditTrail
    path, _ledger = _ledger_with(tmp_path / "l")
    path.write_bytes(_endings(path.read_bytes(), kind))
    ledger = TaskLedger(path)
    ledger.record("after", "done", "endings")
    assert ledger.verify() is True
    path, _trail = _audit_with(tmp_path / "a")
    path.write_bytes(_endings(path.read_bytes(), kind))
    trail = AuditTrail(path)
    trail.record("after")
    assert trail.verify() is True


def test_chain_prefix_anchor_and_torn_tail_still_heal(tmp_path):
    # Crash after append, before anchor update: anchor
    # names a true prefix of an intact chain -- appends
    # must keep working (exactly-once, no refusal).
    from friday.atomic_io import write_chain_anchor
    from friday.mechanisms import TaskLedger
    path, _ledger = _ledger_with(tmp_path)
    lines = _lines(path)
    write_chain_anchor(path, 2, json.loads(lines[1])["hash"])
    ledger = TaskLedger(path)
    ledger.record("after", "done", "prefix anchor")
    assert ledger.verify() is True
    # Torn final line (hard kill mid-append) truncates
    # back to the committed chain and appends land.
    with open(path, "ab") as fh:
        fh.write(b'{"task": "torn", "sta')
    ledger = TaskLedger(path)
    ledger.record("after-torn", "done", "healed")
    assert ledger.verify() is True


def test_event_log_cr_torn_and_duplicate_rows(tmp_path):
    from friday.events.event import Event
    from friday.events.store import EventStore

    def ev(eid, logical, goal="hi"):
        return Event(id=eid, logical_time=logical,
                     wall_time=1700000000.0 + logical,
                     event_type="goal_submitted",
                     source="test", payload={"goal": goal})

    path = tmp_path / "events.jsonl"
    store = EventStore(str(path))
    store.append(ev("e1", 1))
    store.append(ev("e2", 2))
    raw = _endings(path.read_bytes(), "cr")
    # Duplicate id with a different payload (retried
    # append after hard kill) plus a torn last line.
    dup = json.dumps(ev("e1", 1, "other").to_dict(),
                     sort_keys=True).encode() + b"\r"
    path.write_bytes(raw + dup + b'{"id": "e9", "log')
    store = EventStore(str(path))
    replayed = list(store.replay())
    assert [e.id for e in replayed] == ["e1", "e2"]
    assert replayed[0].payload["goal"] == "hi"  # first wins
    assert store.last_replay_skipped == 2
    store.append(ev("e3", 3))
    store = EventStore(str(path))
    assert [e.id for e in store.replay()] == ["e1", "e2", "e3"]


def test_scheduler_clock_skew_and_hard_kill_exactly_once(
        tmp_path):
    import sqlite3

    from friday.brain.scheduler import Job, Scheduler
    from friday.profile import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(
        user_name="T", autonomy_preset="limitless"))
    now = [1700000000.0]
    ran = []

    def mk(folder):
        return Scheduler(
            folder, gate,
            runner=lambda job: ran.append(job.goal)
            or {"status": "done"},
            clock=lambda: now[0])

    # Interval: clock jumps back past last_run, then
    # forward again -- one run per occurrence, never two.
    sched = mk(tmp_path / "iv")
    sched.create(Job(goal="every", kind="interval",
                     interval_seconds=3600))
    sched.close()
    now[0] += 3700
    sched = mk(tmp_path / "iv")
    assert len(sched.run_due(now[0])) == 1
    sched.close()
    now[0] -= 7200
    sched = mk(tmp_path / "iv")
    assert sched.run_due(now[0]) == []
    sched.close()
    now[0] += 7200 + 3700
    sched = mk(tmp_path / "iv")
    assert len(sched.run_due(now[0])) == 1
    sched.close()
    assert ran == ["every", "every"]

    # Hard kill after attempt-started: lease expiry
    # resolves landed-unknown, the side effect is not
    # duplicated on restart.
    now[0] = 1700000000.0
    ran.clear()
    sched = mk(tmp_path / "kill")
    job = sched.create(Job(goal="once job", kind="once",
                           run_at=now[0] + 60))
    sched.close()
    con = sqlite3.connect(tmp_path / "kill" / "brain.db")
    next_run = con.execute(
        "SELECT next_run FROM jobs WHERE id=?",
        (job.id,)).fetchone()[0]
    con.execute(
        "UPDATE jobs SET claim_token='tok', claim_until=?, "
        "attempt_key=?",
        (now[0] + 30, f"{next_run!r}|"))
    con.commit()
    con.close()
    now[0] += 3600
    sched = mk(tmp_path / "kill")
    out = sched.run_due(now[0])
    sched.close()
    assert ran == []
    assert out and out[0]["status"] != "done"


def test_credential_lockout_clock_back_capped(tmp_path):
    from friday.profile.credentials import (
        LOCKOUT_MAX_SECONDS, CredentialBroker, InMemoryBackend)
    from friday.profile.model import Profile
    now = [1700000000.0]
    broker = CredentialBroker(
        Profile(user_name="Hal", autonomy_preset="limitless"),
        backend=InMemoryBackend(), clock=lambda: now[0])
    broker.attach_index(tmp_path / "index.json")
    handle = broker.store(
        "example.com", "user@example.com",
        "synthetic-value-123", origin="https://example.com")
    for _ in range(3):
        broker.record_auth_result(handle, False)
    assert broker.locked_seconds(handle) > 0
    now[0] -= 86400  # clock corrected backwards a day
    assert broker.locked_seconds(handle) \
        <= LOCKOUT_MAX_SECONDS
    # CR endings in the index load the same handles.
    index = tmp_path / "index.json"
    index.write_bytes(_endings(
        json.dumps(json.loads(index.read_bytes()),
                   indent=1).encode(), "cr"))
    broker2 = CredentialBroker(
        Profile(user_name="Hal", autonomy_preset="limitless"),
        backend=InMemoryBackend(), clock=lambda: now[0])
    broker2.attach_index(index)
    assert len(broker2.handles()) == 1
    assert broker2.last_error == ""


def test_real_panel_kernel_boot_cr_state_offline(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.api.server import _build_kernel
    from friday.profile.model import Profile
    from friday.profile.store import ProfileStore
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.save(Profile(user_name="Hal",
                       autonomy_preset="limitless"))
    folder = store.profile_dir("Hal")
    panel = PanelState(store=ProfileStore(root))
    assert panel.persist_inbox() is True
    panel.close()
    # Editor restore: every text state file comes back
    # with CR or mixed endings at once.
    for name, kind in (("profile.toml", "cr"),
                       ("approvals-tasks.json", "mixed"),
                       ("routines.json", "cr")):
        target = folder / name
        if target.is_file():
            target.write_bytes(
                _endings(target.read_bytes(), kind))
    toast = folder / "deferred-toasts.json"
    toast.write_bytes(_endings(json.dumps({
        "version": 1, "entries": [["t", "b"]],
        "overflow": 0, "overflow_keys": [],
        "overflow_saturated": False}, indent=1).encode(), "cr"))
    for _boot in (1, 2):
        panel = PanelState(store=ProfileStore(root))
        kernel = None
        try:
            kernel = _build_kernel(panel, panel.memory)
            assert kernel.health()["status"] == "ok", \
                kernel.health()
            assert panel.profile.user_name == "Hal"
            assert not [n for n in panel.degraded_notices
                        if "profile.toml" in n
                        or "inbox" in n], \
                panel.degraded_notices
            json.dumps(panel.doctor_view(),
                       ensure_ascii=False).encode("utf-8")
            kernel.submit_goal("after cr restore")
        finally:
            if kernel is not None:
                kernel.shutdown()
            panel.close()
    assert not list(folder.glob("profile.toml.corrupt-*"))
    assert not list(folder.glob("approvals-tasks.json.corrupt-*"))


def test_offline_honest_cr_state_standing():
    from friday.bounded_io import loads_state_toml
    from friday.hardening.doctor import doctor_report
    assert loads_state_toml(
        b"[identity]\ruser_name = \"Hal\"\r"
    )["identity"]["user_name"] == "Hal"
    report = doctor_report(
        local_model=False,
        install={"kind": "source", "profile_writable": True,
                 "degraded_notices": []})
    json.dumps(report, ensure_ascii=False).encode("utf-8")
    checks = {c["name"]: c for c in report["checks"]}
    assert "offline" in \
        checks["offline_drill"]["detail"].lower()
