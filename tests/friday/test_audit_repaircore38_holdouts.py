"""audit-repaircore38 holdouts: smallest-residual continuation.

Each test pins a defect confirmed on base 851eeb9 (fixes37):
secret leakage variants, repair gate/backup/restore partials,
events tamper/replay, corrupt-state fabricated success.
Fakes/tmp only; no network/PC/browser.
"""
import hashlib
import json
import sqlite3
import zipfile

import pytest


# ---------------------------------------------------------- secrets
@pytest.mark.parametrize("text,needle", [
    ('Authorization: Digest username="admin", '
     'response="abcdef1234567890"', "abcdef1234567890"),
    ("Authorization: Negotiate YIIabcdef1234567890",
     "YIIabcdef1234567890"),
    ("Set-Cookie: session=abc123secret; HttpOnly", "abc123secret"),
    ("cookies: session=abc123; other=def456secret", "def456secret"),
    ("X-Session-Id: abcdef1234567890", "abcdef1234567890"),
    ("secret_key_base=abcdef1234567890", "abcdef1234567890"),
    ("backup code: abcd-efgh-ijkl", "abcd-efgh-ijkl"),
    ("otpauth://totp/Example:admin?secret=JBSWY3DPEHPK3PXP"
     "&issuer=Example", "JBSWY3DPEHPK3PXP"),
    ("redis://:password123@127.0.0.1:6379/0", "password123"),
    ("glpat-1234567890abcdefghij", "glpat-1234567890abcdefghij"),
    ("npm_1234567890abcdefghijklmnopqrstuvwx",
     "npm_1234567890abcdefghijklmnopqrstuvwx"),
    ("curl -u admin:secretpassword https://example.com",
     "secretpassword"),
    ("sshpass -p mysecretpassword ssh user@host",
     "mysecretpassword"),
    ("PGPASSWORD=secretpassword psql", "secretpassword"),
    ("connect.sid=s%3Aabcdef1234567890.signature",
     "abcdef1234567890"),
    ("https://example.com/?code=4/0AfJohXn1234567890abcdef",
     "0AfJohXn1234567890abcdef"),
])
def test_secret_variants_redacted(text, needle):
    from friday.secrets_text import contains_secret, redact
    assert contains_secret(text) is True
    assert needle not in redact(text)


def test_pem_pgp_and_ssh2_bodies_redacted():
    from friday.secrets_text import redact
    for block in (
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "lQOYBabcdefbody\n"
            "-----END PGP PRIVATE KEY BLOCK-----",
            "-----BEGIN SSH2 ENCRYPTED PRIVATE KEY-----\n"
            "abcdefbody\n"
            "-----END SSH2 ENCRYPTED PRIVATE KEY-----"):
        assert "abcdefbody" not in redact(block)


def test_mnemonic_phrase_fully_redacted():
    from friday.secrets_text import redact
    out = redact("mnemonic: abandon ability able about above "
                 "absent absorb abstract absurd abuse access "
                 "accident")
    assert "abandon" not in out and "accident" not in out


def test_secret_obj_keys_signature_cookie_pgpassword():
    from friday.secrets_text import redact_obj
    out = redact_obj({"X-Amz-Signature": "abcdef123456",
                      "set-cookie": "session=abc123",
                      "pgpassword": "hunter2secret",
                      "jwt": "eyJhbGciOiJIUzI1NiJ9"})
    assert all(v == "[redacted]" for v in out.values())


def test_benign_secret_prose_still_clean():
    from friday.secrets_text import contains_secret, redact
    for text in ("password field", "cookie policy",
                 "session expired", "token count is 5",
                 "Authorization: required for this page"):
        assert contains_secret(text) is False, text
        assert redact(text) == text


# ---------------------------------------------------------- repair
def test_repair_ci_and_dependency_files_consequential():
    from friday.repair.core import PatchProposal
    for rel in (".github/workflows/ci.yml", "setup.py",
                "requirements-dev.txt", "Dockerfile",
                "friday/kernel/engine.py", "friday/api/server.py"):
        assert PatchProposal({rel: "x"}).is_consequential(), rel


def _pipe(tmp_path, src, **kw):
    from friday.repair.core import RepairPipeline, TestResult
    kw.setdefault("golden_tests", ["tests/test_a.py"])
    kw.setdefault("test_runner",
                  lambda cwd, t: TestResult(1, 0, "1 passed"))
    return RepairPipeline(src, tmp_path / "work", **kw)


def test_repair_rollback_empty_manifest_not_ok(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    pipe = _pipe(tmp_path, src)
    snap = tmp_path / "work" / "snapshots" / "empty1"
    snap.mkdir(parents=True)
    (snap / "manifest.json").write_text("{}", encoding="utf-8")
    assert pipe.rollback("empty1") is False


def test_repair_manifest_json_patch_rolls_back(tmp_path):
    from friday.repair.core import PatchProposal
    src = tmp_path / "src"
    src.mkdir()
    (src / "manifest.json").write_text('{"orig": 1}', encoding="utf-8")
    pipe = _pipe(tmp_path, src)
    out = pipe.repair("err", PatchProposal(
        {"manifest.json": '{"new": 2}'}))
    assert out.status == "promoted"
    assert pipe.rollback(out.snapshot_id) is True
    assert (src / "manifest.json").read_text(encoding="utf-8") == '{"orig": 1}'


def test_repair_audit_flood_does_not_reset_budget(tmp_path):
    from friday.repair.core import PatchProposal
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("x = 1\n", encoding="utf-8")
    pipe = _pipe(tmp_path, src, max_attempts_per_fingerprint=1)
    first = pipe.repair("ValueError: boom",
                        PatchProposal({"a.py": "x = 2\n"}))
    assert first.status == "promoted"
    # Flood the audit tail past the old 5000-entry window.
    with pipe.audit.path.open("a", encoding="utf-8") as fh:
        for i in range(6000):
            fh.write(json.dumps(
                {"event": "filler", "ts": 0, "i": i}) + "\n")
    second = pipe.repair("ValueError: boom",
                         PatchProposal({"a.py": "x = 3\n"}))
    assert second.status in ("budget_exhausted", "loop_detected")
    assert (src / "a.py").read_text(encoding="utf-8") == "x = 2\n"


def test_repair_audit_record_bounds_huge_fields(tmp_path):
    from friday.repair.core import AuditTrail
    trail = AuditTrail(tmp_path / "a.jsonl")
    entry = trail.record("x", blob={"k": ["v" * 100] * 1000})
    assert entry.get("_truncated") is True
    assert trail.verify() is True
    assert len((tmp_path / "a.jsonl").read_text(encoding="utf-8")) < 10000


# ------------------------------------------------- backup / restore
def _zip_backup(path, files):
    manifest = {k: hashlib.sha256(v.encode()).hexdigest()
                for k, v in files.items()}
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr("backup-manifest.json",
                         json.dumps({"files": manifest}))


def test_verify_audit_chain_exact_count(tmp_path):
    from friday.hardening.core import verify_audit_chain
    from friday.repair.core import AuditTrail
    trail = AuditTrail(tmp_path / "a.jsonl")
    for i in range(3):
        trail.record("x", i=i)
    with trail.path.open("a", encoding="utf-8") as fh:
        fh.write("\n")
    result = verify_audit_chain(trail.path)
    # Blank line is not an entry; count is exact, not tail size.
    assert result["entries"] == 3


# ---------------------------------------------------------- doctor
def test_doctor_import_health_missing_accounting_warns():
    from friday.hardening.doctor import doctor_report
    checks = {c["name"]: c for c in doctor_report(
        import_health={"total": 100, "ok": 0, "failed": [],
                       "skipped": []})["checks"]}
    assert checks["import_health"]["status"] == "warn"
    checks = {c["name"]: c for c in doctor_report(
        import_health={"total": 0, "ok": 0, "failed": [],
                       "skipped": []})["checks"]}
    assert checks["import_health"]["status"] == "warn"


def test_doctor_voice_corrupt_row_not_ok():
    from friday.hardening.doctor import doctor_report
    checks = {c["name"]: c for c in doctor_report(
        voice_models=[{"status": "installed", "id": "a",
                       "hash_verified": True},
                      "corrupt"])["checks"]}
    assert checks["voice_models"]["status"] == "warn"


def test_doctor_auth_contradiction_and_offline_corrupt():
    from friday.hardening.doctor import doctor_report
    checks = {c["name"]: c for c in doctor_report(
        bind_host="0.0.0.0", auth_enabled=False,
        auth_mode="key")["checks"]}
    assert checks["auth"]["status"] == "warn"
    checks = {c["name"]: c for c in doctor_report(
        offline_drill_enabled="false")["checks"]}
    assert checks["offline_drill"]["status"] == "warn"


def test_doctor_providers_truncation_named():
    from friday.hardening.doctor import doctor_report
    providers = [{"id": "x", "state": "green"}] + [
        {"id": str(i)} for i in range(150)]
    checks = {c["name"]: c for c in doctor_report(
        providers=providers)["checks"]}
    assert "truncated" in checks["providers"]["detail"]


def test_import_health_env_has_no_secrets(tmp_path, monkeypatch):
    from friday.hardening.import_health import check_import_health
    pkg = tmp_path / "pkg38"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "mod.py").write_text(
        "import os, pathlib\n"
        "pathlib.Path(__file__).with_name('marker.txt').write_text(\n"
        "    'present' if os.environ.get('REPAIRCORE38_SECRET')\n"
        "    else 'absent')\n", encoding="utf-8")
    monkeypatch.setenv("REPAIRCORE38_SECRET", "hunter2secret")
    result = check_import_health(
        modules=["pkg38.mod"], base=tmp_path, timeout_s=30)
    assert result["ok"] == 1
    assert (pkg / "marker.txt").read_text(encoding="utf-8") == "absent"


# ---------------------------------------------------------- events
def test_event_payload_deep_frozen():
    from friday.events.event import Event, make_event
    event = make_event("x.y", "test", 1,
                       {"nested": {"a": 1}, "lst": [1, {"b": 2}]})
    assert event.verify() is True
    with pytest.raises(TypeError):
        event.payload["nested"]["a"] = 9
    with pytest.raises(TypeError):
        event.payload["lst"].append(3)
    assert Event.from_dict(event.to_dict()).verify() is True
    # to_dict is a deep copy: mutating it cannot touch the event.
    data = event.to_dict()
    data["payload"]["nested"]["a"] = 99
    assert event.payload["nested"]["a"] == 1


def test_event_payload_too_deep_refused():
    from friday.events.event import make_event
    deep = current = {}
    for _ in range(40):
        current["n"] = {}
        current = current["n"]
    with pytest.raises(ValueError):
        make_event("x.y", "test", 1, deep)


def test_event_store_replay_eager_and_snapshot(tmp_path):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "e.jsonl"))
    store.append(make_event("x.y", "test", 1, {}))
    with (tmp_path / "e.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("corrupt\n")
    with pytest.raises(ValueError):
        store.replay(from_logical_time="bad")
    iterator = store.replay()
    # Skipped count is known at call time, not first iteration.
    assert store.last_replay_skipped == 1
    store.append(make_event("x.z", "test", 2, {}))
    assert [e.event_type for e in iterator] == ["x.y"]


def test_event_store_append_symlink_refused(tmp_path):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", encoding="utf-8")
    link = tmp_path / "e.jsonl"
    try:
        link.symlink_to(victim)
    except OSError:
        pytest.skip("symlinks unavailable")
    # suite68-a: prod31-a superseded refuse-forever for
    # the kernel event log (ledger shape; audit/toast
    # still fail closed). The symlink is refused as the
    # log and quarantined aside exactly once with a
    # notice; the append lands only in the store's own
    # file and the target is never written through. An
    # unhealable link still refuses typed
    # (test_suite68_fix_a_holdouts).
    store = EventStore(str(link))
    assert "not a regular file" in store.last_recovery
    store.append(make_event("x.y", "test", 1, {}))
    assert victim.read_text(encoding="utf-8") == "keep"
    assert not link.is_symlink()
    assert [e.event_type for e in store.replay()] == ["x.y"]
    assert len(list(tmp_path.glob("e.jsonl.corrupt-*"))) == 1
    assert EventStore(str(link)).last_recovery == ""
    assert len(list(tmp_path.glob("e.jsonl.corrupt-*"))) == 1


def test_event_bus_explicit_failure_not_delivered():
    from friday.events.bus import EventBus
    from friday.events.event import make_event
    bus = EventBus()
    bus.subscribe("x.*", lambda e: False)
    bus.subscribe("x.*", lambda e: {"ok": False})
    bus.subscribe("x.*", lambda e: None)
    assert bus.publish(make_event("x.y", "test", 1, {})) == 1
    assert bus.error_count == 2


# ------------------------------------------- recovery / observability
def test_recovery_payload_corrupt_numbers_sanitised():
    from friday.recovery.engine import (
        FailureClass, RecoveryAlternative, RecoveryLevel,
        RecoveryPlan, RollbackKind)
    plan = RecoveryPlan(
        "g", FailureClass.UNKNOWN, RecoveryLevel.LOCAL,
        RollbackKind.UNDO,
        (RecoveryAlternative(RecoveryLevel.LOCAL, "d", "c",
                             float("nan"), float("inf")),),
        RecoveryAlternative(RecoveryLevel.LOCAL, "d", "c",
                            "secretstring", None),
        True, note="password is hunter2secret")
    payload = plan.to_payload()
    json.dumps(payload, allow_nan=False)  # must be strict JSON
    assert payload["alternatives"][0]["estimated_utility"] == 0.0
    assert payload["chosen"]["estimated_utility"] == 0.0
    assert payload["required_confidence"] == 0.3


def test_recovery_note_redacted_and_attach_once():
    from friday.recovery.engine import RecoveryEngine
    engine = RecoveryEngine()
    plan = engine.recover(
        goal_id="g", requirement="password is hunter2secret",
        evidence=None, reversible=True, competence=1.0)
    assert "hunter2secret" not in plan.note

    class Kernel:
        def __init__(self):
            self.subs = []

        def subscribe(self, event_type, handler):
            self.subs.append(event_type)

    kernel = Kernel()
    engine.attach(kernel)
    engine.attach(kernel)
    assert kernel.subs == ["verification.completed"]


def test_failure_log_attach_once():
    from friday.observability.failure_log import (
        FailureLogSubscriber)

    class Kernel:
        def __init__(self):
            self.subs = []

        def subscribe(self, event_type, handler):
            self.subs.append(event_type)

    kernel = Kernel()
    sub = FailureLogSubscriber()
    sub.attach(kernel)
    sub.attach(kernel)
    assert kernel.subs == ["verification.completed",
                           "recovery.proposed"]


# ------------------------------------------------ core / mechanisms
def test_core_explicit_failure_all_verdicts():
    from friday.core import _explicit_failure
    obj = type("R", (), {"ok": True, "success": False})()
    assert _explicit_failure(obj) is True
    assert _explicit_failure({"status": "failed"}) is True
    assert _explicit_failure({"error": "boom"}) is True
    assert _explicit_failure({"ok": True, "error": None}) is False
    assert _explicit_failure({"ok": True}) is False


def test_mechanisms_stale_ok_false_and_partial_steps():
    from friday.mechanisms import ObserveCache
    cache = ObserveCache()
    cache.observe("goal", "snap one", [{"a": 1}])
    healed = cache.replay(
        "goal", "snap two", execute=lambda s: {"ok": True},
        reobserve=lambda: ("snap two", [{"a": 2}]))
    assert healed["status"] == "self_healed_once"
    stale = cache.replay(
        "goal", "snap three", execute=lambda s: {"ok": True},
        reobserve=lambda: ("snap three", [{"a": 3}]))
    assert stale["status"] == "stale"
    assert stale["ok"] is False
    # Over-cap steps are not cached as a partial routine.
    cache2 = ObserveCache()
    routine = cache2.observe(
        "g", "snap", [{"i": i} for i in range(1005)])
    assert routine.steps == []
    assert cache2.replay(
        "g", "snap", execute=lambda s: {"ok": True})["ok"] is False


def test_mechanisms_fingerprint_tail_and_goal_collision():
    from friday.mechanisms import ObserveCache
    assert ObserveCache.fingerprint("a " * 150000 + "x") != \
        ObserveCache.fingerprint("a " * 150000 + "y")
    cache = ObserveCache()
    goal_a = "g" * 500 + "a"
    goal_b = "g" * 500 + "b"
    cache.observe(goal_a, "snap", [{"a": 1}])
    assert cache.replay(
        goal_b, "snap",
        execute=lambda s: {"ok": True})["status"] == "cache_miss"


def test_task_ledger_blank_tail_keeps_chain(tmp_path):
    from friday.mechanisms import TaskLedger
    ledger = TaskLedger(tmp_path / "led.jsonl")
    ledger.record("t1", "ok")
    with (tmp_path / "led.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("\n")
    entry = ledger.record("t2", "ok")
    assert entry["prev"] != ""
    assert ledger.verify() is True


def test_heartbeat_tick_failure_not_ok_and_redacted():
    from friday.mechanisms import Heartbeat
    beat = Heartbeat(
        lambda: {"status": "error",
                 "detail": "password is hunter2secret"}).beat()
    assert beat["status"] == "error"
    assert "hunter2secret" not in json.dumps(beat)


def test_exact_approval_invalid_amounts_distinct():
    from friday.mechanisms import exact_approval_binding
    assert exact_approval_binding("pay", -1.0, "x") != \
        exact_approval_binding("pay", -2.0, "x")
    assert exact_approval_binding(None, 1.0, "x") != \
        exact_approval_binding("", 1.0, "x")


# ---------------------------------------------- small modules
def test_self_awareness_toggle_off_not_ready():
    from friday.self_awareness import capability_registry

    class Profile:
        assistant_name = "Jarvis"
        user_name = "x"

        def is_enabled(self, toggle):
            return False

    reg = capability_registry(Profile(), [], True, {})
    ready = {c["id"]: c["ready"] for c in reg["capabilities"]}
    assert ready["browser"] is False
    assert ready["desktop"] is False
    assert ready["signin"] is False


def test_exc_note_any_scheme_query_and_bounded():
    from friday.exc_note import exc_note
    note = exc_note(ValueError(
        "failed ftp://host/file?token=abcdef123456789"))
    assert "abcdef123456789" not in note
    big = exc_note(ValueError("x" * 500000))
    assert len(big) <= 300


def test_placeholder_env_refs_and_unicode():
    from friday.placeholder_keys import is_placeholder_key
    for value in ("$API_KEY", "%API_KEY%", "env:API_KEY",
                  "change\u200b-me", "ｃｈａｎｇｅ-me",
                  "password", "admin"):
        assert is_placeholder_key(value) is True, value
    assert is_placeholder_key("test-key-123") is False


def test_sqlite_integrity_error_not_quarantined(tmp_path):
    from friday.sqlite_guard import open_resilient
    db = tmp_path / "s.db"
    conn = sqlite3.connect(db)
    conn.execute("create table t(x unique)")
    conn.execute("insert into t values(1)")
    conn.commit()
    conn.close()

    def init(c):
        c.execute("create table if not exists t(x unique)")
        c.execute("insert into t values(1)")
        c.commit()

    conn, quarantined, _eff = open_resilient(db, init)
    conn.close()
    assert list(tmp_path.glob("s.corrupt-*")) == []
    assert db.exists()


def test_wiring_make_surface_corrupt_settings():
    from friday.wiring import make_surface
    result = make_surface(settings="false", environ="nope",
                          platform="linux")
    assert result.surface is None
    assert result.status["browser"] == "unavailable"


def test_poll_and_stability_outcomes_immutable():
    from friday.polling import PollOutcome
    from friday.stability import StabilityOutcome, StabilityStatus
    outcome = PollOutcome(met=True)
    with pytest.raises(Exception):
        outcome.met = "false"
    stable = StabilityOutcome(status=StabilityStatus.STABLE)
    assert stable.stable is True
    with pytest.raises(Exception):
        stable.status = "stable"
    with pytest.raises(TypeError):
        StabilityOutcome(status="stable")


def test_atomic_mode_setuid_refused(tmp_path):
    from friday.atomic_io import write_text_atomic
    with pytest.raises(ValueError):
        write_text_atomic(tmp_path / "x.txt", "hi", mode=0o4755)


def test_lazy_pyautogui_private_readback():
    from friday._lazy_pyautogui import _LazyPyAutoGUI
    proxy = _LazyPyAutoGUI()
    proxy._custom = 42
    assert proxy._custom == 42
    with pytest.raises(AttributeError):
        proxy._missing_probe
