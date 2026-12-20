"""Self-repair pipeline: diagnose -> patch in isolated copy -> prove
with tests -> promote only on proof -> rollback snapshot -> audit.

Hard rules (plan v3 section 5.4 / phase 7, Shreesh's spec):
- Existing code is never deleted or replaced before the replacement
  has passed targeted + golden tests in an isolated copy/worktree.
- Consequential patches (safety/credentials/auth/payment surfaces,
  deletions, many files, new dependencies) need explicit human
  approval even after tests pass.
- A repair budget and loop prevention stop fix/regress thrash.
- The kill switch can stop a repair at any stage; the original tree
  is untouched until promotion, and promotion itself rolls back on
  any failure mid-write.
Stdlib only. The patch *author* (model/human) is injected; this
module is the proof gate, not the brain.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Callable, Dict, List, Optional

CONSEQUENTIAL_MARKERS = (
    "safety", "credential", "auth", "payment", "gateway", "autonomy",
    "profile/model", "kill", "secret", "keyring", "broker",
    # The proof gate itself, its tests, and secret/config files:
    # a patch that weakens the gate or the golden tests must never
    # auto-promote on the strength of those same tests.
    "repair/", "tests/", ".env", "secrets_text", "terminal/",
    "sqlite_guard",
)
_IGNORE = shutil.ignore_patterns(
    ".git", "__pycache__", ".venv*", "node_modules", ".pytest_cache",
    ".hypothesis", "*.pyc")
_MAX_PATCH_BYTES = 2_000_000
_SECRET_RE = re.compile(
    r"(nvapi-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{16,}|"
    r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> float:
    return time.time()


def _write_exact(path: Path, content: str) -> None:
    """Write patch content byte-for-byte. Text mode on Windows
    translates \n to \r\n, which broke the byte-exact promotion
    verify and rolled back every gated approve on the PC while
    Linux stayed green. Bytes in, bytes out, every platform."""
    path.write_bytes(content.encode("utf-8"))


def _replace(tmp: Path, dst: Path) -> None:
    """os.replace, retrying once after clearing a read-only bit on
    the destination (Windows refuses to replace a read-only file;
    POSIX does not). A proven patch must not roll back over a
    permission bit the repair itself is authorised to replace."""
    try:
        os.replace(tmp, dst)
    except PermissionError:
        if not dst.exists():
            raise
        dst.chmod(dst.stat().st_mode | stat.S_IWRITE)
        os.replace(tmp, dst)


# ---------------------------------------------------------------- diagnose
@dataclass
class Diagnosis:
    kind: str                      # traceback|test_failure|log|unknown
    summary: str
    exception: str = ""
    files: List[str] = field(default_factory=list)
    failing_tests: List[str] = field(default_factory=list)
    fingerprint: str = ""

    def to_dict(self) -> dict:
        return {"kind": self.kind, "summary": self.summary,
                "exception": self.exception, "files": self.files,
                "failing_tests": self.failing_tests,
                "fingerprint": self.fingerprint}


def diagnose(text: str) -> Diagnosis:
    """Parse a traceback / pytest output / log excerpt. Never raises,
    even on empty, binary-ish or huge input."""
    text = (text or "")[-200_000:]
    files: List[str] = []
    for m in re.finditer(r'File "([^"]+)", line \d+', text):
        p = m.group(1).replace("\\", "/")
        if p not in files:
            files.append(p)
    failing = []
    for m in re.finditer(r"^(?:FAILED|ERROR)\s+(\S+)", text, re.M):
        if m.group(1) not in failing:
            failing.append(m.group(1))
    exc, summary, kind = "", "", "unknown"
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in reversed(lines):
        m = re.match(r"^([\w.]+(?:Error|Exception|Warning|Interrupt|"
                     r"Exit|Timeout|Failure)?):\s*(.*)$", ln)
        if m and ("Traceback" in text or m.group(1)[0].isupper()):
            exc, summary = m.group(1), ln[:300]
            break
    if "Traceback (most recent call last)" in text:
        kind = "traceback"
    elif failing:
        kind = "test_failure"
        summary = summary or f"{len(failing)} failing test(s)"
    elif re.search(r"\b(ERROR|CRITICAL|FATAL)\b", text):
        kind = "log"
        summary = summary or next(
            (ln[:300] for ln in lines if "ERROR" in ln), "log error")
    if not summary:
        summary = (lines[-1][:300] if lines else "no error text supplied")
    norm = re.sub(r"0x[0-9a-fA-F]+|\d+", "#", summary)
    fp = _sha(f"{kind}|{exc}|{norm}|{sorted(failing)}".encode())[:16]
    return Diagnosis(kind, summary, exc, files, failing, fp)


# ---------------------------------------------------------------- proposal
@dataclass
class PatchProposal:
    """Full new contents per relative path; None means delete (only
    ever executed at promotion, after proof)."""
    files: Dict[str, Optional[str]]
    rationale: str = ""
    author: str = "model"

    def validate(self) -> List[str]:
        problems: List[str] = []
        if not self.files:
            problems.append("empty patch")
        total = 0
        for rel, content in self.files.items():
            p = PurePosixPath(rel.replace("\\", "/"))
            w = PureWindowsPath(rel)
            # Windows drive/UNC paths are not absolute under POSIX
            # rules but escape the tree on Windows: refuse both.
            if p.is_absolute() or w.is_absolute() or w.drive or \
                    ".." in p.parts or ".." in w.parts or not p.parts \
                    or ":" in rel.split("/")[0].split("\\")[0]:
                problems.append(f"unsafe path: {rel}")
            if ".git" in p.parts:
                problems.append(f"refuses to patch .git: {rel}")
            if content is not None:
                total += len(content.encode("utf-8", "replace"))
                if _SECRET_RE.search(content):
                    problems.append(f"secret-looking content in {rel}")
        if total > _MAX_PATCH_BYTES:
            problems.append("patch too large")
        return problems

    @property
    def patch_hash(self) -> str:
        h = hashlib.sha256()
        for rel in sorted(self.files):
            h.update(rel.encode())
            c = self.files[rel]
            h.update(b"\0DELETE\0" if c is None else c.encode())
        return h.hexdigest()[:16]

    def is_consequential(self) -> bool:
        if len(self.files) > 5:
            return True
        for rel, content in self.files.items():
            low = rel.lower()
            if content is None:
                return True                      # any deletion
            if any(m in low for m in CONSEQUENTIAL_MARKERS):
                return True
            if low.endswith(("requirements.txt", "requirements-312.txt",
                             "pyproject.toml", "cargo.toml",
                             "package.json")):
                return True                      # dependency change
        return False


@dataclass
class TestResult:
    __test__ = False
    passed: int = 0
    failed: int = 0
    output: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.failed == 0 and self.passed > 0 and not self.timed_out


def default_test_runner(cwd: Path, targets: List[str],
                        timeout: float = 900.0) -> TestResult:
    """Run pytest in the isolated copy. Offline, dry-run env."""
    env = dict(os.environ, FRIDAY_DRY_RUN="1", NO_PROXY="*",
               PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             *targets], cwd=str(cwd), env=env, capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return TestResult(0, 1, str(exc)[:2000], timed_out=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    passed = failed = 0
    m = re.search(r"(\d+) passed", out)
    if m:
        passed = int(m.group(1))
    m = re.search(r"(\d+) (?:failed|error)", out)
    if m:
        failed = int(m.group(1))
    if proc.returncode != 0 and failed == 0:
        failed = 1
    return TestResult(passed, failed, out[-4000:])


def targeted_tests_for(proposal: PatchProposal,
                       diagnosis: Diagnosis) -> List[str]:
    targets = list(diagnosis.failing_tests)
    for rel in proposal.files:
        p = PurePosixPath(rel)
        if p.suffix == ".py" and p.parts and p.parts[0] == "friday":
            guess = "tests/" + "/".join(p.parts[:-1]) + \
                    f"/test_{p.stem}.py"
            if guess not in targets:
                targets.append(guess)
    return targets


# ---------------------------------------------------------------- audit
class AuditTrail:
    """Append-only hash-chained JSONL. Tampering breaks verify()."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _last_hash(self) -> str:
        if not self.path.exists():
            return "genesis"
        last = ""
        for line in self.path.read_text(
                encoding="utf-8", errors="replace").splitlines():
            if line.strip():
                last = line
        if not last:
            return "genesis"
        try:
            return json.loads(last).get("hash", "genesis")
        except ValueError:
            return "corrupt"

    def record(self, event: str, **fields: Any) -> dict:
        with self._lock:
            entry = {"ts": _now(), "event": event, **fields,
                     "prev": self._last_hash()}
            entry["hash"] = _sha(json.dumps(
                entry, sort_keys=True, default=str).encode())[:24]
            with self.path.open("a", encoding="utf-8",
                                newline="") as fh:
                fh.write(json.dumps(entry, default=str) + "\n")
            return entry

    def entries(self) -> List[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(
                encoding="utf-8", errors="replace").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                out.append({"event": "corrupt_line"})
        return out

    def verify(self) -> bool:
        prev = "genesis"
        for entry in self.entries():
            if entry.get("prev") != prev:
                return False
            body = {k: v for k, v in entry.items() if k != "hash"}
            expect = _sha(json.dumps(
                body, sort_keys=True, default=str).encode())[:24]
            if entry.get("hash") != expect:
                return False
            prev = entry["hash"]
        return True


# ---------------------------------------------------------------- pipeline
@dataclass
class RepairOutcome:
    status: str       # promoted|rejected_tests|needs_approval|denied|
    #                   budget_exhausted|loop_detected|killed|busy|
    #                   invalid_patch|corrupt_worktree|failed_rolled_back|
    #                   no_golden_tests
    detail: str = ""
    repair_id: str = ""
    snapshot_id: str = ""
    diagnosis: Optional[dict] = None
    tests: Optional[dict] = None
    consequential: bool = False

    def to_dict(self) -> dict:
        return {"status": self.status, "detail": self.detail,
                "repair_id": self.repair_id,
                "snapshot_id": self.snapshot_id,
                "diagnosis": self.diagnosis, "tests": self.tests,
                "consequential": self.consequential}


class RepairPipeline:
    def __init__(self, source_root: Path, work_root: Path, *,
                 golden_tests: Optional[List[str]] = None,
                 test_runner: Callable = default_test_runner,
                 approve: Optional[Callable[[dict], bool]] = None,
                 kill_switch: Any = None,
                 max_attempts_per_fingerprint: int = 3,
                 budget_window_seconds: float = 86400.0,
                 require_approval_consequential: bool = True,
                 hooks: Optional[Dict[str, Callable]] = None) -> None:
        self.source = Path(source_root)
        self.work = Path(work_root)
        self.work.mkdir(parents=True, exist_ok=True)
        self.golden = list(golden_tests or [])
        self.runner = test_runner
        self.approve = approve
        self.kill = kill_switch
        self.max_attempts = max_attempts_per_fingerprint
        self.window = budget_window_seconds
        self.require_approval = require_approval_consequential
        self.hooks = hooks or {}
        self.audit = AuditTrail(self.work / "repair-audit.jsonl")
        self._lock = threading.Lock()

    # -- helpers ------------------------------------------------------
    def _killed(self) -> bool:
        return bool(self.kill is not None
                    and getattr(self.kill, "tripped", False))

    def _attempts(self, fingerprint: str) -> List[dict]:
        cutoff = _now() - self.window
        return [e for e in self.audit.entries()
                if e.get("event") == "attempt"
                and e.get("fingerprint") == fingerprint
                and e.get("ts", 0) >= cutoff]

    def _snapshot(self, repair_id: str,
                  proposal: PatchProposal) -> Path:
        snap = self.work / "snapshots" / repair_id
        snap.mkdir(parents=True, exist_ok=True)
        manifest = {}
        for rel in proposal.files:
            src = self.source / rel
            if src.is_file():
                data = src.read_bytes()
                dst = snap / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)
                manifest[rel] = {"sha256": _sha(data),
                                 "existed": True}
            else:
                manifest[rel] = {"sha256": None, "existed": False}
        (snap / "manifest.json").write_text(
            json.dumps(manifest, indent=1), encoding="utf-8",
            newline="")
        return snap

    def rollback(self, snapshot_id: str) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", snapshot_id or ""):
            return False  # snapshot ids are ours, never a path
        snap = self.work / "snapshots" / snapshot_id
        manifest_file = snap / "manifest.json"
        if not manifest_file.is_file():
            return False
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        ok = True
        for rel, info in manifest.items():
            _p = PurePosixPath(str(rel).replace("\\", "/"))
            if _p.is_absolute() or ".." in _p.parts:
                ok = False
                continue  # tampered manifest cannot escape source
            dst = self.source / rel
            try:
                if info["existed"]:
                    data = (snap / rel).read_bytes()
                    if _sha(data) != info["sha256"]:
                        ok = False
                        continue
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dst.with_name(dst.name + ".repair-tmp")
                    tmp.write_bytes(data)
                    _replace(tmp, dst)
                elif dst.exists():
                    dst.unlink()
            except OSError:
                ok = False
        self.audit.record("rollback", snapshot_id=snapshot_id, ok=ok)
        return ok

    # -- main ---------------------------------------------------------
    def repair(self, error_text: str, proposal: PatchProposal) -> RepairOutcome:
        diagnosis = diagnose(error_text)
        repair_id = uuid.uuid4().hex[:12]
        base = dict(repair_id=repair_id, diagnosis=diagnosis.to_dict(),
                    consequential=proposal.is_consequential())
        problems = proposal.validate()
        if problems:
            self.audit.record("invalid_patch", repair_id=repair_id,
                              problems=problems)
            return RepairOutcome("invalid_patch", "; ".join(problems),
                                 **base)
        if not self.golden:
            return RepairOutcome(
                "no_golden_tests",
                "refusing to promote without a golden test set: "
                "no proof, no replacement", **base)
        if self._killed():
            return RepairOutcome("killed", "kill switch tripped", **base)
        # loop prevention + budget
        attempts = self._attempts(diagnosis.fingerprint)
        # a patch that passed tests and only waited for approval is
        # not a loop when re-submitted after approval
        awaiting = {e.get("repair_id") for e in self.audit.entries()
                    if e.get("event") == "needs_approval"}
        if any(a.get("patch_hash") == proposal.patch_hash
               and a.get("repair_id") not in awaiting
               for a in attempts):
            self.audit.record("loop_detected", repair_id=repair_id,
                              fingerprint=diagnosis.fingerprint)
            return RepairOutcome(
                "loop_detected",
                "identical patch already tried for this error; "
                "a different fix is required", **base)
        if len(attempts) >= self.max_attempts:
            return RepairOutcome(
                "budget_exhausted",
                f"{len(attempts)} attempts for this error in window; "
                "human review required", **base)
        if not self._lock.acquire(blocking=False):
            return RepairOutcome(
                "busy", "another repair is already running", **base)
        try:
            return self._repair_locked(repair_id, diagnosis, proposal,
                                       base)
        finally:
            self._lock.release()

    def _repair_locked(self, repair_id, diagnosis, proposal, base):
        self.audit.record("attempt", repair_id=repair_id,
                          fingerprint=diagnosis.fingerprint,
                          patch_hash=proposal.patch_hash,
                          files=sorted(proposal.files),
                          consequential=base["consequential"],
                          rationale=proposal.rationale[:300])
        snap = self._snapshot(repair_id, proposal)
        base = {**base, "snapshot_id": repair_id}
        copy_root = self.work / "worktrees" / repair_id
        try:
            if copy_root.exists():
                shutil.rmtree(copy_root)
            shutil.copytree(self.source, copy_root, ignore=_IGNORE)
        except OSError as exc:
            return RepairOutcome("failed_rolled_back",
                                 f"isolated copy failed: {exc}", **base)
        # corrupt-worktree check: copy must match source for patched
        # files before we touch anything
        for rel in proposal.files:
            src, dst = self.source / rel, copy_root / rel
            if src.is_file() != dst.is_file() or (
                    src.is_file()
                    and _sha(src.read_bytes()) != _sha(dst.read_bytes())):
                self.audit.record("corrupt_worktree",
                                  repair_id=repair_id, file=rel)
                return RepairOutcome(
                    "corrupt_worktree",
                    f"isolated copy does not match source for {rel}; "
                    "original untouched", **base)
        hook = self.hooks.get("after_copy")
        if hook:
            hook(copy_root)
            for rel in proposal.files:
                src, dst = self.source / rel, copy_root / rel
                if src.is_file() and (not dst.is_file() or _sha(
                        src.read_bytes()) != _sha(dst.read_bytes())):
                    return RepairOutcome(
                        "corrupt_worktree",
                        f"worktree corrupted after copy ({rel})", **base)
        # apply patch ONLY in the copy
        for rel, content in proposal.files.items():
            dst = copy_root / rel
            if content is None:
                if dst.exists():
                    dst.unlink()
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                _write_exact(dst, content)
        if self._killed():
            self.audit.record("killed", repair_id=repair_id,
                              stage="before_tests")
            return RepairOutcome("killed",
                                 "kill switch mid-repair; original "
                                 "untouched", **base)
        targets = targeted_tests_for(proposal, diagnosis)
        # only run targeted paths that exist in the copy; golden is
        # the non-negotiable regression proof
        existing = [t for t in targets
                    if (copy_root / t.split("::")[0]).exists()]
        result = self.runner(copy_root, existing + self.golden)
        tests = {"passed": result.passed, "failed": result.failed,
                 "targets": existing + self.golden,
                 "timed_out": result.timed_out}
        base = {**base, "tests": tests}
        self.audit.record("test_result", repair_id=repair_id, **tests)
        if self._killed():
            return RepairOutcome("killed",
                                 "kill switch after tests; not "
                                 "promoted", **base)
        if not result.ok:
            return RepairOutcome(
                "rejected_tests",
                "patch did not pass targeted+golden tests; original "
                "code kept. " + result.output[-500:], **base)
        if base["consequential"] and self.require_approval:
            approved = bool(self.approve and self.approve(
                {"repair_id": repair_id,
                 "patch_hash": proposal.patch_hash,
                 "files": sorted(proposal.files),
                 "rationale": proposal.rationale, "tests": tests,
                 "diagnosis": diagnosis.to_dict()}))
            if not approved:
                self.audit.record("needs_approval",
                                  repair_id=repair_id)
                return RepairOutcome(
                    "needs_approval",
                    "tests pass but patch is consequential; human "
                    "approval required before promotion", **base)
        # promote: atomic per file, verify, rollback on any failure
        try:
            hook = self.hooks.get("before_promote_file")
            for rel, content in proposal.files.items():
                if self._killed():
                    raise InterruptedError("kill switch during promote")
                if hook:
                    hook(rel)
                dst = self.source / rel
                if content is None:
                    if dst.exists():
                        dst.unlink()
                else:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dst.with_name(dst.name + ".repair-tmp")
                    _write_exact(tmp, content)
                    _replace(tmp, dst)
                    if _sha(dst.read_bytes()) != _sha(
                            content.encode("utf-8")):
                        raise OSError(f"verify failed for {rel}")
        except (OSError, InterruptedError) as exc:
            rolled = self.rollback(repair_id)
            self.audit.record("promote_failed", repair_id=repair_id,
                              error=str(exc)[:300], rolled_back=rolled)
            status = "killed" if isinstance(exc, InterruptedError) \
                else "failed_rolled_back"
            return RepairOutcome(
                status,
                f"promotion failed ({exc}); rollback "
                f"{'succeeded' if rolled else 'INCOMPLETE'}", **base)
        self.audit.record("promoted", repair_id=repair_id,
                          files=sorted(proposal.files))
        shutil.rmtree(copy_root, ignore_errors=True)
        return RepairOutcome(
            "promoted",
            "patch passed targeted+golden tests and was promoted; "
            f"rollback snapshot {repair_id} retained", **base)
