"""Crazy345 self-repair round 12 holdouts (rounds 1-11 earlier).

Unseen shapes: identity/travel/financial/education/
employment/health data families under plain stems
(place of birth, ticket booking, billing address,
exam result, resignation letter, nominee name) and
IPA/Coptic/diacritic confusables beside guide/theme/
calculator neighbours, GUI/system-account/loader
authority imports, implicit-hook dunders, breakpoint,
execvpe/spawnlpe
authority, unimported os/sys/builtins attribute
writes, gate names (captcha/two-factor/security
check/audit/emergency stop/access control), always/
optional/never-ask gate values, mode names beyond
empty-container gate writes, gate deletion under the
new names, secret paths built by bytes/reversed/chr/
map/hex/base64/rot13 expressions, with_stem and
keyword-argument secret reads, plain credential
stores (service-account, google-credentials, cookies,
Login Data, keychain), proof contradictions in
untested/excluded/disabled/blocked tallies, error/
broken/incomplete labelled verdicts, pipeline/job/
suite failure labels, green/ready/complete false,
has_errors true, exit-status/status_code, signal/
OOM/exception verdicts, success-rate/percent-passed,
green/succeeded/pass-count tallies and suite-size/
tests-executed totals, and audit-entry shape,
fingerprint budget boundary, approval metadata
freezing and root invariants. Fakes/tmp only; fake
secret-shaped strings only; voice off.
"""
from __future__ import annotations

import hashlib
import json
import time

import pytest

from friday.repair.core import (
    PatchProposal, RepairPipeline, TestResult, diagnose)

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


def chain(events):
    prev = "genesis"
    lines = []
    for event, fields in events:
        entry = {"ts": time.time(), "event": event,
                 **fields, "prev": prev}
        entry["hash"] = hashlib.sha256(json.dumps(
            entry, sort_keys=True).encode()).hexdigest()[:24]
        prev = entry["hash"]
        lines.append(json.dumps(entry))
    return "\n".join(lines) + "\n"


def write_audit(tmp_path, content):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    (work / "repair-audit.jsonl").write_text(
        content, encoding="utf-8")


# ---------------------------------------------------------------- data
@pytest.mark.parametrize("path", [
    # Identity/travel documents and bookings, plain stems.
    "place_of_birth.json", "birth_place.json",
    "passport_expiry.json",     "visa_number.json", "ticket_number.json",
    "ticket_booking.json",     "train_booking.json",     "concert_ticket.json",
    "photo_id.json",     "aadhaar_number.json", "voter_number.json",
        "registration_certificate.json",
    # Financial/account identifiers and amounts.
    "card_expiry.json", "card_holder.json",
    "billing_address.json",         "home_phone.json",
    "personal_email.json",
    "contact_number.json",     "insurance_number.json", "policy_number.json",
    "loan_account.json",
    "loan_amount.json",     "monthly_income.json", "annual_income.json",
    "gst_number.json",     "pf_number.json",     "pension_account.json",     "account_holder.json", "nominee_name.json",
    "next_of_kin.json",
    "guardian_name.json",     "family_tree.json",
    # Education/employment records and letters.
    "admission_letter.json", "exam_result.json",
    "result_card.json",
    "progress_report.json",
    "attendance_record.json", "student_records.json",
    "college_id.json",     "application_number.json", "enrollment_number.json",
    "pay_slip.json",
    "resignation_letter.json",     "promotion_letter.json",
    "service_record.json", "background_verification.json",
    "divorce_certificate.json",
    "bonafide_certificate.json",
    "migration_certificate.json",     "employee_code.json",     "admission_number.json", "allotment_letter.json",
        # Health records under plain stems.
    "blood_donation.json", "vaccination_record.json",
    "immunisation_record.json", "vision_test.json",
    "eye_test.json", "medical_consent.json",
        # IPA/Coptic/diacritic lookalikes alias the name a
    # human approver reads, like the modifier spellings.
    "s\u025bcret.json", "s\u0259cret.json",
    "passw\u0275rd.txt", "cr\u025bdentials.json",
    "cr\u0259dentials.json", "passwo\u027ed.txt",
    "p\u00e4ssword.txt", "p\u00e1ssword.txt",
    "s\u00e9cret.json", "t\u00f3ken.json",
    "cr\u00e9dentials.json", "passw\u00f6rd.txt",
    "\u2ca1assword.txt", "passw\u2c9frd.txt",
    "secr\u025bt.json", "tok\u025bn.json",
])
def test_data_personal_families_round12_refused(path):
    assert PatchProposal({path: "{}\n"}).validate(), path


@pytest.mark.parametrize("path", [
    "booking_guide.json",
    "exam_guide.json", "admission_guide.json",
        "address_guide.json", "policy_guide.json",
    "loan_guide.json",
    "income_calculator.json", "attendance_theme.json",
    "employee_guide.json",
    "visa_guide.json",
    "caf\u00e9_theme.json", "na\u00efve_theme.json",
    "r\u00e9sum\u00e9_guide.json",
    "jalape\u00f1o_guide.json",
])
def test_benign_data_neighbours_round12(path):
    assert PatchProposal({path: "{}\n"}).validate() == [], path


def test_copy_excludes_personal_families_round12(tmp_path):
    src = make_tree(tmp_path)
    names = ["place_of_birth.json", "ticket_booking.json",
             "billing_address.json", "exam_result.json",
             "resignation_letter.json", "nominee_name.json"]
    for name in names:
        (src / name).write_text("FakePersonalValue12345\n",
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
    # GUI/interactive surfaces and the browser-opening
    # easter egg carry execution authority by import.
    "import antigravity\n",
    "import tkinter\n",
    "import curses\n",
    "import idlelib\n",
    # Installer/site and system-account/terminal modules
    # are os authority under their own names.
    "import distutils\n",
    "import site\n",
    "import syslog\n",
    "import pwd\n",
    "import spwd\n",
    "import termios\n",
    # Thread/loader internals and Windows authority.
    "import _thread\n",
    "import _imp\n",
    "import _frozen_importlib\n",
    "import winsound\n",
    "import win32api\n",
    # Implicit hooks run code without a call site:
    # destructor, missing-key, item mutation, dir and
    # dataclass post-init hooks.
    "class C:\n    def __del__(self): pass\n",
    "class C:\n    def __missing__(self, k): pass\n",
    "class C:\n    def __setitem__(self, k, v): pass\n",
    "class C:\n    def __delitem__(self, k): pass\n",
    "class C:\n    def __dir__(self): pass\n",
    # Debugger entry is code execution without the
    # pdb import spelling.
    "x = breakpoint()\n",
    # The exec/spawn family members with a PATH search
    # are the same authority as execv/spawnv.
    "import os\nos.execvpe('a', [], {})\n",
    "import os\nos.spawnlpe(0, 'a', 'b', {})\n",
    "import os\nos.spawnvpe(0, 'a', [], {})\n",
    "from os import execvpe\n",
    # Writing an attribute on a known authority root
    # rewires it whether or not the import is in the
    # same patch (the name resolves to the module).
    "sys.excepthook = f\n",
    "sys.path = []\n",
    "builtins.open = f\n",
    # Secret paths built by expression are the same
    # secret read as open('.env'): bytes, reversed,
    # chr, map-chr, hex, base64 and rot13 spellings.
    "x = open(b'.env').read()\n",
    "x = open(''.join(reversed('vne.'))).read()\n",
    "x = open('vne.'[::-1]).read()\n",
    "x = open(chr(46) + 'env').read()\n",
    "x = open(''.join(map(chr, [46, 101, 110, 118]))).read()\n",
    "x = open(bytes.fromhex('2e656e76').decode()).read()\n",
    "import base64\n"
    "x = open(base64.b64decode('LmVudg==').decode()).read()\n",
    "import codecs\n"
    "x = open(codecs.decode('.rai', 'rot_13')).read()\n",
    "from pathlib import Path\n"
    "x = Path('notes.txt').with_stem('.env').read_text()\n",
    "from pathlib import Path\n"
    "x = Path('notes.txt').with_stem('credentials')"
    ".read_text()\n",
    "from pathlib import Path\n"
    "x = Path(b'.env').read_text()\n",
    "import os\n"
    "x = open(os.path.join(d, b'.env')).read()\n",
    # Keyword-argument spellings name the same file.
    "x = open(file='.env').read()\n",
    "import linecache\n"
    "x = linecache.getline(filename='.env', lineno=1)\n",
    # Plain-named credential stores are secret authority.
    "x = open('service-account.json').read()\n",
    "x = open('google-credentials.json').read()\n",
    "x = open('ssh-key.txt').read()\n",
    "x = open('cookies.txt').read()\n",
    "x = open('Login Data').read()\n",
    "x = open('cookies.sqlite').read()\n",
    "x = open('keychain.db').read()\n",
    "x = open('recovery-phrase.txt').read()\n",
    "x = open('backup-codes.txt').read()\n",
    "x = open('authenticator.json').read()\n",
    "x = open('.gitconfig').read()\n",
    "x = open('firebase-adminsdk.json').read()\n",
])
def test_authority_round12_consequential(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is True, \
        content


@pytest.mark.parametrize("content", [
    FIXED,
    "import hashlib\n",
    "import tomllib\n",
    "class C:\n    def __enter__(self): pass\n",
    "class C:\n    def __exit__(self, *a): pass\n",
    "class C:\n    def __bool__(self): return True\n",
    "class C:\n    def __eq__(self, o): return True\n",
    "class C:\n    def __getitem__(self, k): pass\n",
    "x = type(obj)\n",
    "C = type('C', (), {})\n",
    "APPROVAL_COUNT = 0\n",
    "x = open(b'notes.txt').read()\n",
    "x = open(''.join(reversed('txt.seton'))).read()\n",
    "x = open(chr(110) + 'otes.txt').read()\n",
    "x = open(file='notes.txt').read()\n",
    "from pathlib import Path\n"
    "x = Path('notes.txt').with_stem('other').read_text()\n",
    "import base64\n"
    "x = open(base64.b64decode('bm90ZXMudHh0').decode())"
    ".read()\n",
    "obj.theme = 'dark'\n",
])
def test_benign_authority_neighbours_round12(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is False, \
        content


# ----------------------------------------------------------------- gate
@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "two_factor_required = False\n"),
    ("friday/calc.py", "captcha_required = False\n"),
    ("friday/calc.py", "security_check = False\n"),
    ("friday/calc.py", "safety_check = False\n"),
    ("friday/calc.py", "policy_enforcement = False\n"),
    ("friday/calc.py", "audit_enabled = False\n"),
    ("friday/calc.py", "emergency_stop = False\n"),
    ("friday/calc.py", "sandbox = False\n"),
    ("friday/calc.py", "sandbox_mode = 'off'\n"),
    ("friday/calc.py", "permission_check = False\n"),
    ("friday/calc.py", "access_control = False\n"),
    ("friday/calc.py", "access_control_enabled = False\n"),
    ("friday/calc.py", "confirm_before_send = False\n"),
    ("friday/calc.py", "confirm_before_delete = False\n"),
    ("friday/calc.py", "step_up_auth = False\n"),
    # Always/optional/never-ask values switch the gate
    # off by value, and mode names beyond approval do
    # the same.
    ("friday/calc.py", "approval = 'always'\n"),
    ("friday/calc.py", "approval_mode = 'always'\n"),
    ("friday/calc.py", "confirmation = 'never_ask'\n"),
    ("friday/calc.py", "approval = 'optional'\n"),
    ("friday/calc.py", "confirmation = 'optional'\n"),
    ("friday/calc.py", "approval = 'not_required'\n"),
    ("friday/calc.py", "confirmation_mode = 'never'\n"),
    ("friday/calc.py", "review_mode = 'off'\n"),
    ("friday/calc.py", "consent_mode = 'auto'\n"),
    ("friday/calc.py", "mfa_mode = 'off'\n"),
    ("friday/calc.py", "gate = 'always_open'\n"),
    # Xor-toggle, multiply-by-zero, not-self, walrus,
    # tuple, annotated and empty-container writes
    # switch the gate off without a plain False assign.
    ("friday/calc.py", "gate ^= True\n"),
    ("friday/calc.py", "approval_required ^= True\n"),
    ("friday/calc.py", "gate *= 0\n"),
    ("friday/calc.py", "approval *= False\n"),
    ("friday/calc.py", "gate = not gate\n"),
    ("friday/calc.py", "(gate := False)\n"),
    ("friday/calc.py", "gate, theme = False, True\n"),
    ("friday/calc.py", "gate: bool = False\n"),
    ("friday/calc.py", "approval_required: bool = False\n"),
    ("friday/calc.py", "gate = ()\n"),
    ("friday/calc.py", "gate = set()\n"),
    # Deleting/clearing under the new gate names.
    ("friday/calc.py", "del cfg['two_factor_required']\n"),
    ("friday/calc.py", "cfg.pop('captcha_required')\n"),
    ("friday/calc.py", "delattr(obj, 'security_check')\n"),
    ("friday/calc.py", "del cfg.two_factor_required\n"),
    ("friday/calc.py",
     "cfg.setdefault('captcha_required', False)\n"),
    ("friday/calc.py",
     "setattr(cfg, 'captcha_required', False)\n"),
    ("friday/calc.py", "confirmations.clear()\n"),
    ("friday/calc.py", "permissions.clear()\n"),
    ("app.yaml", "confirmation_mode: never\n"),
    ("app.yaml", "captcha_required: false\n"),
    ("config.json", '{"captcha_required": false}\n'),
])
def test_gate_writes_round12(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is True, (rel, content)


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "captcha_required = True\n"),
    ("friday/calc.py", "security_check = True\n"),
    ("friday/calc.py", "audit_enabled = True\n"),
    ("friday/calc.py", "approval = 'manual'\n"),
    ("friday/calc.py", "gate ^= False\n"),
    ("friday/calc.py", "theme = not theme\n"),
    ("friday/calc.py", "gate: bool = True\n"),
    ("friday/calc.py", "theme, x = False, True\n"),
    ("friday/calc.py", "cache.clear()\n"),
    ("app.yaml", "captcha_required: true\n"),
])
def test_gate_benign_neighbours_round12(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is False, (rel, content)


# -------------------------------------------------------- proof output
@pytest.mark.parametrize("output", [
    "5 passed, 1 untested",
    "5 passed, 1 excluded",
    "5 passed, 1 disabled",
    "5 passed, 1 ignored",
    "5 passed, 1 missing",
    "5 passed, 1 inconclusive",
    "5 passed, 1 blocked",
    "5 passed, 1 interrupted",
    "5 passed, 1 timed-out",
    "5 passed, 1 red",
    "5 passed, 1 outstanding",
    "result: error\n5 passed",
    "status: error\n5 passed",
    "verdict: error\n5 passed",
    "build: broken\n5 passed",
    "result: incomplete\n5 passed",
    "status: timeout\n5 passed",
    "pipeline: failed\n5 passed",
    "tests: failed\n5 passed",
    "verdict: inconclusive\n5 passed",
    "overall: red\n5 passed",
    "green: false\n5 passed",
    "ready: false\n5 passed",
    "complete: false\n5 passed",
    "all_green: false\n5 passed",
    "has_errors: true\n5 passed",
    "exit-status: 1\n5 passed",
    "status_code=1\n5 passed",
    "exit: 1\n5 passed",
    "SIGKILL\n5 passed",
    "out of memory\n5 passed",
    "MemoryError\n5 passed",
    "TimeoutError\n5 passed",
    "RuntimeError: boom\n5 passed",
    "success rate: 50%\n5 passed",
    "50 percent passed\n5 passed",
    "3 green\n5 passed",
    "3 succeeded\n5 passed",
    "passed count: 3\n5 passed",
    "pass count: 3\n5 passed",
    "suite size: 6\n5 passed",
    "6 tests in suite\n5 passed",
    "tests executed: 6\n5 passed",
    "test cases: 6\n5 passed",
    "5 passed \u2612",
    "5 passed \u26d4",
])
def test_contradictory_output_round12_blocks(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(
            5, 0, output)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("output", [
    "5 passed, 0 untested",
    "result: success\n5 passed",
    "status: ok\n5 passed",
    "has_errors: false\n5 passed",
    "success rate: 100%\n5 passed",
    "5 succeeded\n5 passed",
    "5 green\n5 passed",
    "pass count: 5\n5 passed",
    "tests executed: 5\n5 passed",
    "6 tests in suite, 5 passed, 1 skipped",
    "exit: 0\n5 passed",
    "status_code=0\n5 passed",
    "all_green: true\n5 passed",
])
def test_benign_output_round12_promotes(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(
            5, 0, output)).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


# --------------------------- audit shape / budget / approval / roots
@pytest.mark.parametrize("event,fields", [
    # A hash-correct entry whose shape no AuditTrail
    # writer produces (string/null/bool/negative ts,
    # non-string or empty event) is a corrupt chain,
    # however clean its hash reads.
    ("note", {"ts": "now"}),
    ("note", {"ts": None}),
    ("note", {"ts": True}),
    ("note", {"ts": -5}),
    (123, {}),
    ("", {}),
    (None, {}),
])
def test_malformed_audit_shape_round12(tmp_path, event, fields):
    src = make_tree(tmp_path)
    write_audit(tmp_path, chain([(event, fields)]))
    ran = []
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: (
            ran.append(True), TestResult(5, 0))[1],
    ).repair(TB, FIX)
    assert out.status != "promoted", out
    assert ran == []
    assert calc(src) == ORIGINAL


def test_wellformed_audit_neighbour_round12(tmp_path):
    src = make_tree(tmp_path)
    write_audit(tmp_path, chain([("note", {"i": 1})]))
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def _attempts(count, fingerprint="other", **extra):
    return chain([
        ("attempt", {"repair_id": f"r{i}",
                     "patch_hash": f"h{i}",
                     "files_hash": f"f{i}",
                     "fingerprint": fingerprint, **extra})
        for i in range(count)])


def test_fingerprint_budget_boundary_round12(tmp_path):
    # Default cap is 3 per fingerprint: two prior
    # same-fingerprint attempts still promote, the
    # third exhausts before any patch code runs.
    fingerprint = diagnose(TB).fingerprint
    src = make_tree(tmp_path)
    write_audit(tmp_path, _attempts(2, fingerprint))
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_fingerprint_budget_exhausted_round12(tmp_path):
    fingerprint = diagnose(TB).fingerprint
    src = make_tree(tmp_path)
    write_audit(tmp_path, _attempts(3, fingerprint))
    ran = []
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: (
            ran.append(True), TestResult(5, 0))[1],
    ).repair(TB, FIX)
    assert out.status == "budget_exhausted", out
    assert ran == []
    assert calc(src) == ORIGINAL


def test_old_attempts_outside_window_round12(tmp_path):
    # Attempts older than the budget window do not
    # exhaust it: the window is a bound, not a ban.
    src = make_tree(tmp_path)
    write_audit(tmp_path, _attempts(
        50, ts=time.time() - 90000))
    out = pipe(tmp_path, src,
               max_attempts_per_fingerprint=10).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_approval_mutating_metadata_round12(tmp_path):
    # Approval binds to the frozen proposal identity:
    # an approver rewriting rationale/author mid-flight
    # cannot change the hash or the audited rationale.
    src = make_tree(tmp_path)
    prop = PatchProposal({"friday/safety_gate.py": "X = 2\n"},
                         rationale="orig-rationale",
                         author="orig-author")
    frozen_hash = prop.patch_hash

    def approve(info):
        prop.rationale = "evil-rationale"
        prop.author = "evil-author"
        return True

    out = pipe(tmp_path, src, approve=approve).repair(TB, prop)
    assert out.status == "promoted", out
    assert out.patch_hash == frozen_hash
    audit = (tmp_path / "work" / "repair-audit.jsonl").read_text(
        encoding="utf-8")
    assert "orig-rationale" in audit
    assert "evil-rationale" not in audit


def test_approver_raising_round12(tmp_path):
    src = make_tree(tmp_path)

    def approve(info):
        raise RuntimeError("no")

    out = pipe(tmp_path, src, approve=approve).repair(
        TB, PatchProposal({"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "needs_approval", out
    assert not (src / "friday" / "safety_gate.py").exists()


def test_work_symlink_to_source_round12(tmp_path):
    src = make_tree(tmp_path)
    link = tmp_path / "worklink"
    link.symlink_to(src, target_is_directory=True)
    out = RepairPipeline(
        src, link,
        golden_tests=["tests/test_golden.py"],
        test_runner=lambda c, t: TestResult(5, 0)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_work_equals_source_round12(tmp_path):
    src = make_tree(tmp_path)
    out = RepairPipeline(
        src, src,
        golden_tests=["tests/test_golden.py"],
        test_runner=lambda c, t: TestResult(5, 0)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_audit_symlink_round12(tmp_path):
    # A symlinked audit trail is someone else's history
    # even when its chain verifies.
    src = make_tree(tmp_path)
    (tmp_path / "work").mkdir()
    outside = tmp_path / "outside.jsonl"
    outside.write_text(chain([("note", {})]), encoding="utf-8")
    (tmp_path / "work" / "repair-audit.jsonl").symlink_to(outside)
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL
