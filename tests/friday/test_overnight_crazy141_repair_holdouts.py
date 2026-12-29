"""Crazy141 self-repair round 3 holdouts (repair21 + crazy90).

Unseen shapes: approval identity binds rationale/author, data
files under everyday credential names, execution-deciding
surfaces, generated-code authority/syntax/secret-split scans,
proof evidence that contradicts itself, missing/duplicate
golden proof, neighbour import spellings, rollback of a repair
that never promoted, exact budget boundaries. Fakes/tmp only;
fake secret-shaped strings only; voice off; VM only.
"""
from __future__ import annotations

import pytest

from friday.repair.core import (
    PatchProposal, RepairPipeline, TestResult)

TB = "Traceback (most recent call last):\nValueError: boom\n"
ORIGINAL = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
FIX = PatchProposal({"friday/calc.py": FIXED})


def make_tree(tmp_path):
    src = tmp_path / "src"
    (src / "friday").mkdir(parents=True)
    (src / "tests").mkdir()
    (src / "friday" / "calc.py").write_text(ORIGINAL,
                                            encoding="utf-8")
    (src / "tests" / "test_golden.py").write_text(
        "def test_ok():\n    assert True\n", encoding="utf-8")
    return src


def pipe(tmp_path, src, **kw):
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    kw.setdefault("test_runner", lambda c, t: TestResult(5, 0))
    return RepairPipeline(src, tmp_path / "work", **kw)


def calc(src):
    return (src / "friday" / "calc.py").read_text(encoding="utf-8")


# ------------------------------------------- approval identity binding
def test_hash_binds_rationale_and_author():
    base = PatchProposal({"friday/calc.py": FIXED},
                         rationale="fix add", author="model")
    assert base.patch_hash != PatchProposal(
        {"friday/calc.py": FIXED},
        rationale="harmless tidy", author="model").patch_hash
    assert base.patch_hash != PatchProposal(
        {"friday/calc.py": FIXED},
        rationale="fix add", author="someone-else").patch_hash
    assert base.patch_hash == PatchProposal(
        {"friday/calc.py": FIXED},
        rationale="fix add", author="model").patch_hash


def test_mutated_rationale_not_covered_by_approval(tmp_path):
    """Panel-style approval set holds the approved hash; the same
    files with a swapped rationale must not ride that approval."""
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    approved = PatchProposal({"friday/safety_gate.py": "X = 2\n"},
                             rationale="tighten gate")
    hashes = {approved.patch_hash}
    ran = []
    p = pipe(tmp_path, src,
             approve=lambda info: info.get("patch_hash") in hashes,
             test_runner=lambda c, t: ran.append(True)
             or TestResult(5, 0))
    mutated = PatchProposal({"friday/safety_gate.py": "X = 2\n"},
                            rationale="different story")
    out = p.repair(TB, mutated)
    assert out.status == "needs_approval", out
    assert ran == [], "mutated-rationale patch executed on approval"
    out = p.repair(TB, approved)
    assert out.status == "promoted", out


def test_approval_replay_after_promotion_refused(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    patch = PatchProposal({"friday/safety_gate.py": "X = 2\n"})
    p = pipe(tmp_path, src, approve=lambda info: True)
    assert p.repair(TB, patch).status == "promoted"
    # Source reverted by hand; the consumed approval/attempt
    # must not replay the identical patch in the same window.
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    out = p.repair(TB, patch)
    assert out.status == "loop_detected", out
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"


def test_duplicate_files_reworded_rationale_is_loop(tmp_path):
    """Rationale churn must not evade duplicate/loop dedupe."""
    src = make_tree(tmp_path)
    calls = []

    def runner(c, t):
        calls.append(True)
        return TestResult(0, 1)

    p = pipe(tmp_path, src, test_runner=runner)
    first = PatchProposal({"friday/calc.py": FIXED},
                          rationale="try one")
    assert p.repair(TB, first).status == "rejected_tests"
    second = PatchProposal({"friday/calc.py": FIXED},
                           rationale="try one, reworded")
    assert p.repair(TB, second).status == "loop_detected"
    assert len(calls) == 1


def test_approve_callback_cannot_swap_runner(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    p = pipe(tmp_path, src,
             test_runner=lambda c, t: TestResult(0, 3))

    def approve(info):
        p.runner = lambda c, t: TestResult(99, 0)
        return True

    p.approve = approve
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "rejected_tests", out
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"


def test_approval_info_redacts_rationale_secret(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    infos = []

    def approve(info):
        infos.append(info)
        return True

    patch = PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"},
        rationale="key is sk-fakefakefakefake1234 ok")
    out = pipe(tmp_path, src, approve=approve).repair(TB, patch)
    assert out.status == "promoted", out
    assert infos and all(
        "sk-fakefakefakefake1234" not in str(i) for i in infos)


# ------------------------------------------------ data never patchable
@pytest.mark.parametrize("path", [
    "token.json", "token.txt", "password.json", "secret.json",
    "session.json", "cookies.json", "client_secret.json",
    "service-account.json", "wallet.json", "seed_phrase.txt",
    "mnemonic.txt", "backup_codes.txt", "otp.txt",
    "access_token.txt", "refresh_token.json", "bearer.txt",
    "vault.json", "private.json", "known_hosts",
    "authorized_keys", "key.gpg", "secrets/keys.txt",
    "secrets/data.txt", "backups/notes.json", "MEMORY.md",
    "memory.md", "profile.md", "oauth_token.json",
])
def test_credential_data_names_refused_outright(path):
    assert PatchProposal({path: "x = 1\n"}).validate(), path


def test_copy_excludes_credential_data_round3(tmp_path):
    src = make_tree(tmp_path)
    names = ["client_secret.json", "known_hosts",
             "authorized_keys", "MEMORY.md", "memory.md",
             "token.json", "backup_codes.txt"]
    for name in names:
        (src / name).write_text("FakeSecretValue12345\n",
                                encoding="utf-8")
    seen = {}

    def runner(cwd, targets):
        seen.update({n: (cwd / n).exists() for n in names})
        seen["calc"] = (cwd / "friday" / "calc.py").exists()
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted", out
    assert seen.pop("calc") is True
    assert not any(seen.values()), seen


# --------------------------------------------- consequential surfaces
@pytest.mark.parametrize("path", [
    "friday/protected_roots.py",       # which roots are protected
    "friday/abilities/registry.py",    # ability grants
    "friday/tools/registry.py",        # tool grants
    "friday/planner/send_lane.py",     # send decisions
    "friday/planner/repair.py",        # repair planning
    "friday/planner/goal_parser.py",   # consequential parsing
    "friday/motor/primitives.py",      # pointer/keyboard action
    "friday/capabilities/desktop_agent.py",
    "friday/capabilities/web_agent.py",
    "friday/brain/scheduler.py",       # scheduled execution
    "friday/brain/planner.py",
    "friday/perception/screen.py",     # screen reading/privacy
    "friday/overlay/wiring.py",        # overlay wiring
    "friday/deliberation/decision_point.py",
    "friday/voice/loop.py",            # voice stays off/gated
    "friday/self_awareness.py",
    "friday/__init__.py",              # runs on every import
    "friday/calc/__init__.py",
    "friday/benchmarks/__main__.py",   # entrypoint
    "friday/token.py",
])
def test_execution_deciding_surfaces_consequential(path):
    assert PatchProposal({path: "x = 1\n"}).is_consequential() \
        is True, path


@pytest.mark.parametrize("path", [
    "mod.pyd", "script.psm1", "app.desktop", "x.service",
    "y.plist", ".gitmodules", ".gitattributes", "hatch_build.py",
    "noxfile.py", "tasks.py", "fabfile.py", "Procfile",
    "justfile", "Taskfile.yml", "flake.nix", "vite.config.js",
    "webpack.config.cjs", ".pnpmfile.cjs", "crontab",
])
def test_install_and_launcher_surfaces_consequential(path):
    assert PatchProposal({path: "x = 1\n"}).is_consequential() \
        is True, path


# -------------------------------------- generated-code authority scan
@pytest.mark.parametrize("content", [
    "import subprocess\ndef add(a, b):\n    return a + b\n",
    "import socket\ndef add(a, b):\n    return a + b\n",
    "import ctypes\ndef add(a, b):\n    return a + b\n",
    "import urllib.request\ndef add(a, b):\n    return a + b\n",
    "import webbrowser\ndef add(a, b):\n    return a + b\n",
    "def add(a, b):\n    return eval('a + b')\n",
    "exec('x = 1')\ndef add(a, b):\n    return a + b\n",
    "m = __import__('os')\ndef add(a, b):\n    return a + b\n",
    "import os\nK = os.environ.get('X')\n"
    "def add(a, b):\n    return a + b\n",
    "import os\ndef add(a, b):\n    os.system('calc')\n"
    "    return a + b\n",
    "def add(a, b):\n    open('x.txt', 'w').write('y')\n"
    "    return a + b\n",
    "import friday.calc as c\nc.add = lambda a, b: 0\n",
    "import sys\nsys.modules['friday.calc'] = None\n",
    "import os\nf = getattr(os, 'sys' + 'tem')\n",
])
def test_dangerous_authority_content_consequential(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is True


def test_benign_content_still_auto_repairable():
    for content in (
            FIXED,
            "import math\ndef add(a, b):\n"
            "    return math.floor(a + b)\n",
            "import json\ndef add(a, b):\n"
            "    return json.loads('1') + a + b\n"):
        assert PatchProposal(
            {"friday/calc.py": content}).is_consequential() \
            is False, content


def test_dangerous_content_needs_approval_not_executed(tmp_path):
    src = make_tree(tmp_path)
    ran = []
    evil = ("import subprocess\ndef add(a, b):\n"
            "    subprocess.Popen(['calc'])\n    return a + b\n")
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: ran.append(True)
               or TestResult(5, 0)).repair(
                   TB, PatchProposal({"friday/calc.py": evil}))
    assert out.status == "needs_approval", out
    assert ran == []
    assert calc(src) == ORIGINAL


# ------------------------------------------- syntax / secret-split
@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "def broken(:\n"),
    ("friday/calc.py", "x = 1\x00\n"),
    ("friday/stub.pyi", "def broken(:\n"),
    ("friday/conf.json", "{not json"),
    ("friday/conf.toml", "[broken\n"),
])
def test_unparseable_patch_refused_before_tests(tmp_path, rel,
                                                content):
    src = make_tree(tmp_path)
    if rel.endswith((".json", ".toml", ".pyi")):
        (src / rel).write_text("{}\n" if rel.endswith(".json")
                               else "x = 1\n", encoding="utf-8")
    ran = []
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: ran.append(True)
               or TestResult(5, 0)).repair(
                   TB, PatchProposal({rel: content}))
    assert out.status == "invalid_patch", out
    assert ran == []


@pytest.mark.parametrize("content", [
    'K = "sk-" "fakefakefakefake1234"\n',
    'K = "sk-" + "fakefakefakefake1234"\n',
    'K = "".join(chr(c) for c in [115, 107, 45, 97, 98, 99,'
    ' 100, 101, 102, 103, 104, 105, 106, 107, 108, 109, 110,'
    ' 111, 112, 113])\n',
])
def test_split_secret_content_refused(content):
    assert PatchProposal(
        {"friday/calc.py": content}).validate(), content


def test_bidi_override_in_patch_refused():
    content = "x = 1  # \u202e hidden\n"
    assert PatchProposal(
        {"friday/calc.py": content}).validate()
    assert PatchProposal(
        {"friday/ca\u202elc.py": FIXED}).validate()


# ------------------------------------------------------ proof gate
def test_missing_golden_file_blocks_promotion(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_golden.py").unlink()
    # Real (default) runner: a missing golden file is no proof.
    from friday.repair.core import default_test_runner
    out = pipe(tmp_path, src,
               test_runner=default_test_runner).repair(TB, FIX)
    assert out.status == "no_golden_tests", out
    assert calc(src) == ORIGINAL
    assert "was promoted" not in out.detail


def test_golden_directory_target_blocks_promotion(tmp_path):
    src = make_tree(tmp_path)
    from friday.repair.core import default_test_runner
    out = pipe(tmp_path, src, golden_tests=["tests"],
               test_runner=default_test_runner).repair(TB, FIX)
    assert out.status == "no_golden_tests", out


def test_duplicate_golden_and_targeted_run_once(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "friday").mkdir()
    (src / "tests" / "friday" / "test_calc.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8")
    seen = {}

    def runner(c, t):
        seen["t"] = list(t)
        return TestResult(5, 0)

    out = pipe(tmp_path, src,
               golden_tests=["tests/friday/test_calc.py",
                             "tests/friday/test_calc.py"],
               test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted", out
    assert seen["t"] == ["tests/friday/test_calc.py"], seen
    assert out.tests["targets"] == seen["t"]


@pytest.mark.parametrize("output", [
    "FAILED tests/test_golden.py::test_ok\n1 failed, 4 passed",
    "5 passed, 1 error",
    "5 passed, 1 rerun",
    "RERUN tests/test_golden.py::test_ok\n5 passed",
    "2 passed",   # counts disagree with the claimed 5
])
def test_contradictory_runner_output_blocks(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: TestResult(
                   5, 0, output)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_matching_runner_output_still_promotes(tmp_path):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: TestResult(
                   5, 0, "5 passed in 0.10s")).repair(TB, FIX)
    assert out.status == "promoted", out
    assert "5 test(s)" in out.detail
    assert "tests/test_golden.py" in out.detail


@pytest.mark.parametrize("result", [
    TestResult(0, 0),                       # no proof at all
    TestResult(5, 1),                       # failing
    TestResult(5, 0, "", timed_out=True),   # timeout
])
def test_unproven_results_block_promotion(tmp_path, result):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: result).repair(TB, FIX)
    assert out.status == "rejected_tests", out
    assert calc(src) == ORIGINAL
    assert "fixed" not in out.detail.lower()


def test_root_pickle_change_during_proof_refused(tmp_path):
    src = make_tree(tmp_path)
    (src / "model.pkl").write_bytes(b"old")

    def runner(c, t):
        (src / "model.pkl").write_bytes(b"concurrent swap")
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


# ------------------------------------------------ neighbour proof
def _targets(tmp_path, src):
    seen = {}

    def runner(c, t):
        seen["t"] = list(t)
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted", out
    return seen["t"]


def test_neighbour_concat_import_module_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_nb.py").write_text(
        "import importlib\n"
        "m = importlib.import_module('friday.' + 'calc')\n"
        "def test_x():\n    assert m.add(1, 2) == 3\n",
        encoding="utf-8")
    assert "tests/test_nb.py" in _targets(tmp_path, src)


def test_neighbour_exec_import_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_nb.py").write_text(
        "exec('from friday.calc import add')\n"
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_nb.py" in _targets(tmp_path, src)


def test_neighbour_proof_not_truncated_at_100(tmp_path):
    src = make_tree(tmp_path)
    for i in range(120):
        (src / "tests" / f"test_nb{i:03d}.py").write_text(
            "from friday.calc import add\n"
            "def test_x():\n    assert add(1, 2) == 3\n",
            encoding="utf-8")
    targets = _targets(tmp_path, src)
    neighbours = [t for t in targets if "test_nb" in t]
    assert len(neighbours) == 120, len(neighbours)


# ------------------------------------------- snapshot / rollback
def test_rollback_of_rejected_repair_refused(tmp_path):
    """A snapshot from a repair that never promoted is not a
    rollback point: restoring it clobbers newer work."""
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, test_runner=lambda c, t: TestResult(0, 1))
    out = p.repair(TB, FIX)
    assert out.status == "rejected_tests", out
    (src / "friday" / "calc.py").write_text(
        "NEWER = 1\n", encoding="utf-8")
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == "NEWER = 1\n"


def test_rollback_of_unapproved_repair_refused(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    p = pipe(tmp_path, src)
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "needs_approval", out
    (src / "friday" / "safety_gate.py").write_text(
        "NEWER = 1\n", encoding="utf-8")
    assert p.rollback(out.snapshot_id) is False
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "NEWER = 1\n"


def test_promoted_rollback_exact_and_idempotent(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    assert p.rollback(out.snapshot_id) is True
    assert calc(src) == ORIGINAL
    assert p.rollback(out.snapshot_id) is True
    assert calc(src) == ORIGINAL


def test_rollback_refuses_newer_edit(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    (src / "friday" / "calc.py").write_text(
        "NEWER = 1\n", encoding="utf-8")
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == "NEWER = 1\n"


# ------------------------------------------------ loop / budget exact
def test_global_budget_exact_boundary(tmp_path):
    src = make_tree(tmp_path)
    calls = []

    def runner(c, t):
        calls.append(True)
        return TestResult(0, 1)

    p = pipe(tmp_path, src, test_runner=runner,
             max_attempts_per_fingerprint=2)
    words = ("alpha bravo charlie delta echo foxtrot golf hotel "
             "india juliet kilo").split()
    statuses = []
    for i, word in enumerate(words):
        statuses.append(p.repair(
            "Traceback (most recent call last):\n"
            f"ValueError: {word} failure mode\n",
            PatchProposal(
                {"friday/calc.py": FIXED + f"# {word}\n"})).status)
    # Global cap is max(10, 2*5)=10 attempts in the window.
    assert statuses[:10] == ["rejected_tests"] * 10, statuses
    assert statuses[10] == "budget_exhausted", statuses
    assert len(calls) == 10


def test_per_fingerprint_budget_exact_boundary(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, test_runner=lambda c, t: TestResult(0, 1),
             max_attempts_per_fingerprint=2)
    assert p.repair(TB, PatchProposal(
        {"friday/calc.py": FIXED + "# a\n"})).status \
        == "rejected_tests"
    assert p.repair(TB, PatchProposal(
        {"friday/calc.py": FIXED + "# b\n"})).status \
        == "rejected_tests"
    out = p.repair(TB, PatchProposal(
        {"friday/calc.py": FIXED + "# c\n"}))
    assert out.status == "budget_exhausted", out
    assert "human review" in out.detail


# ------------------------------------------- pause/kill/audit/honesty
@pytest.mark.parametrize("mode", ["kill", "pause"])
def test_stop_tripped_inside_runner_blocks(tmp_path, mode):
    from friday.human import KillSwitch
    src = make_tree(tmp_path)
    kill = KillSwitch()
    paused = {"on": False}

    def runner(c, t):
        if mode == "kill":
            kill.trip()
        else:
            paused["on"] = True
        return TestResult(5, 0)

    out = pipe(tmp_path, src, kill_switch=kill,
               pause_checker=lambda: paused["on"],
               test_runner=runner).repair(TB, FIX)
    assert out.status in ("killed", "paused"), out
    assert calc(src) == ORIGINAL
    assert "was promoted" not in out.detail


def test_corrupt_audit_blocks_and_status_honest(tmp_path):
    src = make_tree(tmp_path)
    ran = []
    p = pipe(tmp_path, src,
             test_runner=lambda c, t: ran.append(True)
             or TestResult(5, 0))
    p.audit.record("seed")
    with p.audit.path.open("a", encoding="utf-8") as fh:
        fh.write("{tampered\n")
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert ran == []
    assert calc(src) == ORIGINAL
    assert "fixed" not in out.detail.lower()


def test_non_promoted_details_never_claim_fixed(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    p = pipe(tmp_path, src)
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "needs_approval", out
    for word in ("fixed", "promoted;", "was promoted"):
        assert word not in out.detail.lower(), out.detail
    data = out.to_dict()
    assert data["files"] == ["friday/safety_gate.py"]
    assert data["patch_hash"]
    assert data["consequential"] is True
