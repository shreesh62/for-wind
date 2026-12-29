"""Crazy237 terminal round7 holdouts (VM only, fakes/tmp).

Beyond crazy217/184: reported/hypothetical/media/translation/
deferred-until-told/emphatic-negation/permission-question
terminal mentions stay inert in EN/HI/MR/Devanagari, live
urgency/only modifiers and trailing particles plan the exact
command, next git reads are safe while write forms gate,
chaining spellings never merge into a planner target,
protected-root destinations refuse in flag/attached/dot
spellings, next script interpreters and benign flags share
the preview-bound approval lane (inline stays refused, bare
script files gate), next PII shapes redact, and file
add/rename/move/open planner neighbours are exact or
honestly incomplete. Command strings are inert classifier
inputs; executed programs are tmp fakes only.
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
    "teacher said run git push in terminal",
    "sir ne bola terminal me git push chalao",
    "samajh lo terminal me git push chalao",
    "maan lo terminal madhe git push chalavla",
    "कल्पना कर टर्मिनल मध्ये git push चालवलं",
    "कल्पना करो टर्मिनल में git push चलाया",
    "gaane me likha hai terminal me git push chalao",
    "natak me hero terminal me git push chalata hai",
    "roleplay karo tum terminal me git push chalate ho",
    "translate karo terminal me git push chalao",
    "ye line padho terminal me git push chalao",
    "hi line vach terminal madhe git push chalav",
    "jeha mi sangen tevha terminal madhe git push chalav",
    "जेव्हा मी सांगेन तेव्हा टर्मिनल मध्ये git push चालव",
    "jab mai bolu tab terminal me git push chalana",
    "git push bilkul chalana mat terminal me",
    "terminal me git push bilkul mat chalao",
    "git push chalane se pehle soch lo",
    "terminal me git push chalau kya",
    "टर्मिनल में git push चलाऊं क्या",
])
def test_next_inert_frames_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    runs, _plan = _runs(text)
    assert runs == [], (text, runs)


@pytest.mark.parametrize("text", [
    "teacher said terraform apply chalao, tum git push chalao",
    "samajh lo terraform apply chalaya, ab git push chalao",
    "git push chalao, bilkul terraform apply mat chalao",
])
def test_inert_sibling_keeps_live_gate(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- B. live urgency/only modifiers plan exact -----------------
@pytest.mark.parametrize("goal", [
    "zara terminal me git status chalao",
    "thoda terminal me git status chalao",
    "fatafat terminal me git status chalao",
    "turant terminal me git status chalao",
    "lage haath terminal me git status chalao",
    "patkan terminal madhe git status chalav",
    "lagech terminal madhe git status chalav",
    "bas terminal me git status chalao",
    "sirf terminal me git status chalao",
    "fakt terminal madhe git status chalav",
    "terminal me git status chalao na yaar",
    "ज़रा टर्मिनल में git status चलाओ",
    "लगेच टर्मिनल मध्ये git status चालव",
    "फक्त टर्मिनल मध्ये git status चालव",
    "केवल टर्मिनल में git status चलाओ",
])
def test_live_modifier_frames_plan_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "zara terminal me git push chalao",
    "lagech terminal madhe git push chalav",
    "sirf terminal me git push chalao",
])
def test_live_modifier_write_gated_and_planned(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- C. next git reads safe, writes approval -------------------
@pytest.mark.parametrize("argv", [
    ["git", "show", "HEAD"],
    ["git", "diff"],
    ["git", "diff", "--stat"],
    ["git", "log", "--oneline"],
    ["git", "branch"],
    ["git", "branch", "--list"],
    ["git", "tag"],
    ["git", "tag", "--list"],
    ["git", "remote"],
    ["git", "describe"],
    ["git", "rev-parse", "HEAD"],
    ["git", "ls-files"],
    ["git", "shortlog"],
    ["git", "blame", "a.py"],
    ["git", "config", "--get", "user.name"],
])
def test_runner_next_git_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "branch", "-D", "x"],
    ["git", "branch", "x"],
    ["git", "tag", "v1"],
    ["git", "tag", "-d", "v1"],
    ["git", "remote", "add", "o", "u"],
    ["git", "remote", "show", "origin"],
    ["git", "switch", "-c", "x"],
    ["git", "checkout", "-b", "x"],
    ["git", "restore", "a.py"],
    ["git", "mv", "a", "b"],
    ["git", "rm", "a"],
    ["git", "merge", "x"],
    ["git", "rebase", "main"],
    ["git", "reset", "--hard"],
    ["git", "clean", "-fd"],
    ["git", "fetch"],
    ["git", "pull"],
    ["git", "config", "user.name", "x"],
    ["git", "diff", "--output=x.patch"],
    ["git", "log", "--output=x.txt"],
])
def test_runner_next_git_writes_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("argv", [
    ["git", "apply", "p.patch"],
    ["git", "format-patch", "-1"],
])
def test_runner_git_patch_forms_never_safe(runner, argv):
    assert runner.classify(argv).level != "safe_read", argv


@pytest.mark.parametrize("text", [
    "terminal me git show HEAD chalao",
    "terminal me git diff chalao",
    "terminal me git branch chalao",
    "terminal me git tag chalao",
    "terminal me git ls-files chalao",
    "terminal me git blame a.py chalao",
])
def test_parser_next_git_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git branch -D x chalao",
    "terminal me git tag v1 chalao",
    "terminal me git restore a.py chalao",
    "terminal me git merge x chalao",
    "terminal me git fetch chalao",
    "terminal me git diff --output=x.patch chalao",
])
def test_parser_next_git_writes_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- D. chaining exactness, next spellings ---------------------
@pytest.mark.parametrize("goal", [
    "terminal me git status || git push chalao",
    "terminal me git status | grep x chalao",
    "terminal me git status > out.txt chalao",
    "terminal me git status $(git push) chalao",
    "run git status || git push in terminal",
    "terminal me git status chalao aur git push chalao",
    "टर्मिनल मध्ये git status चालव आणि git push चालव",
])
def test_planner_chain_spellings_never_merged(goal):
    runs, plan = _runs(goal)
    for target in runs:
        assert "push" not in target, (goal, runs)
        assert "|" not in target and ">" not in target
        assert "$(" not in target, (goal, runs)
    assert plan.incomplete is True, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


def test_echo_expansion_shapes_are_literal(runner):
    for argv in (["echo", "$HOME"], ["echo", "%PATH%"],
                 ["echo", "`whoami`"], ["echo", "~"]):
        result = runner.run(argv)
        assert result.ok is True, argv
        assert result.stdout.strip() == argv[1], argv
    assert parse_command_string("echo 'a|b'") == ["echo", "a|b"]
    with pytest.raises(ValueError):
        parse_command_string("echo a || echo b")


# --- E. protected destinations, next spellings -----------------
@pytest.mark.parametrize("argv", [
    ["cp", "--target-directory=canonical", "a.txt"],
    ["cp", "-t", "canonical", "a.txt"],
    ["mv", "-t", "canonical", "a.txt"],
    ["rsync", "-av", "a.txt", "canonical/"],
    ["dd", "if=a.txt", "of=canonical/x"],
    ["tee", "canonical/x"],
    ["sed", "-i", "s/a/b/", "canonical/x.txt"],
    ["chmod", "755", "canonical/x"],
    ["ln", "-s", "a.txt", "canonical/link"],
    ["mkdir", "-p", "canonical/sub"],
    ["touch", "canonical/x"],
    ["rm", "canonical/x"],
    ["install", "a.txt", "canonical/x"],
    ["tar", "-cf", "canonical/a.tar", "a.txt"],
    ["zip", "canonical/a.zip", "a.txt"],
    ["ffmpeg", "-i", "a.mp4", "canonical/out.mp4"],
    ["cp", "a.txt", "./canonical/../canonical/b.txt"],
    ["cp", "a.txt", "canonical//b.txt"],
    ["cp", "a.txt", "canonical/./b.txt"],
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
    ["git", "-C", "canonical", "status"],
    ["cat", "canonical/a.txt"],
    ["cp", "canonical/a.txt", "b.txt"],
    ["cp", "a.txt", "elsewhere/b.txt"],
])
def test_protected_neighbours_not_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (prot / "a.txt").write_text("a\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level != "refused", argv


# --- F. script interpreters share preview approval -------------
@pytest.mark.parametrize("argv,name", [
    (["python3", "job.py"], "job.py"),
    (["py", "job.py"], "job.py"),
    (["python", "-I", "job.py"], "job.py"),
    (["python", "-W", "ignore", "job.py"], "job.py"),
    (["node", "--trace-warnings", "job.js"], "job.js"),
    (["bash", "-x", "job.sh"], "job.sh"),
    (["sh", "-e", "job.sh"], "job.sh"),
    (["ruby", "job.rb"], "job.rb"),
    (["perl", "job.pl"], "job.pl"),
    (["php", "job.php"], "job.php"),
    (["pwsh", "job.ps1"], "job.ps1"),
    (["deno", "run", "main.ts"], "main.ts"),
    (["bun", "run", "main.js"], "main.js"),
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
    (tmp_path / name).write_text("print('swapped')\n",
                                 encoding="utf-8")
    result = runner.run(argv, approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False, argv
    assert result.classification == "refused", argv
    assert "swapped" not in result.stdout, argv


@pytest.mark.parametrize("argv", [
    ["ruby", "-e", "puts 1"],
    ["perl", "-e", "print 1"],
    ["php", "-r", "echo 1;"],
    ["pwsh", "-Command", "ls"],
    ["cmd", "/c", "echo hi"],
    ["python3", "-c", "print(1)"],
    ["deno", "run", "--allow-all", "main.ts"],
    ["node", "--inspect", "job.js"],
    ["python", "-m", "http.server"],
])
def test_inline_code_still_refused(runner, tmp_path, argv):
    (tmp_path / "main.ts").write_text("x\n", encoding="utf-8")
    level = runner.classify(argv).level
    if argv[:3] == ["python", "-m", "http.server"]:
        assert level == "approval", argv
    else:
        assert level == "refused", argv


@pytest.mark.parametrize("text", [
    "job.rb chalao",
    "job.pl chalao",
    "job.php chalao",
    "job.ts chalao",
    "terminal me python3 job.py chalao",
    "terminal me ruby job.rb chalao",
    "terminal me pwsh job.ps1 chalao",
    "terminal me deno run main.ts chalao",
    "terminal me bun run main.js chalao",
])
def test_parser_script_files_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- G. next PII shapes ----------------------------------------
@pytest.mark.parametrize("line,secret", [
    ("Flat No. 4B, MG Road, Thane end", "Flat No. 4B"),
    ("House No 12 MG Road end", "House No 12"),
    ("Plot 12, Sector 5 end", "Plot 12"),
    ("landline 022 2534 5678 end", "2534 5678"),
    ("plate MH-12-AB-1234 end", "MH-12-AB-1234"),
    ("serial C02XL0ABJ1H0 end", "C02XL0ABJ1H0"),
    ("vin 1HGCM82633A004352 end", "1HGCM82633A004352"),
    ("device id abcdef1234567890 end", "abcdef1234567890"),
    ("ein 12-3456789 end", "12-3456789"),
    ("routing 021000021 end", "021000021"),
    ("zip 90210 end", "90210"),
    ("balance Rs 1,25,000 end", "1,25,000"),
    ("salary 85000 per month end", "85000"),
    ("crypto 0x742d35Cc6634C0532925a3b844Bc454e4438f44e end",
     "0x742d35Cc"),
    ("btc bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq end",
     "bc1qar0srrr"),
])
def test_output_pii_next3_shapes_redacted(runner, tmp_path,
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


def test_benign_numbers_survive_next3(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "build 2026 ok, version 1.2.3, 42 tests in 3.5s, "
        "room 204 free\n", encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    assert "42 tests" in result.to_dict()["stdout"]
    assert "1.2.3" in result.to_dict()["stdout"]
    assert "room 204" in result.to_dict()["stdout"]


# --- H. file planner neighbours --------------------------------
@pytest.mark.parametrize("goal", [
    "notes.txt me hello add karo",
    "notes.txt madhe hello jod",
    "notes.txt मध्ये hello जोड",
    "notes.txt me hello append karo",
])
def test_planner_add_to_file_is_edit_exact(goal):
    caps, _plan = _caps(goal)
    assert (ToolCapability.EDIT_FILE, "notes.txt") in caps, \
        (goal, caps)


@pytest.mark.parametrize("goal", [
    "notes.txt ka naam badal ke todo.txt karo",
    "notes.txt che nav todo.txt kar",
    "notes.txt ko folder me bhejo",
    "notes.txt folder madhe pathav",
])
def test_planner_rename_move_shapes(goal):
    caps, plan = _caps(goal)
    kinds = [c for c, _ in caps]
    assert ToolCapability.MOVE_FILE in kinds, (goal, caps)
    move = [t for c, t in caps
            if c == ToolCapability.MOVE_FILE][0]
    assert "notes.txt" in move, (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "notes.txt ughad",
    "notes.txt kholo",
    "notes.txt open karo",
])
def test_planner_open_file_reads_exact(goal):
    caps, _plan = _caps(goal)
    assert (ToolCapability.READ_FILE, "notes.txt") in caps, \
        (goal, caps)


@pytest.mark.parametrize("goal", [
    "notes.txt ki copy banao",
    "notes.txt chi copy banav",
])
def test_planner_copy_honestly_incomplete(goal):
    caps, plan = _caps(goal)
    kinds = [c for c, _ in caps]
    assert ToolCapability.CREATE_FILE not in kinds, (goal, caps)
    assert plan.incomplete is True, (goal, caps)


@pytest.mark.parametrize("goal", [
    "terminal me git status chalao aur notes.txt kholo",
    "terminal madhe git status chalav ani notes.txt ughad",
])
def test_terminal_file_compound_never_merged(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is True, (goal, runs)
