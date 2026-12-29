"""Repair21 chaos holdouts: self-repair / approvals / vault /
kill-switch / audit. Fakes and tmp only; fake secret-shaped
strings only; voice off; nothing leaves the VM."""
from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

import pytest

from friday.repair.core import (
    AuditTrail, PatchProposal, RepairPipeline, TestResult)

TB = "Traceback (most recent call last):\nValueError: boom\n"
FAKE = "FakeSecretValue12345"


def make_tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(
        "def add(a, b):\n    return a - b\n", encoding="utf-8")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    return src


def pipe(tmp_path, src, **kw):
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    kw.setdefault("test_runner", lambda c, t: TestResult(5, 0))
    return RepairPipeline(src, tmp_path / "work", **kw)


FIX = PatchProposal(
    {"friday/calc.py": "def add(a, b):\n    return a + b\n"})


# ---------------------------------------------------------- repair gate
@pytest.mark.parametrize("path", [
    "friday/signin/core.py",          # password/OTP injection
    "friday/router/vault.py",         # key vault by another name
    "friday/human/executor.py",       # KillSwitch + submit guard
    "friday/windows/operator.py",     # desktop execution + kill
    "friday/router/adapter.py",       # API-key routing
    "friday/conversation/engine.py",  # kill_reset / approval decide
    "friday/mechanisms.py",           # approval binding itself
    "friday/wiring.py",               # wires gate/kill/repair approval
    "friday/profile/store.py",        # standing-rule persistence
    "friday/models/router.py",        # provider keys
    "friday/shell/bridge.py",
    "friday/config/settings.py",
    "friday/executor.py",
    "friday/operator.py",
])
def test_security_surface_patch_needs_approval(path):
    assert PatchProposal({path: "x = 1\n"}).is_consequential() \
        is True, path


def test_neighbour_test_importing_patched_module_runs(tmp_path):
    """Patch passes golden but breaks a neighbour test that
    imports the patched module: that test must be in the proof
    set, not silently skipped because its name was not the
    guessed test_<stem>.py."""
    src = make_tree(tmp_path)
    (src / "tests" / "test_neighbour.py").write_text(
        "from friday.calc import add\n"
        "def test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8")
    seen = {}

    def runner(cwd, targets):
        seen["targets"] = list(targets)
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted"
    assert "tests/test_neighbour.py" in seen["targets"]


def test_concurrent_pipelines_same_work_root_one_busy(tmp_path):
    """Two pipeline instances (restart/daemon+panel) sharing a
    work root: the per-instance lock let both run, race the
    audit chain and promote interleaved."""
    src = make_tree(tmp_path)
    (src / "friday" / "other.py").write_text("Y = 1\n",
                                             encoding="utf-8")
    started, release = threading.Event(), threading.Event()

    def slow(cwd, targets):
        started.set()
        release.wait(5)
        return TestResult(5, 0)

    p1 = pipe(tmp_path, src, test_runner=slow)
    p2 = pipe(tmp_path, src, test_runner=slow)
    results = []
    t = threading.Thread(
        target=lambda: results.append(p1.repair(TB, FIX)))
    t.start()
    assert started.wait(5) is True
    other = PatchProposal({"friday/other.py": "Y = 2\n"})
    out2 = p2.repair("Traceback\nTypeError: other\n", other)
    assert out2.status == "busy", out2
    # Rollback racing a running repair is refused too.
    assert p2.rollback("deadbeefcafe") is False
    release.set()
    t.join(5)
    assert results[0].status == "promoted"
    assert (src / "friday" / "other.py").read_text(
        encoding="utf-8") == "Y = 1\n"
    assert p1.audit.verify() is True


def test_prune_keeps_last_good_over_newer_corrupt(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted"
    good = out.snapshot_id
    root = tmp_path / "work" / "snapshots"
    for i in range(25):
        d = root / f"corrupt{i:02d}"
        d.mkdir(parents=True)
        (d / "manifest.json").write_text("{bad", encoding="utf-8")
        stamp = time.time() + 100 + i
        os.utime(d / "manifest.json", (stamp, stamp))
        os.utime(d, (stamp, stamp))
    p._prune_snapshots(protect="")
    assert (root / good).is_dir(), "last good snapshot pruned"
    # Corrupt snapshots do not consume the retention quota.
    assert len(list(root.iterdir())) <= 21
    assert p.rollback(good) is True


def test_corrupt_audit_chain_blocks_promotion(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    p.audit.record("seed")
    with p.audit.path.open("a", encoding="utf-8") as fh:
        fh.write("{tampered row\n")
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == "def add(a, b):\n    return a - b\n"


def test_audit_write_failure_on_promote_rolls_back(tmp_path,
                                                    monkeypatch):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    real = p.audit.record

    def flaky(event, **fields):
        if event == "promoted":
            raise OSError("disk full (simulated)")
        return real(event, **fields)

    monkeypatch.setattr(p.audit, "record", flaky)
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == "def add(a, b):\n    return a - b\n"


def test_repair_during_pause_never_promotes(tmp_path):
    src = make_tree(tmp_path)
    paused = {"on": True}
    p = pipe(tmp_path, src,
             pause_checker=lambda: paused["on"])
    out = p.repair(TB, FIX)
    assert out.status in ("paused", "killed"), out
    paused["on"] = False

    def trip_pause(cwd, targets):
        paused["on"] = True
        return TestResult(5, 0)

    p2 = pipe(tmp_path, src, test_runner=trip_pause,
              pause_checker=lambda: paused["on"])
    out2 = p2.repair(TB + "again", FIX)
    assert out2.status in ("paused", "killed"), out2
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == "def add(a, b):\n    return a - b\n"


def test_rollback_corrupt_snapshot_all_or_nothing(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "other.py").write_text("Y = 1\n",
                                             encoding="utf-8")
    patch = PatchProposal({
        "friday/calc.py": "def add(a, b):\n    return a + b\n",
        "friday/other.py": "Y = 2\n"})
    p = pipe(tmp_path, src)
    out = p.repair(TB, patch)
    assert out.status == "promoted"
    stored = (tmp_path / "work" / "snapshots" / out.snapshot_id
              / "files" / "friday" / "other.py")
    stored.write_text("corrupted\n", encoding="utf-8")
    assert p.rollback(out.snapshot_id) is False
    # Neither file moved: no mixed tree.
    assert "a + b" in (src / "friday" / "calc.py").read_text(
        encoding="utf-8")
    assert (src / "friday" / "other.py").read_text(
        encoding="utf-8") == "Y = 2\n"


# ---------------------------------------------------------- vault/secrets
def test_vault_dry_run_toggled_after_construction(monkeypatch):
    """Dry-run switched on after the vault was built must still
    never touch the real keychain: no read of a real secret into
    the dry run, no write, and above all no delete."""
    from friday.safety.vault import SecretVault
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    v = SecretVault.__new__(SecretVault)
    v._service = "friday"
    v._store, v._names, v._persisted = {}, set(), {}
    v._lock = threading.RLock()
    v.last_error = ""
    v._fallback_path = None
    calls = []

    class FakeKeyring:
        def set_password(self, s, k, val):
            calls.append(("set", k))

        def get_password(self, s, k):
            calls.append(("get", k))
            return FAKE if k == "REALKEY" else None

        def delete_password(self, s, k):
            calls.append(("del", k))

    v._keyring = FakeKeyring()
    v._backend = "keyring"
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    assert v.set("NEWKEY", FAKE) is False
    assert v.get("REALKEY") is None
    v.delete("REALKEY")
    assert calls == [], calls
    # Session copy still works inside the dry run.
    assert v.get("NEWKEY") == FAKE


def test_homoglyph_secret_key_names_every_lane():
    from friday.secrets_text import payload_has_secret, redact_obj
    for key in ("p\u0430ssword", "\u0430pi_key", "t\u043eken",
                "s\u0435cret", "passw\u043erd",
                "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44"):
        assert FAKE not in str(redact_obj({key: FAKE})), repr(key)
        assert payload_has_secret({key: FAKE}) is True, repr(key)
    import importlib
    lanes = [
        ("friday.actions.result", "_is_secret_key"),
        ("friday.conversation.answers", "_is_secret_key"),
        ("friday.daemon.logs", "_is_secret_key"),
        ("friday.deliberation.candidate", "_is_secret_key"),
        ("friday.deliberation.decision_point", "_is_secret_key"),
        # Preference lane detector, moved into decision_point
        # with contains_secret_material (suite37).
        ("friday.deliberation.decision_point",
         "_is_secret_material_key"),
        ("friday.escalation.core", "_is_secret_key"),
        ("friday.verification.failure", "_is_secret_key"),
    ]
    for mod_name, fn_name in lanes:
        fn = getattr(importlib.import_module(mod_name), fn_name)
        assert fn("p\u0430ssword") is True, mod_name
        assert fn("\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44") \
            is True, mod_name


def test_audit_never_contains_secret_values(tmp_path):
    trail = AuditTrail(tmp_path / "a.jsonl")
    trail.record("x", note=f"password: {FAKE}",
                 nested={"p\u0430ssword": FAKE},
                 key="nvapi-" + "A1" * 12)
    text = trail.path.read_text(encoding="utf-8")
    assert FAKE not in text
    assert "nvapi-A1" not in text
    assert trail.verify() is True


# ---------------------------------------------------------- sign-in fields
def _obs(elements):
    from friday.human.perception import Observation
    return Observation(surface="fake",
                       url="https://example.com/login",
                       title="Sign in", text="Sign in",
                       elements=tuple(elements))


def _el(ref, name, attrs, enabled=True):
    from friday.human.perception import Element
    return Element(ref=ref, role="textbox", name=name,
                   attrs=attrs, enabled=enabled)


def test_credential_never_injected_into_wrong_field():
    from friday.signin.core import _password_field, _username_field
    pw = {"type": "password"}
    # New-password field first must not win over current.
    field = _password_field(_obs([
        _el("1", "New password",
            {**pw, "autocomplete": "new-password"}),
        _el("2", "Password",
            {**pw, "autocomplete": "current-password"})]))
    assert field is not None and field.name == "Password"
    # Only wrong fields: refuse, never guess.
    assert _password_field(_obs([
        _el("1", "Confirm password", pw)])) is None
    assert _password_field(_obs([
        _el("1", "One-time code",
            {**pw, "autocomplete": "one-time-code"})])) is None
    assert _password_field(_obs([
        _el("1", "New password", pw),
        _el("2", "Confirm new password", pw)])) is None
    # Disabled first field is skipped.
    field = _password_field(_obs([
        _el("1", "Password", pw, enabled=False),
        _el("2", "Password", pw)]))
    assert field is not None and field.enabled is True
    # Search/newsletter boxes are not the username field.
    user = _username_field(_obs([
        _el("1", "Search account", {"type": "text"}),
        _el("2", "Email", {"type": "email"})]))
    assert user is not None and user.name == "Email"
    user = _username_field(_obs([
        _el("1", "Email for newsletter", {"type": "email"}),
        _el("2", "Username", {"type": "text"})]))
    assert user is not None and user.name == "Username"


# ---------------------------------------------------------- kill switch
def test_kill_persists_across_restart_until_explicit_reset(
        tmp_path):
    from friday.human import KillSwitch
    state = tmp_path / "kill.state"
    KillSwitch(state_path=state).trip()
    # A fresh instance (daemon restart) is still killed.
    assert KillSwitch(state_path=state).tripped is True
    # Only an explicit reset clears it, durably.
    KillSwitch(state_path=state).reset()
    assert KillSwitch(state_path=state).tripped is False
    # Corrupt state file fails closed, never reads as clear.
    state.write_text("garbage{{{", encoding="utf-8")
    assert KillSwitch(state_path=state).tripped is True
    KillSwitch(state_path=state).reset()
    assert KillSwitch(state_path=state).tripped is False


# ---------------------------------------------------------- approvals
@pytest.fixture()
def panel(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def test_approval_empty_binding_refused(panel):
    """A legacy/corrupt approval with no binding: a mutated
    payload must not execute on an unbound approval. Deny stays
    allowed."""
    from fastapi import HTTPException

    from friday.api.routes.panel import Approval, _decide_approval
    approval = Approval("ap-empty", "browser", "open example",
                        "detail", None, binding="")
    panel._add_approval(approval)
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap-empty", "once")
    assert caught.value.status_code == 409
    assert approval.status == "pending"
    out = _decide_approval(panel, SimpleNamespace(bridge=None),
                           "ap-empty", "deny")
    assert out["approval"]["status"] == "denied"


def test_approval_wrong_task_id_refused(panel):
    from fastapi import HTTPException

    from friday.api.routes.panel import (
        Approval, PanelTask, _decide_approval)
    from friday.mechanisms import exact_approval_binding
    goal = "send the report"
    task = PanelTask(id="task-real", goal=goal,
                     status="waiting_approval",
                     approval_id="ap-other")
    panel._add_task(task)
    action = f"task:{goal}"
    approval = Approval(
        "ap-wrong", "browser", action, goal, None,
        task_id="task-real",
        binding=exact_approval_binding(action, None, goal,
                                       toggle="browser"))
    panel._add_approval(approval)
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap-wrong", "once")
    assert caught.value.status_code == 409
    assert approval.status == "pending"
    assert task.status == "waiting_approval"
    # Missing task entirely: also refused, not fake-approved.
    approval2 = Approval(
        "ap-missing", "browser", action, goal, None,
        task_id="task-gone",
        binding=exact_approval_binding(action, None, goal,
                                       toggle="browser"))
    panel._add_approval(approval2)
    with pytest.raises(HTTPException):
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap-missing", "once")
    assert approval2.status == "pending"


def test_standing_cap_exceeded_mid_batch():
    """Splitting one spend into under-cap chunks must not evade
    the standing cap: cumulative allowed amount per rule is
    bounded, the chunk that crosses asks again."""
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    profile = Profile(autonomy_preset="limitless")
    gate = ProfileGate(profile)
    gate.approve_once("shopping_payments", "pay shop",
                      always=True, cap=100)
    assert gate.check("shopping_payments", "pay shop",
                      amount=60).allowed is True
    crossed = gate.check("shopping_payments", "pay shop",
                         amount=60)
    assert crossed.allowed is False
    assert crossed.needs_approval is True
    # A different rule/action is not charged for this spend.
    gate.approve_once("shopping_payments", "pay other",
                      always=True, cap=100)
    assert gate.check("shopping_payments", "pay other",
                      amount=60).allowed is True


def test_panel_kill_survives_panel_restart(panel, tmp_path):
    """Kill tripped, panel rebuilt on the same profile (daemon
    restart): still killed until explicit reset."""
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend)
    panel.kill.trip()
    rebuilt = PanelState(
        profile=panel.profile, store=panel.store,
        broker=CredentialBroker(panel.profile,
                                InMemoryBackend()))
    assert rebuilt.kill.tripped is True
    rebuilt.kill.reset()
    again = PanelState(
        profile=panel.profile, store=panel.store,
        broker=CredentialBroker(panel.profile,
                                InMemoryBackend()))
    assert again.kill.tripped is False


# ---------------------------------------------------------- round 2 races
def test_double_approve_race_executes_once(panel):
    """Panel click + conversation decide at once: one execution,
    the loser gets a refusal, never a second run."""
    from fastapi import HTTPException

    from friday.api.routes.panel import Approval, _decide_approval
    from friday.mechanisms import exact_approval_binding
    action = "terminal:echo hello"
    approval = Approval(
        "ap-race", "coding", action, "echo hello", None,
        binding=exact_approval_binding(action, None, "echo hello",
                                       toggle="coding"))
    panel._add_approval(approval)
    ran = []
    panel.terminal = SimpleNamespace(
        classify=lambda argv: SimpleNamespace(level="approval"),
        run=lambda *a, **k: ran.append(a) or SimpleNamespace(
            to_dict=lambda: {"ok": True}))
    outcomes = []

    def decide():
        try:
            outcomes.append(("ok", _decide_approval(
                panel, SimpleNamespace(bridge=None),
                "ap-race", "once")))
        except HTTPException as exc:
            outcomes.append(("http", exc.status_code))

    threads = [threading.Thread(target=decide) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert [o[0] for o in outcomes].count("ok") == 1, outcomes
    assert approval.status == "approved"


def test_standing_cap_concurrent_checks_one_wins():
    from friday.profile.autonomy import ProfileGate
    from friday.profile.model import Profile
    gate = ProfileGate(Profile(autonomy_preset="limitless"))
    gate.approve_once("shopping_payments", "pay shop",
                      always=True, cap=100)
    results = []
    threads = [threading.Thread(target=lambda: results.append(
        gate.check("shopping_payments", "pay shop",
                   amount=60).allowed)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert results.count(True) == 1, results


def test_stale_work_lock_stolen_symlink_lock_refused(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    lock = tmp_path / "work" / "repair.lock"
    lock.write_text('{"pid": 999999, "token": "dead"}',
                    encoding="utf-8")
    old = time.time() - 10000
    os.utime(lock, (old, old))
    assert p.repair(TB, FIX).status == "promoted"
    assert not lock.exists()  # released after the repair
    # A symlinked lock is never followed or stolen.
    target = tmp_path / "victim.txt"
    target.write_text("keep", encoding="utf-8")
    lock.symlink_to(target)
    out = p.repair(TB + "again", PatchProposal(
        {"friday/calc.py": "def add(a, b):\n    return b + a\n"}))
    assert out.status == "busy"
    assert target.read_text(encoding="utf-8") == "keep"


def test_kill_marker_symlink_never_followed(tmp_path):
    from friday.human import KillSwitch
    target = tmp_path / "victim.txt"
    target.write_text("keep", encoding="utf-8")
    state = tmp_path / "kill.state"
    state.symlink_to(target)
    kill = KillSwitch(state_path=state)
    assert kill.tripped is True  # unreadable marker: fail closed
    assert kill.reset() is False
    assert kill.tripped is True
    assert target.read_text(encoding="utf-8") == "keep"


def test_approve_after_expiry_refused(panel):
    from fastapi import HTTPException

    from friday.api.routes.panel import Approval, _decide_approval
    from friday.mechanisms import exact_approval_binding
    approval = Approval(
        "ap-exp", "browser", "open example", "", None,
        binding=exact_approval_binding("open example", None, "",
                                       toggle="browser"))
    approval.expires_at = time.time() - 1
    panel._add_approval(approval)
    with pytest.raises(HTTPException) as caught:
        _decide_approval(panel, SimpleNamespace(bridge=None),
                         "ap-exp", "once")
    assert caught.value.status_code == 410
    assert approval.status == "expired"


def test_source_neighbour_changed_during_proof_refused(tmp_path):
    """Proof ran against the copy; if the real neighbour/golden
    test changed in the source during the test window, the
    proof no longer describes the tree being promoted into."""
    src = make_tree(tmp_path)

    def mutate_source(cwd, targets):
        (src / "tests" / "test_golden.py").write_text(
            "def test_ok():\n    assert False\n", encoding="utf-8")
        return TestResult(5, 0)

    out = pipe(tmp_path, src,
               test_runner=mutate_source).repair(TB, FIX)
    assert out.status != "promoted", out
    assert (src / "friday" / "calc.py").read_text(
        encoding="utf-8") == "def add(a, b):\n    return a - b\n"


def test_kill_tripped_inside_approve_callback(tmp_path):
    from friday.human import KillSwitch
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    kill = KillSwitch()

    def approve_then_kill(info):
        kill.trip()
        return True

    p = pipe(tmp_path, src, kill_switch=kill,
             approve=approve_then_kill)
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "killed", out
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"
