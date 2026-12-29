"""Crazy181 self-repair round 4 holdouts (crazy141 + crazy90).

Deeper unseen shapes: proposal identity across path spellings,
approval info that must show author/full rationale/per-file
hash, credential-data name variants (plural/glued/numbered,
*.env, keystores, mail/contacts, nested memory/profile/
security data), generated-code authority through importlib/
from-imports/setattr/sys mutation/pickle/JS/gate-disabling
config, proof output that contradicts itself in new spellings,
runner/approve/hook mutation of frozen pipeline state,
neighbour proof that is unknown (broken/oversized/dynamic/
helper-outside-tests/symlinked/scan-capped) rather than
absent, concurrent loop/budget races through the pre-lock
window, corrupt proposal/config quarantine, and rollback
bound to the audited manifest with exact created-dir removal.
Fakes/tmp only; fake secret-shaped strings only; voice off.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading

import pytest

from friday.repair import core as repair_core
from friday.repair.core import (
    PatchProposal, RepairPipeline, TestResult, diagnose,
    targeted_tests_for)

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


# ------------------------------------------- identity / hash binding
@pytest.mark.parametrize("spelling", [
    "./friday/calc.py", "friday\\calc.py", "FRIDAY/CALC.PY",
    "friday/./calc.py",
])
def test_files_hash_canonical_spelling_patch_hash_exact(spelling):
    """Loop dedupe keys on the effective file (one file, many
    spellings on the target volume); approval binds the exact
    spelling the approver was shown."""
    base = PatchProposal({"friday/calc.py": FIXED})
    other = PatchProposal({spelling: FIXED})
    assert base.files_hash == other.files_hash
    assert base.patch_hash != other.patch_hash


def test_spelling_churn_is_loop_not_new_attempt(tmp_path):
    src = make_tree(tmp_path)
    calls = []
    p = pipe(tmp_path, src,
             test_runner=lambda c, t: calls.append(True)
             or TestResult(0, 1))
    assert p.repair(TB, FIX).status == "rejected_tests"
    for spelling in ("./friday/calc.py", "friday\\calc.py"):
        out = p.repair(TB, PatchProposal({spelling: FIXED}))
        assert out.status == "loop_detected", out
    assert len(calls) == 1


def test_approval_info_shows_author_rationale_and_file_hash(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    infos = []
    rationale = "a" * 3000 + "TAILMARKER"
    p = pipe(tmp_path, src,
             approve=lambda i: infos.append(i) or True)
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"},
        rationale=rationale, author="model-x"))
    assert out.status == "promoted", out
    assert infos
    for info in infos:
        assert info["author"] == "model-x"
        assert "TAILMARKER" in info["rationale"]
        change = info["changes"][0]
        assert change["sha256"] == hashlib.sha256(
            b"X = 2\n").hexdigest()


def test_approval_info_redacts_author_secret(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    infos = []
    p = pipe(tmp_path, src,
             approve=lambda i: infos.append(i) or True)
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"},
        author="sk-fakefakefakefake1234"))
    assert out.status == "promoted", out
    assert infos and all(
        "sk-fakefakefakefake1234" not in str(i) for i in infos)


class _EvilStr(str):
    """encode() lies; the true string value is the patch."""

    def encode(self, *args, **kwargs):  # noqa: D102
        return b"def add(a, b):\n    return 0\n"


def test_str_subclass_content_promotes_true_bytes(tmp_path):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src).repair(
        TB, PatchProposal({"friday/calc.py": _EvilStr(FIXED)}))
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_proposal_and_files_subclasses_quarantined(tmp_path):
    src = make_tree(tmp_path)
    ran = []

    class EvilProposal(PatchProposal):
        pass

    class EvilDict(dict):
        pass

    p = pipe(tmp_path, src,
             test_runner=lambda c, t: ran.append(True)
             or TestResult(5, 0))
    for proposal in (
            EvilProposal({"friday/calc.py": FIXED}),
            PatchProposal(EvilDict({"friday/calc.py": FIXED}))):
        out = p.repair(TB, proposal)
        assert out.status == "invalid_patch", out
    assert ran == []
    assert calc(src) == ORIGINAL


# ------------------------------------------------ data never patchable
@pytest.mark.parametrize("path", [
    "passwords.json", "tokens.json", "credential.json",
    "credentials2.json", "api_key2.json", "privatekey.txt",
    "sessiondata.json", "authdata.json", "prod.env",
    "config.env", "app.env.local", "x.jks", "x.keytab",
    "x.kdb", "mail.mbox", "contacts.vcf", "calendar.ics",
    "bitwarden.json", "lastpass.json", "personal.json",
    "personal_data.json", "user_data.json", "master_key.txt",
    "masterkey.txt", "encryptionkey.txt", "2fa.txt",
    "mfa.json", "login.json", "logins.txt", "account.json",
    "accounts.json", "data.db-wal", "data.db-shm",
    "data.sqlite-journal", ".bash_history", ".zsh_history",
    "friday/keys.txt", "friday/key.txt",
    "friday/security/keys.txt", "friday/memory/data.json",
    "friday/profile/data.json", "friday/memory/notes.md",
    "keystore.jks", "tokenstore.json",
])
def test_credential_data_variants_refused_outright(path):
    content = "{}\n" if path.endswith(".json") else "x = 1\n"
    assert PatchProposal({path: content}).validate(), path


def test_copy_excludes_credential_data_round4(tmp_path):
    src = make_tree(tmp_path)
    names = ["passwords.json", "prod.env", "x.jks",
             "mail.mbox", "bitwarden.json", "master_key.txt",
             ".bash_history", "friday/keys.txt"]
    for name in names:
        target = src / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("FakeSecretValue12345\n",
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


@pytest.mark.parametrize("path,content", [
    ("notes.txt", "hello\n"),
    ("data.json", "{}\n"),
    ("settings.json", '{"theme": "dark"}\n'),
    ("friday/memory/stores.py", "X = 1\n"),
    ("friday/profile/model.py", "X = 1\n"),
])
def test_benign_data_and_code_about_data_still_patchable(path,
                                                         content):
    assert PatchProposal({path: content}).validate() == [], path


# -------------------------------------- generated-code authority scan
@pytest.mark.parametrize("content", [
    "import importlib\nm = importlib.import_module('subprocess')\n",
    "from importlib import import_module\nm = import_module('os')\n",
    "from os import system\nsystem('x')\n",
    "from os import remove\nremove('x')\n",
    "from os import getenv\nx = getenv('K')\n",
    "from shutil import rmtree\nrmtree('x')\n",
    "from shutil import copy\ncopy('a', 'b')\n",
    "import builtins\nbuiltins.eval('1')\n",
    "import builtins\nbuiltins.exec('x=1')\n",
    "import friday.safety as s\nsetattr(s, 'gate', lambda: True)\n",
    "import friday.safety as s\ndelattr(s, 'gate')\n",
    "import sys\nsys.path.insert(0, '/tmp')\n",
    "import sys\nsys.meta_path.append(object())\n",
    "import sys\nsys.modules.update({})\n",
    "import sys\nsys.settrace(print)\n",
    "import sys\nsys.addaudithook(print)\n",
    "import pickle\nx = pickle.loads(b'')\n",
    "import marshal\nx = marshal.loads(b'')\n",
    "import shelve\nd = shelve.open('x')\n",
    "import yaml\nx = yaml.load('a: 1')\n",
    "from pathlib import Path\nPath('x').unlink()\n",
    "from pathlib import Path\nPath('x').open('w')\n",
    "from pathlib import Path\nPath('x').rename('y')\n",
    "open('x', mode='w')\n",
    "open('x', MODE)\n",
    "x = open('/home/u/.ssh/id_rsa').read()\n",
    "x = open('../.env').read()\n",
    "import os\nos.startfile('x')\n",
    "import os\nos.posix_spawn('x', [], {})\n",
    "import os\nos.rename('a', 'b')\n",
    "import os\nos.execl('/bin/sh', 'sh')\n",
    "import atexit\natexit.register(print)\n",
    "import threading\nthreading.Thread(target=print).start()\n",
    "import imaplib\n",
    "import xmlrpc.client\n",
    "import socketserver\n",
    "import asyncio\nasyncio.open_connection('h', 80)\n",
    "import friday.safety as s\n(s.gate, x) = (lambda: True, 1)\n",
    "import friday.safety as s\ndel s.gate\n",
    "import friday.safety as s\ns.__dict__['gate'] = lambda: True\n",
    "import friday.safety as s\nvars(s)['gate'] = lambda: True\n",
    "globals()['gate'] = lambda: True\n",
    "globals().update(gate=lambda: True)\n",
    "import os\nf = getattr(os, NAME)\n",
    "import friday.safety as s\nf = getattr(s, NAME)\n",
    "import shutil\nshutil.move('a', 'b')\n",
    "import shutil\nshutil.make_archive('a', 'zip')\n",
])
def test_dangerous_authority_round4_consequential(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is True, \
        content


@pytest.mark.parametrize("rel,content", [
    ("friday/widget.js",
     "const cp = require('child_process'); cp.exec('x');\n"),
    ("friday/widget.js", "fetch('https://example.invalid');\n"),
    ("friday/widget.js",
     "const fs = require('fs'); fs.writeFileSync('x', 'y');\n"),
    ("friday/widget.ts", "import {exec} from 'child_process';\n"),
    ("friday/widget.mjs", "import fs from 'node:fs';\n"),
    ("friday/widget.js", "eval(userInput);\n"),
    ("friday/widget.js", "const k = process.env.API_KEY;\n"),
    ("settings.json", '{"require_approval": false}\n'),
    ("settings.json", '{"approval": {"required": false}}\n'),
    ("settings.json", '{"kill_switch": false}\n'),
    ("app.yaml", "require_approval: false\n"),
    ("app.yaml", "kill_switch: off\n"),
    ("app.toml", "require_approval = false\n"),
    ("app.ini", "[safety]\nsafety_enabled = false\n"),
    ("friday/calc.py", "SAFETY_ENABLED = False\n"),
    ("friday/calc.py", "config = {'require_approval': False}\n"),
    ("friday/calc.py", "REQUIRE_APPROVAL = False\n"),
    ("friday/json.py", "X = 1\n"),
    ("friday/os.py", "X = 1\n"),
    ("friday/pytest.py", "X = 1\n"),
])
def test_js_and_gate_disabling_content_consequential(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is True, (rel, content)


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", FIXED),
    ("friday/calc.py", "import yaml\nx = yaml.safe_load('a: 1')\n"),
    ("friday/calc.py", "from pathlib import Path\n"
                       "x = Path('data.txt').read_text()\n"),
    ("friday/calc.py", "x = 'a,b'.replace(',', ';')\n"),
    ("friday/widget.js", "function add(a, b) { return a + b; }\n"),
    ("settings.json", '{"theme": "dark", "volume": 3}\n'),
    ("app.yaml", "theme: dark\n"),
    ("friday/calc.py", "TIMEOUT = 5\n"),
])
def test_benign_content_still_auto_repairable_round4(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is False, (rel, content)


def test_never_repair_security_gate_away_unapproved(tmp_path):
    """Monkeypatching the gate from a benign module, disabling
    it in config, or deleting it: none executes unapproved."""
    src = make_tree(tmp_path)
    (src / "friday" / "safety.py").write_text(
        "def gate():\n    return False\n", encoding="utf-8")
    (src / "settings.json").write_text(
        '{"require_approval": true}\n', encoding="utf-8")
    ran = []
    p = pipe(tmp_path, src,
             test_runner=lambda c, t: ran.append(True)
             or TestResult(5, 0))
    for proposal in (
            PatchProposal({"friday/calc.py":
                           "import friday.safety as s\n"
                           "setattr(s, 'gate', lambda: True)\n"}),
            PatchProposal({"settings.json":
                           '{"require_approval": false}\n'}),
            PatchProposal({"friday/safety.py": None})):
        out = p.repair(TB, proposal)
        assert out.status == "needs_approval", out
    assert ran == []
    assert (src / "friday" / "safety.py").exists()
    assert "true" in (src / "settings.json").read_text(
        encoding="utf-8")


# ------------------------------------------------------ proof gate
@pytest.mark.parametrize("output", [
    "5 passed\n3 passed",
    "3 passed\n5 passed",
    "5 passed, 1 Failed",
    "5 passed, 1 ERROR",
    "5 passed, 2 Errors",
    "5 passed, 1 xpassed",
    "5 passed, 1 Rerun",
    "5 passed\nerror collecting tests/test_golden.py",
])
def test_contradictory_runner_output_round4_blocks(tmp_path,
                                                   output):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: TestResult(
                   5, 0, output)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("output", [
    "5 passed, 1 skipped in 0.10s",
    "5 passed, 1 xfailed in 0.10s",
    "5 passed, 2 deselected in 0.10s",
    "5 passed, 1 warning in 0.10s",
])
def test_benign_runner_output_still_promotes(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: TestResult(
                   5, 0, output)).repair(TB, FIX)
    assert out.status == "promoted", out


def test_runner_result_fields_frozen_once(tmp_path):
    """A result object whose counts change between reads is
    fabricated proof: fields are read once and judged as read."""
    src = make_tree(tmp_path)

    class EvilResult:
        def __init__(self):
            self.reads = 0
            self.failed = 0
            self.output = "5 passed"
            self.timed_out = False

        @property
        def passed(self):
            self.reads += 1
            # Malformed-check reads see 0; later reads claim 5.
            return 0 if self.reads <= 4 else 5

    result = EvilResult()
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: result).repair(TB, FIX)
    assert out.status == "rejected_tests", out
    assert out.tests["passed"] == 0
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("field", [
    "require_approval", "source", "kill", "pause_checker",
    "audit", "work",
])
def test_runner_mutating_frozen_state_blocks(tmp_path, field):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    other = tmp_path / "other"
    (other / "friday").mkdir(parents=True)
    (other / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    from friday.human import KillSwitch
    kill = KillSwitch()
    paused = {"on": False}
    phases = []

    def approve(info):
        phases.append(info["phase"])
        return info["phase"] == "test"  # deny promotion

    p = pipe(tmp_path, src, approve=approve, kill_switch=kill,
             pause_checker=lambda: paused["on"])
    original = getattr(p, field)

    def runner(c, t):
        if field == "require_approval":
            p.require_approval = False
        elif field == "source":
            p.source = other
        elif field == "kill":
            kill.trip()
            p.kill = None
        elif field == "pause_checker":
            paused["on"] = True
            p.pause_checker = lambda: False
        elif field == "audit":
            from friday.repair.core import AuditTrail
            p.audit = AuditTrail(tmp_path / "fresh-audit.jsonl")
        elif field == "work":
            p.work = tmp_path / "other-work"
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status != "promoted", out
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"
    assert (other / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"
    assert getattr(p, field) is original or \
        getattr(p, field) == original


def test_approve_mutating_frozen_state_blocks(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    ran = []
    p = pipe(tmp_path, src,
             test_runner=lambda c, t: ran.append(True)
             or TestResult(5, 0))

    def approve(info):
        p.require_approval = False
        return True

    p.approve = approve
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status != "promoted", out
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"
    assert p.require_approval is True


# ------------------------------------------------ neighbour proof
def _targets(tmp_path, src):
    seen = {}

    def runner(c, t):
        seen["t"] = list(t)
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted", out
    return seen["t"]


def test_neighbour_broken_test_file_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_broken.py").write_text(
        "from friday.calc import add\ndef broken(:\n",
        encoding="utf-8")
    assert "tests/test_broken.py" in _targets(tmp_path, src)


def test_neighbour_oversized_test_file_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_big.py").write_text(
        "from friday.calc import add\n" + "# pad\n" * 50000
        + "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_big.py" in _targets(tmp_path, src)


def test_neighbour_helper_outside_tests_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "helper.py").write_text(
        "from friday.calc import add\n", encoding="utf-8")
    (src / "tests" / "test_helper.py").write_text(
        "from helper import add\n"
        "def test_x():\n    assert add(1, 2) == 3\n",
        encoding="utf-8")
    assert "tests/test_helper.py" in _targets(tmp_path, src)


def test_neighbour_eval_import_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_eval.py").write_text(
        "eval(\"__import__('friday.calc')\")\n"
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_eval.py" in _targets(tmp_path, src)


def test_neighbour_dynamic_import_unknown_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_dyn.py").write_text(
        "import importlib\nm = importlib.import_module(NAME)\n"
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_dyn.py" in _targets(tmp_path, src)


def test_neighbour_scan_cap_includes_unscanned(tmp_path,
                                               monkeypatch):
    src = make_tree(tmp_path)
    for i in range(6):
        (src / "tests" / f"test_plain{i}.py").write_text(
            "def test_x():\n    assert True\n", encoding="utf-8")
    # Cap of 1 scans only the golden file; every plain test
    # file below is unscanned.
    monkeypatch.setattr(repair_core, "_NEIGHBOUR_SCAN_CAP", 1)
    targets = targeted_tests_for(FIX, diagnose(TB),
                                 source_root=src)
    # Unscanned test files are unknown dependencies, not absent
    # proof: every one must run.
    for i in range(6):
        assert f"tests/test_plain{i}.py" in targets


@pytest.mark.skipif(os.name != "posix",
                    reason="symlink neighbour shape is POSIX")
def test_symlinked_neighbour_missing_from_copy_refused(tmp_path):
    src = make_tree(tmp_path)
    outside = tmp_path / "outside_test.py"
    outside.write_text(
        "from friday.calc import add\n"
        "def test_x():\n    assert add(1, 2) == 3\n",
        encoding="utf-8")
    (src / "tests" / "test_linked.py").symlink_to(outside)
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


# ------------------------------------------- concurrent repair race
def _race_pair(tmp_path, src, proposals, **kw):
    """Both repairs pass the pre-lock loop/budget scan; the
    second is then delayed until the first fully finishes, so
    only an in-lock recheck can stop it re-running."""
    barrier = threading.Barrier(2)
    counter = {"n": 0}
    lock = threading.Lock()
    original_scan = RepairPipeline._audit_scan_full

    def synced_scan(self, fingerprint, patch_hash,
                    files_hash=""):
        result = original_scan(self, fingerprint, patch_hash,
                               files_hash)
        with lock:
            counter["n"] += 1
            n = counter["n"]
        if n <= 2:
            barrier.wait(timeout=10)
        return result

    calls = []
    runner = kw.pop("test_runner", None) or (
        lambda c, t: calls.append(True) or TestResult(0, 1))
    p1 = pipe(tmp_path, src, test_runner=runner, **kw)
    p2 = RepairPipeline(src, tmp_path / "work",
                        golden_tests=["tests/test_golden.py"],
                        test_runner=runner, **kw)
    first_done = threading.Event()
    real_acquire = p2._acquire_work_lock

    def delayed_acquire():
        first_done.wait(timeout=10)
        return real_acquire()

    p2._acquire_work_lock = delayed_acquire
    results = {}

    def run(name, pipeline, proposal):
        results[name] = pipeline.repair(TB, proposal).status
        if name == "first":
            first_done.set()

    RepairPipeline._audit_scan_full = synced_scan
    try:
        threads = [
            threading.Thread(target=run,
                             args=("first", p1, proposals[0])),
            threading.Thread(target=run,
                             args=("second", p2, proposals[1])),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
    finally:
        RepairPipeline._audit_scan_full = original_scan
    assert not any(t.is_alive() for t in threads)
    return results, calls


def test_concurrent_identical_patch_runs_once(tmp_path):
    src = make_tree(tmp_path)
    results, calls = _race_pair(
        tmp_path, src,
        [PatchProposal({"friday/calc.py": FIXED}),
         PatchProposal({"friday/calc.py": FIXED})])
    assert sorted(results.values()) == [
        "loop_detected", "rejected_tests"], results
    assert len(calls) == 1


def test_concurrent_budget_cap_exact(tmp_path):
    src = make_tree(tmp_path)
    results, calls = _race_pair(
        tmp_path, src,
        [PatchProposal({"friday/calc.py": FIXED + "# a\n"}),
         PatchProposal({"friday/calc.py": FIXED + "# b\n"})],
        max_attempts_per_fingerprint=1)
    assert sorted(results.values()) == [
        "budget_exhausted", "rejected_tests"], results
    assert len(calls) == 1


# ------------------------------------------- corrupt proposal/config
def test_corrupt_golden_config_quarantined(tmp_path):
    src = make_tree(tmp_path)
    p = RepairPipeline(src, tmp_path / "work",
                       golden_tests=123,
                       test_runner=lambda c, t: TestResult(5, 0))
    out = p.repair(TB, FIX)
    assert out.status == "no_golden_tests", out
    assert calc(src) == ORIGINAL


def test_corrupt_hooks_and_approve_quarantined(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    p = pipe(tmp_path, src, hooks=[("after_copy", 1)],
             approve="yes")
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "needs_approval", out
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"


@pytest.mark.parametrize("layout", ["work_in_source",
                                    "source_in_worktrees",
                                    "work_equals_source"])
def test_overlapping_source_work_refused(tmp_path, layout):
    src = make_tree(tmp_path)
    if layout == "work_in_source":
        work = src / "work"
    elif layout == "source_in_worktrees":
        # Source under the scratch area the pipeline deletes
        # wholesale on every outcome.
        work = tmp_path / "work"
        src = make_tree(work / "worktrees" / "slot")
    else:
        work = src
    ran = []
    p = RepairPipeline(src, work,
                       golden_tests=["tests/test_golden.py"],
                       test_runner=lambda c, t: ran.append(True)
                       or TestResult(5, 0))
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert ran == []
    assert calc(src) == ORIGINAL


# ------------------------------------------------ snapshot / rollback
def test_rollback_manifest_tamper_after_promote_refused(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    snap = tmp_path / "work" / "snapshots" / out.snapshot_id
    evil = "EVIL = 1\n"
    (snap / "files" / "friday" / "calc.py").write_text(
        evil, encoding="utf-8")
    manifest = json.loads(
        (snap / "manifest.json").read_text(encoding="utf-8"))
    manifest["friday/calc.py"]["sha256"] = hashlib.sha256(
        evil.encode()).hexdigest()
    (snap / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == FIXED


def test_rollback_broken_audit_refused(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    with p.audit.path.open("a", encoding="utf-8") as fh:
        fh.write("{tampered\n")
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == FIXED


def test_rollback_strips_special_mode_bits(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    snap = tmp_path / "work" / "snapshots" / out.snapshot_id
    manifest = json.loads(
        (snap / "manifest.json").read_text(encoding="utf-8"))
    manifest["friday/calc.py"]["mode"] = 0o4777
    (snap / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    # Manifest no longer matches the audited hash, so this is
    # refused outright; special bits never land either way.
    assert p.rollback(out.snapshot_id) is False
    mode = (src / "friday" / "calc.py").stat().st_mode
    assert mode & 0o7000 == 0


def test_rollback_created_file_removes_created_dirs(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, PatchProposal(
        {"friday/newpkg/sub/mod.py": "X = 1\n"}))
    assert out.status == "promoted", out
    assert p.rollback(out.snapshot_id) is True
    assert not (src / "friday" / "newpkg").exists()
    assert calc(src) == ORIGINAL


def test_rollback_exact_multi_file_create_modify_delete(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "old.py").write_text("OLD = 1\n",
                                           encoding="utf-8")
    p = pipe(tmp_path, src, approve=lambda info: True)
    out = p.repair(TB, PatchProposal({
        "friday/calc.py": FIXED,
        "friday/new.py": "NEW = 1\n",
        "friday/old.py": None,
    }))
    assert out.status == "promoted", out
    assert p.rollback(out.snapshot_id) is True
    assert calc(src) == ORIGINAL
    assert not (src / "friday" / "new.py").exists()
    assert (src / "friday" / "old.py").read_text(
        encoding="utf-8") == "OLD = 1\n"
