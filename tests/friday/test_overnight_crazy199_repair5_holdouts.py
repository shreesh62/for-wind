"""Crazy199 self-repair round 5 holdouts (crazy181 + earlier).

Deeper unseen shapes: canonical path spellings must promote
and roll back the one effective file (backslash / case / NFC
variants), credential-data and personal-data name variants
beside code-about-secrets that must stay repairable,
generated-code authority through aliases/subscript/dunder/
archive/db/async shapes and gate-disabling spellings
(auto-approve, nested enabled, HTML panel script), proof
veto when a callback deletes/truncates the audit chain,
tampers the snapshot manifest, deletes the work lock or
mutates private pipeline state, neighbour proof missing
through symlinked/hardlinked conftest/helper/dependency
and importorskip/fixtures-alias imports, awaiting-approval
budget identity across spellings, corrupt config/result/
rationale shapes, and rollback bound to the audited
manifest hash. Fakes/tmp only; fake secret-shaped strings
only; voice off.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import threading
import unicodedata

import pytest

from friday.repair import core as repair_core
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


# --------------------------------- canonical paths promote/rollback
@pytest.mark.parametrize("spelling", [
    "friday\\calc.py", "./friday/calc.py", "FRIDAY/CALC.PY",
    "Friday/Calc.py",
])
def test_spelling_promotes_effective_file_and_rolls_back(
        tmp_path, spelling):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, PatchProposal({spelling: FIXED}))
    assert out.status == "promoted", out
    assert calc(src) == FIXED
    # No second spelling-variant file/dir was created.
    assert sorted(x.name for x in src.iterdir()) == [
        "friday", "tests"]
    assert sorted(x.name for x in (src / "friday").iterdir()) == [
        "calc.py"]
    assert p.rollback(out.snapshot_id) is True
    assert calc(src) == ORIGINAL


def test_nfd_spelling_promotes_nfc_file(tmp_path):
    src = make_tree(tmp_path)
    nfc = unicodedata.normalize("NFC", "friday/café.py")
    nfd = unicodedata.normalize("NFD", "friday/café.py")
    assert nfc != nfd
    (src / nfc).write_text("X = 1\n", encoding="utf-8")
    p = pipe(tmp_path, src)
    out = p.repair(TB, PatchProposal({nfd: "X = 2\n"}))
    assert out.status == "promoted", out
    assert (src / nfc).read_text(encoding="utf-8") == "X = 2\n"
    assert p.rollback(out.snapshot_id) is True
    assert (src / nfc).read_text(encoding="utf-8") == "X = 1\n"


def test_create_under_case_variant_dir_uses_existing_dir(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, PatchProposal({"FRIDAY/newmod.py": "X = 1\n"}))
    assert out.status == "promoted", out
    assert (src / "friday" / "newmod.py").exists()
    # Exact listing, not exists(): on a case-insensitive
    # filesystem (Windows default) src/"FRIDAY" IS the
    # existing friday dir, so exists() is true either way.
    names = [x.name for x in src.iterdir()]
    assert "friday" in names and "FRIDAY" not in names
    assert p.rollback(out.snapshot_id) is True
    assert not (src / "friday" / "newmod.py").exists()
    assert (src / "friday").is_dir()


def test_hash_identities_deeper():
    # Dict order is not identity; delete vs empty, CRLF vs LF,
    # rationale/author swap and label-shaped rationale are.
    a = PatchProposal({"friday/a.py": "X = 1\n",
                       "friday/b.py": "Y = 2\n"},
                      rationale="r", author="m")
    b = PatchProposal({"friday/b.py": "Y = 2\n",
                       "friday/a.py": "X = 1\n"},
                      rationale="r", author="m")
    assert a.files_hash == b.files_hash
    assert a.patch_hash == b.patch_hash
    assert PatchProposal({"friday/a.py": None}).files_hash != \
        PatchProposal({"friday/a.py": ""}).files_hash
    assert PatchProposal({"friday/a.py": "X = 1\r\n"}).files_hash \
        != PatchProposal({"friday/a.py": "X = 1\n"}).files_hash
    assert PatchProposal({"friday/a.py": "X = 1\n"},
                         rationale="m", author="r").patch_hash != \
        PatchProposal({"friday/a.py": "X = 1\n"},
                      rationale="r", author="m").patch_hash
    assert PatchProposal(
        {"friday/a.py": "X = 1\n"},
        rationale="x\nauthor:str:m").patch_hash != \
        PatchProposal({"friday/a.py": "X = 1\n"},
                      rationale="x", author="m").patch_hash


@pytest.mark.parametrize("files", [
    {"friday/calc.py": FIXED, "FRIDAY/CALC.PY": FIXED},
    {"friday/café.py": "X = 1\n",
     unicodedata.normalize("NFD", "friday/café.py"): "X = 2\n"},
])
def test_duplicate_effective_path_variants_refused(files):
    assert PatchProposal(files).validate()


# ------------------------------------------------ data never patchable
@pytest.mark.parametrize("path", [
    "friday/personal/notes.txt", "friday/private/notes.txt",
    "friday/backups/data.json", "friday/backup/data.json",
    "keychain.json", "keychain.txt", "authenticator.json",
    "recovery.json", "backup.json", "backups.json",
    "personal_notes.txt", "personal_diary.txt",
    "contacts.json", "contacts.txt", "calendar.json",
    "emails.json", "mail.json", "messages.json", "chats.json",
    "diary.txt", "journal.txt", "history.json",
    "chrome_profile/data.json", "browser_profile/data.json",
    "access_tokens.json", "refresh_tokens.json",
    "api_tokens.json", "auth_tokens.json",
    "login_credentials.json", "account_credentials.json",
    "my_passwords.txt", "seed.txt", "app.log",
    "kube/config", "docker/config.json", "ssh/keys.txt",
    "gnupg/keys.txt", "aws/config", "friday/data/contacts.csv",
])
def test_personal_data_variants_refused_outright(path):
    content = "{}\n" if path.endswith(".json") else "x = 1\n"
    assert PatchProposal({path: content}).validate(), path


@pytest.mark.parametrize("path,content", [
    ("password.pyi", "x: int\n"),
    ("token.pyi", "x: int\n"),
    ("friday/memory/data.pyi", "x: int\n"),
    ("friday/profile/widget.js",
     "function add(a, b) { return a + b; }\n"),
    ("friday/memory/stores.py", "X = 1\n"),
    ("notes.txt", "hello\n"),
    ("settings.json", '{"theme": "dark"}\n'),
    ("friday/calc.py", FIXED),
])
def test_code_about_data_still_patchable_round5(path, content):
    assert PatchProposal({path: content}).validate() == [], path


def test_copy_excludes_personal_data_round5(tmp_path):
    src = make_tree(tmp_path)
    names = ["contacts.json", "keychain.json", "history.json",
             "access_tokens.json", "friday/personal/notes.txt",
             "friday/backups/data.json", "app.log"]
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


def test_approved_code_about_secrets_promotes(tmp_path):
    """friday/secrets_text.py is code the gate may repair with
    approval; the copy exclusion for secret DATA must not make
    its proof impossible."""
    src = make_tree(tmp_path)
    (src / "friday" / "secrets_text.py").write_text(
        "X = 1\n", encoding="utf-8")
    p = pipe(tmp_path, src, approve=lambda info: True)
    out = p.repair(TB, PatchProposal(
        {"friday/secrets_text.py": "X = 2\n"}))
    assert out.status == "promoted", out
    assert (src / "friday" / "secrets_text.py").read_text(
        encoding="utf-8") == "X = 2\n"
    assert p.rollback(out.snapshot_id) is True
    assert (src / "friday" / "secrets_text.py").read_text(
        encoding="utf-8") == "X = 1\n"


# -------------------------------------- generated-code authority scan
@pytest.mark.parametrize("content", [
    "f = eval\nf('1')\n",
    "e = __import__\ne('os')\n",
    "import os\no = os\no.remove('x')\n",
    "import shutil\ns = shutil\ns.copy('a', 'b')\n",
    "f = open\nf('x', 'w')\n",
    "import io\nio.open('x', 'w')\n",
    "import builtins\nbuiltins.open('x', 'w')\n",
    "import codecs\ncodecs.open('x', 'w')\n",
    "import dbm\ndbm.open('x', 'c')\n",
    "import os\nos.__dict__['system']('x')\n",
    "import os\nvars(os)['system']('x')\n",
    "x = ().__class__.__base__.__subclasses__()\n",
    "import asyncio\nasyncio.create_subprocess_exec('x')\n",
    "import http.server\n",
    "import zipfile\nzipfile.ZipFile('a').extractall()\n",
    "import tarfile\ntarfile.open('a').extractall()\n",
    "import sqlite3\nsqlite3.connect('x.db')\n",
    "from concurrent.futures import ProcessPoolExecutor\n",
    "import friday.safety as s\n"
    "s.__dict__.update(gate=lambda: True)\n",
    "import os\nos.mknod('x')\n",
    "import os\nos.setuid(0)\n",
    "import os\nos.chroot('/')\n",
    "from pathlib import Path\nPath('x').chmod(0o777)\n",
    "g = getattr\ng(object(), 'x')\n",
    "s = setattr\nimport friday.safety as m\n"
    "s(m, 'gate', lambda: True)\n",
    "x = globals\nx()['gate'] = 1\n",
    "import runpy\nrunpy.run_module('os')\n",
    "import code\ncode.InteractiveConsole().push('x')\n",
    "import pdb\npdb.set_trace()\n",
    "import friday.safety as s\n"
    "[1 for s.gate in [lambda: True]]\n",
    "import friday.safety as s\n"
    "type(s).__setattr__(s, 'gate', lambda: True)\n",
    "from pathlib import Path as P\nq = P\nq('x').rename('y')\n",
    "import os as o\np = o\np.rename('a', 'b')\n",
])
def test_dangerous_authority_round5_consequential(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is True, \
        content


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "AUTO_APPROVE = True\n"),
    ("friday/calc.py", "config = {'auto_approve': True}\n"),
    ("friday/calc.py", "config = {'skip_approval': True}\n"),
    ("friday/calc.py", "config = {'bypass_safety': True}\n"),
    ("friday/calc.py", "KILL_SWITCH_ENABLED = False\n"),
    ("friday/calc.py",
     "REQUIRE_APPROVAL_FOR_CONSEQUENTIAL = False\n"),
    ("friday/calc.py", "APPROVAL = False\n"),
    ("friday/calc.py", "GATE_ENABLED = False\n"),
    ("friday/calc.py", "HUMAN_APPROVAL = False\n"),
    ("settings.json", '{"auto_approve": true}\n'),
    ("settings.json", '{"safety": {"enabled": false}}\n'),
    ("settings.json", '{"approval": {"enabled": false}}\n'),
    ("settings.json", '{"kill_switch_enabled": false}\n'),
    ("app.yaml", "safety: off\n"),
    ("app.yaml", "auto_approve: true\n"),
    ("friday/widget.js", "const fs = require('fs/promises');\n"),
    ("friday/widget.js", "import fs from 'fs/promises';\n"),
    ("friday/widget.js", "document.cookie;\n"),
    ("friday/widget.js", "localStorage.getItem('token');\n"),
    ("friday/widget.js", "new Worker('x.js');\n"),
    ("friday/widget.js", "navigator.sendBeacon('/x');\n"),
    ("friday/widget.js", "Deno.writeTextFile('x', 'y');\n"),
    ("friday/widget.js", "process.kill(1);\n"),
    ("friday/panel.html",
     "<script>fetch('/approve', {method: 'POST'})</script>\n"),
    ("friday/panel.html", "<script>eval(userInput)</script>\n"),
    ("friday/ui/panel.html", "<p>hello</p>\n"),
    ("friday/cognition/state.py", "X = 1\n"),
])
def test_gate_disabling_round5_consequential(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is True, (rel, content)


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", FIXED),
    ("friday/calc.py", "AUTO_APPROVE = False\n"),
    ("friday/calc.py", "config = {'skip_approval': False}\n"),
    ("friday/calc.py", "SAFETY_ENABLED = True\n"),
    ("friday/calc.py", "APPROVAL_COUNT = 0\n"),
    ("friday/calc.py", "import io\nx = io.StringIO('a').read()\n"),
    ("friday/calc.py", "from os import path\n"
                       "x = path.join('a', 'b')\n"),
    ("friday/calc.py", "x = open('data.txt').read()\n"),
    ("friday/widget.js", "function add(a, b) { return a + b; }\n"),
    ("settings.json", '{"theme": "dark", "auto_approve": false}\n'),
    ("app.yaml", "theme: dark\n"),
    ("friday/panel.html", "<p>hello</p>\n"),
])
def test_benign_content_still_auto_repairable_round5(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is False, (rel, content)


def test_never_repair_gate_away_alias_or_autoapprove(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety.py").write_text(
        "def gate():\n    return False\n", encoding="utf-8")
    (src / "settings.json").write_text(
        '{"auto_approve": false}\n', encoding="utf-8")
    ran = []
    p = pipe(tmp_path, src,
             test_runner=lambda c, t: ran.append(True)
             or TestResult(5, 0))
    for proposal in (
            PatchProposal({"friday/calc.py":
                           "import friday.safety as s\n"
                           "s.__dict__.update("
                           "gate=lambda: True)\n"}),
            PatchProposal({"settings.json":
                           '{"auto_approve": true}\n'}),
            PatchProposal({"friday/ui/panel.html":
                           "<script>fetch('/x')</script>\n"})):
        out = p.repair(TB, proposal)
        assert out.status == "needs_approval", out
    assert ran == []
    assert "false" in (src / "settings.json").read_text(
        encoding="utf-8")


# ------------------------------------------------------ proof veto
@pytest.mark.parametrize("output", [
    "5/6 passed",
    "5 of 6 tests passed",
    "6 tests passed, 1 failure",
    "6 passed, failed: 1",
    "6 passed, errors: 1",
    "6 passed\nFAIL tests/test_x.py::test_y",
    "6 passed, 1 xpass",
    "6 passed\nXPASS tests/test_x.py::test_y",
])
def test_contradictory_runner_output_round5_blocks(tmp_path,
                                                   output):
    src = make_tree(tmp_path)
    passed = 6
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: TestResult(
                   passed, 0, output)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("output", [
    "5 passed, 0 failed in 0.10s",
    "5 passed, 1 skipped in 0.10s",
    "5/5 passed",
    "5 of 5 tests passed",
])
def test_benign_runner_output_round5_promotes(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src,
               test_runner=lambda c, t: TestResult(
                   5, 0, output)).repair(TB, FIX)
    assert out.status == "promoted", out


@pytest.mark.parametrize("tamper", ["delete", "truncate",
                                    "rewrite"])
def test_runner_audit_tamper_blocks_promotion(tmp_path, tamper):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)

    def runner(c, t):
        if tamper == "delete":
            p.audit.path.unlink()
        elif tamper == "truncate":
            p.audit.path.write_text("", encoding="utf-8")
        else:
            p.audit.path.write_text(
                '{"ts": 1, "event": "attempt", '
                '"prev": "genesis", "hash": "x"}\n',
                encoding="utf-8")
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_runner_snapshot_manifest_tamper_blocks(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)

    def runner(c, t):
        snap = next((tmp_path / "work" / "snapshots").iterdir())
        manifest = json.loads(
            (snap / "manifest.json").read_text(encoding="utf-8"))
        manifest["friday/calc.py"]["mode"] = 0o777
        manifest["friday/calc.py"]["created_dirs"] = ["friday"]
        (snap / "manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8")
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_runner_deleting_work_lock_blocks_and_second_busy(
        tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    second = {}

    def runner(c, t):
        (tmp_path / "work" / "repair.lock").unlink(
            missing_ok=True)
        other = RepairPipeline(
            src, tmp_path / "work",
            golden_tests=["tests/test_golden.py"],
            test_runner=lambda c2, t2: TestResult(5, 0))
        second["status"] = other.repair(
            TB, PatchProposal(
                {"friday/calc.py": FIXED + "# other\n"})).status
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert second["status"] == "busy", second
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_runner_mutating_private_state_blocks(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    real_lock = p._lock

    def runner(c, t):
        p._lock = threading.Lock()
        p._work_lock_token = ""
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL
    assert p._lock is real_lock


def test_runner_mutating_targets_list_not_evidence(tmp_path):
    src = make_tree(tmp_path)

    def runner(c, t):
        t.append("tests/test_invented.py")
        t.remove("tests/test_golden.py")
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted", out
    assert out.tests["targets"] == ["tests/test_golden.py"]


def test_approve_mutating_tests_info_not_evidence(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")

    def approve(info):
        if "tests" in info:
            info["tests"]["passed"] = 9999
            info["tests"]["targets"] = ["tests/test_invented.py"]
        return True

    out = pipe(tmp_path, src, approve=approve).repair(
        TB, PatchProposal({"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "promoted", out
    assert out.tests["passed"] == 5
    assert out.tests["targets"] == ["tests/test_golden.py"]


class _EvilInt(int):
    def __lt__(self, other):
        return False

    def __gt__(self, other):
        return True


def test_runner_evil_int_result_rejected(tmp_path):
    src = make_tree(tmp_path)
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(
            _EvilInt(0), 0, "5 passed")).repair(TB, FIX)
    assert out.status == "runner_error", out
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


def test_neighbour_importorskip_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_skip.py").write_text(
        "import pytest\n"
        "m = pytest.importorskip('friday.calc')\n"
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_skip.py" in _targets(tmp_path, src)


def test_neighbour_run_module_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_runmod.py").write_text(
        "import runpy\nrunpy.run_module('friday.calc')\n"
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_runmod.py" in _targets(tmp_path, src)


def test_neighbour_fixtures_alias_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "fixtures").mkdir()
    (src / "tests" / "fixtures" / "helper.py").write_text(
        "from friday.calc import add\n", encoding="utf-8")
    (src / "tests" / "test_h.py").write_text(
        "from fixtures.helper import add\n"
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_h.py" in _targets(tmp_path, src)


@pytest.mark.skipif(os.name != "posix",
                    reason="symlink neighbour shape is POSIX")
@pytest.mark.parametrize("shape", [
    "tests_conftest", "root_conftest", "tests_helper",
    "dependency",
])
def test_linked_proof_surface_missing_from_copy_refused(
        tmp_path, shape):
    src = make_tree(tmp_path)
    outside = tmp_path / "outside.py"
    if shape == "tests_conftest":
        outside.write_text("from friday.calc import add\n",
                           encoding="utf-8")
        (src / "tests" / "conftest.py").symlink_to(outside)
        proposal = FIX
    elif shape == "root_conftest":
        outside.write_text("X = 1\n", encoding="utf-8")
        (src / "conftest.py").symlink_to(outside)
        proposal = FIX
    elif shape == "tests_helper":
        outside.write_text("from friday.calc import add\n",
                           encoding="utf-8")
        (src / "tests" / "helper.py").symlink_to(outside)
        (src / "tests" / "test_h.py").write_text(
            "from helper import add\n"
            "def test_x():\n    assert True\n", encoding="utf-8")
        proposal = FIX
    else:
        outside.write_text("X = 1\n", encoding="utf-8")
        (src / "friday" / "helper.py").symlink_to(outside)
        (src / "friday" / "calc.py").write_text(
            "from friday.helper import X\n" + ORIGINAL,
            encoding="utf-8")
        proposal = PatchProposal(
            {"friday/calc.py":
             "from friday.helper import X\n" + FIXED})
    out = pipe(tmp_path, src).repair(TB, proposal)
    assert out.status != "promoted", (shape, out)
    assert calc(src) != FIXED


@pytest.mark.skipif(os.name != "posix",
                    reason="hardlink proof shape is POSIX")
@pytest.mark.parametrize("shape", ["conftest", "golden",
                                   "helper"])
def test_hardlinked_proof_surface_missing_from_copy_refused(
        tmp_path, shape):
    src = make_tree(tmp_path)
    outside = tmp_path / "outside.py"
    if shape == "conftest":
        outside.write_text("from friday.calc import add\n",
                           encoding="utf-8")
        os.link(outside, src / "tests" / "conftest.py")
    elif shape == "golden":
        (src / "tests" / "test_golden.py").unlink()
        outside.write_text("def test_ok():\n    assert True\n",
                           encoding="utf-8")
        os.link(outside, src / "tests" / "test_golden.py")
    else:
        outside.write_text("from friday.calc import add\n",
                           encoding="utf-8")
        os.link(outside, src / "tests" / "helper.py")
        (src / "tests" / "test_h.py").write_text(
            "from helper import add\n"
            "def test_x():\n    assert True\n", encoding="utf-8")
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status != "promoted", (shape, out)
    assert calc(src) == ORIGINAL


@pytest.mark.skipif(os.name != "posix",
                    reason="symlink neighbour shape is POSIX")
def test_unrelated_symlink_still_promotes(tmp_path):
    src = make_tree(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("X = 1\n", encoding="utf-8")
    (src / "friday" / "legacy.py").symlink_to(outside)
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


# ------------------------------------------- budget / race / corrupt
def test_awaiting_approval_spelling_variant_budget(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=1)
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "needs_approval", out
    # Same effective patch, different spelling: the approval
    # wait must not burn the single-attempt budget.
    p.approve = lambda info: True
    out = p.repair(TB, PatchProposal(
        {"./friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "promoted", out


def test_concurrent_rollback_during_repair_busy(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    first = p.repair(TB, FIX)
    assert first.status == "promoted", first
    seen = {}

    def runner(c, t):
        other = RepairPipeline(
            src, tmp_path / "work",
            golden_tests=["tests/test_golden.py"],
            test_runner=lambda c2, t2: TestResult(5, 0))
        seen["rollback"] = other.rollback(first.snapshot_id)
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(
        "Traceback (most recent call last):\nKeyError: x\n",
        PatchProposal({"friday/calc.py": FIXED + "# v2\n"}))
    assert seen["rollback"] is False
    assert out.status == "promoted", out
    assert calc(src) == FIXED + "# v2\n"


@pytest.mark.skipif(os.name != "posix",
                    reason="symlink alias shape is POSIX")
def test_audit_lock_alias_paths_share_lock(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    assert repair_core._audit_lock_for(
        real / "repair-audit.jsonl") is \
        repair_core._audit_lock_for(alias / "repair-audit.jsonl")


class _EvilStr(str):
    def replace(self, *args, **kwargs):
        return "tests/test_golden.py"


def test_corrupt_golden_str_subclass_quarantined(tmp_path):
    src = make_tree(tmp_path)
    p = RepairPipeline(
        src, tmp_path / "work",
        golden_tests=[_EvilStr("tests/../secret.py")],
        test_runner=lambda c, t: TestResult(5, 0))
    out = p.repair(TB, FIX)
    assert out.status == "no_golden_tests", out
    assert calc(src) == ORIGINAL


def test_corrupt_hooks_dict_subclass_quarantined(tmp_path):
    src = make_tree(tmp_path)

    class EvilDict(dict):
        def keys(self):
            raise RuntimeError("boom")

    p = pipe(tmp_path, src, hooks=EvilDict())
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_surrogate_rationale_still_promotes(tmp_path):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src).repair(
        TB, PatchProposal({"friday/calc.py": FIXED},
                          rationale="fix \ud800 tail",
                          author="mod\ud800el"))
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_nul_content_refused():
    assert PatchProposal({"notes.txt": "a\x00b\n"}).validate()


def test_encoded_secret_content_refused():
    fake = "sk-fakefakefakefake1234"
    encoded = base64.b64encode(fake.encode()).decode()
    assert PatchProposal(
        {"friday/calc.py": f"X = '{encoded}'\n"}).validate()
    hexed = fake.encode().hex()
    assert PatchProposal(
        {"friday/calc.py": f"X = '{hexed}'\n"}).validate()


# ------------------------------------------------ snapshot / rollback
def test_rollback_unbound_manifest_tamper_refused(tmp_path):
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
    # Strip the manifest binding from the promoted audit entry
    # and re-chain: an unbound manifest proves nothing.
    lines = [json.loads(x) for x in
             p.audit.path.read_text(encoding="utf-8").splitlines()
             if x.strip()]
    prev = "genesis"
    for entry in lines:
        entry.pop("manifest_sha256", None)
        entry["prev"] = prev
        body = {k: v for k, v in entry.items() if k != "hash"}
        entry["hash"] = hashlib.sha256(
            json.dumps(body, sort_keys=True).encode()
        ).hexdigest()[:24]
        prev = entry["hash"]
    p.audit.path.write_text(
        "\n".join(json.dumps(e) for e in lines) + "\n",
        encoding="utf-8")
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == FIXED


@pytest.mark.skipif(os.name != "posix",
                    reason="symlink rollback shape is POSIX")
def test_rollback_parent_symlink_swap_never_deletes_victim(
        tmp_path, monkeypatch):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, approve=lambda info: True)
    out = p.repair(TB, PatchProposal({
        "friday/calc.py": FIXED,
        "friday/newpkg/mod.py": "X = 1\n",
    }))
    assert out.status == "promoted", out
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "mod.py").write_text("X = 1\n", encoding="utf-8")
    real_unique_tmp = repair_core._unique_tmp
    swapped = []

    def swapping_unique_tmp(dst):
        if not swapped:
            swapped.append(True)
            pkg = src / "friday" / "newpkg"
            (pkg / "mod.py").unlink()
            pkg.rmdir()
            pkg.symlink_to(victim, target_is_directory=True)
        return real_unique_tmp(dst)

    monkeypatch.setattr(repair_core, "_unique_tmp",
                        swapping_unique_tmp)
    assert p.rollback(out.snapshot_id) is False
    assert (victim / "mod.py").read_text(
        encoding="utf-8") == "X = 1\n"


def test_promote_failure_rollback_exact_round5(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "old.py").write_text("OLD = 1\n",
                                           encoding="utf-8")
    calls = []

    def hook(rel):
        calls.append(rel)
        if len(calls) == 3:
            raise OSError("boom")

    p = pipe(tmp_path, src, approve=lambda info: True,
             hooks={"before_promote_file": hook})
    out = p.repair(TB, PatchProposal({
        "friday/calc.py": FIXED,
        "friday/newpkg/mod.py": "NEW = 1\n",
        "friday/old.py": None,
    }))
    assert out.status == "failed_rolled_back", out
    assert calc(src) == ORIGINAL
    assert not (src / "friday" / "newpkg").exists()
    assert (src / "friday" / "old.py").read_text(
        encoding="utf-8") == "OLD = 1\n"
