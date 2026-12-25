"""audit-fixes41 repaircore holdouts: strict verdicts, canonical
events, secret-key variants, doctor/backup/repair honesty."""
import json

import pytest


# ---------------------------------------------------------- core / bus
@pytest.mark.parametrize("raw", [
    {"verified": False}, {"verified": "yes"}, {"approved": 1},
    {"completed": False}, {"succeeded": "true"}, {"done": 0},
    {"status": "timeout"}, {"status": "cancelled"},
    {"status": "denied"}, {"status": "partial"},
    {"errors": ["boom"]}, {"error": {"message": "boom"}},
    {"ok": True, "verified": False},
])
def test_core_explicit_failure_widened(raw):
    from friday.core import _explicit_failure
    assert _explicit_failure(raw) is True


def test_core_explicit_failure_benign_still_clean():
    from friday.core import _explicit_failure
    assert _explicit_failure({"ok": True, "verified": True,
                              "errors": [], "error": None}) is False
    assert _explicit_failure({"status": "done"}) is False
    assert _explicit_failure(None) is False


def test_bus_verified_false_not_delivered():
    from friday.events.bus import EventBus
    from friday.events.event import make_event
    bus = EventBus()
    bus.subscribe("*", lambda e: {"verified": False})
    bus.subscribe("*", lambda e: {"status": "timeout"})
    bus.subscribe("*", lambda e: {"ok": True})
    assert bus.publish(make_event("x.y", "s", 1)) == 1
    assert bus.error_count == 2


def test_execute_with_repair_repair_fn_failure_no_retry():
    from friday.actions.result import ActionResult, ActionStatus
    from friday.core import EngineConfig, FridayEngine
    eng = object.__new__(FridayEngine)
    eng._config = FridayEngine._sanitise_config(EngineConfig())
    calls = []

    def action():
        calls.append(1)
        return {"ok": False}

    # action failure is hard failure; use needs-repair path via
    # unverified: skip perception success is verified=False but
    # is_success True, so instead stub execute_verified.
    result = ActionResult(status=ActionStatus.NEEDS_REPAIR,
                          action_type="x", message="no")
    eng.execute_verified = lambda **kw: result
    out = eng.execute_with_repair(
        action_fn=action, action_type="x",
        repair_fn=lambda r: {"ok": False})
    assert out is result
    assert out.metadata.get("do_not_retry") is True


# ---------------------------------------------------------- events
@pytest.mark.parametrize("payload", [
    {"a": float("nan")}, {"a": float("inf")}, {"a": 10 ** 5000},
    {"a": b"bytes"}, {"a": bytearray(b"x")}, {"a": {1, 2}},
    {1: "int key"}, {"a": object()},
])
def test_event_payload_must_be_canonical_json(payload):
    from friday.events.event import Event
    with pytest.raises((TypeError, ValueError)):
        Event(id="i", logical_time=1, wall_time=1.0,
              event_type="x.y", source="s", payload=payload)


def test_event_payload_normal_still_signed():
    from friday.events.event import make_event
    e = make_event("x.y", "s", 1, {"a": [1, 2.5, True, None, "t"]})
    assert e.verify() is True


def test_event_store_replay_duplicate_keys_skipped(tmp_path):
    from friday.events.event import make_event
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "e.jsonl"))
    event = make_event("x.y", "s", 1, {"a": 1})
    store.append(event)
    line = (tmp_path / "e.jsonl").read_text(encoding="utf-8").strip()
    dup = line.replace('"event_type":"x.y"',
                       '"event_type":"evil","event_type":"x.y"')
    (tmp_path / "e.jsonl").write_text(dup + "\n", encoding="utf-8")
    assert list(store.replay()) == []
    assert store.last_replay_skipped == 1


def test_latest_checkpoint_absurd_name_skipped(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "e.jsonl"))
    (tmp_path / ("e.checkpoint." + "9" * 200 + ".1.json")
     ).write_text("{}", encoding="utf-8")
    (tmp_path / "e.checkpoint.-5.999999999999.json").write_text("{}", encoding="utf-8")
    assert store.latest_checkpoint() is None


def test_load_checkpoint_duplicate_keys_refused(tmp_path):
    from friday.events.store import EventStore
    store = EventStore(str(tmp_path / "e.jsonl"))
    p = tmp_path / "c.json"
    p.write_text('{"logical_time":1,"logical_time":2,"state":{}}', encoding="utf-8")
    with pytest.raises(ValueError):
        store.load_checkpoint(str(p))


# ---------------------------------------------------------- secrets
@pytest.mark.parametrize("key", [
    "otp_code", "apiKeyValue", "passwordValue", "token2",
    "secret123", "authTokenValue", "x_api_key_value",
])
def test_secret_key_variants_redacted(key):
    from friday.secrets_text import payload_has_secret, redact_obj
    assert redact_obj({key: "hunter2value"})[key] == "[redacted]"
    assert payload_has_secret({key: "hunter2value"}) is True


def test_secret_in_dict_key_redacted():
    from friday.secrets_text import payload_has_secret, redact_obj
    key = "sk-" + "a" * 24
    out = redact_obj({key: "v"})
    assert key not in out
    assert payload_has_secret({key: "v"}) is True


def test_redact_obj_bytearray_not_aliased():
    from friday.secrets_text import redact_obj
    raw = bytearray(b"hello")
    out = redact_obj({"x": raw})
    raw[:] = b"pwned"
    assert bytes(out["x"]) == b"hello"


@pytest.mark.parametrize("value", [
    "sk-proj-xxxx", "nvapi-abc-xxxx", "Bearer change-me",
    "api_key=change-me",
])
def test_placeholder_template_variants(value):
    from friday.placeholder_keys import is_placeholder_key
    assert is_placeholder_key(value) is True


def test_exc_note_home_with_spaces_and_unc():
    from friday.exc_note import exc_note
    note = exc_note(RuntimeError(
        r"failed C:\Users\Alice Smith\file.txt and "
        r"\\server\Users\bob\file and /home/carol smith/x"))
    assert "Alice" not in note and "Smith" not in note
    assert "bob" not in note and "carol" not in note


# ---------------------------------------------------------- doctor
def test_doctor_corrupt_containers_warn_not_crash():
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        toggles={"a": True}, chrome=["x"], install=["x"],
        downloads=["x"], voice_models="x", providers="x",
        abilities={"rejected": {"a": 1}}, background=[{"x": 1}])
    by_name = {c["name"]: c for c in report["checks"]}
    for name in ("chrome", "install", "downloads",
                 "voice_models", "providers"):
        assert by_name[name]["status"] == "warn", name


def test_doctor_download_done_with_error_not_ok():
    from friday.hardening.doctor import _downloads_check
    assert _downloads_check(
        {"status": "done", "error": "checksum failed"}
    )["status"] == "warn"
    assert _downloads_check(
        {"status": "done", "percent": 40})["status"] == "warn"
    assert _downloads_check({"status": "done"})["status"] == "ok"


def test_doctor_provider_corrupt_row_warning_beside_ok():
    from friday.hardening.doctor import _providers_check
    check = _providers_check(
        [{"id": "x" * 500, "state": "green"}, "corrupt-row",
         {"id": "saved1", "state": "saved"}])
    # A corrupt row beside a saved provider is a warning,
    # never ok: the saved key is unverified and one row
    # could not be read at all.
    assert check["status"] == "warn"
    assert "corrupt" in check["detail"]
    assert "saved1" in check["detail"]
    # Beside a genuinely working (green + saved) route the
    # same corrupt row is a named non-blocking warning and
    # the check stays ok: chat really does work.
    working = _providers_check(
        [{"id": "good1", "state": "green",
          "key": {"state": "green", "saved": True}},
         "corrupt-row"])
    assert working["status"] == "ok"
    assert "corrupt" in working["detail"]
    assert "good1" in working["detail"]


def test_doctor_toggles_corrupt_value_warns():
    from friday.hardening.doctor import doctor_report
    report = doctor_report(
        toggles={"browser": "true", 5: True},
        abilities={"rejected": {"a": 1}}, background=[{"x": 1}])
    toggles = [c for c in report["checks"]
               if c["name"] == "toggles"][0]
    assert toggles["status"] == "warn"


# ---------------------------------------------------------- backup


def test_hardening_status_view_not_aliased(tmp_path):
    from friday.hardening.core import HardeningController
    kill = type("K", (), {"tripped": False})()
    controller = HardeningController(tmp_path, kill=kill)
    view = controller.status_view()
    view["budgets"]["fastpath_ms"] = 999999
    view["offline_drill"]["summary"] = "fabricated"
    assert controller.budgets.fastpath_ms != 999999
    assert controller.last_drill["summary"] != "fabricated"


def test_verify_audit_chain_symlink_not_ok(tmp_path):
    from friday.hardening.core import verify_audit_chain
    from friday.repair.core import AuditTrail
    real = tmp_path / "real.jsonl"
    AuditTrail(real).record("attempt")
    link = tmp_path / "link.jsonl"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert verify_audit_chain(link)["ok"] is False


# ---------------------------------------------------------- repair
def test_audit_record_custom_object_and_nan_safe(tmp_path):
    from friday.repair.core import AuditTrail
    trail = AuditTrail(tmp_path / "a.jsonl")

    class Leaky:
        def __str__(self):
            return "password=hunter2secret"

    trail.record("x", note=Leaky(), nested={"o": Leaky()},
                 n=float("nan"), big=10 ** 5000)
    text = (tmp_path / "a.jsonl").read_text(encoding="utf-8")
    assert "hunter2secret" not in text
    assert "NaN" not in text
    json.loads(text)  # strict-ish: no NaN token survives above
    assert trail.verify() is True


def test_audit_entries_limit_strict_and_bounded(tmp_path):
    from friday.repair.core import AuditTrail
    trail = AuditTrail(tmp_path / "a.jsonl")
    trail.record("one")
    trail.record("two")
    # float limit is corrupt input, not a truncation instruction
    assert len(trail.entries(limit=1.9)) == 2
    assert len(trail.entries(limit=1)) == 1


def test_repair_golden_unsafe_target_not_dropped(tmp_path):
    from friday.repair.core import PatchProposal, RepairPipeline
    source = tmp_path / "src"
    source.mkdir()
    (source / "a.py").write_text("x = 1\n", encoding="utf-8")
    pipe = RepairPipeline(
        source, tmp_path / "work",
        golden_tests=["../outside.py"],
        test_runner=lambda cwd, targets: pytest.fail(
            "runner must not run on a truncated golden set"))
    outcome = pipe.repair("boom", PatchProposal({"a.py": "x = 2\n"}))
    assert outcome.status == "no_golden_tests"
    assert (source / "a.py").read_text(encoding="utf-8") == "x = 1\n"


def test_patch_proposal_author_and_dependency_manifests():
    from friday.repair.core import PatchProposal
    errors = PatchProposal({"a.py": "x"}, author=123).validate()
    assert errors and any("author" in e.lower() for e in errors), errors
    for name in ("go.mod", "Gemfile", "composer.json",
                 "build.gradle", "CMakeLists.txt",
                 ".pre-commit-config.yaml",
                 ".circleci/config.yml", "app.csproj"):
        assert PatchProposal({name: "x"}).is_consequential() is True, name


def test_audit_scan_unhashable_repair_id_no_crash(tmp_path):
    from friday.repair.core import RepairPipeline
    source = tmp_path / "src"
    source.mkdir()
    pipe = RepairPipeline(source, tmp_path / "work",
                          golden_tests=["tests/test_x.py"])
    pipe.audit.path.write_text(json.dumps(
        {"event": "needs_approval", "repair_id": ["x"]}) + "\n", encoding="utf-8")
    attempts, awaiting = pipe._audit_scan("fp")
    assert attempts == [] and awaiting == set()


# ---------------------------------------------------------- sqlite
def test_sqlite_init_explicit_failure_not_success(tmp_path):
    from friday.sqlite_guard import open_resilient
    path = tmp_path / "x.db"
    conn, quarantined, effective = open_resilient(
        path, lambda c: {"ok": False})
    try:
        # Degraded honestly (recovered/memory + marker), never
        # the original path reported clean.
        assert quarantined == "unmovable"
        assert effective != path
        assert str(effective) != str(path)
    finally:
        conn.close()
