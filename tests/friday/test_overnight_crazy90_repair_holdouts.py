"""Crazy90 self-repair round 2 holdouts (building on repair21).

Unseen adversarial shapes: proof exactness against concurrent
edits, neighbour-import proof beyond the guessed test name,
security-surface consequentiality, secret/profile/memory data
never touched, loop/budget churn, broken audit before execution,
pause/kill blocking rollback, proposal honesty. Fakes/tmp only;
fake secret-shaped strings only; voice off; VM only.
"""
from __future__ import annotations

import os
import threading
import time

import pytest

from friday.repair.core import (
    AuditTrail, PatchProposal, RepairPipeline, TestResult)

TB = "Traceback (most recent call last):\nValueError: boom\n"
ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
FIX = PatchProposal({"friday/calc.py": FIXED})


def make_tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(
        ORIGINAL, encoding="utf-8", newline="")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n",
        encoding="utf-8", newline="")
    return src


def pipe(tmp_path, src, **kw):
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    kw.setdefault("test_runner", lambda c, t: TestResult(5, 0))
    return RepairPipeline(src, tmp_path / "work", **kw)


def calc(src):
    return (src / "friday" / "calc.py").read_text(encoding="utf-8")


# ------------------------------------------------- consequential surfaces
@pytest.mark.parametrize("path", [
    "friday/verification/verifier.py",   # proof verdicts
    "friday/verdict.py",                 # delivery verdicts
    "friday/actions/delivery.py",        # send gate
    "friday/actions/file_tool.py",       # overwrite approval
    "friday/actions/primitives.py",      # execution primitives
    "friday/bridge.py",                  # wires operator + keys
    "friday/onboarding/models.py",       # credential onboarding
    "friday/memory/stores.py",           # personal-data persistence
    "friday/memory_brain/core.py",
    "friday/cloudqueue/core.py",         # off-machine queue + signer
    "friday/overlay/privacy.py",         # screen-visible redaction
    "friday/planner/_constraints.py",    # consequential categories
    "friday/token_store.py",
])
def test_security_surface_round2_needs_approval(path):
    assert PatchProposal({path: "x = 1\n"}).is_consequential() \
        is True, path


@pytest.mark.parametrize("path", [
    "run.pyw", "lib.dll", "mod.pyc", "evil.pth", "script.vbs",
    "setup.msi", "helper.exe",
    ".github/actions/setup/action.yml",  # composite CI action
    ".githooks/pre-commit",
    ".vscode/tasks.json",                # auto-run editor tasks
    "docker-compose.yml",
    "constraints.txt",                   # dependency constraints
    "environment.yml",                   # conda dependencies
    "main.py", "start_friday.py",        # entrypoints
    "json.py", "hashlib.py", "pytest.py",  # stdlib/tool shadowing
])
def test_executable_and_shadow_surfaces_consequential(path):
    assert PatchProposal({path: "x = 1\n"}).is_consequential() \
        is True, path


def test_benign_module_still_auto_repairable():
    assert PatchProposal(
        {"friday/calc.py": FIXED}).is_consequential() is False
    assert PatchProposal(
        {"friday/notes.py": "x = 1\n"}).is_consequential() is False


# ------------------------------------------- secrets/profile/memory data
@pytest.mark.parametrize("path", [
    ".env", ".env.local", "credentials.json", "api_keys.json",
    "profiles/user.json", "profile/settings.json",
    "friday_data/notes.txt", "jarvis_memory/notes.md",
    "memory/notes.md", "user_data/export.json",
    "id_rsa", "cert.pem", ".ssh/config", "security/keys.txt",
])
def test_patch_never_touches_secret_or_personal_data(path):
    """Approval must not rehabilitate a patch to secret/profile/
    memory data: repair is for code, data is refused outright."""
    assert PatchProposal({path: "x = 1\n"}).validate(), path


def test_code_about_secrets_still_patchable_with_approval():
    for path in ("friday/memory/stores.py",
                 "friday/secrets_text.py",
                 "friday/profile/store.py"):
        assert PatchProposal({path: "x = 1\n"}).validate() == [], path


def test_copy_excludes_personal_data_but_keeps_code(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "memory").mkdir()
    (src / "friday" / "memory" / "stores.py").write_text(
        "X = 1\n", encoding="utf-8")
    data_files = ["profile.json", "memory.json", "api_keys.json",
                  "Cookies", "Login Data", "notes.bak",
                  "private_keys.json"]
    for name in data_files:
        (src / name).write_text("FakeSecretValue12345\n",
                                encoding="utf-8")
    for rel in ("memory/notes.md", "profile/settings.json",
                "user_data/export.txt"):
        target = src / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("FakeSecretValue12345\n", encoding="utf-8")
    seen = {}

    def runner(cwd, targets):
        seen["present"] = {
            rel: (cwd / rel).exists()
            for rel in data_files + [
                "memory/notes.md", "profile/settings.json",
                "user_data/export.txt",
                "friday/memory/stores.py", "friday/calc.py"]}
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted", out
    for rel, present in seen["present"].items():
        if rel.startswith("friday/"):
            assert present is True, rel
        else:
            assert present is False, rel


# ------------------------------------------------ neighbour-import proof
def _targets_seen(tmp_path, src):
    seen = {}

    def runner(cwd, targets):
        seen["targets"] = list(targets)
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted", out
    return seen["targets"]


def test_neighbour_underscore_test_suffix_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "calc_test.py").write_text(
        "from friday.calc import add\n"
        "def test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8")
    assert "tests/calc_test.py" in _targets_seen(tmp_path, src)


def test_neighbour_transitive_helper_import_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "helper.py").write_text(
        "from friday.calc import add\n", encoding="utf-8")
    (src / "tests" / "test_via_helper.py").write_text(
        "from tests.helper import add\n"
        "def test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8")
    assert "tests/test_via_helper.py" in _targets_seen(tmp_path, src)


def test_neighbour_dynamic_import_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_dynamic.py").write_text(
        "import importlib\n"
        "calc = importlib.import_module('friday.calc')\n"
        "def test_add():\n    assert calc.add(1, 2) == 3\n",
        encoding="utf-8")
    assert "tests/test_dynamic.py" in _targets_seen(tmp_path, src)


def test_neighbour_conftest_import_pulls_its_tests(tmp_path):
    src = make_tree(tmp_path)
    sub = src / "tests" / "sub"
    sub.mkdir()
    (sub / "conftest.py").write_text(
        "from friday.calc import add\n", encoding="utf-8")
    (sub / "test_fixture_user.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    targets = _targets_seen(tmp_path, src)
    assert "tests/sub/test_fixture_user.py" in targets


def test_neighbour_non_friday_and_top_level_modules(tmp_path):
    src = make_tree(tmp_path)
    (src / "jarvis").mkdir()
    (src / "jarvis" / "calc.py").write_text("X = 1\n",
                                            encoding="utf-8")
    (src / "widget.py").write_text("Y = 1\n", encoding="utf-8")
    (src / "tests" / "test_jarvis_calc.py").write_text(
        "import jarvis.calc\ndef test_ok():\n    assert True\n",
        encoding="utf-8")
    (src / "tests" / "test_widget_user.py").write_text(
        "import widget\ndef test_ok():\n    assert True\n",
        encoding="utf-8")
    seen = {}

    def runner(cwd, targets):
        seen.setdefault("all", []).extend(targets)
        return TestResult(5, 0)

    p = pipe(tmp_path, src, test_runner=runner)
    out = p.repair(TB, PatchProposal({"jarvis/calc.py": "X = 2\n"}))
    assert out.status == "promoted", out
    assert "tests/test_jarvis_calc.py" in seen["all"]
    seen["all"] = []
    out = p.repair(TB + "widget",
                   PatchProposal({"widget.py": "Y = 2\n"}))
    assert out.status == "promoted", out
    assert "tests/test_widget_user.py" in seen["all"]


# ------------------------------------------------ proof exactness races
def test_runner_mutating_copy_patched_file_refused(tmp_path):
    """Tests that rewrite the patched file in the copy proved
    different bytes than the proposal being promoted."""
    src = make_tree(tmp_path)

    def runner(cwd, targets):
        (cwd / "friday" / "calc.py").write_text(
            "def add(a, b):\n    return 999\n", encoding="utf-8")
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_source_dependency_changed_during_proof_refused(tmp_path):
    """A concurrent task edits a dependency the patch relies on:
    the proof ran against the old combination."""
    src = make_tree(tmp_path)
    (src / "friday" / "other.py").write_text("Y = 1\n",
                                             encoding="utf-8")

    def runner(cwd, targets):
        (src / "friday" / "other.py").write_text(
            "Y = 2  # concurrent edit\n", encoding="utf-8")
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL
    assert "concurrent edit" in (src / "friday" / "other.py") \
        .read_text(encoding="utf-8")


def test_source_new_shadow_module_during_proof_refused(tmp_path):
    src = make_tree(tmp_path)

    def runner(cwd, targets):
        (src / "friday" / "shadow.py").write_text(
            "X = 1\n", encoding="utf-8")
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_approve_callback_mutating_source_refused(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    (src / "friday" / "other.py").write_text("Y = 1\n",
                                             encoding="utf-8")

    def approve(info):
        if info.get("phase") == "promote":
            (src / "friday" / "other.py").write_text(
                "Y = 2\n", encoding="utf-8")
        return True

    out = pipe(tmp_path, src, approve=approve).repair(
        TB, PatchProposal({"friday/safety_gate.py": "X = 2\n"}))
    assert out.status != "promoted", out
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"


def test_promote_hook_mutating_next_file_keeps_edit(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "other.py").write_text("Y = 1\n",
                                             encoding="utf-8")
    patch = PatchProposal({"friday/calc.py": FIXED,
                           "friday/other.py": "Y = 2\n"})

    def hook(rel):
        if rel.endswith("other.py"):
            (src / "friday" / "other.py").write_text(
                "Y = 3  # concurrent\n", encoding="utf-8")

    out = pipe(tmp_path, src,
               hooks={"before_promote_file": hook}).repair(TB, patch)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL          # first file rolled back
    assert "concurrent" in (src / "friday" / "other.py") \
        .read_text(encoding="utf-8")      # intervening edit kept


def test_promote_hook_mutating_promoted_file_not_claimed(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "other.py").write_text("Y = 1\n",
                                             encoding="utf-8")
    patch = PatchProposal({"friday/calc.py": FIXED,
                           "friday/other.py": "Y = 2\n"})

    def hook(rel):
        if rel.endswith("other.py"):
            (src / "friday" / "calc.py").write_text(
                "def add(a, b):\n    return 7  # concurrent\n",
                encoding="utf-8")

    out = pipe(tmp_path, src,
               hooks={"before_promote_file": hook}).repair(TB, patch)
    assert out.status != "promoted", out
    assert "concurrent" in calc(src)      # edit not clobbered
    assert (src / "friday" / "other.py").read_text(
        encoding="utf-8") == "Y = 1\n"    # rest restored


@pytest.mark.parametrize("mode", ["kill", "pause"])
def test_stop_tripped_inside_promote_hook(tmp_path, mode):
    from friday.human import KillSwitch
    src = make_tree(tmp_path)
    kill = KillSwitch()
    paused = {"on": False}

    def hook(rel):
        if mode == "kill":
            kill.trip()
        else:
            paused["on"] = True

    out = pipe(tmp_path, src, kill_switch=kill,
               pause_checker=lambda: paused["on"],
               hooks={"before_promote_file": hook}).repair(TB, FIX)
    assert out.status in ("killed", "paused"), out
    assert calc(src) == ORIGINAL


# ------------------------------------------------------------- audit gate
def test_broken_audit_blocks_before_patch_code_executes(tmp_path):
    src = make_tree(tmp_path)
    ran = []

    def runner(cwd, targets):
        ran.append(True)
        return TestResult(5, 0)

    p = pipe(tmp_path, src, test_runner=runner)
    p.audit.record("seed")
    with p.audit.path.open("a", encoding="utf-8") as fh:
        fh.write("{tampered row\n")
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert ran == [], "patch tests executed on a broken audit chain"
    assert calc(src) == ORIGINAL


def test_audit_tampered_during_promote_rolls_back(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)

    def hook(rel):
        with p.audit.path.open("a", encoding="utf-8") as fh:
            fh.write("{tampered mid-promote\n")

    p.hooks = {"before_promote_file": hook}
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL
    assert p.audit.verify() is False  # tamper stays visible


def test_concurrent_audit_instances_one_chain(tmp_path):
    """Two AuditTrail objects on one path (panel + pipeline)
    must not fork the hash chain."""
    path = tmp_path / "a.jsonl"
    trails = [AuditTrail(path), AuditTrail(path)]
    real_last = AuditTrail._last_hash

    def slow_last(self):
        value = real_last(self)
        time.sleep(0.02)
        return value

    AuditTrail._last_hash = slow_last
    try:
        threads = [
            threading.Thread(
                target=lambda t=t, i=i: t.record("x", i=i))
            for i in range(10) for t in trails]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
    finally:
        AuditTrail._last_hash = real_last
    assert trails[0].verify() is True
    assert len(trails[0].entries()) == 20


# --------------------------------------------------------- loop / budget
def test_same_patch_reworded_error_is_loop(tmp_path):
    src = make_tree(tmp_path)
    calls = []

    def runner(cwd, targets):
        calls.append(True)
        return TestResult(0, 1)

    p = pipe(tmp_path, src, test_runner=runner)
    assert p.repair(TB, FIX).status == "rejected_tests"
    out = p.repair(
        "Traceback (most recent call last):\n"
        "TypeError: completely different wording\n", FIX)
    assert out.status == "loop_detected", out
    assert len(calls) == 1


def test_fingerprint_and_patch_churn_hits_global_budget(tmp_path):
    src = make_tree(tmp_path)
    calls = []

    def runner(cwd, targets):
        calls.append(True)
        return TestResult(0, 1)

    p = pipe(tmp_path, src, test_runner=runner,
             max_attempts_per_fingerprint=2)
    statuses = []
    words = ("alpha bravo charlie delta echo foxtrot golf hotel "
             "india juliet kilo lima").split()
    for i, word in enumerate(words):
        patch = PatchProposal(
            {"friday/calc.py": FIXED + f"# variant {word}\n"})
        statuses.append(p.repair(
            "Traceback (most recent call last):\n"
            f"ValueError: {word} failure mode\n",
            patch).status)
    assert "budget_exhausted" in statuses, statuses
    assert len(calls) <= 10, calls


def test_approved_retry_not_budget_blocked_at_max_one(tmp_path):
    """max_attempts=1: the needs-approval attempt must not burn
    the whole budget so the approved retry can never promote."""
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    patch = PatchProposal({"friday/safety_gate.py": "X = 2\n"})
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=1)
    assert p.repair(TB, patch).status == "needs_approval"
    p.approve = lambda info: True
    out = p.repair(TB, patch)
    assert out.status == "promoted", out


# ------------------------------------------------------ pause/kill/rollback
@pytest.mark.parametrize("mode", ["kill", "pause"])
def test_rollback_blocked_while_stopped(tmp_path, mode):
    from friday.human import KillSwitch
    src = make_tree(tmp_path)
    kill = KillSwitch()
    paused = {"on": False}
    p = pipe(tmp_path, src, kill_switch=kill,
             pause_checker=lambda: paused["on"])
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    if mode == "kill":
        kill.trip()
    else:
        paused["on"] = True
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == FIXED
    kill.reset()
    paused["on"] = False
    assert p.rollback(out.snapshot_id) is True
    assert calc(src) == ORIGINAL


# ------------------------------------------------ snapshot/rollback exact
def test_patch_target_directory_refused_cleanly(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "pkg").mkdir()
    (src / "friday" / "pkg" / "keep.py").write_text(
        "K = 1\n", encoding="utf-8")
    ran = []
    p = pipe(tmp_path, src,
             test_runner=lambda c, t: ran.append(True)
             or TestResult(5, 0))
    out = p.repair(TB, PatchProposal({"friday/pkg": "x = 1\n"}))
    assert out.status == "invalid_patch", out
    out2 = p.repair(TB + "del",
                    PatchProposal({"friday/pkg": None},
                                  ))
    assert out2.status in ("invalid_patch", "needs_approval"), out2
    assert (src / "friday" / "pkg" / "keep.py").exists()
    assert ran == []


def test_delete_nonexistent_and_noop_not_promoted(tmp_path):
    src = make_tree(tmp_path)
    ran = []
    p = pipe(tmp_path, src, approve=lambda info: True,
             test_runner=lambda c, t: ran.append(True)
             or TestResult(5, 0))
    out = p.repair(TB, PatchProposal({"friday/ghost.py": None}))
    assert out.status == "invalid_patch", out
    out = p.repair(TB + "noop",
                   PatchProposal({"friday/calc.py": ORIGINAL}))
    assert out.status == "invalid_patch", out
    assert ran == []
    assert calc(src) == ORIGINAL


def test_promote_failure_restores_create_modify_delete(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "old.py").write_text("OLD = 1\n",
                                           encoding="utf-8")
    os.chmod(src / "friday" / "calc.py", 0o751)
    patch = PatchProposal({
        "friday/calc.py": FIXED,
        "friday/newmod.py": "N = 1\n",
        "friday/old.py": None,
        "friday/last.py": "L = 1\n"})

    def hook(rel):
        if rel.endswith("last.py"):
            raise PermissionError("simulated")

    out = pipe(tmp_path, src, approve=lambda info: True,
               hooks={"before_promote_file": hook}).repair(TB, patch)
    assert out.status == "failed_rolled_back", out
    assert calc(src) == ORIGINAL
    assert not (src / "friday" / "newmod.py").exists()
    assert (src / "friday" / "old.py").read_text(
        encoding="utf-8") == "OLD = 1\n"
    if os.name != "nt":  # POSIX mode bits inapplicable on Windows
        assert oct((src / "friday" / "calc.py").stat().st_mode
                   & 0o777) == oct(0o751)


def test_rollback_byte_exact_binary_and_mode(tmp_path):
    src = make_tree(tmp_path)
    raw = b"\xff\xfe binary \x00 tail no newline"
    (src / "friday" / "calc.py").write_bytes(raw)
    os.chmod(src / "friday" / "calc.py", 0o640)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    assert p.rollback(out.snapshot_id) is True
    assert (src / "friday" / "calc.py").read_bytes() == raw
    if os.name != "nt":
        assert oct((src / "friday" / "calc.py").stat().st_mode
                   & 0o777) == oct(0o640)


def test_failed_repair_leaves_last_good_and_rollback(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    first = p.repair(TB, FIX)
    assert first.status == "promoted", first
    p.runner = lambda c, t: TestResult(0, 2)
    bad = PatchProposal(
        {"friday/calc.py": "def add(a, b):\n    return 0\n"})
    out = p.repair(TB + "second", bad)
    assert out.status == "rejected_tests", out
    assert calc(src) == FIXED          # last good still running
    assert p.audit.verify() is True
    assert p.rollback(first.snapshot_id) is True
    assert calc(src) == ORIGINAL


# ---------------------------------------------------- proposal honesty
def test_approval_info_and_outcome_describe_change(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "old.py").write_text("OLD = 1\n",
                                           encoding="utf-8")
    infos = []

    def approve(info):
        infos.append(info)
        return True

    patch = PatchProposal({
        "friday/safety_gate.py": "X = 2\n",     # create, consequential
        "friday/calc.py": FIXED,                # modify
        "friday/old.py": None},                 # delete
        rationale="fix add, drop old")
    out = pipe(tmp_path, src, approve=approve).repair(TB, patch)
    assert out.status == "promoted", out
    assert infos, "consequential patch never consulted approval"
    changes = {c["path"]: c["action"]
               for c in infos[0].get("changes", [])}
    assert changes == {"friday/safety_gate.py": "create",
                       "friday/calc.py": "modify",
                       "friday/old.py": "delete"}, infos[0]
    data = out.to_dict()
    assert data["patch_hash"] == patch.patch_hash
    assert sorted(data["files"]) == sorted(patch.files)
    assert data["tests"]["targets"]


def test_promoted_detail_names_actual_proof(tmp_path):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status == "promoted", out
    # Only the golden test existed; claiming targeted+golden
    # proof would overstate the evidence.
    assert "targeted+golden" not in out.detail
    assert "tests/test_golden.py" in out.detail
    assert "5" in out.detail
