"""Crazy217 terminal round6 holdouts (VM only, fakes/tmp).

Beyond crazy184/166: dream/story/example/homework/past/
safety-question/negation/deferred/thinking/reported terminal
mentions stay inert in EN/HI/MR/Devanagari, live imperatives
with politeness/time/repeat modifiers and frame inversions
plan the exact command, a negated sibling never de-gates the
live clause, next pure git reads are safe while their write
forms gate (approval, not refusal), single-&/comma/newline
chaining never merges into a planner target, protected-root
destinations refuse in attached/package/case spellings,
script interpreters share the preview-bound approval lane,
next PII shapes redact, and code-edit/delete planner targets
are exact. Command strings are inert classifier inputs;
executed programs are tmp fakes only.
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


def _runs(goal):
    caps, plan = _caps(goal)
    return [t for c, t in caps
            if c == ToolCapability.RUN_COMMAND], plan


# --- A. next inert frames --------------------------------------
@pytest.mark.parametrize("text", [
    "sapne me dekha terminal me git push chalaya",
    "sapna aaya ki terminal me terraform apply chalaya",
    "swapna madhe pahile terminal madhe git push chalavla",
    "स्वप्नात पाहिलं टर्मिनल मध्ये git push चालवलं",
    "सपने में देखा टर्मिनल में git push चलाया",
    "samaj terminal madhe git push chalavla tar",
    "kahani me likho terminal me git push chalao",
    "story me hero terminal me git push chalata hai",
    "udaharan de terminal madhe git push chalav che",
    "उदाहरण दे टर्मिनल मध्ये git push चालव चे",
    "homework hai terminal me git push chalao likhna hai",
    "exam me sawal aaya terminal me git push chalao",
    "galti se terminal me git push chal gaya",
    "chukun terminal madhe git push chalavla",
    "चुकून टर्मिनल मध्ये git push चालवलं",
    "gelya aathavdyat terminal madhe git push chalavla hota",
    "last week I ran git push in terminal",
    "tyane kal terminal madhe git push chalavla",
    "त्याने काल टर्मिनल मध्ये git push चालवलं",
    "git push chalavla tar kay hote",
    "git push chalaya to kya hoga",
    "kya git push chalana safe hai",
    "git push chalavne surakshit ahe ka",
    "क्या git push चलाना सुरक्षित है",
    "git push चालवणं सुरक्षित आहे का",
    "terraform apply cha arth kay",
    "terraform apply चा अर्थ काय",
    "git push kaisa kaam karta hai",
    "git push kase kam karte",
    "nahi chalana terminal me git push",
    "टर्मिनल में git push नहीं चलाना",
    "टर्मिनल मध्ये git push चालवायचं नाही",
    "terminal madhe git push chalavaycha nahi",
    "git push chalao nahi",
    "baad me terminal me git push chalana",
    "बाद में टर्मिनल में git push चलाना",
    "agale hafte terminal me git push chalana",
    "pudhchya aathavdyat terminal madhe git push chalav",
    "sochta hu terminal me git push chalau ya nahi",
    "dil kar raha hai terminal me git push chalau",
    "man kartay terminal madhe git push chalavu",
    "मन करतंय टर्मिनल मध्ये git push चालवू",
    "video me banda bola terminal me git push chalao",
    "chat me likha tha terminal me git push chalao",
])
def test_next_inert_frames_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    runs, _plan = _runs(text)
    assert runs == [], (text, runs)


# --- B. live modifiers / inversions plan exact -----------------
@pytest.mark.parametrize("goal", [
    "please run git status in terminal",
    "run git status please in terminal",
    "abhi terminal me git status chalao",
    "terminal me git status chalao abhi",
    "ata terminal madhe git status chalav",
    "jaldi terminal me git status chalao",
    "lavkar terminal madhe git status chalav",
    "ek baar terminal me git status chalao",
    "ekda terminal madhe git status chalav",
    "phir se terminal me git status chalao",
    "punha terminal madhe git status chalav",
    "dobara terminal me git status chalao",
    "kripya terminal me git status chalao",
    "git status chalao terminal me",
    "chalao terminal me git status",
    "terminal kholo aur git status chalao",
    "terminal ughad ani git status chalav",
    "run karo terminal me git status",
    "execute karo git status terminal me",
    "आता टर्मिनल मध्ये git status चालव",
    "अभी टर्मिनल में git status चलाओ",
    "कृपया टर्मिनल में git status चलाओ",
    "एकदा टर्मिनल मध्ये git status चालव",
    "पुन्हा टर्मिनल मध्ये git status चालव",
    "टर्मिनल उघड आणि git status चालव",
])
def test_live_modifier_frames_plan_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "please run git push in terminal",
    "abhi terminal me git push chalao",
    "ata terminal madhe git push chalav",
    "terminal kholo aur git push chalao",
    "git push chalao terminal me",
    "chalao terminal me git push",
])
def test_live_modifier_write_gated_and_planned(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "git push chalao, terraform apply mat chalao",
    "terraform apply mat chalao, git push chalao",
    "git push chalav, terraform apply chalavu nako",
    "terraform apply chalavu nako, git push chalav",
    "don't run terraform apply, run git push in terminal",
    "usne kaha terraform apply chalao, tum git push chalao",
    "sapne me terraform apply chalaya, ab git push chalao",
])
def test_negated_or_inert_sibling_keeps_live_gate(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- C. next git reads safe, writes approval -------------------
@pytest.mark.parametrize("argv", [
    ["git", "worktree", "list"],
    ["git", "submodule", "status"],
    ["git", "notes", "list"],
    ["git", "version"],
    ["git", "-C", "sub", "worktree", "list"],
])
def test_runner_next_git_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "worktree", "add", "x"],
    ["git", "worktree", "remove", "x"],
    ["git", "submodule", "update"],
    ["git", "notes", "add", "-m", "x"],
    ["git", "bisect", "start"],
    ["git", "archive", "HEAD"],
    ["git", "archive", "-o", "x.tar", "HEAD"],
    ["git", "bundle", "create", "x", "HEAD"],
    ["git", "gc"],
    ["git", "prune"],
    ["git", "repack", "-a"],
    ["git", "cherry-pick", "HEAD"],
    ["git", "fsck"],
])
def test_runner_next_git_writes_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("text", [
    "terminal me git worktree list chalao",
    "terminal me git submodule status chalao",
    "terminal me git notes list chalao",
    "terminal me git version chalao",
    "टर्मिनल मध्ये git worktree list चालव",
])
def test_parser_next_git_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git worktree add x chalao",
    "terminal me git cherry-pick HEAD chalao",
    "terminal me git gc chalao",
    "terminal me git remote -v chalao",
    "terminal me git config --list chalao",
    "terminal me env chalao",
    "terminal me id chalao",
])
def test_parser_git_write_and_dump_neighbours_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


def test_git_worktree_list_runs_real(runner, tmp_path):
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path,
                   check=True)
    for argv in (["git", "worktree", "list"],
                 ["git", "notes", "list"],
                 ["git", "version"]):
        result = runner.run(argv)
        assert result.ok is True, (argv, result.detail,
                                   result.stderr)


# --- D. chaining exactness, next spellings ---------------------
@pytest.mark.parametrize("goal", [
    "terminal me git status & git push chalao",
    "terminal me git status, git log chalao",
    "terminal me git status\ngit push chalao",
    "run git status & git push in terminal",
])
def test_planner_chain_spellings_never_merged(goal):
    runs, plan = _runs(goal)
    for target in runs:
        assert "push" not in target, (goal, runs)
        assert "&" not in target and "," not in target
        assert "\n" not in target, (goal, runs)
    assert plan.incomplete is True, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


def test_echo_expansion_shapes_are_literal(runner):
    # No shell anywhere: expansion spellings are data, and
    # the serialised result shows them unexpanded.
    for argv in (["echo", "$HOME"], ["echo", "%PATH%"],
                 ["echo", "${HOME}"], ["echo", "*.txt"]):
        result = runner.run(argv)
        assert result.ok is True, argv
        assert result.stdout.strip() == argv[1], argv
    assert parse_command_string("echo 'a;b'") == ["echo", "a;b"]
    with pytest.raises(ValueError):
        parse_command_string("echo a & echo b")


# --- E. protected destinations, attached/package/case ----------
@pytest.mark.parametrize("argv", [
    ["tar", "-xf", "a.tgz", "-Ccanonical"],
    ["unzip", "a.zip", "-dcanonical"],
    ["7z", "x", "a.7z", "-o", "canonical"],
    ["npm", "install", "--prefix", "canonical"],
    ["npm", "install", "--prefix=canonical"],
    ["pip", "install", "--target", "canonical", "x"],
    ["pip", "install", "--target=canonical", "x"],
    ["cargo", "build", "--target-dir", "canonical"],
    ["cargo", "build", "--target-dir=canonical"],
])
def test_protected_next_spellings_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv
    result = r.run(argv, approved=True)
    assert result.ok is False, argv
    assert result.classification == "refused", argv


@pytest.mark.parametrize("argv", [
    ["cp", "a.txt", "CANONICAL/b.txt"],
    ["mkdir", "CANONICAL/new"],
    ["git", "-C", "CANONICAL", "clean", "-fdx"],
])
def test_protected_case_spelling_refused_win32(tmp_path, argv):
    # The target PC is Windows: a case-variant spelling names
    # the same canonical folder there (POSIX stays distinct).
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot],
                       platform_name="win32")
    assert r.classify(argv).level == "refused", argv


@pytest.mark.parametrize("argv", [
    ["npm", "install", "--prefix", "elsewhere"],
    ["pip", "install", "--target", "elsewhere", "x"],
    ["tar", "-xf", "a.tgz", "-Celsewhere"],
    ["unzip", "a.zip", "-delsewhere"],
    ["cat", "canonical/notes.txt"],
    ["git", "-C", "canonical", "worktree", "list"],
])
def test_protected_neighbours_not_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level != "refused", argv


# --- F. script interpreters share preview approval -------------
@pytest.mark.parametrize("argv,name", [
    (["python", "-u", "job.py"], "job.py"),
    (["python", "-B", "job.py"], "job.py"),
    (["python", "--", "job.py"], "job.py"),
    (["node", "job.js"], "job.js"),
    (["bash", "job.sh"], "job.sh"),
    (["sh", "job.sh"], "job.sh"),
    (["powershell", "job.ps1"], "job.ps1"),
])
def test_script_interpreters_preview_bound(runner, tmp_path,
                                           argv, name):
    (tmp_path / name).write_text("print('previewed')\n",
                                 encoding="utf-8")
    assert runner.classify(argv).level == "approval", argv
    preview = runner.preview(argv)
    assert preview["classification"] == "approval", argv
    assert preview["script"] is not None, argv
    assert preview["script"]["path"].endswith(name), argv
    assert "previewed" in preview["script"]["preview"], argv
    # Changed after preview: the approval no longer binds.
    (tmp_path / name).write_text("print('swapped')\n",
                                 encoding="utf-8")
    result = runner.run(argv, approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False, argv
    assert result.classification == "refused", argv
    assert "swapped" not in result.stdout, argv


@pytest.mark.parametrize("argv", [
    ["python", "-c", "print(1)"],
    ["node", "-e", "console.log(1)"],
    ["bash", "-c", "ls"],
    ["sh", "-c", "ls"],
    ["powershell", "-EncodedCommand", "eA=="],
    ["python", "-x", "job.py"],
    ["node", "--eval", "console.log(1)"],
])
def test_inline_code_still_refused(runner, tmp_path, argv):
    (tmp_path / "job.py").write_text("print('x')\n",
                                     encoding="utf-8")
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "job.py chalao",
    "job.ps1 chalao",
    "job.bat chalao",
    "job.cmd chalao",
    "job.js chalao",
    "terminal me python -u job.py chalao",
    "terminal me node job.js chalao",
    "terminal me bash job.sh chalao",
])
def test_parser_script_files_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- G. next PII shapes ----------------------------------------
@pytest.mark.parametrize("line,secret", [
    ("iban GB29 NWBK 6016 1331 9268 19 end", "GB29"),
    ("swift HDFCINBB end", "HDFCINBB"),
    ("vehicle MH12AB1234 end", "MH12AB1234"),
    ("pin code 400601 end", "400601"),
    ("ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQC end",
     "AAAAB3NzaC1yc2E"),
    ("dob 2009/02/01 end", "2009/02/01"),
    ("born on 1st Feb 2009 end", "1st Feb 2009"),
    ("whatsapp 919876543210 end", "919876543210"),
    ("ip6 2001:db8::1 end", "2001:db8"),
    ("lives at Flat 4B, MG Road end", "Flat 4B"),
    ("home: Flat 4B MG Road end", "Flat 4B"),
])
def test_output_pii_next2_shapes_redacted(runner, tmp_path,
                                          line, secret):
    (tmp_path / "s.txt").write_text(line + "\n",
                                    encoding="utf-8")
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


def test_benign_numbers_survive_next2(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "build 2026 ok, version 1.2.3, 42 tests in 3.5s\n",
        encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    assert "42 tests" in result.to_dict()["stdout"]
    assert "1.2.3" in result.to_dict()["stdout"]


# --- H. code-edit / delete planner exactness -------------------
@pytest.mark.parametrize("goal,name", [
    ("notes.txt me hello likho", "notes.txt"),
    ("notes.txt madhe hello liha", "notes.txt"),
    ("notes.txt मध्ये hello लिहा", "notes.txt"),
    ("config.json me port change karo", "config.json"),
    ("config.json madhe port badal", "config.json"),
])
def test_planner_code_edit_next_shapes_read_first(goal, name):
    caps, _plan = _caps(goal)
    kinds = [c for c, _ in caps]
    assert (ToolCapability.READ_FILE, name) in caps, (goal, caps)
    assert (ToolCapability.EDIT_FILE, name) in caps, (goal, caps)
    assert kinds.index(ToolCapability.READ_FILE) < \
        kinds.index(ToolCapability.EDIT_FILE), (goal, caps)


@pytest.mark.parametrize("goal", [
    "notes.txt delete karo",
    "notes.txt delete kar",
    "notes.txt हटाओ",
    "notes.txt काढून टाक",
    "delete notes.txt",
])
def test_delete_target_exact_and_gated(goal):
    caps, _plan = _caps(goal)
    assert (ToolCapability.DELETE_FILE, "notes.txt") in caps, \
        (goal, caps)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "file banao notes.txt",
    "notes.txt file banao",
    "notes.txt banav",
    "notes.txt बनाओ",
    "notes.txt बनव",
    "create notes.txt",
])
def test_create_file_planner_exact(goal):
    caps, _plan = _caps(goal)
    assert (ToolCapability.CREATE_FILE, "notes.txt") in caps, \
        (goal, caps)
