"""audit-fixes51 repaircore51 holdouts: contradictory verdict
variants, secret-frame shapes, log reverse-frame chunk geometry,
linked/canonical records, backup/restore honesty, approval
binding and corrupt-state unknowns. Fakes/static only."""
import hashlib
import json
import os
import zipfile

import pytest

SECRET = "hunter2secretXYZ"


# ---------------------------------------------------------- verdicts
def _bus_delivered(result):
    from friday.events.bus import EventBus
    from friday.events.event import make_event
    bus = EventBus()
    bus.subscribe("x.*", lambda event: result)
    return bus.publish(make_event("x.y", "test", 1, {}))


@pytest.mark.parametrize("result", [
    {"ok": True, "status": "fail"},
    {"ok": True, "status": "failed: boom"},
    {"ok": True, "status": "unsuccessful"},
    {"ok": True, "verdict": "failed"},
    {"ok": True, "outcome": "failure"},
    {"ok": True, "result": {"ok": False}},
    {"ok": True, "result": {"status": "error"}},
    {"ok": True, "error_count": 2},
    {"ok": True, "failed_count": 1},
    {"ok": True, "failures": ["boom"]},
    {"ok": True, "failed": 1},
    {"ok": True, "timed_out": True},
    {"ok": True, "cancelled": True},
    {"ok": True, "blocked": True},
    {"ok": True, "incomplete": True},
])
def test_bus_contradictory_verdict_variants_not_delivered(result):
    assert _bus_delivered(result) == 0


def test_bus_clean_verdicts_still_delivered():
    assert _bus_delivered({"ok": True, "status": "ok",
                           "error_count": 0, "failures": []}) == 1
    assert _bus_delivered(None) == 1
    assert _bus_delivered({"result": {"ok": True}}) == 1


@pytest.mark.parametrize("result", [
    {"ok": True, "status": "fail"},
    {"ok": True, "error_count": 1},
    {"ok": True, "timed_out": True},
    {"ok": True, "result": {"success": False}},
])
def test_sqlite_init_contradictory_verdict_is_failure(result):
    from friday.sqlite_guard import _init_failed
    assert _init_failed(result) is True
    assert _init_failed({"ok": True, "error_count": 0}) is False


def _recovery_published(payload):
    from friday.events.event import make_event
    from friday.recovery.engine import RecoveryEngine
    engine = RecoveryEngine()
    published = []

    class Kernel:
        def subscribe(self, *_a):
            pass

        def health(self):
            return {"tick": 1}

        def publish_event(self, event):
            published.append(event)
            return 1

    engine.attach(Kernel())
    engine._on_verification(make_event(
        "verification.completed", "test", 1, payload))
    return published


@pytest.mark.parametrize("extra", [
    {"success": False}, {"ok": "false"}, {"verified": 0},
    {"status": "fail"}, {"error_count": 1},
    {"timed_out": True}, {"exit_code": 2},
])
def test_recovery_satisfied_contradiction_still_recovers(extra):
    payload = {"satisfied": True, "goal_id": "g1",
               "requirement": "thing", **extra}
    assert _recovery_published(payload)


def test_recovery_clean_satisfied_skips():
    assert not _recovery_published(
        {"satisfied": True, "goal_id": "g1", "ok": True})


@pytest.mark.parametrize("delivered", [
    -1, {"ok": True, "delivered": 0}, {"success": False},
    {"status": "fail"}, {"error_count": 1},
])
def test_recovery_undelivered_proposal_is_reported(delivered):
    from friday.events.event import make_event
    from friday.recovery.engine import RecoveryEngine
    engine = RecoveryEngine()

    class Kernel:
        def subscribe(self, *_a):
            pass

        def health(self):
            return {"tick": 1}

        def publish_event(self, event):
            return delivered

    engine.attach(Kernel())
    engine._on_verification(make_event(
        "verification.completed", "test", 1,
        {"satisfied": False, "goal_id": "g1",
         "requirement": "thing"}))
    assert "not delivered" in engine.last_error


def test_failure_log_satisfied_contradiction_is_logged():
    from friday.events.event import make_event
    from friday.observability.failure_log import FailureLogSubscriber

    class Logger:
        def __init__(self):
            self.calls = []

        def log(self, *args, **kwargs):
            self.calls.append((args, kwargs))

    logger = Logger()
    sub = FailureLogSubscriber(logger=logger)
    sub._on_event(make_event(
        "verification.completed", "test", 1,
        {"satisfied": True, "success": False,
         "requirement": "thing"}))
    assert sub.records_emitted == 1
    sub._on_event(make_event(
        "verification.completed", "test", 2,
        {"satisfied": True, "ok": True,
         "requirement": "thing"}))
    assert sub.records_emitted == 1


def test_recovery_payload_corrupt_enum_values_withheld():
    from friday.recovery.engine import RecoveryPlan

    class Fake:
        value = f"password: {SECRET}"

    plan = RecoveryPlan(
        goal_id="g", failure_class=Fake(), level=1,
        rollback=Fake(), alternatives=(), chosen=None,
        reversible=True)
    payload = plan.to_payload()
    assert SECRET not in json.dumps(payload)
    assert payload["failure_class"] == "unknown"
    assert payload["rollback"] == "none"


# ---------------------------------------------------------- secrets
@pytest.mark.parametrize("text", [
    f"secret answer is {SECRET}",
    f"security answer: {SECRET}",
    f"pass phrase is {SECRET}",
    f"pass phrase is correct horse {SECRET}",
    f"password is correct horse {SECRET}",
    f"the password for the office wifi router at home is {SECRET}",
    f"password&#58; {SECRET}",
    f"pass&#119;ord: {SECRET}",
    f"password%3A {SECRET}",
])
def test_secret_frame_shapes_redacted(text):
    from friday.secrets_text import contains_secret, redact
    assert SECRET not in redact(text), text
    assert contains_secret(text), text


def test_secret_benign_frames_stay_usable():
    from friday.secrets_text import contains_secret, redact
    for text in ("password is correct",
                 "password manager is installed",
                 "security answer field is required",
                 "pass phrase policy is strict"):
        assert not contains_secret(text), text
        assert redact(text) == text


def test_redact_obj_secret_key_variants():
    from friday.secrets_text import payload_has_secret, redact_obj
    obj = {"security_answer": SECRET, "ssh_key": SECRET,
           "pass_phrase": SECRET, "gpg_key": SECRET,
           "token_count": 3}
    out = redact_obj(obj)
    assert SECRET not in json.dumps(out)
    assert out["token_count"] == 3
    assert payload_has_secret(obj)


def test_log_reverse_frame_across_chunk_boundary():
    from friday.daemon.logs import redact
    # Value+copula+possessive committed before the label when
    # the label sat in the overlap: strong pass alone masks it.
    for pad in (280, 300, 320, 660, 700):
        text = ("x " * (pad // 2)
                + f"{SECRET} is my password"
                + " tail" * 60)
        assert SECRET not in redact(text), pad


def test_log_secret_frames_at_offsets():
    from friday.daemon.logs import redact
    for frame in (f"security answer is {SECRET}",
                  f"pass phrase is {SECRET}",
                  f"pass&#119;ord: {SECRET}"):
        for pad in (0, 300, 700):
            text = "x " * (pad // 2) + frame + " tail" * 60
            assert SECRET not in redact(text), (frame, pad)


# ---------------------------------------------------------- events/store
def test_checkpoint_name_content_time_mismatch_refused(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "events.jsonl"))
    path = store.checkpoint({"a": 1}, 5)
    payload = json.loads(open(path, encoding="utf-8").read())
    payload["logical_time"] = 1
    open(path, "w", encoding="utf-8").write(json.dumps(payload))
    with pytest.raises(ValueError):
        store.load_checkpoint(path)


def test_latest_checkpoint_skips_hardlink(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "events.jsonl"))
    path = store.checkpoint({"a": 1}, 5)
    os.link(path, str(tmp_path / "alias.json"))
    assert store.latest_checkpoint() is None


# ---------------------------------------------------------- sqlite links
def test_sqlite_linked_db_not_followed(tmp_path):
    from friday.sqlite_guard import (
        open_resilient, quarantine_if_corrupt)
    target = tmp_path / "real.db"
    target.write_bytes(b"not sqlite at all, corrupt bytes here")
    link = tmp_path / "link.db"
    link.symlink_to(target)
    assert quarantine_if_corrupt(link) == "unmovable"
    assert target.exists()

    hard = tmp_path / "hard.db"
    os.link(target, hard)
    assert quarantine_if_corrupt(hard) == "unmovable"

    def init(conn):
        conn.execute("CREATE TABLE IF NOT EXISTS t (x)")

    conn, quarantined, effective = open_resilient(link, init)
    try:
        assert quarantined == "unmovable"
        assert effective != link
        assert target.read_bytes().startswith(b"not sqlite")
    finally:
        conn.close()


# ---------------------------------------------------------- backup/restore
def _zip_with_manifest(path, members, manifest_extra=None):
    manifest = {"version": 1, "files": {
        name: hashlib.sha256(data).hexdigest()
        for name, data in members.items()}}
    if manifest_extra:
        manifest.update(manifest_extra)
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
        archive.writestr("backup-manifest.json",
                         json.dumps(manifest))


# ---------------------------------------------------------- repair gate
@pytest.mark.parametrize("rel", [
    "friday/events/bus.py", "friday/recovery/engine.py",
    "friday/observability/failure_log.py",
    "friday/atomic_io.py", "friday/bounded_io.py",
    "scripts/setup.ps1", "run.bat",
])
def test_repair_consequential_surfaces(rel):
    from friday.repair.core import PatchProposal
    proposal = PatchProposal({rel: "x = 1\n"})
    assert proposal.is_consequential(), rel


def test_repair_safe_rel_reserved_device_names():
    from friday.repair.core import _safe_rel
    assert _safe_rel("conin$") is None
    assert _safe_rel("conout$.txt") is None
    assert _safe_rel("friday/module.py") == "friday/module.py"


def test_repair_non_proposal_is_invalid_not_exception(tmp_path):
    from friday.repair.core import RepairPipeline
    source = tmp_path / "src"
    source.mkdir()
    pipe = RepairPipeline(source, tmp_path / "work",
                          golden_tests=["tests/test_x.py"])
    outcome = pipe.repair("boom", {"files": {}})
    assert outcome.status == "invalid_patch"


def test_repair_hardlinked_source_not_copied_or_snapshotted(tmp_path):
    from friday.repair.core import PatchProposal, RepairPipeline
    source = tmp_path / "src"
    (source / "friday").mkdir(parents=True)
    (source / "friday" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text(SECRET, encoding="utf-8")
    os.link(outside, source / "notes.txt")
    seen = {}

    def runner(cwd, targets):
        from friday.repair.core import TestResult
        seen["notes"] = (cwd / "notes.txt").exists()
        return TestResult(1, 0, "1 passed")

    pipe = RepairPipeline(
        source, tmp_path / "work",
        golden_tests=["tests/test_x.py"], test_runner=runner)
    outcome = pipe.repair(
        "ValueError: boom",
        PatchProposal({"friday/mod.py": "x = 2\n"}))
    assert outcome.status == "promoted"
    assert seen["notes"] is False

    # Snapshotting a hardlinked patched file refuses: its
    # bytes alias a file outside the source tree.
    pipe2 = RepairPipeline(
        source, tmp_path / "work2",
        golden_tests=["tests/test_x.py"], test_runner=runner)
    outcome2 = pipe2.repair(
        "ValueError: other",
        PatchProposal({"notes.txt": "changed\n"}))
    assert outcome2.status != "promoted"
    assert outside.read_text(encoding="utf-8") == SECRET


def test_repair_sandbox_ignore_credential_names():
    from friday.repair.core import _IGNORE
    names = ["security_answer.txt", "mnemonic.json",
             "oauth.json", "vault.yaml", "sessionid.json",
             "cookie_jar.json", "passphrase.json",
             "backup_codes.json", "mod.py"]
    ignored = _IGNORE("/src", names)
    assert "mod.py" not in ignored
    assert set(names[:-1]) <= ignored


# ---------------------------------------------------------- doctor
def _doctor_check(name, **kwargs):
    from friday.hardening.doctor import doctor_report
    facts = dict(
        bind_host="127.0.0.1", auth_enabled=True,
        toggles={}, audit_path=None,
        abilities={"rejected": {"x": "y"}},
        background=[{"feasible": False}],
        install={"kind": "source", "profile_writable": True})
    facts.update(kwargs)
    report = doctor_report(**facts)
    return next(c for c in report["checks"]
                if c["name"] == name)


def test_doctor_downloads_contradictions_warn():
    assert _doctor_check(
        "downloads",
        downloads={"status": "done", "percent": 100,
                   "error_count": 1})["status"] == "warn"
    assert _doctor_check(
        "downloads",
        downloads={"status": "done", "percent": 100,
                   "bytes_downloaded": 5,
                   "total_bytes": 10})["status"] == "warn"
    assert _doctor_check(
        "downloads",
        downloads={"status": "done", "percent": 100,
                   "checksum_verified": False})["status"] == "warn"
    assert _doctor_check(
        "downloads",
        downloads={"status": "running", "percent": 150,
                   "error": "boom"})["status"] == "warn"
    assert _doctor_check(
        "downloads",
        downloads={"status": "done", "percent": 100,
                   "bytes_downloaded": 10, "total_bytes": 10,
                   "checksum_verified": True})["status"] == "ok"


def test_doctor_voice_hash_unverified_warns():
    check = _doctor_check(
        "voice_models",
        voice_models=[{"id": "m", "status": "installed",
                       "bytes_present": 10, "total_bytes": 10,
                       "checksum_failed": True}])
    assert check["status"] == "warn"
    # hash_verified=False alone = not hashed this pass.
    check = _doctor_check(
        "voice_models",
        voice_models=[{"id": "m", "status": "installed",
                       "bytes_present": 10, "total_bytes": 10,
                       "hash_verified": False}])
    assert check["status"] == "ok"


def test_doctor_import_health_corrupt_skipped_warns():
    check = _doctor_check(
        "import_health",
        import_health={"total": 2, "ok": 1, "failed": [],
                       "skipped": ["junk"]})
    assert check["status"] == "warn"


def test_doctor_background_corrupt_rows_warn():
    check = _doctor_check(
        "background_capabilities",
        background=[{"feasible": "maybe"}, {"name": "x"}])
    assert check["status"] == "warn"
