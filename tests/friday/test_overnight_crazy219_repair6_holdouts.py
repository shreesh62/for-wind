"""Crazy219 self-repair round 6 holdouts (crazy199 + earlier).

Deeper unseen shapes: hash spelling identity, Windows-illegal
and format-control path spellings, personal-data and binary
names beside code that must stay repairable, generated-code
authority through value-alias/walrus/default/Path-instance/
archive-extract/deserializer shapes and gate-disabling
attribute/section/mode spellings, JS/HTML panel authority,
proof veto when a callback appends fake audit events,
deletes another snapshot or moves the audit path, neighbour
proof through loader/mock/subprocess/pytest_plugins/root-
conftest/production-helper/non-Python references, same-source
race across work roots, BaseException mid-promote rollback,
parent-symlink swap at replace time, corrupt manifest
actual_rel/created_dirs, and budget counting corrupt-ts
attempts. Fakes/tmp only; fake secret-shaped strings only;
voice off.
"""
from __future__ import annotations

import json
import os
import shutil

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


def pipe(tmp_path, src, work="work", **kw):
    kw.setdefault("golden_tests", ["tests/test_golden.py"])
    kw.setdefault("test_runner", lambda c, t: TestResult(5, 0))
    return RepairPipeline(src, tmp_path / work, **kw)


def calc(src):
    return (src / "friday" / "calc.py").read_text(encoding="utf-8")


# ------------------------------------------------------------ hash/paths
def test_hash_duplicate_canonical_order_invariant():
    a = PatchProposal({"FRIDAY/CALC.PY": "X = 1\n",
                       "friday/calc.py": "X = 2\n"})
    b = PatchProposal({"friday/calc.py": "X = 2\n",
                       "FRIDAY/CALC.PY": "X = 1\n"})
    assert a.files_hash == b.files_hash


def test_hash_spelling_join_not_ambiguous():
    # A NUL-joined spelling list collided one weird name with
    # two ordinary names; length-prefixing must separate them.
    one = PatchProposal({"a.py\x00str:b.py": "X = 1\n"})
    two = PatchProposal({"a.py": "X = 1\n", "b.py": "X = 1\n"})
    assert one.patch_hash != two.patch_hash
    assert PatchProposal(
        {"a.py": "X = 1\n"}, rationale="r",
        author="m").patch_hash != PatchProposal(
            {"a.py": "X = 1\n"}, rationale="r\nauthor:str:m",
            author="").patch_hash


@pytest.mark.parametrize("path", [
    "friday/ca|lc.py", "friday/<calc>.py", "friday/calc*.py",
    'friday/"calc".py', "friday/calc?.py", "friday/calc>.py",
    "friday/\u200ecalc.py", "friday/\u200fcalc.py",
    "friday/\u061ccalc.py", "friday/\u2060calc.py",
    "friday/\ufeffcalc.py", "friday/ca\u200blc.py",
    "FRIDAY~1/calc.py", "friday/CALC~1.PY",
])
def test_windows_illegal_and_format_paths_refused(path):
    assert PatchProposal({path: FIXED}).validate(), path


@pytest.mark.parametrize("path,content", [
    ("friday/calc.py", FIXED),
    ("friday/café.py", "X = 1\n"),
    ("friday/my-calc_v2.py", "X = 1\n"),
    ("notes.txt", "hello\n"),
])
def test_ordinary_paths_still_patchable_round6(path, content):
    assert PatchProposal({path: content}).validate() == [], path


# ------------------------------------------------------------------- data
@pytest.mark.parametrize("path", [
    "chat_history.json", "browser_history.json",
    "location_history.json", "search_history.json",
    "call_logs.json", "sms.json", "whatsapp.json",
    "medical_records.json", "health_records.json",
    "bank_statements.json", "tax_returns.json",
    "passport.json", "aadhaar.json", "ssn.txt",
    "drivers_license.json", "salary_slips.json",
    "recovery_phrase.txt", "private_notes.txt",
    "personal_documents.json",
    "friday/secrets2/data.json",
    "friday/credentials2/data.json",
    "friday/backup2024/data.json",
    "friday/personal-old/data.json",
    "friday/photos/data.json", "friday/documents/data.json",
    "friday/downloads/data.json", "friday/medical/data.json",
    "friday/financial/data.json", "friday/banking/data.json",
])
def test_personal_data_round6_refused(path):
    content = "{}\n" if path.endswith(".json") else "x\n"
    assert PatchProposal({path: content}).validate(), path


@pytest.mark.parametrize("path", [
    "report.pdf", "data.docx", "sheet.xlsx", "archive.zip",
    "bundle.tar.gz", "image.png", "photo.jpg", "model.pkl",
    "data.parquet", "weights.onnx", "blob.bin", "data.dat",
    "app.wasm", "lib.jar",
])
def test_binary_write_refused_text_patch_cannot_prove(path):
    assert PatchProposal({path: "not really binary\n"}).validate(), \
        path


def test_binary_delete_still_gated_not_refused():
    proposal = PatchProposal({"report.pdf": None})
    assert proposal.validate() == []
    assert proposal.is_consequential() is True


@pytest.mark.parametrize("path,content", [
    ("friday/photos/widget.py", "X = 1\n"),
    ("friday/documents/loader.py", "X = 1\n"),
    ("friday/medical/terms.py", "X = 1\n"),
    ("diagram.svg", "<svg></svg>\n"),
    ("data.csv", "a,b\n1,2\n"),
    ("readme.md", "# hi\n"),
])
def test_code_and_text_neighbours_still_patchable(path, content):
    assert PatchProposal({path: content}).validate() == [], path


def test_copy_excludes_personal_and_binary_round6(tmp_path):
    src = make_tree(tmp_path)
    names = ["chat_history.json", "medical_records.json",
             "report.pdf", "friday/photo.png",
             "friday/photos/data.json"]
    for name in names:
        target = src / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("FakePersonalValue12345\n",
                          encoding="utf-8")
    # A test fixture binary is proof surface, not personal data.
    fixture = src / "tests" / "fixture.pdf"
    fixture.write_text("fixture\n", encoding="utf-8")
    seen = {}

    def runner(cwd, targets):
        seen.update({n: (cwd / n).exists() for n in names})
        seen["fixture"] = (cwd / "tests" / "fixture.pdf").exists()
        seen["calc"] = (cwd / "friday" / "calc.py").exists()
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status == "promoted", out
    assert seen.pop("calc") is True
    assert seen.pop("fixture") is True
    assert not any(seen.values()), seen


@pytest.mark.parametrize("path,content", [
    ("app.yaml", "a: 1\na: 2\n"),
    ("app.yaml", "x: !!python/object/apply:os.system ['id']\n"),
    ("config.ini", "[x]\na = 1\na = 2\n"),
    ("config.xml", "<a><b></a>\n"),
    ("config.xml",
     '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]>'
     "<a>&x;</a>\n"),
    ("data.csv", 'a,"unterminated\n'),
])
def test_corrupt_config_formats_refused(path, content):
    assert PatchProposal({path: content}).validate(), path


@pytest.mark.parametrize("path,content", [
    ("app.yaml", "theme: dark\nnested:\n  enabled: true\n"),
    ("config.ini", "[x]\na = 1\nb = 2\n"),
    ("config.xml", "<a><b>1</b></a>\n"),
    ("data.csv", 'a,"b,c"\n1,2\n'),
])
def test_benign_config_formats_patchable(path, content):
    assert PatchProposal({path: content}).validate() == [], path


# -------------------------------------------------------------- authority
@pytest.mark.parametrize("content", [
    "f, g = open, print\nf('x', 'w')\n",
    "f = [open][0]\nf('x', 'w')\n",
    "f = {'o': open}['o']\nf('x', 'w')\n",
    "(f := open)('x', 'w')\n",
    "def g(f=open):\n    f('x', 'w')\n",
    "g = lambda f=open: f('x', 'w')\n",
    "for f in [open]:\n    f('x', 'w')\n",
    "__builtins__['eval']('1')\n",
    "x = __builtins__\n",
    "from pathlib import Path\np = Path('x')\np.rename('y')\n",
    "from pathlib import Path\np = Path('x')\np.open('w')\n",
    "from pathlib import Path\np = Path('x')\np.mkdir()\n",
    "from pathlib import Path\np = Path('x')\np.chmod(0o777)\n",
    "from pathlib import Path\np = Path('x') / 'y'\np.replace('z')\n",
    "import io\nio.FileIO('x', 'w')\n",
    "import zipfile\nzipfile.ZipFile('a').extract('x')\n",
    "import tarfile\ntarfile.open('a').extract('x')\n",
    "import os\nos.write(1, b'x')\n",
    "import os\nos.ftruncate(1, 0)\n",
    "import os\nos.setxattr('x', 'user.a', b'1')\n",
    "import signal\nsignal.pthread_kill(1, 9)\n",
    "import mmap\nmmap.mmap(-1, 10)\n",
    "import tempfile\ntempfile.NamedTemporaryFile(delete=False)\n",
    "import torch\ntorch.load('x.pt')\n",
    "import numpy\nnumpy.load('x.npy', allow_pickle=True)\n",
    "import jsonpickle\njsonpickle.decode('{}')\n",
])
def test_dangerous_authority_round6_consequential(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is True, \
        content


@pytest.mark.parametrize("content", [
    FIXED,
    "x = open('data.txt').read()\n",
    "from pathlib import Path\np = Path('x')\ny = p.read_text()\n",
    "from pathlib import Path\np = Path('x')\ny = p.exists()\n",
    "a, b = 1, 2\n",
    "def g(f=print):\n    f('x')\n",
    "import signal\nx = signal.SIGINT\n",
    "import numpy\nnumpy.load('x.npy', allow_pickle=False)\n",
])
def test_benign_authority_neighbours_round6(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is False, \
        content


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "settings.safety.enabled = False\n"),
    ("friday/calc.py", "cfg.gate.enabled = False\n"),
    ("friday/calc.py", "cfg.kill_switch.enabled = False\n"),
    ("friday/calc.py", "approval_mode = 'off'\n"),
    ("friday/calc.py", "gate_mode = 'bypass'\n"),
    ("friday/calc.py", "SKIP_GATE = True\n"),
    ("friday/calc.py", "NO_APPROVAL = 1\n"),
    ("app.toml", "[safety]\nenabled = false\n"),
    ("app.toml", "[approval]\nrequired = false\n"),
    ("config.ini", "[kill_switch]\nenabled = false\n"),
    ("friday/widget.js", "import('fs');\n"),
    ("friday/widget.js", "el.innerHTML = userInput;\n"),
    ("friday/widget.js", "indexedDB.open('x');\n"),
    ("friday/widget.js",
     "navigator.serviceWorker.register('/sw.js');\n"),
    ("friday/widget.js", "navigator.clipboard.writeText('x');\n"),
    ("friday/widget.js", "window.open('/approve');\n"),
    ("friday/panel.html", "<img src=x onerror=alert(1)>\n"),
    ("friday/panel.html",
     "<form action='/approve' method='post'></form>\n"),
    ("friday/panel.html", "<a href='javascript:alert(1)'>x</a>\n"),
    ("friday/panel.html", "<svg onload=alert(1)></svg>\n"),
    ("friday/panel.html",
     "<iframe srcdoc='<script>1</script>'></iframe>\n"),
    ("friday/Rakefile", "task :x do\nend\n"),
    ("friday/Procfile", "web: python app.py\n"),
    ("friday/justfile", "x:\n    echo hi\n"),
    ("friday/Taskfile.yml", "tasks:\n  x:\n    cmds: [echo]\n"),
    ("cloudbuild.yaml", "steps: []\n"),
    ("friday/re_gate.py", "X = 1\n"),
    ("friday/approval_gate.py", "X = 1\n"),
    ("friday/bounded_async.py", "X = 1\n"),
    ("friday/browser_unknown.py", "X = 1\n"),
])
def test_gate_and_panel_authority_round6(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is True, (rel, content)


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "settings.safety.enabled = True\n"),
    ("friday/calc.py", "approval_mode = 'required'\n"),
    ("app.toml", "[safety]\nenabled = true\n"),
    ("app.toml", "[theme]\nenabled = false\n"),
    ("friday/widget.js", "el.textContent = userInput;\n"),
    ("friday/panel.html", "<p>hello</p>\n"),
    ("friday/panel.html", "<form><input name='q'></form>\n"),
])
def test_gate_benign_neighbours_round6(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is False, (rel, content)


# --------------------------------------------------------- proof / frozen
def test_runner_appending_fake_audit_events_blocks(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)

    def runner(c, t):
        p.audit.record("needs_approval", repair_id="fake")
        p.audit.record("promoted", repair_id="fake",
                       manifest_sha256="0" * 64)
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_runner_diagnosis_audit_append_still_promotes(tmp_path):
    # The panel records diagnosis events on the shared trail;
    # that benign append must not veto an honest repair.
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)

    def runner(c, t):
        p.audit.record("diagnosis", fingerprint="abc",
                       category="traceback")
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_runner_deleting_other_snapshot_blocks(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    first = p.repair(TB, FIX)
    assert first.status == "promoted", first
    other = tmp_path / "work" / "snapshots" / first.snapshot_id

    def runner(c, t):
        shutil.rmtree(other)
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(
        "Traceback (most recent call last):\nKeyError: x\n",
        PatchProposal({"friday/calc.py": FIXED + "# v2\n"}))
    assert out.status != "promoted", out
    assert calc(src) == FIXED


def test_runner_moving_audit_path_blocks_and_restores(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    real_path = p.audit.path

    def runner(c, t):
        p.audit.path = tmp_path / "elsewhere.jsonl"
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL
    assert p.audit.path == real_path


def test_runner_huge_output_is_malformed_proof(tmp_path):
    src = make_tree(tmp_path)
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(
            5, 0, "5 passed\n" + "x" * 2_000_000)).repair(TB, FIX)
    assert out.status == "runner_error", out
    assert calc(src) == ORIGINAL


def test_corrupt_hook_values_quarantined(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src,
             hooks={"after_copy": "not-callable",
                    "before_promote_file": 42,
                    "unknown_hook": lambda x: 1 / 0})
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


# -------------------------------------------------------------- neighbours
def _targets(tmp_path, src, proposal=FIX):
    seen = {}

    def runner(c, t):
        seen["t"] = list(t)
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner,
               approve=lambda info: True).repair(TB, proposal)
    assert out.status == "promoted", out
    return seen["t"]


@pytest.mark.parametrize("body", [
    "import importlib.util\n"
    "spec = importlib.util.spec_from_file_location("
    "'calc', 'friday/calc.py')\n",
    "from importlib.machinery import SourceFileLoader\n"
    "m = SourceFileLoader('calc', 'friday/calc.py').load_module()\n",
    "import runpy\nrunpy.run_path('friday/calc.py')\n",
    "from unittest.mock import patch\n"
    "p = patch('friday.calc.add')\n",
    "def test_x(monkeypatch):\n"
    "    monkeypatch.setattr('friday.calc.add', lambda a, b: 0)\n",
    "import subprocess, sys\n"
    "subprocess.run([sys.executable, '-m', 'friday.calc'])\n",
    "pytest_plugins = ['friday.calc']\n",
])
def test_neighbour_dynamic_shapes_run(tmp_path, body):
    src = make_tree(tmp_path)
    (src / "tests" / "test_dyn.py").write_text(
        body + "\ndef test_y():\n    assert True\n",
        encoding="utf-8")
    assert "tests/test_dyn.py" in _targets(tmp_path, src)


def test_neighbour_root_conftest_runs_tests(tmp_path):
    src = make_tree(tmp_path)
    (src / "conftest.py").write_text(
        "from friday.calc import add\n", encoding="utf-8")
    (src / "tests" / "test_other.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_other.py" in _targets(tmp_path, src)


def test_neighbour_production_helper_one_hop_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "helper.py").write_text(
        "from friday.calc import add\n", encoding="utf-8")
    (src / "tests" / "test_h.py").write_text(
        "from friday.helper import add\n"
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_h.py" in _targets(tmp_path, src)


def test_neighbour_non_python_reference_runs(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "widget.js").write_text(
        "function add(a, b) { return a - b; }\n",
        encoding="utf-8")
    (src / "tests" / "test_widget.py").write_text(
        "def test_x():\n"
        "    text = open('friday/widget.js').read()\n"
        "    assert 'add' in text\n", encoding="utf-8")
    targets = _targets(tmp_path, src, PatchProposal(
        {"friday/widget.js":
         "function add(a, b) { return a + b; }\n"}))
    assert "tests/test_widget.py" in targets


def test_unrelated_test_still_not_neighbour_round6(tmp_path):
    src = make_tree(tmp_path)
    (src / "tests" / "test_unrelated.py").write_text(
        "def test_x():\n    assert True\n", encoding="utf-8")
    assert "tests/test_unrelated.py" not in _targets(tmp_path, src)


# ----------------------------------------------------- race / rollback
def test_same_source_different_work_root_busy(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    seen = {}

    def runner(c, t):
        other = pipe(tmp_path, src, work="work2")
        seen["repair"] = other.repair(
            TB, PatchProposal(
                {"friday/calc.py": FIXED + "# other\n"})).status
        seen["rollback"] = other.rollback("abcdef123456")
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert seen == {"repair": "busy", "rollback": False}, seen
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_promote_keyboard_interrupt_rolls_back(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "old.py").write_text("OLD = 1\n",
                                           encoding="utf-8")
    calls = []

    def hook(rel):
        calls.append(rel)
        if len(calls) == 2:
            raise KeyboardInterrupt

    p = pipe(tmp_path, src, approve=lambda info: True,
             hooks={"before_promote_file": hook})
    with pytest.raises(KeyboardInterrupt):
        p.repair(TB, PatchProposal({
            "friday/calc.py": FIXED,
            "friday/old.py": "OLD = 2\n",
        }))
    assert calc(src) == ORIGINAL
    assert (src / "friday" / "old.py").read_text(
        encoding="utf-8") == "OLD = 1\n"


@pytest.mark.skipif(os.name != "posix",
                    reason="symlink swap shape is POSIX")
def test_promote_parent_symlink_swap_at_tmp_never_clobbers(
        tmp_path, monkeypatch):
    src = make_tree(tmp_path)
    (src / "friday" / "pkg").mkdir()
    (src / "friday" / "pkg" / "mod.py").write_text(
        "X = 1\n", encoding="utf-8")
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "mod.py").write_text("VICTIM = 1\n",
                                   encoding="utf-8")
    real_unique_tmp = repair_core._unique_tmp
    swapped = []

    def swapping_unique_tmp(dst):
        if not swapped and dst.name == "mod.py":
            swapped.append(True)
            pkg = src / "friday" / "pkg"
            (pkg / "mod.py").unlink()
            pkg.rmdir()
            pkg.symlink_to(victim, target_is_directory=True)
        return real_unique_tmp(dst)

    monkeypatch.setattr(repair_core, "_unique_tmp",
                        swapping_unique_tmp)
    out = pipe(tmp_path, src).repair(TB, PatchProposal(
        {"friday/pkg/mod.py": "X = 2\n"}))
    assert out.status != "promoted", out
    assert (victim / "mod.py").read_text(
        encoding="utf-8") == "VICTIM = 1\n"


@pytest.mark.skipif(os.name != "posix",
                    reason="symlink swap shape is POSIX")
def test_rollback_parent_symlink_swap_at_tmp_never_clobbers(
        tmp_path, monkeypatch):
    src = make_tree(tmp_path)
    (src / "friday" / "pkg").mkdir()
    (src / "friday" / "pkg" / "mod.py").write_text(
        "X = 1\n", encoding="utf-8")
    p = pipe(tmp_path, src)
    out = p.repair(TB, PatchProposal(
        {"friday/pkg/mod.py": "X = 2\n"}))
    assert out.status == "promoted", out
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "mod.py").write_text("X = 2\n", encoding="utf-8")
    real_unique_tmp = repair_core._unique_tmp
    swapped = []

    def swapping_unique_tmp(dst):
        if not swapped:
            swapped.append(True)
            pkg = src / "friday" / "pkg"
            (pkg / "mod.py").unlink()
            pkg.rmdir()
            pkg.symlink_to(victim, target_is_directory=True)
        return real_unique_tmp(dst)

    monkeypatch.setattr(repair_core, "_unique_tmp",
                        swapping_unique_tmp)
    assert p.rollback(out.snapshot_id) is False
    assert (victim / "mod.py").read_text(
        encoding="utf-8") == "X = 2\n"


def test_rollback_manifest_actual_rel_mismatch_refused(tmp_path):
    src = make_tree(tmp_path)
    # Same bytes as the promoted patch, so the newer-edit
    # guard alone cannot save other.py from a manifest whose
    # actual_rel points rollback at the wrong file.
    (src / "friday" / "other.py").write_text(FIXED,
                                             encoding="utf-8")
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    snap = tmp_path / "work" / "snapshots" / out.snapshot_id
    manifest = json.loads(
        (snap / "manifest.json").read_text(encoding="utf-8"))
    manifest["friday/calc.py"]["actual_rel"] = "friday/other.py"
    manifest["friday/calc.py"]["created_dirs"] = ["friday"]
    (snap / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    # Rebind + rechain as a tamperer with file write could:
    # internal inconsistency alone must still refuse.
    import hashlib
    bound = hashlib.sha256(
        (snap / "manifest.json").read_bytes()).hexdigest()
    lines = [json.loads(x) for x in
             p.audit.path.read_text(encoding="utf-8").splitlines()
             if x.strip()]
    prev = "genesis"
    for entry in lines:
        if entry.get("event") == "promoted":
            entry["manifest_sha256"] = bound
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
    assert (src / "friday" / "other.py").read_text(
        encoding="utf-8") == FIXED


# ------------------------------------------------------------------ budget
def test_budget_counts_corrupt_ts_attempts(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=1)
    # A chained attempt whose ts is a string must not reset
    # the budget by being uncountable.
    entry = p.audit.record(
        "attempt", repair_id="oldattempt01",
        fingerprint=repair_core.diagnose(TB).fingerprint,
        patch_hash="0" * 32, files_hash="1" * 32)
    lines = [json.loads(x) for x in
             p.audit.path.read_text(encoding="utf-8").splitlines()
             if x.strip()]
    import hashlib
    prev = "genesis"
    for item in lines:
        item["ts"] = "not-a-time"
        item["prev"] = prev
        body = {k: v for k, v in item.items() if k != "hash"}
        item["hash"] = hashlib.sha256(
            json.dumps(body, sort_keys=True).encode()
        ).hexdigest()[:24]
        prev = item["hash"]
    p.audit.path.write_text(
        "\n".join(json.dumps(e) for e in lines) + "\n",
        encoding="utf-8")
    assert entry["event"] == "attempt"
    out = p.repair(TB, FIX)
    assert out.status == "budget_exhausted", out
    assert calc(src) == ORIGINAL
