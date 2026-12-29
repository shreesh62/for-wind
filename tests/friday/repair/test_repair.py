"""Slice 7 self-repair: best/worst/every scenario."""
import threading
from pathlib import Path


from friday.human import KillSwitch
from friday.repair import (PatchProposal, RepairPipeline, TestResult,
                           diagnose)

TB = ('Traceback (most recent call last):\n'
      '  File "friday/calc.py", line 3, in add\n'
      'ValueError: bad input 42\n')
FAILED = "FAILED tests/friday/test_calc.py::test_add - assert 1 == 2\n"


def make_tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (src / "tests" / "test_golden.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    return src


def passing(cwd, targets):
    # proof the patch is live in the copy, not the original
    assert (Path(cwd) / "friday/calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a + b\n"
    return TestResult(passed=5, failed=0, output="5 passed")


def pipeline(tmp_path, src, **kw):
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    kw.setdefault("test_runner", passing)
    return RepairPipeline(src, tmp_path / "work", **kw)


FIX = PatchProposal({"friday/calc.py": "def add(a, b):\n    return a + b\n"},
                    rationale="fix add")


def test_diagnose_traceback_testfailure_log_garbage_huge():
    d = diagnose(TB)
    assert d.kind == "traceback" and d.exception == "ValueError"
    assert d.files == ["friday/calc.py"] and d.fingerprint
    d2 = diagnose(FAILED)
    assert d2.kind == "test_failure"
    assert d2.failing_tests == ["tests/friday/test_calc.py::test_add"]
    assert diagnose("2026 ERROR disk gone").kind == "log"
    assert diagnose("").kind == "unknown"
    assert diagnose("\x00\xff" * 100000).summary != ""  # never raises
    # fingerprint stable across volatile numbers
    assert diagnose(TB).fingerprint == diagnose(
        TB.replace("42", "99")).fingerprint


def test_best_case_promotes_and_snapshot_rolls_back(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src)
    out = pipe.repair(TB, FIX)
    assert out.status == "promoted", out.detail
    assert (src / "friday/calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a + b\n"
    assert pipe.audit.verify() is True
    assert pipe.rollback(out.snapshot_id) is True
    assert (src / "friday/calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a - b\n"


def test_patch_breaks_tests_no_promote_original_kept(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src, test_runner=lambda c, t: TestResult(
        passed=4, failed=1, output="1 failed"))
    out = pipe.repair(TB, FIX)
    assert out.status == "rejected_tests"
    assert (src / "friday/calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a - b\n"


def test_no_golden_tests_refuses(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src, golden_tests=[])
    assert pipe.repair(TB, FIX).status == "no_golden_tests"


def test_consequential_needs_approval_then_approved(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text("X = 1\n", encoding="utf-8")
    patch = PatchProposal({"friday/safety_gate.py": "X = 2\n"})
    pipe = pipeline(tmp_path, src,
                    test_runner=lambda c, t: TestResult(3, 0))
    out = pipe.repair(TB, patch)
    assert out.status == "needs_approval"
    assert out.consequential is True
    assert (src / "friday/safety_gate.py").read_text(encoding="utf-8") == "X = 1\n"
    # Same pipe (a new work dir would lose the audit), new approver.
    pipe.approve = lambda info: True
    out2 = pipe.repair(TB + "again", patch)
    assert out2.status == "promoted"
    assert (src / "friday/safety_gate.py").read_text(encoding="utf-8") == "X = 2\n"


def test_deletion_only_after_proof_and_approval(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "old.py").write_text("OLD = 1\n", encoding="utf-8")
    patch = PatchProposal({"friday/old.py": None})
    assert patch.is_consequential() is True
    pipe = pipeline(tmp_path, src,
                    test_runner=lambda c, t: TestResult(2, 0),
                    approve=lambda info: True)
    out = pipe.repair(TB, patch)
    assert out.status == "promoted"
    assert not (src / "friday/old.py").exists()
    assert pipe.rollback(out.snapshot_id) is True
    assert (src / "friday/old.py").exists()


def test_invalid_patch_traversal_secret_empty(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src)
    assert pipe.repair(TB, PatchProposal(
        {"../evil.py": "x"})).status == "invalid_patch"
    assert pipe.repair(TB, PatchProposal(
        {"/abs.py": "x"})).status == "invalid_patch"
    assert pipe.repair(TB, PatchProposal({})).status == "invalid_patch"
    assert pipe.repair(TB, PatchProposal(
        {"friday/x.py": "KEY='" + "nvapi-" + "1" * 16 + "'"})
    ).status == "invalid_patch"
    assert pipe.repair(TB, PatchProposal(
        {".git/config": "x"})).status == "invalid_patch"


def test_loop_prevention_and_budget(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src, max_attempts_per_fingerprint=2,
                    test_runner=lambda c, t: TestResult(0, 1))
    assert pipe.repair(TB, FIX).status == "rejected_tests"
    assert pipe.repair(TB, FIX).status == "loop_detected"
    other = PatchProposal({"friday/calc.py": "def add(a,b):\n    return b+a\n"})
    assert pipe.repair(TB, other).status == "rejected_tests"
    third = PatchProposal({"friday/calc.py": "def add(a,b):\n    return a+b+0\n"})
    assert pipe.repair(TB, third).status == "budget_exhausted"


def test_kill_switch_before_and_mid_repair(tmp_path):
    src = make_tree(tmp_path)
    kill = KillSwitch()
    kill.trip()
    pipe = pipeline(tmp_path, src, kill_switch=kill)
    assert pipe.repair(TB, FIX).status == "killed"
    kill.reset()

    def trip_runner(cwd, targets):
        kill.trip()
        return TestResult(5, 0)
    pipe2 = pipeline(tmp_path, src, kill_switch=kill,
                     test_runner=trip_runner)
    out = pipe2.repair(TB, FIX)
    assert out.status == "killed"
    assert (src / "friday/calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a - b\n"


def test_corrupt_worktree_aborts(tmp_path):
    src = make_tree(tmp_path)

    def corrupt(copy_root):
        (Path(copy_root) / "friday/calc.py").write_text("tampered\n", encoding="utf-8")
    pipe = pipeline(tmp_path, src, hooks={"after_copy": corrupt})
    out = pipe.repair(TB, FIX)
    assert out.status == "corrupt_worktree"
    assert (src / "friday/calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a - b\n"


def test_concurrent_repairs_one_busy(tmp_path):
    src = make_tree(tmp_path)
    started = threading.Event()
    release = threading.Event()

    def slow(cwd, targets):
        started.set()
        release.wait(5)
        return TestResult(5, 0)
    pipe = pipeline(tmp_path, src, test_runner=slow)
    results = []
    t = threading.Thread(
        target=lambda: results.append(pipe.repair(TB, FIX)))
    t.start()
    assert started.wait(5) is True
    other = PatchProposal({"friday/calc.py": "def add(a,b):\n    return b+a\n"})
    assert pipe.repair(TB + "x", other).status == "busy"
    release.set()
    t.join(5)
    assert results[0].status == "promoted"


def test_promote_failure_permission_diskfull_rolls_back(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "other.py").write_text("Y = 1\n", encoding="utf-8")
    patch = PatchProposal({
        "friday/calc.py": "def add(a, b):\n    return a + b\n",
        "friday/other.py": "Y = 2\n"})

    def boom(rel):
        if rel.endswith("other.py"):
            raise PermissionError("denied (simulated disk/perm)")
    pipe = pipeline(tmp_path, src,
                    test_runner=lambda c, t: TestResult(5, 0),
                    hooks={"before_promote_file": boom})
    out = pipe.repair(TB, patch)
    assert out.status == "failed_rolled_back"
    # first file was promoted then rolled back: original restored
    assert (src / "friday/calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a - b\n"
    assert (src / "friday/other.py").read_text(encoding="utf-8") == "Y = 1\n"
    assert pipe.audit.verify() is True


def test_audit_tamper_detected(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src)
    pipe.repair(TB, FIX)
    assert pipe.audit.verify() is True
    path = pipe.audit.path
    path.write_text(path.read_text(encoding="utf-8").replace("promoted", "promot3d"), encoding="utf-8")
    assert pipe.audit.verify() is False


def test_devanagari_error_and_patch(tmp_path):
    src = make_tree(tmp_path)
    patch = PatchProposal(
        {"friday/calc.py": "# जोड़ ठीक किया\n"
                           "def add(a, b):\n    return a + b\n"},
        rationale="हिंग्लिश error fix karo")
    pipe = pipeline(tmp_path, src,
                    test_runner=lambda c, t: TestResult(5, 0))
    out = pipe.repair("त्रुटि: जोड़ गलत है\n" + TB, patch)
    assert out.status == "promoted"
    assert "जोड़" in (src / "friday/calc.py").read_text(
        encoding="utf-8")


def test_timeout_result_rejected(tmp_path):
    src = make_tree(tmp_path)
    pipe = pipeline(tmp_path, src, test_runner=lambda c, t: TestResult(
        0, 1, "timeout", timed_out=True))
    assert pipe.repair(TB, FIX).status == "rejected_tests"


def test_windows_newline_translation_promotes_byte_exact(
        tmp_path, monkeypatch):
    """PC defect 2026-12-20: on Windows, Path.write_text translates
    \\n to \\r\\n, so the byte-exact verify after promotion failed
    and every gated approve rolled back (failed_rolled_back) while
    Linux stayed green. Simulate Windows text mode faithfully:
    write_text without newline='' turns every \\n into \\r\\n.
    Promotion must still land the patch byte-for-byte (LF, CRLF,
    mixed, no trailing newline) and rollback must restore the
    original bytes exactly."""
    src = make_tree(tmp_path)
    original = (src / "friday/calc.py").read_bytes()
    real_write_text = Path.write_text

    def windows_write_text(self, data, encoding=None, errors=None,
                           newline=None):
        if newline is None:  # Windows text mode translation
            data = data.replace("\n", "\r\n")
        return real_write_text(self, data, encoding=encoding,
                               errors=errors, newline="")

    monkeypatch.setattr(Path, "write_text", windows_write_text)
    content = "def add(a, b):\r\n    return a + b\n# tail no newline"
    patch = PatchProposal({"friday/calc.py": content},
                          rationale="windows newline fix")
    pipe = pipeline(tmp_path, src,
                    test_runner=lambda c, t: TestResult(5, 0))
    out = pipe.repair(TB, patch)
    assert out.status == "promoted", out.detail
    assert (src / "friday/calc.py").read_bytes() == \
        content.encode("utf-8")
    assert pipe.rollback(out.snapshot_id) is True
    assert (src / "friday/calc.py").read_bytes() == original


def test_promote_replace_permission_retry(tmp_path, monkeypatch):
    """Windows os.replace over a read-only destination raises
    PermissionError; promotion retries once after clearing the
    read-only bit instead of rolling back a proven patch."""
    import friday.repair.core as core
    src = make_tree(tmp_path)
    real_replace = core.os.replace
    calls = {"n": 0}

    def flaky_replace(tmp, dst):
        if str(dst).endswith("calc.py") and calls["n"] == 0:
            calls["n"] += 1
            raise PermissionError("read-only destination")
        return real_replace(tmp, dst)

    monkeypatch.setattr(core.os, "replace", flaky_replace)
    pipe = pipeline(tmp_path, src)
    out = pipe.repair(TB, FIX)
    assert out.status == "promoted", out.detail
    assert (src / "friday/calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a + b\n"
