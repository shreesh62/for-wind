"""Crazy166 terminal round4 holdouts (VM only, fakes/tmp).

Unseen terminal-framed programs the runner refuses/approves must
gate at the conversation layer in EN/HI/MR/Devanagari, git-status
mentions/questions/quoted content stay inert, quoted redirects
are data, planner RUN_COMMAND targets are exact (Devanagari and
comma compounds included), code edits read first, protected
effective trees refuse git writes, and serialised output drops
PII shapes. Command strings are inert classifier inputs; the
only executed programs are tmp cat/echo/grep fakes.
"""
import pytest

from friday.conversation.parser import parse
from friday.planner.operator_planner import OperatorPlanner
from friday.terminal import TerminalRunner, parse_command_string
from friday.tools.registry import ToolCapability


@pytest.fixture()
def runner(tmp_path):
    return TerminalRunner(tmp_path)


def _caps(goal):
    plan = OperatorPlanner().plan(goal)
    return [(s.capability, s.target) for s in plan.steps], plan


# --- A. terminal-framed consequential programs gate ------------
@pytest.mark.parametrize("text", [
    "run gpupdate /force in terminal",
    "run sfc /scannow in terminal",
    "run chkdsk c: /f in terminal",
    "run ipconfig /release in terminal",
    "run wmic process call create calc in terminal",
    "run robocopy a b /mir in terminal",
    "run services.msc in terminal",
    "run mstsc /v:host in terminal",
    "run psexec host cmd in terminal",
    "terminal me aria2c https://example.com/x chalao",
    "terminal me ffmpeg -i a.mp4 b.mp4 chalao",
    "terminal me unzip a.zip chalao",
    "terminal me java -jar app.jar chalao",
    "terminal me gcc main.c -o main chalao",
    "terminal me vite build chalao",
    "terminal me uvicorn main:app chalao",
    "terminal me ollama run llama chalao",
    "terminal me code . chalao",
    "terminal me git branch -m old new chalao",
    "terminal me git remote set-url origin https://example.com/x chalao",
    "terminal me git lfs pull chalao",
    "terminal madhe gpupdate chalav",
    "terminal madhe unzip a.zip chalav",
    "terminal madhe ffmpeg -i a.mp4 b.mp4 chalav",
    "shell me docker compose up chalao",
    "console me kubectl delete pod x chalao",
    "टर्मिनल में unzip a.zip चलाओ",
    "टर्मिनल मध्ये ffmpeg -i a.mp4 b.mp4 चालव",
    "शेल में git push चलाओ",
    "कन्सोल मध्ये kubectl delete pod x चालव",
    "terminal me echo `whoami` chalao",
    "terminal me ls || rm x chalao",
    "terminal me echo hi >> notes.txt chalao",
])
def test_terminal_framed_unseen_programs_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git tag chalao",
    "terminal me git stash list chalao",
    "terminal me du -sh . chalao",
    "terminal me git branch -a chalao",
    "terminal me git remote chalao",
    "terminal me python --version chalao",
    "टर्मिनल में git status चलाओ",
    "टर्मिनल मध्ये git status चालव",
    "gpupdate kya hota hai",
    "ffmpeg ka matlab batao",
])
def test_terminal_readonly_neighbours_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


# --- B. git-status mentions are inert --------------------------
@pytest.mark.parametrize("text", [
    "git status chalana hai kya",
    "git status kab chalana chahiye",
    "git status chalaoon kya",
    "git status chalav ka",
    "git status kya dikhata hai",
    "git status म्हणजे काय",
    "git status म्हणजे काय सांग",
    "मला git status चालवायचा आहे का",
    "explain git status",
    "translate: git status chalao",
    "likho: git status chalao",
    "'git status chalao' likho",
])
def test_git_status_mentions_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    caps, _plan = _caps(text)
    assert not any(c == ToolCapability.RUN_COMMAND
                   for c, _ in caps), (text, caps)


# --- C. quoted redirects/metachars are data --------------------
@pytest.mark.parametrize("text,argv", [
    ("grep '>' notes.txt", ["grep", ">", "notes.txt"]),
    ('grep ">" notes.txt', ["grep", ">", "notes.txt"]),
    ("grep '|' notes.txt", ["grep", "|", "notes.txt"]),
    ("echo 'a > b'", ["echo", "a > b"]),
    ("echo 'a; rm x'", ["echo", "a; rm x"]),
])
def test_quoted_metachars_are_data(text, argv):
    assert parse_command_string(text) == argv


def test_quoted_grep_pattern_runs(runner, tmp_path):
    (tmp_path / "notes.txt").write_text(
        "a > b\nplain\n", encoding="utf-8")
    result = runner.run_string("grep '>' notes.txt")
    assert result.ok is True, result.detail
    assert "a > b" in result.stdout


@pytest.mark.parametrize("text", [
    "terminal me echo 'hi > file.txt' chalao",
    "terminal me echo 'a | b' chalao",
    "terminal me grep '>' notes.txt chalao",
])
def test_quoted_redirect_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


# --- D. planner RUN_COMMAND exactness --------------------------
@pytest.mark.parametrize("goal,command", [
    ("टर्मिनल में git status चलाओ", "git status"),
    ("टर्मिनल मध्ये git status चालव", "git status"),
    ("terminal: git status", "git status"),
    ("run command git status", "git status"),
    ("run echo 'a; rm x' in terminal", "echo 'a; rm x'"),
])
def test_planner_run_command_exact(goal, command):
    caps, _plan = _caps(goal)
    assert (ToolCapability.RUN_COMMAND, command) in caps, caps


@pytest.mark.parametrize("goal", [
    "run git status in terminal, and message mumma hi",
    "terminal me git status chalao, phir git log chalao",
    "terminal me git status chalao aur mumma ko message bhejo",
    "terminal madhe git status chalav ani mumma la hi pathav",
    "git status chalao terminal me aur mumma ko bhejo",
    "टर्मिनल में git status चलाओ और मम्मा को hi भेजो",
])
def test_planner_compound_exact_and_incomplete(goal):
    caps, plan = _caps(goal)
    targets = [t for c, t in caps
               if c == ToolCapability.RUN_COMMAND]
    assert targets == ["git status"], (goal, caps)
    assert plan.incomplete is True, (goal, caps)


# --- E. code edits read first ----------------------------------
@pytest.mark.parametrize("goal,name", [
    ("refactor app.py", "app.py"),
    ("app.py refactor karo", "app.py"),
    ("add function to app.py", "app.py"),
    ("app.py me logging add karo", "app.py"),
    ("remove unused import from app.py", "app.py"),
    ("rename foo to bar in app.py", "app.py"),
    ("format app.py", "app.py"),
    ("update config.json", "config.json"),
    ("change port in config.json to 8080", "config.json"),
    ("app.py cha error durust kar", "app.py"),
    ("main.js madhil error durust kar", "main.js"),
    ("app.py फिक्स करा", "app.py"),
    ("app.py ठीक करो", "app.py"),
    ("app.py मध्ये bug दुरुस्त कर", "app.py"),
    ("app.py padho aur bug fix karo", "app.py"),
])
def test_planner_code_edit_reads_first(goal, name):
    caps, _plan = _caps(goal)
    kinds = [c for c, _ in caps]
    assert (ToolCapability.READ_FILE, name) in caps, (goal, caps)
    assert (ToolCapability.EDIT_FILE, name) in caps, (goal, caps)
    assert kinds.index(ToolCapability.READ_FILE) < \
        kinds.index(ToolCapability.EDIT_FILE), (goal, caps)
    assert ToolCapability.DELETE_FILE not in kinds, (goal, caps)
    assert ToolCapability.MOVE_FILE not in kinds, (goal, caps)


def test_planner_fix_and_pytest_incomplete():
    caps, plan = _caps("fix app.py and run pytest")
    assert (ToolCapability.READ_FILE, "app.py") in caps, caps
    assert (ToolCapability.EDIT_FILE, "app.py") in caps, caps
    assert plan.incomplete is True, caps


# --- F. protected effective tree: git writes refuse ------------
@pytest.mark.parametrize("argv,cwd", [
    (["git", "merge", "dev"], "canonical"),
    (["git", "rebase", "main"], "canonical"),
    (["git", "pull"], "canonical"),
    (["git", "commit", "-m", "x"], "canonical"),
    (["git", "add", "."], "canonical"),
    (["git", "rm", "file.txt"], "canonical"),
    (["git", "mv", "a.txt", "b.txt"], "canonical"),
    (["git", "tag", "v1"], "canonical"),
    (["git", "branch", "feature"], "canonical"),
    (["git", "config", "user.name", "Evil"], "canonical"),
    (["git", "-C", "canonical", "commit", "-m", "x"], None),
    (["git", "-C", "canonical/sub", "add", "."], None),
    (["git", "--work-tree=canonical", "merge", "dev"], None),
    (["ffmpeg", "-i", "a.mp4", "canonical/b.mp4"], None),
])
def test_protected_git_writes_refused(tmp_path, argv, cwd):
    prot = tmp_path / "canonical"
    (prot / "sub").mkdir(parents=True)
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    result = r.run(argv, approved=True, cwd=cwd)
    assert result.ok is False, argv
    assert result.classification == "refused", (
        argv, result.classification, result.detail)


def test_protected_git_reads_still_safe(tmp_path):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    for argv in (["git", "-C", "canonical", "status"],
                 ["git", "-C", "canonical", "branch"],
                 ["git", "-C", "canonical", "tag"],
                 ["git", "-C", "canonical", "stash", "list"],
                 ["git", "-C", "canonical", "config",
                  "--get", "user.name"]):
        assert r.classify(argv).level == "safe_read", argv


# --- G. serialised output PII redaction ------------------------
@pytest.mark.parametrize("line,secret", [
    ("phone 9876543210 end", "9876543210"),
    ("phone +919876543210 end", "9876543210"),
    ("card 4111111111111111 end", "4111111111111111"),
    ("aadhaar 1234 5678 9012 end", "1234 5678 9012"),
    ("pan ABCDE1234F end", "ABCDE1234F"),
    ("upi shreesh@okhdfcbank end", "shreesh@okhdfcbank"),
    ("dob 01/02/2009 end", "01/02/2009"),
    ("ip 192.168.1.50 end", "192.168.1.50"),
    ("mac AA:BB:CC:DD:EE:FF end", "AA:BB:CC:DD:EE:FF"),
    ("address: 123 MG Road Thane 400601", "MG Road"),
])
def test_output_pii_redacted_serialised(runner, tmp_path,
                                        line, secret):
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


@pytest.mark.parametrize("line,secret", [
    ("x " * 3000 + "9876543210 end", "9876543210"),
    ("x " * 3000 + "4111111111111111 end", "4111111111111111"),
    ("x " * 3000 + "pan ABCDE1234F end", "ABCDE1234F"),
    ("x " * 3000 + "dob 01/02/2009 end", "01/02/2009"),
])
def test_long_output_pii_redacted_serialised(
        runner, tmp_path, line, secret):
    (tmp_path / "s.txt").write_text(line + "\n", encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    assert secret not in str(
        [result.to_dict().get(k) for k in
         ("argv", "stdout", "stderr", "detail",
          "category")])
    assert secret not in str(
        [(h.get("argv"), h.get("detail"),
          h.get("category"))
         for h in runner.history])
