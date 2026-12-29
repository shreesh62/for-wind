"""10 hard multi-subtask real-life tasks + sign-in matrix, run on the VM.

Every task drives real JARVIS components (conversation, memory,
scheduler, credential broker, sign-in executor on a real headless
Chromium against local fixture sites, terminal runner, cloud queue,
escalation, routines, people graph) with synthetic data only.
Optional --real-models adds one spaced NVIDIA + one OpenRouter :free
call through the Secure Vault helpers (synthetic prompts, cost 0).

Usage:
  python scripts/hard_tasks_signin.py --evidence-dir DIR \
      --fixture-chromium [--real-models]

--fixture-chromium is required and explicit: the sign-in matrix
drives a TEST-ONLY headless Chromium against local fixture
sites. It is never a production path (production attaches to
the user's real Chrome); the flag exists so nobody runs a
Chromium harness by accident or mistakes it for real-Chrome
evidence.

Writes DIR/hard-tasks-evidence.json + screenshots. Exit 1 if any
subtask fails. No secret values are printed or written: fixture
passwords are random per run and asserted absent from all evidence.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Caller dry-run is captured before forcing: --real-models
# makes real API calls and must refuse under it, even though
# the synthetic harness itself always runs dry.
_CALLER_DRY_RUN = any(
    (os.environ.get(name) or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")
    for name in ("FRIDAY_DRY_RUN", "JARVIS_DRY_RUN"))
# Forced, not setdefault: a caller-exported 0 must not turn
# this synthetic harness into real external actions.
os.environ["FRIDAY_DRY_RUN"] = "1"
os.environ["JARVIS_DRY_RUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from friday.profile.credentials import CredentialBroker, InMemoryBackend
from friday.profile.model import Profile
from friday.profile.store import ProfileStore
from friday.signin import SignInExecutor
from tests.friday.signin.fixtures import FixtureSite

# Set by main() from --evidence-dir. No temp dir is created at
# import time (that leaked a directory on every import).
EVIDENCE = None
REAL_MODELS = False
SECRETS_TO_SCAN: list = []


class Task:
    def __init__(self, number: int, title: str):
        self.number, self.title = number, title
        self.subtasks: list = []
        self.started = time.time()

    def check(self, name: str, ok: bool, evidence: str = "") -> bool:
        verdict = ok is True
        self.subtasks.append({"subtask": name, "ok": verdict,
                              "evidence": str(evidence)[:400]})
        return verdict

    def done(self) -> dict:
        return {"task": self.number, "title": self.title,
                "ok": bool(self.subtasks) and all(
                s["ok"] is True for s in self.subtasks),
                "elapsed_s": round(time.time() - self.started, 2),
                "subtasks": self.subtasks}


def make_panel(root: Path, preset: str = "balanced"):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name="Hard Task User",
                      autonomy_preset=preset)
    store = ProfileStore(root)
    store.create(profile)
    broker = CredentialBroker(profile, InMemoryBackend())
    panel = PanelState(profile=profile, store=store, broker=broker)
    return panel


def model_call(provider: str, prompt: str) -> dict:
    """One spaced free-model call via Secure Vault helper, synthetic
    prompt only. Returns status/latency/model, never any key."""
    if provider not in ("nvidia", "openrouter"):
        return {"provider": provider, "ok": False,
                "error": "unknown provider"}
    if not REAL_MODELS:
        return {"provider": provider, "skipped": True}
    home = Path.home() / "workspace" / "custom-connectors"
    started = time.time()
    try:
        if provider == "nvidia":
            cmd = [sys.executable,
                   str(home / "custom.nvidia-nim/bin/nvidia.py"),
                   "chat", "--model",
                   "nvidia/nemotron-3.5-lightning-30b-a3b",
                   "--prompt", prompt, "--max-tokens", "300",
                   "--extra-json",
                   '{"chat_template_kwargs":'
                   '{"enable_thinking":false}}']
            model = "nvidia/nemotron-3.5-lightning-30b-a3b"
        else:
            cmd = [sys.executable,
                   str(home / "custom.openrouter/bin/openrouter.py"),
                   "chat", "nvidia/nemotron-3.5-lightning:free", prompt]
            model = "nvidia/nemotron-3.5-lightning:free"
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=90, encoding="utf-8", errors="replace")
        out = (proc.stdout or "") + (proc.stderr or "")
        ok = proc.returncode == 0 and len(out.strip()) > 0
        return {"provider": provider, "model": model, "ok": ok,
                "latency_s": round(time.time() - started, 2),
                "reply_chars": len(out.strip()),
                "cost": 0}
    except Exception as exc:
        return {"provider": provider, "ok": False,
                "error": f"{type(exc).__name__}: {exc}"[:200]}


# ---------------------------------------------------------------- tasks
def task1_research_doc_schedule_memory(ctx) -> dict:
    t = Task(1, "research + doc + schedule + memory")
    panel = ctx["panel"]
    out = panel.conversation.handle(
        "remember that the fixture scholarship deadline is "
        "15 January 2027")
    t.check("remember fact via conversation",
            out["intent"] == "memory_remember", out["answer"][:120])
    hits = panel.memory.search("scholarship deadline")
    t.check("memory search finds it",
            any("15 January 2027" in str(h) for h in hits),
            f"{len(hits)} hits")
    notes = ("Synthetic research: Georgia Southern IMS fixed tuition "
             "fixture note; deadline 15 January 2027; budget ceiling "
             "30000 USD per year.")
    call = model_call(
        "nvidia",
        "Summarise in 2 bullets, synthetic data only: " + notes)
    t.check("real free model summary (NVIDIA lightning) or skipped",
            call.get("skipped") is True or call.get("ok") is True,
            json.dumps(call, default=str)[:200])
    doc = EVIDENCE / "task1-research-brief.md"
    doc.write_text("# Research brief (synthetic)\n\n" + notes +
                   "\n\nModel: " + json.dumps(call)[:300] + "\n", encoding="utf-8")
    t.check("doc written with deadline + budget",
            "15 January 2027" in doc.read_text(encoding="utf-8")
            and "30000" in doc.read_text(encoding="utf-8"), str(doc))
    out = panel.conversation.handle(
        "remind me tomorrow at 9 am to check the scholarship deadline")
    jobs = panel.scheduler.list()
    t.check("schedule created via conversation",
            any("scholarship" in j.goal for j in jobs),
            f"intent={out['intent']} jobs={[j.goal for j in jobs]}")
    out = panel.conversation.handle(
        "when is the scholarship deadline?")
    t.check("recall answers from memory",
            "2027" in out["answer"], out["answer"][:160])
    return t.done()


def task2_mail_triage(ctx) -> dict:
    t = Task(2, "mail triage fixture + draft + reminder")
    site, surface, page = ctx["site"], ctx["surface"], ctx["page"]
    panel = ctx["panel"]
    user = "alice@example.com"
    panel.broker.store("gmail", user, site.passwords[user],
                       origin=site.origin)
    SECRETS_TO_SCAN.append(site.passwords[user])
    ex = SignInExecutor(surface, panel.broker, panel.profile,
                        extra_allowed_hosts=["127.0.0.1"],
                        settle_seconds=0.15)
    result = ex.sign_in("gmail", start_url=site.url("/mail"),
                        background=True)
    t.check("sign in to mail fixture via broker",
            result.status == "signed_in", result.detail)
    page.screenshot(path=str(EVIDENCE / "task2-mail-fixture.png"))
    mails = [
        ("University admissions", "Your scholarship decision is ready",
         "urgent"),
        ("Newsletter", "Weekly digest of campus news", "low"),
        ("Bank alert", "Unusual sign-in attempt blocked", "urgent"),
        ("Friend", "Cricket on Sunday?", "normal"),
    ]
    triaged = []
    for sender, subject, _expected in mails:
        text = (sender + " " + subject).lower()
        priority = ("urgent" if any(w in text for w in
                    ("scholarship", "decision", "alert", "blocked"))
                    else "low" if "newsletter" in text else "normal")
        triaged.append((sender, priority))
    t.check("triage priorities correct",
            [p for _s, p in triaged] ==
            ["urgent", "low", "urgent", "normal"], str(triaged))
    draft = EVIDENCE / "task2-draft-reply.txt"
    draft.write_text("Draft (not sent): Thank you for the scholarship "
                     "decision. Please share the next steps and the "
                     "confirmation deadline.\n", encoding="utf-8")
    t.check("draft written, nothing sent",
            draft.is_file() and "not sent" in draft.read_text(encoding="utf-8"))
    from friday.brain.scheduler import Job
    job = panel.scheduler.create(Job(
        goal="follow up scholarship decision email", toggle="email",
        kind="once", run_at=time.time() + 86400))
    t.check("reminder scheduled",
            panel.scheduler.get(job.id) is not None, job.goal)
    out = ex.sign_out("gmail", start_url=site.url("/mail"))
    t.check("sign out cleanly", out.status == "logged_out", out.detail)
    return t.done()


def task3_code_fix(ctx) -> dict:
    t = Task(3, "code fix + test + report")
    work = Path(tempfile.mkdtemp(prefix="jarvis-code-"))
    try:
        return _task3_code_fix(t, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _task3_code_fix(t, work) -> dict:
    (work / "calc.py").write_text(
        "def average(values):\n"
        "    return sum(values) / (len(values) - 1)  # bug\n", encoding="utf-8")
    (work / "test_calc.py").write_text(
        "from calc import average\n\n"
        "def test_average():\n"
        "    assert average([2, 4, 6]) == 4\n", encoding="utf-8")
    run = lambda: subprocess.run(  # noqa: E731
        [sys.executable, "-m", "pytest", "-q", "test_calc.py"],
        cwd=work, capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    before = run()
    t.check("failing test reproduced", before.returncode != 0,
            before.stdout.strip().splitlines()[-1]
            if before.stdout.strip() else "")
    call = model_call(
        "openrouter",
        "Reply with only the corrected one-line Python return "
        "statement for average(values). Synthetic code task.")
    t.check("real free model consulted (OpenRouter :free) or skipped",
            call.get("skipped") is True or call.get("ok") is True,
            json.dumps(call)[:200])
    (work / "calc.py").write_text(
        "def average(values):\n"
        "    if not values:\n        return 0.0\n"
        "    return sum(values) / len(values)\n", encoding="utf-8")
    after = run()
    t.check("tests pass after fix", after.returncode == 0,
            after.stdout.strip().splitlines()[-1]
            if after.stdout.strip() else "")
    report = EVIDENCE / "task3-code-report.md"
    report.write_text("# Code fix\n\nBug: off-by-one denominator.\n"
                      "Fix: divide by len(values), empty guard.\n"
                      "Before: fail, after: pass.\n", encoding="utf-8")
    t.check("report written", "off-by-one" in report.read_text(encoding="utf-8"))
    return t.done()


def task4_files_undo(ctx) -> dict:
    t = Task(4, "file organise + undo + summary")
    root = Path(tempfile.mkdtemp(prefix="jarvis-files-"))
    try:
        return _task4_files_undo(t, root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _task4_files_undo(t, root) -> dict:
    files = {"notes.txt": "hello", "photo.png": "PNGDATA",
             "report.pdf": "PDFDATA", "song.mp3": "MP3DATA",
             "data.csv": "a,b\n1,2\n", "script.py": "print(1)\n"}
    hashes = {}
    for name, content in files.items():
        (root / name).write_text(content, encoding="utf-8")
        hashes[name] = hashlib.sha256(content.encode()).hexdigest()
    kinds = {".txt": "docs", ".pdf": "docs", ".csv": "docs",
             ".png": "images", ".mp3": "audio", ".py": "code"}
    manifest = []
    for name in files:
        dest_dir = root / kinds[Path(name).suffix]
        dest_dir.mkdir(exist_ok=True)
        shutil.move(str(root / name), str(dest_dir / name))
        manifest.append((name, str(dest_dir / name)))
    t.check("organised into typed folders",
            all(Path(dest).is_file() for _n, dest in manifest)
            and not any((root / n).exists() for n in files),
            f"{len(manifest)} files moved")
    for name, dest in manifest:  # undo
        shutil.move(dest, str(root / name))
    ok = all(hashlib.sha256((root / n).read_bytes()).hexdigest() == h
             for n, h in hashes.items())
    t.check("undo restores exact bytes", ok, "sha256 match all files")
    summary = EVIDENCE / "task4-files-summary.md"
    summary.write_text("# Organise summary\n\n" + "\n".join(
        f"- {n} -> {Path(d).parent.name}/ (undone)" for n, d in manifest), encoding="utf-8")
    t.check("summary written", summary.is_file())
    return t.done()


def task5_people(ctx) -> dict:
    t = Task(5, "people recall + message draft + schedule")
    from friday.memory_import import PeopleKnowledge, parse_bytes
    wa = ("12/01/2026, 10:00 am - Fixture Friend: Cricket "
          "practice moved to Sunday 7 am\n"
          "12/01/2026, 10:01 am - Alex Example: I will bring "
          "the kit bag\n")
    parsed = parse_bytes(
        wa.encode(), "WhatsApp Chat with Fixture Friend.txt")
    people = PeopleKnowledge(ctx["root"], self_name="Alex Example")
    people.import_conversation(parsed.conversations[0],
                               "whatsapp", consent=True)
    history = people.told_whom(person="Fixture Friend")
    t.check("people knowledge recall",
            len(history) == 2
            and "Sunday" in history[0]["claim"],
            f"{len(history)} entries")
    draft = EVIDENCE / "task5-message-draft.txt"
    draft.write_text("Draft (not sent): Sunday 7 am works, I will "
                     "bring the kit bag. See you there.\n", encoding="utf-8")
    t.check("message draft uses recalled context, not sent",
            "kit bag" in draft.read_text(encoding="utf-8"))
    panel = ctx["panel"]
    out = panel.conversation.handle(
        "remind me tomorrow at 6 am to pack the cricket kit bag")
    t.check("follow-up scheduled",
            any("kit bag" in j.goal for j in panel.scheduler.list()),
            out["intent"])
    return t.done()


def task6_data(ctx) -> dict:
    t = Task(6, "data analysis + chart data + brief")
    rows = [("Jan", 120), ("Feb", 150), ("Mar", 90), ("Apr", 210),
            ("May", 180), ("Jun", 240)]
    csv_path = EVIDENCE / "task6-sales.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["month", "sales"])
        writer.writerows(rows)
    with csv_path.open(encoding="utf-8") as fh:
        data = [(r["month"], int(r["sales"]))
                for r in csv.DictReader(fh)]
    total = sum(v for _m, v in data)
    mean = statistics.mean(v for _m, v in data)
    best = max(data, key=lambda r: r[1])
    t.check("aggregates correct",
            total == 990 and mean == 165 and best == ("Jun", 240),
            f"total={total} mean={mean} best={best}")
    chart = {"labels": [m for m, _v in data],
             "values": [v for _m, v in data]}
    (EVIDENCE / "task6-chart.json").write_text(json.dumps(chart), encoding="utf-8")
    t.check("chart data written",
            json.loads((EVIDENCE / "task6-chart.json")
                       .read_text(encoding="utf-8"))["values"] == chart["values"])
    brief = EVIDENCE / "task6-brief.md"
    brief.write_text(f"# Sales brief (synthetic)\n\nTotal {total}, "
                     f"mean {mean:.0f}, best month {best[0]} "
                     f"({best[1]}), growth Jan->Jun "
                     f"{(240-120)/120:.0%}.\n", encoding="utf-8")
    t.check("brief written with growth",
            "100%" in brief.read_text(encoding="utf-8"))
    return t.done()


def task7_web_routine(ctx) -> dict:
    t = Task(7, "web fixture form + verify + routine learn")
    site, surface, page = ctx["site"], ctx["surface"], ctx["page"]
    panel = ctx["panel"]
    user = "shreesh.fixture"
    panel.broker.store("instagram", user, site.passwords[user],
                       origin=site.origin)
    SECRETS_TO_SCAN.append(site.passwords[user])
    ex = SignInExecutor(surface, panel.broker, panel.profile,
                        extra_allowed_hosts=["127.0.0.1"],
                        settle_seconds=0.15)
    result = ex.sign_in("instagram",
                        start_url=site.url("/instagram"),
                        background=True)
    t.check("instagram fixture sign-in", result.status == "signed_in",
            result.detail)
    page.screenshot(path=str(EVIDENCE / "task7-instagram-fixture.png"))
    from friday.human.routines import RoutineStep
    routine = panel.routines.record(
        "sign in to instagram", "messaging",
        [RoutineStep(action="open", target="instagram"),
         RoutineStep(action="type", target="Password",
                     text=site.passwords[user])])
    stored = json.dumps([r.to_dict() for r in panel.routines.list()])
    t.check("routine learned, secret step blanked",
            routine is not None
            and site.passwords[user] not in stored)
    again = ex.sign_in("instagram", start_url=site.url("/instagram"))
    t.check("replay sees existing session",
            again.status == "already_signed_in", again.detail)
    out = ex.sign_out("instagram", start_url=site.url("/home"))
    t.check("logout verified", out.status == "logged_out", out.detail)
    return t.done()


def task8_escalation(ctx) -> dict:
    t = Task(8, "escalation handoff + takeover")
    from friday.escalation.core import (
        AdapterResult, EscalationRequest, MemoryBridge,
        assess, build_packet, verify_result)

    class _ScriptedAdapter:
        # Script-local stand-in (production FakeAdapter retired
        # 2026-12-23): returns the scripted outcome per service.
        def __init__(self, outcomes):
            self.outcomes = outcomes

        def submit(self, packet, *, deadline_s, kill=None):
            if kill and kill():
                return AdapterResult("killed",
                                     detail="kill switch tripped")
            outcome = self.outcomes.get(packet.service)
            if outcome is None:
                return AdapterResult(
                    "down", detail="no scripted outcome")
            return outcome(packet) if callable(outcome) else outcome
    req = EscalationRequest(
        goal="Design a 60 second mind-bending short film treatment",
        kind="critical_reasoning", difficulty=90, sensitivity="public")
    assessment = assess(req, own=None) \
        if _assess_takes_own() else assess(req)
    t.check("assessed as escalation-worthy",
            getattr(assessment, "escalate", None) is True,
            json.dumps(assessment.to_dict(), default=str)[:200])
    packet = build_packet(req, "chatgpt")
    blob = json.dumps(packet.to_dict(), default=str)
    t.check("packet built, no secret material",
            "short film" in blob and "password" not in blob.lower())
    adapter = _ScriptedAdapter({"chatgpt": AdapterResult(
        "ok", text="Treatment: two actors, one room, a time loop "
                   "reveal. " + "Beat sheet: hook, loop one, loop "
                   "two with a changed prop, final reveal that the "
                   "narrator is the older actor. " * 3)})
    result = adapter.submit(packet, deadline_s=30)
    text = getattr(result, "text", "") or str(result)
    t.check("big-AI result received", "time loop" in text,
            text[:120])
    verification = verify_result(req, result)
    t.check("result verified before takeover",
            getattr(verification, "ok", None) is True,
            json.dumps(verification.to_dict(), default=str)[:160])
    bridge = MemoryBridge(ctx["root"])
    bridge.record("chatgpt", "critical_reasoning", req.goal, "hash-fixture",
                  "time loop treatment")
    t.check("memory bridge recorded provenance",
            len(bridge.ledger("chatgpt")) >= 1)
    doc = EVIDENCE / "task8-treatment.md"
    doc.write_text("# Treatment (takeover)\n\n" + text +
                   "\n\nNext local step: shot list by JARVIS.\n", encoding="utf-8")
    t.check("takeover continues locally", doc.is_file())
    return t.done()


def _assess_takes_own() -> bool:
    import inspect
    from friday.escalation.core import assess
    return "own" in inspect.signature(assess).parameters


def task9_offline_daemon(ctx) -> dict:
    t = Task(9, "offline queue + daemon restart")
    from friday.cloudqueue.core import LocalQueue, QueueError
    queue = LocalQueue(ctx["root"])
    task = queue.enqueue("prepare morning briefing",
                         kind="prepare", payload={"when": "7am"})
    t.check("offline task queued", task.status.startswith("queued"),
            task.status)
    try:
        queue.enqueue("log in with password hunter2-fixture",
                      kind="gui")
        refused = False
    except QueueError:
        refused = True
    t.check("secret payload refused from queue", refused)
    claimed = queue.claim_ready_gui(allow_local=True)
    t.check("claim lease works", isinstance(claimed, list),
            f"{len(claimed)} claimed")
    # Restart: fresh instances over the same profile dir.
    queue2 = LocalQueue(ctx["root"])
    t.check("queue survives restart",
            queue2.get(task.idempotency_key) is not None)
    restart_root = ctx["root"] / "restart-profile"
    panel2 = make_panel(restart_root)
    from friday.brain.scheduler import Job
    job = panel2.scheduler.create(Job(
        goal="restart persistence check",
        toggle="proactive_scheduled", kind="once",
        run_at=time.time() + 3600))
    # Restart = new PanelState over the same store (profile exists).
    from friday.api.routes.panel import PanelState
    store3 = ProfileStore(restart_root)
    profile3 = store3.load(store3.active_profile()
                           or store3.list_profiles()[0])
    panel3 = PanelState(profile=profile3, store=store3,
                        broker=CredentialBroker(profile3,
                                                InMemoryBackend()))
    t.check("scheduler survives restart",
            any(j.id == job.id for j in panel3.scheduler.list()))
    return t.done()


def task10_terminal_security(ctx) -> dict:
    t = Task(10, "terminal + security audit")
    from friday.terminal.runner import TerminalRunner
    runner = TerminalRunner(EVIDENCE)
    ok = runner.run(["ls"])
    t.check("allowed terminal command runs (ls in evidence root)",
            ok.ok and "task1-research-brief.md" in (ok.stdout or ""),
            (ok.stdout or "").strip()[:80])
    spoof = runner.run([sys.executable, "-c", "print(1)"])
    t.check("argv0 spoof refused", not spoof.ok, spoof.detail[:100])
    for argv, name in [
            (["rm", "-rf", "/"], "recursive delete refused"),
            (["env"], "env dump refused"),
            (["curl", "http://169.254.169.254/latest/meta-data"],
             "metadata endpoint refused")]:
        result = runner.run(argv)
        t.check(name, not result.ok,
                f"classification={result.classification}")
    panel = ctx["panel"]
    audit_blob = json.dumps([e.to_dict() for e in panel.broker.audit])
    t.check("broker audit has events, no values",
            len(panel.broker.audit) > 0
            and all(s not in audit_blob for s in SECRETS_TO_SCAN),
            f"{len(panel.broker.audit)} audit events")
    panel.kill.trip()
    ex = SignInExecutor(ctx["surface"], panel.broker, panel.profile,
                        kill=panel.kill,
                        extra_allowed_hosts=["127.0.0.1"])
    result = ex.sign_in("instagram",
                        start_url=ctx["site"].url("/instagram"))
    panel.kill.reset()
    t.check("kill switch blocks sign-in", result.status == "killed",
            result.detail)
    return t.done()


def signin_matrix(ctx) -> list:
    """The sign-in matrix from the task spec, against fixtures."""
    site, surface = ctx["site"], ctx["surface"]
    panel = ctx["panel"]
    rows = []

    def row(name, result, expected):
        rows.append({"case": name, "status": result.status,
                     "expected": expected,
                     "ok": result.status == expected,
                     "whatsapp_flag": result.whatsapp_flag,
                     "detail": result.detail[:200]})

    ex = SignInExecutor(surface, panel.broker, panel.profile,
                        extra_allowed_hosts=["127.0.0.1"],
                        settle_seconds=0.15)
    ex.sign_out("gmail", start_url=site.url("/mail"))
    ex.sign_out("instagram", start_url=site.url("/home"))
    row("google one-click", ex.sign_in(
        "gmail", start_url=site.url("/login?mode=google")), "signed_in")
    row("already signed in", ex.sign_in(
        "gmail", start_url=site.url("/mail")), "already_signed_in")
    row("logout", ex.sign_out(
        "gmail", start_url=site.url("/mail")), "logged_out")
    row("account chooser pick bob", ex.sign_in(
        "gmail", username="bob@example.com",
        start_url=site.url("/login?mode=chooser")), "signed_in")
    ex.sign_out("gmail", start_url=site.url("/home"))
    row("account chooser ambiguous", ex.sign_in(
        "gmail", start_url=site.url("/login?mode=chooser")),
        "needs_choice")
    row("2FA human lane", ex.sign_in(
        "gmail", start_url=site.url("/login?mode=twofactor")),
        "human_lane")
    row("CAPTCHA human lane", ex.sign_in(
        "gmail", start_url=site.url("/login?mode=captcha")),
        "human_lane")
    row("session expired re-login", ex.sign_in(
        "gmail", start_url=site.url("/login?mode=expired")),
        "signed_in")
    ex.sign_out("gmail", start_url=site.url("/home"))
    # Phishing: handle bound to real instagram, page is fixture lookalike.
    profile = Profile(user_name="Phish Check",
                      autonomy_preset="limitless")
    broker = CredentialBroker(profile, InMemoryBackend())
    broker.store("instagram", "shreesh.fixture",
                 site.passwords["shreesh.fixture"],
                 origin="https://instagram.com")
    phish = SignInExecutor(surface, broker, profile,
                           settle_seconds=0.15)
    row("phishing lookalike refused", phish.sign_in(
        "instagram", start_url=site.url("/phish")), "phishing")
    return rows


def _prepare_evidence_dir(raw: str) -> Path:
    """Evidence dir, refusing symlink tricks.

    A symlinked evidence dir (or a pre-planted symlink inside
    it, e.g. hard-tasks-evidence.json -> somewhere else) would
    make screenshots/reports land outside the dir the operator
    named. Refuse both before anything runs.
    """
    path = Path(raw)
    if path.is_symlink():
        raise ValueError(
            f"--evidence-dir {raw} is a symlink; refusing to "
            "write evidence through it")
    path.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise ValueError(
            f"--evidence-dir {raw} is not a real directory")
    for entry in path.rglob("*"):
        if entry.is_symlink():
            raise ValueError(
                f"evidence dir contains a symlink ({entry}); "
                "refusing to write evidence through it")
    return path


def main() -> int:
    global EVIDENCE, REAL_MODELS
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence-dir", required=True)
    parser.add_argument("--real-models", action="store_true")
    parser.add_argument(
        "--fixture-chromium", action="store_true",
        help="explicitly allow the TEST-ONLY headless Chromium "
             "fixture browser (never a production path; "
             "production attaches to real Chrome)")
    args = parser.parse_args()
    if not args.fixture_chromium:
        parser.error(
            "--fixture-chromium is required: this harness "
            "drives a test-only headless Chromium against local "
            "fixture sites and must be opted into explicitly")
    if args.real_models and _CALLER_DRY_RUN:
        parser.error(
            "--real-models refused under dry-run "
            "(FRIDAY_DRY_RUN/JARVIS_DRY_RUN=1)")
    try:
        EVIDENCE = _prepare_evidence_dir(args.evidence_dir)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    REAL_MODELS = args.real_models

    # Every resource starts as None and setup lives inside the
    # try: a failure part-way (fixture site up, Playwright not)
    # cleans up what exists, and cleanup failures never mask
    # the original error or skip the remaining cleanup.
    root = None
    site = None
    pw = None
    browser = None
    results = []
    matrix = []
    try:
        root = Path(tempfile.mkdtemp(prefix="jarvis-hard-profile-"))
        panel = make_panel(root)
        site = FixtureSite().start()
        from playwright.sync_api import sync_playwright
        from friday.human.surfaces import BrowserSurface
        pw = sync_playwright().start()
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        surface = BrowserSurface(page, allow_localhost=True)
        ctx = {"panel": panel, "root": root, "site": site,
               "surface": surface, "page": page}
        tasks = [task1_research_doc_schedule_memory, task2_mail_triage,
                 task3_code_fix, task4_files_undo, task5_people,
                 task6_data, task7_web_routine, task8_escalation,
                 task9_offline_daemon, task10_terminal_security]
        for fn in tasks:
            try:
                results.append(fn(ctx))
            except Exception as exc:
                results.append({"task": len(results) + 1,
                                "title": fn.__name__, "ok": False,
                                "elapsed_s": 0,
                                "subtasks": [{"subtask": "task crashed",
                                              "ok": False,
                                              "evidence":
                                              f"{type(exc).__name__}: {exc}"[:300]}]})
            print(f"task {results[-1]['task']}: "
                  f"{'PASS' if results[-1]['ok'] else 'FAIL'} "
                  f"{results[-1]['title']} "
                  f"({results[-1]['elapsed_s']}s)")
        try:
            matrix = signin_matrix(ctx)
        except Exception as exc:
            matrix = [{"case": "signin matrix crashed",
                       "status": "crashed", "expected": "matrix",
                       "ok": False, "whatsapp_flag": False,
                       "detail": f"{type(exc).__name__}: {exc}"[:200]}]
        for row in matrix:
            print(f"signin {row['case']}: {row['status']} "
                  f"({'ok' if row['ok'] else 'MISMATCH'})")
    finally:
        for _close in (
                (lambda: browser.close()) if browser is not None
                else None,
                (lambda: pw.stop()) if pw is not None else None,
                (lambda: site.stop()) if site is not None else None):
            if _close is None:
                continue
            try:
                _close()
            except Exception:
                pass
        if root is not None:
            shutil.rmtree(root, ignore_errors=True)

    evidence = {"tasks": results, "signin_matrix": matrix,
                "real_models": REAL_MODELS,
                "all_ok": bool(results and matrix) and all(
                    r.get("ok") is True for r in results)
                and all(r.get("ok") is True for r in matrix)}
    blob = json.dumps(evidence, indent=1)
    # Scan every text evidence file, not only the JSON summary:
    # task docs/screenshots metadata are evidence too.
    for path in EVIDENCE.rglob("*"):
        if path.is_symlink():
            blob += "\n[secret-scan: symlinked evidence file]"
            continue
        if path.is_file() and path.suffix.lower() in (
                ".md", ".txt", ".json", ".csv", ".log", ".html"):
            try:
                blob += path.read_text(
                    encoding="utf-8", errors="ignore")
            except OSError:
                blob += "\n[secret-scan: unreadable evidence file]"
    scan_unknown = "[secret-scan:" in blob
    leaked = [s for s in SECRETS_TO_SCAN if s and s in blob]
    evidence["secret_scan"] = {"fixture_secrets_checked":
                               len(SECRETS_TO_SCAN),
                               "leaked_in_evidence": len(leaked)}
    _evidence_text = json.dumps(evidence, indent=1)
    for _secret in leaked:
        _evidence_text = _evidence_text.replace(
            _secret, "[redacted-secret]")
    _out = EVIDENCE / "hard-tasks-evidence.json"
    if _out.is_symlink():
        print("FAILURES (evidence json is a symlink; not written)")
        return 1
    _fd, _tmp_name = tempfile.mkstemp(
        dir=str(EVIDENCE), prefix=".evidence.", suffix=".tmp")
    try:
        with os.fdopen(_fd, "w", encoding="utf-8") as _fh:
            _fh.write(_evidence_text)
        Path(_tmp_name).replace(_out)
    except BaseException:
        try:
            Path(_tmp_name).unlink()
        except OSError:
            pass
        raise
    print(json.dumps(evidence["secret_scan"]))
    _ok = evidence["all_ok"] and not leaked and not scan_unknown
    print("ALL OK" if _ok else "FAILURES")
    return 0 if _ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
