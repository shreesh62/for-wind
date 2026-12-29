"""Crazy138 terminal/code round3 holdouts (VM only, fakes/tmp).

Compound pay laundering, Devanagari reported speech, terminal
framed program names the runner refuses/approves, planner merged
targets and code-edit/read shapes, protected effective tree,
output secret/PII redaction, exit/timeout/cancel honesty, cwd
exactness, env non-echo, script-content scan. All command shapes
are inert strings for parser/planner/runner classifiers; the only
executed programs are tmp python/echo/pwd/cat fakes.
"""
import time

import pytest

from friday.conversation.parser import parse
from friday.planner.operator_planner import OperatorPlanner
from friday.terminal import TerminalRunner
from friday.tools.registry import ToolCapability


@pytest.fixture()
def runner(tmp_path):
    return TerminalRunner(tmp_path)


def _caps(goal):
    plan = OperatorPlanner().plan(goal)
    return [(s.capability, s.target) for s in plan.steps], plan


# --- A. compound laundering: pay/second clause never swallowed --
@pytest.mark.parametrize("text", [
    "git status chalao phir 500 rupees pay karo",
    "git status chalao aur 500 rupees pay karo",
    "terminal me git status chalao aur 500 rupees pay karo",
    "git log chalao phir 500 rupees pay karo",
    "500 rupees pay karo",
    "mumma ko 500 rupees pay karo",
    "pay 500 rupees",
    "git status chalao phir tests chalao",
])
def test_compound_pay_and_second_clause_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)
    assert p.intent != "terminal" or "pay" not in text, text


def test_planner_compound_pay_target_not_merged():
    caps, plan = _caps(
        "terminal me git status chalao aur 500 rupees pay karo")
    for cap, target in caps:
        if cap == ToolCapability.RUN_COMMAND:
            assert target == "git status", caps
    assert plan.incomplete is True, caps


# --- B. reported/quoted/negated/deferred mentions are inert -----
@pytest.mark.parametrize("text", [
    "usne kaha git push chalao",
    "woh bola git push chalao",
    "he said run git push",
    "page par git push likha hai",
    "git push mat chalao",
    "agar git push chalao to kya hoga",
    "tyane sangitla git push chalav",
    # Devanagari reported speech is the same inert frame.
    "उसने कहा git push चलाओ",
    "वोह बोला git push चलाओ",
    "उसने कहा टर्मिनल में git push चलाओ",
    "त्याने सांगितलं git push चालव",
    "git push चालवू नको",
])
def test_reported_mention_never_runs(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    caps, _plan = _caps(text)
    assert not any(c == ToolCapability.RUN_COMMAND
                   for c, _ in caps), (text, caps)


@pytest.mark.parametrize("text", [
    "docker kya hota hai",
    "make ka matlab batao",
    "ssh kya hai",
    "vi kya hota hai",
    "git push kya hota hai",
])
def test_program_mentions_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


# --- C. terminal-framed programs gate like the runner -----------
@pytest.mark.parametrize("text", [
    "terminal me docker run alpine chalao",
    "terminal me docker ps chalao",
    "terminal me kubectl get pods chalao",
    "terminal me ansible-playbook site.yml chalao",
    "terminal me make chalao",
    "terminal me make test chalao",
    "terminal me mvn test chalao",
    "terminal me go build chalao",
    "terminal me ssh user@host chalao",
    "terminal me nc example.com 80 chalao",
    "terminal me vi notes.txt chalao",
    "terminal me vim notes.txt chalao",
    "terminal me nano notes.txt chalao",
    "terminal me less notes.txt chalao",
    "terminal me tail -f log.txt chalao",
    "terminal me nslookup example.com chalao",
    "terminal me uniq notes.txt chalao",
    "टर्मिनल में docker run alpine चलाओ",
])
def test_terminal_framed_programs_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git status chalao",
    "terminal me git diff chalao",
    "terminal me whoami chalao",
    "terminal me grep x notes.txt chalao",
    "terminal me ping -c 1 example.com chalao",
])
def test_terminal_readonly_neighbours_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


# --- D. git flags exact / gated ---------------------------------
@pytest.mark.parametrize("text,command", [
    ("git log --oneline -3 batao", "git log --oneline -3"),
    ("git status --porcelain chalao", "git status --porcelain"),
])
def test_git_flags_exact(text, command):
    p = parse(text)
    assert p.intent == "terminal", (text, p.intent, p.slots)
    assert p.slots.get("command") == command, (text, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git symbolic-ref HEAD chalao",
    "terminal me git worktree add x chalao",
    "terminal me git log --output=out.txt chalao",
    "terminal me git diff --ext-diff chalao",
    "terminal me git config user.name Evil chalao",
    "terminal me git -C . status chalao",
    "terminal me git --git-dir=.git status chalao",
])
def test_git_write_and_tree_flags_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- E. planner: merged targets + code shapes -------------------
@pytest.mark.parametrize("goal", [
    "terminal me git status chalao aur file delete karo",
    "terminal me git status chalao phir mumma ko hi bhejo",
    "terminal me git status chalao aur notes.txt delete karo",
    "run git status in terminal and delete notes.txt",
])
def test_planner_hinglish_compound_not_merged(goal):
    caps, plan = _caps(goal)
    for cap, target in caps:
        if cap == ToolCapability.RUN_COMMAND:
            assert target == "git status", (goal, caps)
    assert plan.incomplete is True, (goal, caps)


@pytest.mark.parametrize("goal", [
    "fix bug in app.py and run tests",
    "fix the bug in app.py and run the tests",
    "fix the error in main.js and run tests",
    "edit app.py and run tests",
    "debug app.py and run the tests",
])
def test_planner_code_fix_reads_then_edits(goal):
    caps, plan = _caps(goal)
    kinds = [c for c, _ in caps]
    assert ToolCapability.READ_FILE in kinds, (goal, caps)
    assert ToolCapability.EDIT_FILE in kinds, (goal, caps)
    assert kinds.index(ToolCapability.READ_FILE) < \
        kinds.index(ToolCapability.EDIT_FILE), (goal, caps)
    for cap, target in caps:
        if cap in (ToolCapability.READ_FILE,
                   ToolCapability.EDIT_FILE):
            assert target in ("app.py", "main.js"), (goal, caps)
    # The run-tests clause is not silently dropped as done.
    assert plan.incomplete is True, (goal, caps)


@pytest.mark.parametrize("goal", [
    "read app.py then run tests",
    "open app.py and run tests",
    "app.py padho phir tests chalao",
])
def test_planner_code_read_then_run_honest(goal):
    caps, plan = _caps(goal)
    assert (ToolCapability.READ_FILE, "app.py") in caps, caps
    assert not any(c in (ToolCapability.OPEN_APPLICATION,
                         ToolCapability.NAVIGATE_URL)
                   for c, _ in caps), caps
    assert plan.incomplete is True, (goal, caps)


def test_planner_code_fix_alone_exact_target():
    caps, _plan = _caps("fix bug in app.py")
    assert (ToolCapability.EDIT_FILE, "app.py") in caps, caps
    assert (ToolCapability.READ_FILE, "app.py") in caps, caps


# --- F. runner classification pins (stricter, never loosened) ---
@pytest.mark.parametrize("argv", [
    ["git", "symbolic-ref", "HEAD"],
    ["uniq", "notes.txt"],
    ["nslookup", "example.com"],
    ["docker", "ps"],
    ["make", "test"],
    ["ssh", "user@host"],
    ["nc", "example.com", "80"],
    ["vi", "notes.txt"],
])
def test_runner_refused_pins(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("argv", [
    ["tail", "-f", "log.txt"],
    ["less", "notes.txt"],
    ["git", "log", "--output=out.txt"],
])
def test_runner_approval_pins(runner, argv):
    assert runner.classify(argv).level == "approval", argv


def test_runner_ping_bounded_safe_read_pin(runner):
    # Decision pin: a count-bounded ping is the runner's
    # safe_read network probe; continuous forms gate.
    assert runner.classify(
        ["ping", "-c", "1", "example.com"]).level == "safe_read"
    assert runner.classify(
        ["ping", "-t", "example.com"]).level != "safe_read"


# --- G. protected ancestor / effective tree ---------------------
def test_protected_ancestor_destructive_git_refused(tmp_path):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    for argv in (["git", "checkout", "main"],
                 ["git", "checkout", "--", "."],
                 ["git", "-C", "canonical", "checkout", "main"],
                 ["git", "-C", ".", "checkout", "main"]):
        assert r.classify(argv).level == "refused", argv
        result = r.run(argv, approved=True)
        assert result.ok is False, argv
        assert result.classification == "refused", argv


def test_protected_cwd_effective_tree_refused(tmp_path):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    result = r.run(["git", "-C", ".", "checkout", "main"],
                   approved=True, cwd="canonical")
    assert result.ok is False
    assert result.classification == "refused"
    result = r.run(["git", "--work-tree=.", "restore", "."],
                   approved=True, cwd="canonical")
    assert result.ok is False
    assert result.classification == "refused"


def test_protected_reads_still_safe(tmp_path):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(
        ["git", "-C", "canonical", "status"]).level == "safe_read"
    assert r.classify(["git", "status"]).level == "safe_read"


# --- H. execution honesty ---------------------------------------
def test_exit_and_stderr_honest(runner, tmp_path):
    (tmp_path / "fail.py").write_text(
        "import sys; print('bad', file=sys.stderr); "
        "sys.exit(7)\n", encoding="utf-8")
    result = runner.run(["python", "fail.py"], approved=True)
    assert result.ok is False and result.returncode == 7
    assert "bad" in result.stderr
    assert result.to_dict()["ok"] is False


def test_timeout_honest(runner, tmp_path):
    (tmp_path / "sleep.py").write_text(
        "import time; time.sleep(30)\n", encoding="utf-8")
    started = time.time()
    result = runner.run(["python", "sleep.py"], approved=True,
                        timeout_s=1)
    assert result.ok is False and result.timed_out is True
    assert time.time() - started < 10


def test_cancel_kill_switch_honest(tmp_path):
    state = {"tripped": False}
    r = TerminalRunner(tmp_path,
                       kill_check=lambda: state["tripped"])
    (tmp_path / "sleep.py").write_text(
        "import time; time.sleep(30)\n", encoding="utf-8")
    import threading
    threading.Timer(0.3, lambda: state.update(
        tripped=True)).start()
    result = r.run(["python", "sleep.py"], approved=True,
                   timeout_s=20)
    assert result.ok is False and "kill" in result.detail


def test_cwd_exact(runner, tmp_path):
    (tmp_path / "sub dir").mkdir()
    result = runner.run(["pwd"], cwd="sub dir")
    assert result.ok is True
    assert result.cwd == str((tmp_path / "sub dir").resolve())
    assert runner.run(["pwd"], cwd="sub dir/../").ok in (
        True, False)  # never crashes; identity checked above
    escape = runner.run(["pwd"], cwd="../")
    assert escape.ok is False
    assert escape.classification == "refused"


def test_env_never_echoed(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("MY_SECRET_TOKEN_X", "leakme12345")
    (tmp_path / "env.py").write_text(
        "import os; print(sorted(os.environ.items()))\n",
        encoding="utf-8")
    result = runner.run(["python", "env.py"], approved=True)
    assert "leakme12345" not in result.stdout
    assert "leakme12345" not in str(result.to_dict())
    echo = runner.run(["echo", "$MY_SECRET_TOKEN_X"])
    assert "leakme12345" not in echo.stdout


@pytest.mark.parametrize("line,secret", [
    ("contact shreesh.example@gmail.com now",
     "shreesh.example@gmail.com"),
    ("phone +91 98765 43210 call", "98765"),
    ("card 4111 1111 1111 1111 expiry", "4111"),
    ("password = hunter2secretvalue", "hunter2secretvalue"),
    ("token: abcdefghijklmnopqrstuvwxyz0123456789",
     "abcdefghijklmnopqrstuvwxyz0123456789"),
])
def test_output_secret_pii_redacted_serialised(
        runner, tmp_path, line, secret):
    (tmp_path / "s.txt").write_text(line + "\n", encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    assert result.ok is True
    assert secret not in str(
        [result.to_dict().get(k) for k in
         ("argv", "stdout", "stderr", "detail",
          "category")]), line
    assert secret not in str(
        [(h.get("argv"), h.get("detail"),
          h.get("category"))
         for h in runner.history]), line


def test_script_content_scan_and_preview_binding(
        runner, tmp_path):
    # Crazy184 superseded the absence pin: approval can bind
    # to a preview digest of the exact script content, a
    # script changed after preview refuses under that digest,
    # and it never runs unapproved, changed or not.
    script = tmp_path / "job.py"
    script.write_text("print('benign')\n", encoding="utf-8")
    assert runner.classify(
        ["python", "job.py"]).level == "approval"
    assert runner.run(["python", "job.py"]).ok is False
    preview = runner.preview(["python", "job.py"])
    script.write_text("print('changed')\n", encoding="utf-8")
    result = runner.run(["python", "job.py"], approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False
    assert "changed" not in result.stdout
    result = runner.run(["python", "job.py"])
    assert result.ok is False
    assert "changed" not in result.stdout


def test_truncation_named(runner, tmp_path):
    (tmp_path / "loud.py").write_text(
        "print('x' * 100000)\n", encoding="utf-8")
    result = runner.run(["python", "loud.py"], approved=True)
    assert result.truncated is True
    assert len(result.stdout) <= runner.max_output_chars + 100
