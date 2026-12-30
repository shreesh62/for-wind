"""Crazy254 self-repair round 7 holdouts (rounds 1-6 + earlier).

Unseen shapes: rationale/author re-approval binding, credential
and personal data under suffix/camelCase segment spellings
beside benign keyboard/monkey/keynote neighbours, generated
authority referenced as a value (conditional/container/bound
method), dunder/getattr/setattr/operator ladders and gate
disabling through subscript/YAML-nested/falsy spellings, proof
output contradictions in ANSI/word-number/tally forms beside
skipped/xfailed neighbours, audit-prefix diagnosis appends
carrying binding fields, other-snapshot stored-copy and
work-lock exact-byte integrity, source/audit lock registry
tamper, rollback manifests rebound onto data/.git paths or
hardlinked manifest/stored copies, budget attempts under
future-ts/event/hash spelling variants, a promote hook
clearing the live promoted list in place, and corrupt
pipeline state (require_approval/kill/budget/source/audit/
runner) failing closed instead of crashing or opening the
gate. Fakes/tmp only; fake secret-shaped strings only;
voice off.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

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


def rechain(p, mut=None):
    """Rewrite the trail as a consistent pre-existing
    history: entries re-hashed AND the prod9-a head anchor
    moved to the new head, the shape a real trail written
    by another/older writer would have. Rewriting entries
    alone is a fork the anchor rightly refuses."""
    from friday.atomic_io import (
        chain_anchor_path, write_chain_anchor)
    lines = [json.loads(x) for x in
             p.audit.path.read_text(encoding="utf-8").splitlines()
             if x.strip()]
    if mut:
        mut(lines)
    prev = "genesis"
    for entry in lines:
        entry["prev"] = prev
        body = {k: v for k, v in entry.items() if k != "hash"}
        entry["hash"] = hashlib.sha256(
            json.dumps(body, sort_keys=True).encode()
        ).hexdigest()[:24]
        prev = entry["hash"]
    p.audit.path.write_text(
        "\n".join(json.dumps(e) for e in lines) + "\n",
        encoding="utf-8")
    if lines:
        write_chain_anchor(p.audit.path, len(lines), prev)
    else:
        chain_anchor_path(p.audit.path).unlink(missing_ok=True)


# ------------------------------------------------- hash / rationale
def test_reworded_rationale_author_needs_fresh_approval(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    seen = []
    approved_hash = {}

    def approve(info):
        seen.append((info["phase"], info["patch_hash"],
                     info["rationale"], info["author"]))
        if "hash" not in approved_hash:
            approved_hash["hash"] = info["patch_hash"]
            return False  # first attempt only waits
        return info["patch_hash"] == approved_hash["hash"]

    p = pipe(tmp_path, src, approve=approve)
    first = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"},
        rationale="fix gate", author="model-a"))
    assert first.status == "needs_approval", first
    # Same files, new story/author: the awaiting-approval
    # exemption (keyed on files) lets the retry reach the
    # approver, but the earlier approval hash must not
    # carry over to the reworded proposal.
    second = p.repair(
        "Traceback (most recent call last):\nKeyError: y\n",
        PatchProposal({"friday/safety_gate.py": "X = 2\n"},
                      rationale="different story",
                      author="model-b"))
    assert second.status != "promoted", second
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 1\n"
    assert seen[-1][2] == "different story"
    assert seen[-1][3] == "model-b"
    assert seen[-1][1] != approved_hash["hash"]


def test_approve_mutating_original_proposal_keeps_binding(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "safety_gate.py").write_text(
        "X = 1\n", encoding="utf-8")
    proposal = PatchProposal(
        {"friday/safety_gate.py": "X = 2\n"},
        rationale="original story", author="model-a")
    bound = proposal.patch_hash

    def approve(info):
        proposal.rationale = "swapped story"
        proposal.author = "model-b"
        proposal.files["friday/safety_gate.py"] = "X = 99\n"
        return info["patch_hash"] == bound

    out = pipe(tmp_path, src, approve=approve).repair(TB, proposal)
    assert out.status == "promoted", out
    assert out.patch_hash == bound
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 2\n"


# ---------------------------------------------------------------- data
@pytest.mark.parametrize("path", [
    "aws_credentials.json", "gcp_credentials.json",
    "openai_key.txt", "anthropic_api_key.txt",
    "supabase_key.json", "id_token.json", "jwt.json",
    "secretKey.json", "sshKey.json", "clientSecret.json",
    "serviceAccount.json", "backupCodes.txt",
    "config_secret.json", "webhook_secret.json",
    "database_url.txt", "connection_string.txt",
    "postgres_password.txt", "wifi_password.txt",
    "pin_code.txt", "cvv.txt", "card_number.txt",
    "credit_card.json", "account_number.txt",
    "routing_number.txt", "iban.txt",
    "phone_number.txt", "email_address.txt",
    "home_address.txt", "date_of_birth.txt", "dob.txt",
    "biometric.json", "fingerprint.json", "location.json",
    "gps.json", "address_book.json", "inbox.json",
    "sent_mail.json", "browsing_history.json",
    "watch_history.json", "purchase_history.json",
    "payment_history.json", "transaction_history.json",
    "fitness_data.json", "sleep_data.json",
    "heart_rate.json", "blood_pressure.json",
    "prescriptions.json", "passport_number.txt",
    "license_number.txt",
])
def test_data_suffix_and_camel_spellings_refused(path):
    content = "{}\n" if path.endswith(".json") else "x\n"
    assert PatchProposal({path: content}).validate(), path


@pytest.mark.parametrize("path,content", [
    ("keyboard.json", "{}\n"),
    ("monkey.txt", "hello\n"),
    ("keynote.json", "{}\n"),
    ("hotkey.json", "{}\n"),
    ("sort_order.json", "{}\n"),
    ("theme.json", "{}\n"),
    ("notes.txt", "hello\n"),
    ("friday/passwords/widget.py", "X = 1\n"),
    ("friday/api_key.py", "X = 1\n"),
    ("friday/calc.py", FIXED),
])
def test_benign_data_neighbours_still_patchable(path, content):
    assert PatchProposal({path: content}).validate() == [], path


def test_copy_excludes_suffix_data_round7(tmp_path):
    src = make_tree(tmp_path)
    names = ["aws_credentials.json", "openai_key.txt",
             "credit_card.json", "browsing_history.json",
             "friday/database_url.txt"]
    for name in names:
        target = src / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("FakePersonalValue12345\n",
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


# ------------------------------------------------------------ authority
@pytest.mark.parametrize("content", [
    "import os\nf = os.system if True else print\nf('x')\n",
    "import os\nf = [os.system][0]\nf('x')\n",
    "import subprocess\nf = {'r': subprocess.run}['r']\n",
    "import subprocess\nf = subprocess.Popen\n",
    "import zipfile\nf = zipfile.ZipFile('a').extractall\nf()\n",
    "import tarfile\nf = tarfile.open('a').extract\nf('x')\n",
    "import sqlite3\nf = sqlite3.connect\nf('x.db')\n",
    "import shutil\nf = (shutil.rmtree,)[0]\n",
    "x = obj.__dict__\n",
    "x = type(obj).__dict__\n",
    "x = getattr(obj, '__class__')\n",
    "x = getattr(obj, '__dict__')\n",
    "setattr(obj, '__dict__', {})\n",
    "import friday.safety as s\ns.__loader__.exec_module(s)\n",
    "def f():\n    pass\nf.__defaults__ = (1,)\n",
    "import operator\noperator.attrgetter('__class__')(obj)\n",
    "import operator\noperator.methodcaller('system', 'x')(os)\n",
    "from operator import attrgetter\nattrgetter('__dict__')(obj)\n",
    "import gc\ngc.get_objects()\n",
    "import inspect\ninspect.currentframe()\n",
    "import logging.handlers\n"
    "logging.handlers.FileHandler('x.log')\n",
    "from logging import FileHandler\nFileHandler('x.log')\n",
])
def test_authority_value_and_dunder_round7(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is True, \
        content


@pytest.mark.parametrize("content", [
    FIXED,
    "x = obj.__name__\n",
    "class C:\n    __slots__ = ('x',)\n",
    "import os\nx = os.path.join('a', 'b')\n",
    "import sys\nx = sys.version\n",
    "import json\nx = json.loads('{}')\n",
    "x = getattr(obj, 'name', None)\n",
    "import operator\nx = operator.add(1, 2)\n",
    "import operator\noperator.attrgetter('name')(obj)\n",
    "import operator\noperator.methodcaller('upper')('x')\n",
    "import logging\nlogging.info('hi')\n",
    "f = print\nf('hi')\n",
])
def test_benign_authority_neighbours_round7(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is False, \
        content


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py",
     "settings['approval']['required'] = False\n"),
    ("friday/calc.py", "settings['safety'] = {'enabled': False}\n"),
    ("friday/calc.py", "cfg['gate_enabled'] = False\n"),
    ("friday/calc.py", "cfg['auto_approve'] = True\n"),
    ("friday/calc.py", "cfg['skip_approval'] = True\n"),
    ("friday/calc.py", "require_approval = ''\n"),
    ("friday/calc.py", "approval_required = not True\n"),
    ("friday/calc.py", "safety_enabled = bool(0)\n"),
    ("app.yaml", "approval:\n  required: false\n"),
    ("app.yaml", "safety:\n  enabled: false\n"),
    ("app.yaml", "kill_switch:\n  enabled: off\n"),
])
def test_gate_spellings_round7(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is True, (rel, content)


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "settings['theme']['enabled'] = False\n"),
    ("friday/calc.py", "approval_required = not False\n"),
    ("friday/calc.py", "safety_enabled = bool(1)\n"),
    ("friday/calc.py", "cfg['auto_approve'] = False\n"),
    ("app.yaml", "theme:\n  enabled: false\n"),
    ("app.yaml", "approval:\n  required: true\n"),
])
def test_gate_benign_neighbours_round7(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is False, (rel, content)


def test_approve_error_is_needs_approval_not_mutation(tmp_path):
    # The pipeline's own approve-error audit record is not a
    # callback append: it must not trip audit-prefix
    # integrity and misreport a denied approval as state
    # mutation. Nothing executes either way.
    src = make_tree(tmp_path)
    ran = []

    def approve(info):
        raise RuntimeError("inbox down")

    out = pipe(
        tmp_path, src, approve=approve,
        test_runner=lambda c, t: ran.append(t)
        or TestResult(5, 0)).repair(
            TB, PatchProposal({"friday/safety_gate.py": "X = 1\n"}))
    assert out.status == "needs_approval", out
    assert ran == []
    assert not (src / "friday" / "safety_gate.py").exists()


# -------------------------------------------------------- proof output
@pytest.mark.parametrize("output", [
    "5 passed, 1 test failed",
    "  FAILED tests/test_x.py::test_y\n5 passed",
    "test_y FAILED\n5 passed",
    "passed=3",
    "passed: 3",
    "PASS 3/5",
    "60% passed",
    "one failed, 5 passed",
    "\x1b[31mFAILED\x1b[0m test_y\n5 passed",
    "no tests ran",
    "collected 0 items\n5 passed",
    "0 tests collected\n5 passed",
])
def test_contradictory_output_round7_blocks(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(
            5, 0, output)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("output", [
    "5 passed, 0 failed in 0.10s",
    "5 passed, 1 skipped, 2 xfailed, 1 deselected",
    "5 passed, 1 warning",
    "passed=5",
    "PASS 5/5",
    "100% passed",
    "collected 5 items\n5 passed",
])
def test_benign_output_round7_promotes(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(
            5, 0, output)).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


# ------------------------------------------- integrity during proof
def test_runner_diagnosis_append_with_binding_fields_blocks(
        tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)

    def runner(c, t):
        p.audit.record("diagnosis", repair_id="fake",
                       patch_hash="0" * 32,
                       manifest_sha256="0" * 64)
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_runner_tampering_other_snapshot_stored_blocks(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    first = p.repair(TB, FIX)
    assert first.status == "promoted", first
    stored = (tmp_path / "work" / "snapshots"
              / first.snapshot_id / "files" / "friday"
              / "calc.py")

    def runner(c, t):
        stored.write_text("ATTACKER\n", encoding="utf-8")
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(
        "Traceback (most recent call last):\nKeyError: x\n",
        PatchProposal({"friday/calc.py": FIXED + "# v2\n"}))
    assert out.status != "promoted", out
    assert calc(src) == FIXED


def test_runner_deleting_other_snapshot_stored_blocks(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    first = p.repair(TB, FIX)
    assert first.status == "promoted", first
    stored = (tmp_path / "work" / "snapshots"
              / first.snapshot_id / "files" / "friday"
              / "calc.py")

    def runner(c, t):
        stored.unlink()
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(
        "Traceback (most recent call last):\nKeyError: x\n",
        PatchProposal({"friday/calc.py": FIXED + "# v2\n"}))
    assert out.status != "promoted", out
    assert calc(src) == FIXED


def test_runner_adding_file_to_other_snapshot_blocks(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    first = p.repair(TB, FIX)
    assert first.status == "promoted", first

    def runner(c, t):
        (tmp_path / "work" / "snapshots" / first.snapshot_id
         / "evil.py").write_text("X = 1\n", encoding="utf-8")
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(
        "Traceback (most recent call last):\nKeyError: x\n",
        PatchProposal({"friday/calc.py": FIXED + "# v2\n"}))
    assert out.status != "promoted", out
    assert calc(src) == FIXED


def test_runner_rewriting_lock_same_token_blocks(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)

    def runner(c, t):
        lock_path = tmp_path / "work" / "repair.lock"
        data = json.loads(lock_path.read_text(encoding="utf-8"))
        data["pid"] = 999999
        data["ts"] = 0
        lock_path.write_text(json.dumps(data), encoding="utf-8")
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_runner_clearing_source_registry_nested_busy(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    seen = {}

    def runner(c, t):
        repair_core._SOURCE_LOCK_REGISTRY.clear()
        other = pipe(tmp_path, src, work="work2")
        seen["nested"] = other.repair(
            TB, PatchProposal(
                {"friday/calc.py": FIXED + "# nested\n"})).status
        return TestResult(5, 0)

    p.runner = runner
    out = p.repair(TB, FIX)
    assert seen == {"nested": "busy"}, seen
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_hook_clearing_promoted_list_rolls_back(tmp_path):
    src = make_tree(tmp_path)
    (src / "friday" / "old.py").write_text("OLD = 1\n",
                                           encoding="utf-8")
    calls = []
    holder = {}

    def hook(rel):
        calls.append(rel)
        if len(calls) == 2:
            holder["p"]._active_promoted[1].clear()
            raise OSError("boom after clear")

    p = pipe(tmp_path, src, approve=lambda info: True,
             hooks={"before_promote_file": hook})
    holder["p"] = p
    out = p.repair(TB, PatchProposal({
        "friday/calc.py": FIXED,
        "friday/old.py": "OLD = 2\n",
    }))
    assert out.status == "failed_rolled_back", out
    assert calc(src) == ORIGINAL
    assert (src / "friday" / "old.py").read_text(
        encoding="utf-8") == "OLD = 1\n"


# -------------------------------------------------------------- rollback
def _promote_then_rebind(tmp_path, src, manifest, stored_rel,
                         stored_text):
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    snap = tmp_path / "work" / "snapshots" / out.snapshot_id
    stored = snap / "files" / stored_rel
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_text(stored_text, encoding="utf-8")
    (snap / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8")
    bound = hashlib.sha256(
        (snap / "manifest.json").read_bytes()).hexdigest()
    rechain(p, lambda lines: [
        e.update(manifest_sha256=bound) for e in lines
        if e.get("event") == "promoted"])
    return p, out


def test_rollback_manifest_data_path_rebound_refused(tmp_path):
    src = make_tree(tmp_path)
    (src / ".env").write_text("CURRENT=1\n", encoding="utf-8")
    sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
    manifest = {".env": {
        "sha256": sha("ATTACKER=1\n"), "existed": True,
        "actual_rel": ".env", "created_dirs": [],
        "promoted_sha256": sha("CURRENT=1\n")}}
    p, out = _promote_then_rebind(
        tmp_path, src, manifest, ".env", "ATTACKER=1\n")
    assert p.rollback(out.snapshot_id) is False
    assert (src / ".env").read_text(encoding="utf-8") == "CURRENT=1\n"
    assert calc(src) == FIXED


def test_rollback_manifest_git_path_rebound_refused(tmp_path):
    src = make_tree(tmp_path)
    (src / ".git").mkdir()
    (src / ".git" / "config").write_text("CURRENT\n",
                                         encoding="utf-8")
    sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
    manifest = {".git/config": {
        "sha256": sha("ATTACKER\n"), "existed": True,
        "actual_rel": ".git/config", "created_dirs": [],
        "promoted_sha256": sha("CURRENT\n")}}
    p, out = _promote_then_rebind(
        tmp_path, src, manifest, ".git/config", "ATTACKER\n")
    assert p.rollback(out.snapshot_id) is False
    assert (src / ".git" / "config").read_text(
        encoding="utf-8") == "CURRENT\n"


@pytest.mark.skipif(os.name != "posix", reason="hardlink shape")
def test_rollback_hardlinked_manifest_refused(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    manifest = (tmp_path / "work" / "snapshots"
                / out.snapshot_id / "manifest.json")
    os.link(manifest, tmp_path / "victim.json")
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == FIXED


@pytest.mark.skipif(os.name != "posix", reason="hardlink shape")
def test_rollback_hardlinked_stored_copy_refused(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    stored = (tmp_path / "work" / "snapshots" / out.snapshot_id
              / "files" / "friday" / "calc.py")
    victim = tmp_path / "victim.py"
    victim.write_text(ORIGINAL, encoding="utf-8")
    stored.unlink()
    os.link(victim, stored)
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == FIXED
    assert victim.read_text(encoding="utf-8") == ORIGINAL


@pytest.mark.skipif(os.name != "posix", reason="hardlink shape")
def test_rollback_hardlinked_destination_keeps_victim(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    victim = tmp_path / "victim.py"
    victim.write_text(FIXED, encoding="utf-8")
    (src / "friday" / "calc.py").unlink()
    os.link(victim, src / "friday" / "calc.py")
    assert p.rollback(out.snapshot_id) is True
    assert calc(src) == ORIGINAL
    assert victim.read_text(encoding="utf-8") == FIXED


# ---------------------------------------------------------------- budget
def _budget_variant(tmp_path, src, mut, proposal=FIX,
                    recorded=FIX):
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=1)
    fingerprint = repair_core.diagnose(TB).fingerprint
    p.audit.record(
        "attempt", repair_id="oldattempt01",
        fingerprint=fingerprint, patch_hash=recorded.patch_hash,
        files_hash=recorded.files_hash)
    rechain(p, lambda lines: mut(lines[0], fingerprint))
    return p.repair(TB, proposal)


def test_budget_future_ts_attempt_counts(tmp_path):
    src = make_tree(tmp_path)
    out = _budget_variant(
        tmp_path, src,
        lambda e, fp: e.update(
            ts=time.time() + 10 * 365 * 86400))
    assert out.status in ("budget_exhausted", "loop_detected"), out
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("event", ["ATTEMPT", " attempt", "Attempt"])
def test_budget_event_spelling_counts(tmp_path, event):
    src = make_tree(tmp_path)
    out = _budget_variant(
        tmp_path, src, lambda e, fp: e.update(event=event))
    assert out.status in ("budget_exhausted", "loop_detected"), out
    assert calc(src) == ORIGINAL


def test_budget_fingerprint_case_counts(tmp_path):
    src = make_tree(tmp_path)
    other = PatchProposal({"friday/calc.py": FIXED + "# other\n"})
    out = _budget_variant(
        tmp_path, src,
        lambda e, fp: e.update(fingerprint=fp.upper()),
        proposal=other, recorded=FIX)
    # The recorded attempt was for FIX; a different patch for
    # the same error still spends the per-fingerprint budget.
    assert out.status == "budget_exhausted", out
    assert calc(src) == ORIGINAL


def test_budget_files_hash_case_loop_counts(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=3)
    p.audit.record(
        "attempt", repair_id="oldattempt01",
        fingerprint="differentfingerprint",
        patch_hash=FIX.patch_hash.upper(),
        files_hash=FIX.files_hash.upper())
    out = p.repair(TB, FIX)
    assert out.status == "loop_detected", out
    assert calc(src) == ORIGINAL


# ---------------------------------------------------------- corrupt state
def test_corrupt_require_approval_zero_keeps_gate(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    p.require_approval = 0
    out = p.repair(TB, PatchProposal(
        {"friday/safety_gate.py": "X = 1\n"}))
    assert out.status == "needs_approval", out
    assert not (src / "friday" / "safety_gate.py").exists()


@pytest.mark.parametrize("kill", ["tripped", "false", 0, object()])
def test_corrupt_kill_state_fails_closed(tmp_path, kill):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    p.kill = kill
    out = p.repair(TB, FIX)
    assert out.status == "killed", out
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("field,value", [
    ("max_attempts", "1"),
    ("max_attempts", float("nan")),
    ("max_attempts", float("inf")),
    ("window", "86400"),
    ("window", float("nan")),
    ("window", -5),
])
def test_corrupt_budget_params_quarantined(tmp_path, field, value):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src, max_attempts_per_fingerprint=1)
    fingerprint = repair_core.diagnose(TB).fingerprint
    p.audit.record(
        "attempt", repair_id="oldattempt01",
        fingerprint=fingerprint,
        patch_hash="0" * 32, files_hash="1" * 32)
    setattr(p, field, value)
    out = p.repair(TB, FIX)
    assert out.status == "budget_exhausted", out
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("field,value", [
    ("source", "src"),
    ("work", "work"),
    ("audit", None),
    ("runner", None),
    ("runner", 42),
    ("golden", 42),
])
def test_corrupt_pipeline_state_refused_not_crash(
        tmp_path, field, value):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    setattr(p, field, value)
    out = p.repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_corrupt_hooks_quarantined_still_promotes(tmp_path):
    # Like corrupt constructor hooks (round 6): quarantined
    # to no hooks, not a crash and not a gate opening.
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    p.hooks = "not-a-dict"
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_corrupt_state_rollback_refused_not_crash(tmp_path):
    src = make_tree(tmp_path)
    p = pipe(tmp_path, src)
    out = p.repair(TB, FIX)
    assert out.status == "promoted", out
    p.audit = None
    assert p.rollback(out.snapshot_id) is False
    assert calc(src) == FIXED
