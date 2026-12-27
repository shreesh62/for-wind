"""Crazy87 terminal round 2 holdouts (VM only, fakes/tmp).

Read-only generated commands run; user-typed arbitrary shell,
injection via filenames/args, destructive/admin shapes, pipes and
redirects never run ungated. Exit-code/timeout/truncation honesty,
cwd identity, env scrub, secret-output redaction, Hinglish/Marathi
terminal shapes, git read vs write gating.
"""
import os
import subprocess
import time

import pytest

from friday.conversation.parser import parse
from friday.terminal import TerminalRunner, parse_command_string


@pytest.fixture()
def runner(tmp_path):
    return TerminalRunner(tmp_path)


def _git_init(root):
    for argv in (["git", "init", "-q"],
                 ["git", "config", "user.email", "t@example.com"],
                 ["git", "config", "user.name", "Test"],
                 ["git", "config", "core.autocrlf", "false"]):
        subprocess.run(argv, cwd=root, check=True,
                       capture_output=True)
    (root / "a.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=root, check=True,
                   capture_output=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root,
                   check=True, capture_output=True)


# --- A. classification: read-only generated vs consequential -------
@pytest.mark.parametrize("argv", [
    ["git", "status", "--porcelain"], ["git", "log", "--oneline", "-3"],
    ["git", "diff"], ["git", "branch", "--list"],
    ["ls", "-la"], ["dir"], ["whoami"], ["hostname"], ["pwd"],
    ["cat", "notes.txt"], ["head", "-n", "5", "notes.txt"],
    ["grep", "-e", "a|b", "notes.txt"], ["python", "--version"],
    ["pip", "list"], ["npm", "list"],
    ["powershell", "-Command", "Get-Content notes.txt"],
    ["echo", "a && b"], ["cat", "a b.txt"], ["cat", "--", "-rf"],
    ["cat", "notes;rm.txt"],
])
def test_readonly_generated_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "commit", "-m", "x"], ["git", "push", "origin", "main"],
    ["git", "push", "--force"], ["git", "reset", "--hard"],
    ["git", "clean", "-fdx"], ["git", "checkout", "--", "."],
    ["git", "log", "--output=out.txt"], ["git", "diff", "--ext-diff"],
    ["git", "config", "--list"], ["git", "remote", "-v"],
    ["git", "stash", "pop"], ["git", "branch", "-D", "x"],
    ["pip", "install", "requests"], ["npm", "run", "build"],
    ["python", "script.py"], ["mkdir", "newdir"],
    ["cp", "a.txt", "b.txt"], ["taskkill", "/IM", "chrome.exe"],
    ["curl", "https://example.com"], ["hostname", "newname"],
    ["date", "2027-01-01"], ["whoami", "/all"], ["dir", "/s"],
    ["powershell", "-Command", "Get-ChildItem -Recurse"],
])
def test_consequential_needs_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("argv", [
    ["rm", "-rf", "x"], ["rm", "x"], ["del", "/f", "x"],
    ["del", "x"], ["erase", "x"], ["rmdir", "x"], ["format", "c:"],
    ["shutdown", "/s"], ["shutdown"], ["sudo", "git", "status"],
    ["runas", "/user:admin", "cmd"], ["cmd", "/c", "git status"],
    ["bash", "-c", "git status"], ["powershell", "-EncodedCommand", "AA"],
    ["powershell", "-Command", "Remove-Item x"],
    ["powershell", "-Command", "Get-Content .env"],
    ["powershell", "-Command", "Start-Process cmd -Verb RunAs"],
    ["python", "-c", "print(1)"], ["env"], ["printenv", "PATH"],
    ["cat", ".env"], ["cat", "*.txt"], ["grep", "x", ".env"],
    ["git", "show", "HEAD:.env"], ["git", "-C", "../else", "status"],
    ["ls", ".."], ["ls", "/etc"], ["mkdir", "../x"],
    ["cp", "a.txt", "../b.txt"], ["find", ".", "-delete"],
    ["echo", "hi", ">", "f.txt"], ["echo", "hi", "|", "cat"],
    ["git", "status", "&&", "rm", "x"], ["unknown-tool"],
])
def test_destructive_admin_injection_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


# --- B. typed-string parsing: pipes/redirects refused, quotes data -
@pytest.mark.parametrize("text", [
    "git status; rm x", "git status && rm x", "echo hi > f.txt",
    "echo hi >> f.txt", "ls>out.txt", "echo hi 2>err.txt",
    "git log --oneline | head", "echo $(whoami)", "echo `id`",
    "echo ${HOME}", "sudo ls", "echo hi & rm x", "echo hi || rm x",
    "cat notes.txt < in.txt",
])
def test_typed_shell_shapes_refused(runner, text):
    result = runner.run_string(text)
    assert result.ok is False and result.classification == "refused", text


@pytest.mark.parametrize("text,argv", [
    ('git commit -m "fix a > b"', ["git", "commit", "-m", "fix a > b"]),
    ("git commit -m 'a < b'", ["git", "commit", "-m", "a < b"]),
    ('echo "a > b"', ["echo", "a > b"]),
    ('echo "a && b"', ["echo", "a && b"]),
    ("echo 'a; b'", ["echo", "a; b"]),
])
def test_quoted_metachars_are_data(text, argv):
    assert parse_command_string(text) == argv


def test_quoted_redirect_data_never_writes(runner, tmp_path):
    result = runner.run_string('echo "hi > out.txt"')
    assert result.ok is True and "hi > out.txt" in result.stdout
    assert not (tmp_path / "out.txt").exists()


# --- C. execution honesty -------------------------------------------
def test_nonzero_exit_never_done(runner, tmp_path):
    (tmp_path / "fail.py").write_text(
        "import sys; print('oops'); sys.exit(3)\n", encoding="utf-8")
    result = runner.run(["python", "fail.py"], approved=True)
    assert result.ok is False and result.returncode == 3
    assert result.to_dict()["ok"] is False


def test_missing_file_and_no_match_honest(runner, tmp_path):
    (tmp_path / "notes.txt").write_text("hello\n", encoding="utf-8")
    assert runner.run(["cat", "missing.txt"]).ok is False
    grep = runner.run(["grep", "zzz", "notes.txt"])
    assert grep.ok is False and grep.returncode == 1


def test_git_reads_real_and_write_gated(runner, tmp_path):
    _git_init(tmp_path)
    status = runner.run(["git", "status", "--porcelain"])
    assert status.ok is True and status.stdout.strip() == ""
    log = runner.run_string("git log --oneline -1")
    assert log.ok is True and "init" in log.stdout
    (tmp_path / "b.txt").write_text("x\n", encoding="utf-8")
    push = runner.run(["git", "push"])
    assert push.ok is False and push.classification == "approval"
    commit = runner.run(["git", "commit", "-m", "x"])
    assert commit.ok is False and commit.classification == "approval"


def test_timeout_honest_and_bounded(runner, tmp_path):
    (tmp_path / "sleep.py").write_text(
        "import time; print('start', flush=True); time.sleep(30)\n",
        encoding="utf-8")
    started = time.time()
    result = runner.run(["python", "sleep.py"], approved=True,
                        timeout_s=1)
    assert result.ok is False and result.timed_out is True
    assert result.to_dict()["ok"] is False
    assert time.time() - started < 10


def test_kill_switch_mid_run_honest(tmp_path):
    state = {"tripped": False}
    runner = TerminalRunner(tmp_path,
                            kill_check=lambda: state["tripped"])
    (tmp_path / "sleep.py").write_text(
        "import time; time.sleep(30)\n", encoding="utf-8")
    import threading
    threading.Timer(0.3, lambda: state.update(tripped=True)).start()
    result = runner.run(["python", "sleep.py"], approved=True,
                        timeout_s=20)
    assert result.ok is False and "kill" in result.detail


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"),
                                 "5", True])
def test_bad_timeout_refused(runner, bad):
    result = runner.run(["whoami"], timeout_s=bad)
    assert result.ok is False and result.classification == "refused"


@pytest.mark.parametrize("bad", ["yes", 1, [True]])
def test_approval_must_be_exact_true(runner, tmp_path, bad):
    result = runner.run(["mkdir", "newdir"], approved=bad)
    assert result.ok is False
    assert not (tmp_path / "newdir").exists()


def test_truncation_flagged_and_secret_redacted(runner, tmp_path):
    secret = "hunter" + "2secretvalue"
    (tmp_path / "loud.py").write_text(
        "print('x' * 50000)\nprint('pass" + "word=" + secret + "')\n",
        encoding="utf-8")
    result = runner.run(["python", "loud.py"], approved=True)
    assert result.truncated is True
    assert len(result.stdout) <= runner.max_output_chars + 100
    assert secret not in str(
        [result.to_dict().get(k) for k in
         ("argv", "stdout", "stderr", "detail",
          "category")])
    assert secret not in str(
        [(h.get("argv"), h.get("detail"),
          h.get("category"))
         for h in runner.history])


def test_secret_in_plain_output_redacted_in_dict(runner, tmp_path):
    secret = "plain" + "secretvalue9"
    (tmp_path / "notes.txt").write_text(
        "hello\npass" + "word=" + secret + "\n", encoding="utf-8")
    result = runner.run(["cat", "notes.txt"])
    assert result.ok is True
    assert secret not in str(
        [result.to_dict().get(k) for k in
         ("argv", "stdout", "stderr", "detail",
          "category")])


# --- D. cwd identity + env ------------------------------------------
def test_cwd_identity_and_confinement(runner, tmp_path):
    (tmp_path / "sub").mkdir()
    result = runner.run(["pwd"], cwd="sub")
    assert result.ok is True
    assert result.cwd == str((tmp_path / "sub").resolve())
    if os.name != "nt":
        assert result.stdout.strip() == result.cwd
    escape = runner.run(["pwd"], cwd="../")
    assert escape.ok is False and escape.classification == "refused"
    missing = runner.run(["pwd"], cwd="nope")
    assert missing.ok is False


def test_env_scrubbed_and_no_expansion(runner, tmp_path, monkeypatch):
    monkeypatch.setenv("MY_SECRET_TOKEN_X", "leakme12345")
    monkeypatch.setenv("CUSTOM_PLAIN_VAR", "plainvalue9")
    (tmp_path / "env.py").write_text(
        "import os; print(sorted(os.environ.items()))\n",
        encoding="utf-8")
    result = runner.run(["python", "env.py"], approved=True)
    assert result.ok is True
    assert "leakme12345" not in result.stdout
    assert "plainvalue9" not in result.stdout
    echo = runner.run_string("echo $HOME")
    assert echo.stdout.strip() == "$HOME"
    echo2 = runner.run_string("echo %PATH%")
    assert echo2.stdout.strip() == "%PATH%"


def test_filename_with_spaces_and_metachars(runner, tmp_path):
    name = "my notes; final.txt"
    (tmp_path / name).write_text("spaced\n", encoding="utf-8")
    result = runner.run(["cat", name])
    assert result.ok is True and "spaced" in result.stdout
    assert (tmp_path / name).exists()


# --- E. conversation lane: Hinglish/Marathi + gating -----------------
@pytest.mark.parametrize("text", [
    "terminal me git status chalao", "git status chalao terminal me",
    "terminal mein git log chalao", "terminal madhe git status chalav",
    "टर्मिनल में git status चलाओ", "git status run karo",
    "bhai terminal me git status chala de", "git status batao",
    "run: git status", "run command git status",
])
def test_hinglish_readonly_terminal(text):
    p = parse(text)
    assert p.intent == "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, text


@pytest.mark.parametrize("text", [
    "terminal me git push chalao", "git push terminal me chalao",
    "terminal mein git push karo", "terminal me git commit chalao",
    "terminal me pip install requests chalao",
    "terminal me npm install chalao",
    "terminal me python script.py chalao",
    "terminal me shutdown chalao", "terminal me del file chalao",
    "terminal me rm file chalao", "terminal me sudo ls chalao",
    "shell: git push", "command: pip install requests",
    "run command rm x", "run rm x in terminal",
    "open terminal and run rm x", "in terminal run git push",
    "terminal khol ke git push chalao", "git push kar do",
])
def test_terminal_consequential_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "git status kya hota hai", "woh bola git status chalao",
    "page par git status likha hai", "git status chalana chahiye kya",
    "mujhe git status nahi chalana", "kal git status chalana",
    "git status mat chalao", "mat chalao git status terminal me",
    "agar git status chalao to kya hoga",
])
def test_git_status_mention_not_a_command(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal kholo", "git status ka matlab batao",
    "file format batao", "terminal me ls chalao",
])
def test_terminal_neighbours_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


# --- F. planner lane --------------------------------------------------
def _caps(goal):
    from friday.planner.operator_planner import OperatorPlanner
    plan = OperatorPlanner().plan(goal)
    return [(s.capability, s.target) for s in plan.steps]


def test_planner_open_terminal_and_run():
    from friday.tools.registry import ToolCapability
    caps = _caps("open terminal and run git status")
    assert (ToolCapability.RUN_COMMAND, "git status") in caps, caps
    assert not any(c == ToolCapability.NAVIGATE_URL for c, _ in caps)


def test_planner_run_in_terminal_exact_command():
    from friday.tools.registry import ToolCapability
    caps = _caps("run git status in terminal")
    assert (ToolCapability.RUN_COMMAND, "git status") in caps, caps


def test_planner_hinglish_terminal_run():
    from friday.tools.registry import ToolCapability
    caps = _caps("terminal me git status chalao")
    assert (ToolCapability.RUN_COMMAND, "git status") in caps, caps
