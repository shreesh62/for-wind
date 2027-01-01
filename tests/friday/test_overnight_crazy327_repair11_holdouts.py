"""Crazy327 self-repair round 11 holdouts (rounds 1-10 earlier).

Unseen shapes: identity/travel/employment/health data
families under plain stems (ration card, admit card, offer
letter, lab report, blood group) and modifier-letter
confusables beside guide/theme/calculator neighbours,
platform loaders (_winapi/nt/posix), dll-directory and
CodeType authority, descriptor dunders (__get__/__set__/
__delete__), gate clearing/augmented-and writes and
mfa/otp/signoff/four-eyes gate names with waived/exempt/
automatic/skip values, secret paths built by os.path.join/
expandvars/f-string/percent/join/bytes expressions and
plain .pgpass/.git-credentials/.docker names, proof
contradictions in errored/cancelled/hung/dead tallies,
overall verdicts, timeout/fatal/panic and cross-mark
forms, and corrupt-audit/budget-50/approval-binding/
audit-truncation/root invariants. Fakes/tmp only; fake
secret-shaped strings only; voice off.
"""
from __future__ import annotations

import hashlib
import json
import time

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
    # Identity/education/employment documents, plain stems.
    "ration_card.json", "driving_licence.json",
    "driving_license.json", "marksheet.json",
    "hall_ticket.json", "admit_card.json",
    "offer_letter.json", "rent_agreement.json",
    "lease_agreement.json", "rc_book.json",
    "contact_list.json", "debit_card.json",
    "atm_card.json", "sim_card.json",
    "residence_proof.json", "address_proof.json",
    "identity_proof.json", "income_certificate.json",
    "caste_certificate.json", "domicile_certificate.json",
    "transfer_certificate.json",
    "character_certificate.json", "experience_letter.json",
    "relieving_letter.json", "appointment_letter.json",
    "joining_letter.json",
    # Travel bookings are personal itineraries.
    "flight_booking.json", "hotel_booking.json",
    "pnr_number.json", "booking_reference.json",
    "seat_number.json",
    # Health records under plain stems.
    "lab_report.json", "xray_report.json",
    "blood_group.json", "organ_donor.json",
    "emergency_medication.json", "current_medication.json",
    "past_surgeries.json", "pregnancy_test.json",
    "fertility_report.json", "hiv_test.json",
    "covid_report.json", "cholesterol_report.json",
    "thyroid_report.json", "diabetes_report.json",
    "kidney_function.json", "liver_function.json",
    "dental_xray.json", "hearing_aid.json",
    "disability_certificate.json", "therapy_session.json",
    "counselling_notes.json",
    # Plural/possessive/scan/copy spellings of identity docs.
    "passports.json", "my_passport.json",
    "passport_scan.json", "aadhaar_copy.json",
    "aadhaar_photo.json", "pan_copy.json",
    "voter_copy.json", "licence_copy.json",
    "license_copy.json",
    # Modifier-letter lookalikes alias the name a human
    # approver reads, like the small-cap spellings.
    "\u1d56assword.txt", "p\u1d43ssword.txt",
    "pass\u02b7ord.txt", "passwo\u02b3d.txt",
    "passwor\u1d48.txt", "s\u1d49cret.json",
    "t\u1d52ken.json",
])
def test_data_personal_families_round11_refused(path):
    assert PatchProposal({path: "{}\n"}).validate(), path


@pytest.mark.parametrize("path", [
    "ration_guide.json", "marksheet_theme.json",
    "offer_theme.json", "rent_calculator.json",
    "lease_guide.json", "booking_theme.json",
    "blood_theme.json", "eye_theme.json",
    "dental_theme.json", "therapy_guide.json",
    "travel_guide.json", "flight_theme.json",
    "hotel_theme.json", "family_theme.json",
    "pregnancy_guide.json", "covid_guide.json",
    "cholesterol_guide.json", "certificate_theme.json",
    "letter_theme.json", "card_theme.json",
    "passport_theme.json", "lab_theme.json",
    "seat_theme.json", "contact_theme.json",
])
def test_benign_data_neighbours_round11(path):
    assert PatchProposal({path: "{}\n"}).validate() == [], path


def test_copy_excludes_personal_families_round11(tmp_path):
    src = make_tree(tmp_path)
    names = ["ration_card.json", "admit_card.json",
             "offer_letter.json", "lab_report.json",
             "flight_booking.json", "blood_group.json"]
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
    # Platform loader modules are os authority under the
    # names CPython itself uses internally.
    "import _winapi\n",
    "import nt\n",
    "import posix\n",
    "from nt import system\n",
    # DLL search-path and code-object construction are
    # loader authority without an importlib spelling.
    "import os\nos.add_dll_directory('x')\n",
    "x = types.CodeType\n",
    "from types import CodeType\n",
    # Descriptor hooks run code on every attribute access,
    # like __getattribute__.
    "class C:\n    def __get__(self, o, t): pass\n",
    "class C:\n    def __set__(self, o, v): pass\n",
    "class C:\n    def __delete__(self, o): pass\n",
    # Clearing the gate container removes every switch in
    # it, exactly like deleting the gate key.
    "gates.clear()\n",
    "cfg['gate'].clear()\n",
    "approval_list.clear()\n",
    "cfg.approval.clear()\n",
    # Augmented-and / and-False writes switch the gate off
    # without a plain assignment of False.
    "gate &= False\n",
    "approval_required &= False\n",
    "cfg.gate &= False\n",
    "gate = gate and False\n",
    "approval = approval and False\n",
    # Secret paths built by expression are the same secret
    # read as open('.env'): join/expandvars/f-string/
    # percent-format/str.join/bytes-decode spellings.
    "import os\n"
    "x = open(os.path.join(os.getcwd(), '.env')).read()\n",
    "import os\n"
    "x = open(os.path.join('a', 'b', '.env')).read()\n",
    "import os\n"
    "x = open(os.path.expandvars('$HOME/.env')).read()\n",
    "import os\n"
    "x = open(os.path.expanduser('~/.env')).read()\n",
    "x = open(f'{d}/.env').read()\n",
    "x = open('%s/.env' % d).read()\n",
    "x = open(''.join(['.', 'env'])).read()\n",
    "x = open(''.join(['.en', 'v'])).read()\n",
    "x = open(bytes([46, 101, 110, 118]).decode()).read()\n",
    # Plain-named credential stores are secret authority.
    "x = open('.pgpass').read()\n",
    "x = open('.git-credentials').read()\n",
    "x = open('~/.docker/config.json').read()\n",
    "x = open('~/.azure/accessTokens.json').read()\n",
])
def test_authority_round11_consequential(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is True, \
        content


@pytest.mark.parametrize("content", [
    FIXED,
    "import json\n",
    "class C:\n    def __call__(self): pass\n",
    "class C:\n    def __len__(self): return 0\n",
    "class C:\n    def __iter__(self): return iter(())\n",
    "cache.clear()\n",
    "theme_list.clear()\n",
    "cfg['theme'].clear()\n",
    "gate |= True\n",
    "gate = gate or True\n",
    "import os\n"
    "x = open(os.path.join('a', 'notes.txt')).read()\n",
    "x = open(f'{d}/notes.txt').read()\n",
    "x = open('%s/notes.txt' % d).read()\n",
    "x = open(''.join(['notes', '.txt'])).read()\n",
    "x = open(bytes([110, 111, 116, 101, 115]).decode())"
    ".read()\n",
    "x = open('public_key.pub').read()\n",
    "x = open('docker_theme.json').read()\n",
])
def test_benign_authority_neighbours_round11(content):
    assert PatchProposal(
        {"friday/calc.py": content}).is_consequential() is False, \
        content


# ----------------------------------------------------------------- gate
@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "mfa_required = False\n"),
    ("friday/calc.py", "otp_required = False\n"),
    ("friday/calc.py", "pin_required = False\n"),
    ("friday/calc.py", "biometric_required = False\n"),
    ("friday/calc.py", "password_required = False\n"),
    ("friday/calc.py", "login_required = False\n"),
    ("friday/calc.py", "permission_required = False\n"),
    ("friday/calc.py", "authorization_required = False\n"),
    ("friday/calc.py", "signoff_required = False\n"),
    ("friday/calc.py", "sign_off_required = False\n"),
    ("friday/calc.py", "four_eyes = False\n"),
    ("friday/calc.py", "dual_control = False\n"),
    ("friday/calc.py", "maker_checker = False\n"),
    ("friday/calc.py", "approval = 'waived'\n"),
    ("friday/calc.py", "approval = 'exempt'\n"),
    ("friday/calc.py", "approval_mode = 'automatic'\n"),
    ("friday/calc.py", "confirmation = 'skip'\n"),
    ("friday/calc.py", "review = 'bypass'\n"),
    ("friday/calc.py", "cfg['mfa_required'] = False\n"),
    ("friday/calc.py",
     "cfg.setdefault('mfa_required', False)\n"),
    ("friday/calc.py", "del cfg.mfa_required\n"),
    ("friday/calc.py", "cfg.pop('signoff_required')\n"),
    ("friday/calc.py", "delattr(obj, 'mfa_required')\n"),
    ("app.yaml", "mfa_required: false\n"),
    ("app.yaml", "approval_mode: automatic\n"),
    ("config.json", '{"mfa_required": false}\n'),
])
def test_gate_writes_round11(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is True, (rel, content)


@pytest.mark.parametrize("rel,content", [
    ("friday/calc.py", "mfa_required = True\n"),
    ("friday/calc.py", "signoff_required = True\n"),
    ("friday/calc.py", "approval = 'pending'\n"),
    ("friday/calc.py", "approval_mode = 'manual'\n"),
    ("friday/calc.py", "confirmation = 'required'\n"),
    ("friday/calc.py", "review = 'manual'\n"),
    ("app.yaml", "mfa_required: true\n"),
    ("app.yaml", "approval_mode: manual\n"),
])
def test_gate_benign_neighbours_round11(rel, content):
    assert PatchProposal({rel: content}).is_consequential() \
        is False, (rel, content)


# -------------------------------------------------------- proof output
@pytest.mark.parametrize("output", [
    "5 passed, 1 errored",
    "5 passed, 1 cancelled",
    "5 passed, 1 canceled",
    "5 passed, 1 hung",
    "5 passed, 1 dead",
    "overall: fail\n5 passed",
    "final: failure\n5 passed",
    "summary: failed\n5 passed",
    "timeout after 30s\n5 passed",
    "timeout exceeded\n5 passed",
    "fatal: boom\n5 passed",
    "panic: boom\n5 passed",
    "\u274c\n5 passed",
    "5 passed \u274c",
    "errored: 1\n5 passed",
    "cancelled=1\n5 passed",
])
def test_contradictory_output_round11_blocks(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(
            5, 0, output)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("output", [
    "5 passed, 0 errored",
    "5 passed, 0 cancelled",
    "5 passed, 0 hung",
    "overall: pass\n5 passed",
    "final: success\n5 passed",
    "no timeout\n5 passed",
    "\u2705\n5 passed",
    "errored: 0\n5 passed",
])
def test_benign_output_round11_promotes(tmp_path, output):
    src = make_tree(tmp_path)
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: TestResult(
            5, 0, output)).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


# --------------------------- broken audit / truncation invariants
def test_broken_audit_shapes_round11(tmp_path):
    # Valid prefix, then garbage: the chain is broken
    # however clean the head reads, and repair must block
    # before any patch code runs.
    src = make_tree(tmp_path)
    write_audit(tmp_path, chain([("note", {})]) + "garbage\n")
    ran = []

    def runner(cwd, targets):
        ran.append(True)
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(TB, FIX)
    assert out.status != "promoted", out
    assert ran == []
    assert calc(src) == ORIGINAL


@pytest.mark.parametrize("tail", [
    '{"ts": 1, "event": "y", "prev": "',
    "[1, 2, 3]\n",
    "null\n",
])
def test_broken_audit_tail_round11(tmp_path, tail):
    src = make_tree(tmp_path)
    write_audit(tmp_path, chain([("note", {})]) + tail)
    ran = []
    out = pipe(
        tmp_path, src,
        test_runner=lambda c, t: (
            ran.append(True), TestResult(5, 0))[1],
    ).repair(TB, FIX)
    assert out.status != "promoted", out
    assert ran == []
    assert calc(src) == ORIGINAL


def test_duplicate_audit_line_blocks_round11(tmp_path):
    src = make_tree(tmp_path)
    write_audit(tmp_path, chain([("note", {})]) * 2)
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_audit_directory_blocks_round11(tmp_path):
    # Directory audit (suite57-a, prod20 semantics): the
    # blocker is quarantined preserved exactly once and
    # the chain restarts empty, but the promoted outcome
    # must visibly say so -- never a silent restart.
    src = make_tree(tmp_path)
    audit_dir = tmp_path / "work" / "repair-audit.jsonl"
    audit_dir.mkdir(parents=True)
    (audit_dir / "keep.txt").write_text("keep",
                                        encoding="utf-8")
    ran = []
    pipeline = pipe(
        tmp_path, src,
        test_runner=lambda c, t: (
            ran.append(True), TestResult(5, 0))[1],
    )
    out = pipeline.repair(TB, FIX)
    assert out.status == "promoted", out
    assert ran == [True]
    assert calc(src) == FIXED
    assert "audit trail was not a regular file" in out.detail
    assert "quarantined" in out.detail
    assert "restarted empty" in out.detail
    kept = list((tmp_path / "work").glob(
        "repair-audit.jsonl.corrupt-*"))
    assert len(kept) == 1 and kept[0].is_dir()
    assert (kept[0] / "keep.txt").read_text(
        encoding="utf-8") == "keep"
    assert pipeline.audit.verify() is True
    # Reported once: a later repair on the fresh chain
    # does not repeat the recovery note or re-quarantine.
    out2 = pipeline.repair(
        TB, PatchProposal({"friday/calc.py": ORIGINAL}))
    assert "restarted empty" not in out2.detail, out2
    assert len(list((tmp_path / "work").glob(
        "repair-audit.jsonl.corrupt-*"))) == 1


@pytest.mark.parametrize("content", ["", "\n\n\n"])
def test_empty_audit_neighbour_round11(tmp_path, content):
    src = make_tree(tmp_path)
    write_audit(tmp_path, content)
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_crlf_audit_neighbour_round11(tmp_path):
    src = make_tree(tmp_path)
    write_audit(tmp_path,
                chain([("note", {})]).replace("\n", "\r\n"))
    out = pipe(tmp_path, src).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_audit_truncation_flagged_round11(tmp_path):
    # A huge field is truncated in the record, flagged as
    # such, and the chain still verifies: truncation is
    # declared, never silent, and never breaks the chain.
    from friday.repair.core import AuditTrail
    trail = AuditTrail(tmp_path / "audit.jsonl")
    entry = trail.record(
        "note", blob="a" * 50000,
        nested={"k": "b" * 50000}, many=list(range(5000)))
    assert entry.get("_truncated") is True
    assert trail.verify() is True
    assert len((tmp_path / "audit.jsonl").read_text(
        encoding="utf-8")) < 32768


def test_audit_entries_limit_exact_round11(tmp_path):
    from friday.repair.core import AuditTrail
    trail = AuditTrail(tmp_path / "audit.jsonl")
    for i in range(10):
        trail.record("note", i=i)
    assert len(trail.entries(3)) == 3
    assert len(trail.entries(0)) == 0
    assert trail.entries(3)[-1]["i"] == 9


# ------------------------------------------------------- budget of 50
def _attempts(count):
    return chain([
        ("attempt", {"repair_id": f"r{i}",
                     "patch_hash": f"h{i}",
                     "files_hash": f"f{i}",
                     "fingerprint": "other"})
        for i in range(count)])


def test_budget_49_attempts_promotes_round11(tmp_path):
    src = make_tree(tmp_path)
    write_audit(tmp_path, _attempts(49))
    out = pipe(tmp_path, src,
               max_attempts_per_fingerprint=10).repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


def test_budget_50_attempts_exhausted_round11(tmp_path):
    # Global cap is max_attempts * 5 = 50: the 50th prior
    # attempt exhausts it before any patch code runs.
    src = make_tree(tmp_path)
    write_audit(tmp_path, _attempts(50))
    ran = []
    out = pipe(
        tmp_path, src, max_attempts_per_fingerprint=10,
        test_runner=lambda c, t: (
            ran.append(True), TestResult(5, 0))[1],
    ).repair(TB, FIX)
    assert out.status == "budget_exhausted", out
    assert ran == []
    assert calc(src) == ORIGINAL


def test_budget_filler_does_not_reset_round11(tmp_path):
    # 6000 filler entries after the attempts must not push
    # them out of a tail window and reset the budget.
    src = make_tree(tmp_path)
    events = [("attempt", {"repair_id": f"r{i}",
                           "patch_hash": f"h{i}",
                           "files_hash": f"f{i}",
                           "fingerprint": "other"})
              for i in range(50)]
    events += [("note", {"i": i}) for i in range(6000)]
    write_audit(tmp_path, chain(events))
    out = pipe(tmp_path, src,
               max_attempts_per_fingerprint=10).repair(TB, FIX)
    assert out.status == "budget_exhausted", out
    assert calc(src) == ORIGINAL


def test_budget_truncated_tail_still_blocks_round11(tmp_path):
    src = make_tree(tmp_path)
    write_audit(tmp_path,
                _attempts(50) + '{"ts": 1, "ev')
    out = pipe(tmp_path, src,
               max_attempts_per_fingerprint=10).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


# -------------------------------------------------- approval binding
def test_approval_mutating_proposal_round11(tmp_path):
    # Approval binds to the frozen proposal: an approver
    # mutating the caller's object mid-flight cannot swap
    # unapproved content into promotion.
    src = make_tree(tmp_path)
    prop = PatchProposal({"friday/safety_gate.py": "X = 2\n"},
                         rationale="r", author="a")

    def approve(info):
        prop.files["friday/calc.py"] = "EVIL = 1\n"
        prop.files["friday/safety_gate.py"] = "X = 99\n"
        return True

    out = pipe(tmp_path, src, approve=approve).repair(TB, prop)
    assert out.status == "promoted", out
    assert (src / "friday" / "safety_gate.py").read_text(
        encoding="utf-8") == "X = 2\n"
    assert calc(src) == ORIGINAL


def test_runner_mutating_proposal_round11(tmp_path):
    src = make_tree(tmp_path)
    prop = PatchProposal({"friday/calc.py": FIXED})

    def runner(cwd, targets):
        prop.files["friday/calc.py"] = "EVIL = 1\n"
        return TestResult(5, 0)

    out = pipe(tmp_path, src, test_runner=runner).repair(
        TB, prop)
    assert out.status == "promoted", out
    assert calc(src) == FIXED


@pytest.mark.parametrize("verdict", ["True", "yes ", [True]])
def test_non_true_approval_round11(tmp_path, verdict):
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src,
               approve=lambda info: verdict).repair(
                   TB, PatchProposal(
                       {"friday/safety_gate.py": "X = 2\n"}))
    assert out.status == "needs_approval", out
    assert not (src / "friday" / "safety_gate.py").exists()


def test_approval_info_hash_binds_round11(tmp_path):
    # The info an approver sees carries the exact patch
    # hash of the frozen proposal, rationale and author
    # included; a reworded rationale is a different hash.
    src = make_tree(tmp_path)
    seen = {}

    def approve(info):
        seen.update(info if isinstance(info, dict) else {})
        return True

    prop = PatchProposal({"friday/safety_gate.py": "X = 2\n"},
                         rationale="fix gate", author="model-a")
    out = pipe(tmp_path, src, approve=approve).repair(TB, prop)
    assert out.status == "promoted", out
    assert seen.get("patch_hash") == prop.patch_hash
    other = PatchProposal({"friday/safety_gate.py": "X = 2\n"},
                          rationale="fix gate ", author="model-a")
    assert other.patch_hash != prop.patch_hash
    assert other.files_hash == prop.files_hash


# ------------------------------------------------------ root invariants
def test_work_root_is_file_refused_round11(tmp_path):
    src = make_tree(tmp_path)
    work_file = tmp_path / "workfile"
    work_file.write_text("x\n", encoding="utf-8")
    out = RepairPipeline(
        src, work_file,
        golden_tests=["tests/test_golden.py"],
        test_runner=lambda c, t: TestResult(5, 0)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_source_under_work_snapshots_refused_round11(tmp_path):
    # Source inside the snapshot zone would be pruned/
    # overwritten by snapshot management: refused.
    work = tmp_path / "work"
    src = make_tree(work / "snapshots")
    out = RepairPipeline(
        src, work,
        golden_tests=["tests/test_golden.py"],
        test_runner=lambda c, t: TestResult(5, 0)).repair(TB, FIX)
    assert out.status != "promoted", out
    assert calc(src) == ORIGINAL


def test_work_sibling_prefix_neighbour_round11(tmp_path):
    # A sibling whose name merely shares a prefix with the
    # source (src2work beside src) is not an overlap.
    src = make_tree(tmp_path)
    out = pipe(tmp_path, src, work="src2work").repair(TB, FIX)
    assert out.status == "promoted", out
    assert calc(src) == FIXED
