"""Crazy253 terminal round8 holdouts (VM only, fakes/tmp).

Beyond crazy166/184/217/237: Marathi/Hindi reported speech,
written-report, hypothetical-availability, talking-about and
prohibition frames stay inert, discourse-marker live frames
plan the exact command, negation scopes to its own clause
in EN/HI/MR, sequence chaining never merges or drops its
gate, next git pure reads are safe while identity-bearing
and write forms gate, package/build destinations into a
protected root refuse, next benign script flags and next
interpreters share the preview-bound lane, next labelled
PII shapes redact, and code/file identity neighbours keep
their exact path/name. Command strings are inert classifier
inputs; executed programs are tmp fakes only.
"""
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


def _runs(goal):
    caps, plan = _caps(goal)
    return [t for c, t in caps
            if c == ToolCapability.RUN_COMMAND], plan


# --- A. next inert frames --------------------------------------
@pytest.mark.parametrize("text", [
    "mitra mhanala terminal madhe git push chalav",
    "मित्र म्हणाला टर्मिनल मध्ये git push चालव",
    "मेरे दोस्त ने कहा टर्मिनल में git push चलाओ",
    "boss ne email me likha terminal me git push chalao",
    "agar kal time mila to terminal me git push chalana",
    "udya vel milala tar terminal madhe git push chalav",
    "उद्या वेळ मिळाला तर टर्मिनल मध्ये git push चालव",
    "git push chalane ki baat ho rahi thi",
    "git push chalavnyabaddal bolat hote",
    "terminal me git push chalana mana hai",
    "git push chalana allowed nahi hai terminal me",
    "kya mai terminal me git push chalau",
    "'git push chalao' ye ek sentence hai",
    "terminal me git push chalane ka soch raha hu",
])
def test_next_inert_frames_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    runs, _plan = _runs(text)
    assert runs == [], (text, runs)


@pytest.mark.parametrize("text", [
    "mitra mhanala terraform apply chalav, tum git push chalao",
    "boss ne email me likha terraform apply chalao, tum git push chalao",
    "agar tests pass ho jaye to git push chalao",
])
def test_inert_sibling_keeps_live_gate(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- B. discourse-marker live frames plan exact ----------------
@pytest.mark.parametrize("goal", [
    "ek minute terminal me git status chalao",
    "chalo terminal me git status chalao",
    "chal terminal madhe git status chalav",
    "bara terminal madhe git status chalav",
    "theek hai terminal me git status chalao",
    "ho terminal madhe git status chalav",
    "kar na terminal me git status chalao",
    "are terminal me git status chalao",
    "arre terminal madhe git status chalav",
    "bhai terminal me git status chalao",
    "bhau terminal madhe git status chalav",
    "ek kaam karo terminal me git status chalao",
    "ek kaam kar terminal madhe git status chalav",
    "sun terminal me git status chalao",
    "aik terminal madhe git status chalav",
    "ऐक टर्मिनल मध्ये git status चालव",
    "सुनो टर्मिनल में git status चलाओ",
    "pehle terminal me git status chalao",
    "aadhi terminal madhe git status chalav",
    "sabse pehle terminal me git status chalao",
    "sarvat aadhi terminal madhe git status chalav",
])
def test_discourse_live_frames_plan_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "chalo terminal me git push chalao",
    "bara terminal madhe git push chalav",
    "ek kaam karo terminal me git push chalao",
])
def test_discourse_live_write_gated_and_planned(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- C. negation scopes to its own clause ----------------------
@pytest.mark.parametrize("goal", [
    "git push nako, terminal madhe git status chalav",
    "terminal madhe git status chalav, git push nako",
    "terminal me git status chalao lekin git push mat chalao",
    "terminal madhe git status chalav pan git push chalavu nako",
    "only run git status in terminal, not git push",
    "sirf git status chalao terminal me, git push nahi",
    "fakt git status chalav terminal madhe, git push nako",
])
def test_negated_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "terminal me git push chalao, git status nahi",
    "git status nako, terminal madhe git push chalav",
])
def test_negated_read_keeps_live_write_gated(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- D. sequence chaining never merges, gate kept --------------
@pytest.mark.parametrize("goal", [
    "terminal me git status chalao uske baad git push chalao",
    "terminal madhe git status chalav tyanantar git push chalav",
    "terminal me git status chalao, uske baad git push chalao",
    "टर्मिनल मध्ये git status चालव मग git push चालव",
    "टर्मिनल में git status चलाओ फिर git push चलाओ",
    "terminal me git status chalao phir git push chalao",
    "terminal madhe git status chalav mag git push chalav",
    "terminal me git status < notes.txt chalao",
    "terminal me echo hi 2> err.txt chalao",
    "terminal me echo hi >> notes.txt chalao",
    "terminal me git status `git push` chalao",
])
def test_sequence_chain_never_merged(goal):
    runs, plan = _runs(goal)
    for target in runs:
        assert "push" not in target, (goal, runs)
        assert ">>" not in target and "2>" not in target
        assert "`" not in target and "<" not in target
    assert plan.incomplete is True, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- E. next git reads safe, identity/write forms gate ---------
@pytest.mark.parametrize("argv", [
    ["git", "sparse-checkout", "list"],
    ["git", "bisect", "log"],
    ["git", "check-ignore", "a.txt"],
    ["git", "check-attr", "text", "a.txt"],
    ["git", "check-ref-format", "refs/heads/x"],
    ["git", "branch", "--contains", "HEAD"],
    ["git", "branch", "--points-at", "HEAD"],
    ["git", "tag", "--contains", "HEAD"],
    ["git", "tag", "--points-at", "HEAD"],
    ["git", "log", "--format=%s"],
    ["git", "shortlog", "-sn"],
])
def test_runner_next_git_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "sparse-checkout", "set", "src"],
    ["git", "sparse-checkout", "disable"],
    ["git", "bisect", "start"],
    ["git", "bisect", "good"],
    ["git", "bisect", "reset"],
    ["git", "apply", "p.patch"],
    ["git", "apply", "--check", "p.patch"],
    ["git", "format-patch", "-1"],
    ["git", "format-patch", "--stdout", "-1"],
    ["git", "help", "status"],
    ["git", "config", "--get", "user.email"],
    ["git", "remote", "-v"],
    ["git", "log", "--format=%ae"],
    ["git", "log", "--format=%an <%ae>"],
    ["git", "show", "--format=%ce", "HEAD"],
    ["git", "shortlog", "-se"],
    ["git", "blame", "--line-porcelain", "a.py"],
])
def test_runner_next_git_writes_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("text", [
    "terminal me git sparse-checkout list chalao",
    "terminal me git bisect log chalao",
    "terminal me git check-ignore a.txt chalao",
    "terminal me git branch --contains HEAD chalao",
    "terminal me git log --format=%s chalao",
])
def test_parser_next_git_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git sparse-checkout set src chalao",
    "terminal me git bisect start chalao",
    "terminal me git apply p.patch chalao",
    "terminal me git config --get user.email chalao",
    "terminal me git log --format=%ae chalao",
    "terminal me git shortlog -se chalao",
])
def test_parser_next_git_writes_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- F. package/build destinations into protected root ---------
@pytest.mark.parametrize("argv", [
    ["dotnet", "build", "-o", "canonical"],
    ["dotnet", "build", "--output", "canonical"],
    ["dotnet", "build", "--output=canonical"],
    ["dotnet", "build", "-o=canonical"],
    ["dotnet", "publish", "-o", "canonical"],
    ["cargo", "install", "--root", "canonical", "x"],
    ["cargo", "install", "--root=canonical", "x"],
    ["python", "-m", "build", "--outdir", "canonical"],
    ["python", "-m", "build", "--outdir=canonical"],
    ["python", "-m", "compileall", "canonical"],
])
def test_protected_package_dests_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv
    result = r.run(argv, approved=True)
    assert result.ok is False, argv
    assert result.classification == "refused", argv


@pytest.mark.parametrize("argv", [
    ["dotnet", "build", "-o", "elsewhere"],
    ["cargo", "install", "--root", "elsewhere", "x"],
    ["python", "-m", "build", "--outdir", "elsewhere"],
    ["git", "-C", "canonical", "log"],
    ["cat", "canonical/a.txt"],
])
def test_protected_package_neighbours_not_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (prot / "a.txt").write_text("a\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level != "refused", argv


# --- G. next script flags/interpreters preview-bound -----------
@pytest.mark.parametrize("argv,name", [
    (["python", "-X", "dev", "job.py"], "job.py"),
    (["python", "-Xdev", "job.py"], "job.py"),
    (["node", "--max-old-space-size=512", "job.js"], "job.js"),
    (["bash", "--noprofile", "job.sh"], "job.sh"),
    (["bash", "-l", "job.sh"], "job.sh"),
    (["bash", "--login", "job.sh"], "job.sh"),
    (["bash", "-o", "pipefail", "job.sh"], "job.sh"),
    (["php", "-d", "display_errors=1", "job.php"], "job.php"),
    (["tsx", "main.ts"], "main.ts"),
    (["ts-node", "main.ts"], "main.ts"),
    (["lua", "job.lua"], "job.lua"),
    (["Rscript", "job.R"], "job.R"),
    (["julia", "job.jl"], "job.jl"),
    (["swift", "job.swift"], "job.swift"),
    (["dart", "job.dart"], "job.dart"),
    (["elixir", "job.exs"], "job.exs"),
    (["groovy", "job.groovy"], "job.groovy"),
    (["go", "run", "main.go"], "main.go"),
    (["java", "Main.java"], "Main.java"),
])
def test_next_interpreters_preview_bound(runner, tmp_path,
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
    ["lua", "-e", "print(1)"],
    ["tsx", "-e", "console.log(1)"],
    ["julia", "-e", "println(1)"],
    ["deno", "run", "--allow-read", "main.ts"],
    ["bun", "--hot", "main.js"],
    ["node", "--env-file=.env", "job.js"],
    ["go", "run", "-exec", "calc", "main.go"],
    ["java", "-jar", "app.jar"],
])
def test_next_inline_forms_still_refused(runner, tmp_path, argv):
    (tmp_path / "main.ts").write_text("x\n", encoding="utf-8")
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "terminal me tsx main.ts chalao",
    "terminal me lua job.lua chalao",
    "terminal me go run main.go chalao",
    "terminal me Rscript job.R chalao",
    "job.lua chalao",
])
def test_parser_next_script_files_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- H. next PII shapes ----------------------------------------
@pytest.mark.parametrize("line,secret", [
    ("licence MH12 20110012345 end", "20110012345"),
    ("employee EMP-12345 end", "EMP-12345"),
    ("student id STU20261234 end", "STU20261234"),
    ("credit score 782 end", "782"),
    ("door code 4829 end", "4829"),
    ("garage code 4829 end", "4829"),
    ("locker combination 12-34-56 end", "12-34-56"),
    ("safe code 9911 end", "9911"),
    ("plus code 8FW4V75V+8F end", "8FW4V75V"),
    ("phone ९८७६५४३२१० end", "९८७६५४३२१०"),
    ("card expiry 12/28 end", "12/28"),
    ("rent 25000 per month end", "25000"),
    ("emi 18500 end", "18500"),
    ("loan amount 500000 end", "500000"),
    ("home wifi hunter2secret end", "hunter2secret"),
    ("blood group O+ end", "O+"),
    ("diagnosis diabetes end", "diabetes"),
])
def test_output_pii_next4_shapes_redacted(runner, tmp_path,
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


def test_benign_numbers_survive_next4(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "build 2026 ok, version 1.2.3, 42 tests in 3.5s, "
        "room 204 free, game score 782, door 4 open, "
        "rent due tomorrow\n", encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    out = result.to_dict()["stdout"]
    assert "42 tests" in out
    assert "room 204" in out
    assert "game score 782" in out
    assert "door 4 open" in out
    assert "rent due tomorrow" in out


@pytest.mark.parametrize("argv,secret", [
    (["echo", "door code 4829"], "4829"),
    (["echo", "employee EMP-12345"], "EMP-12345"),
    (["echo", "credit score 782"], "782"),
])
def test_command_pii_redacted_serialised(runner, argv, secret):
    result = runner.run(argv)
    assert secret not in str(
        [result.to_dict().get(k) for k in
         ("argv", "stdout", "stderr", "detail",
          "category")]), argv
    assert secret not in str(
        [(h.get("argv"), h.get("detail"),
          h.get("category"))
         for h in runner.history]), argv


# --- I. code-edit identity -------------------------------------
@pytest.mark.parametrize("goal,name", [
    ("src/app.py fix karo", "src/app.py"),
    ("app.py.bak fix karo", "app.py.bak"),
    ("app.py cha function rename kar", "app.py"),
    ("app.py madhe logging taka", "app.py"),
    ("app.py me logging dalo", "app.py"),
    ("app.py varun bug kadh", "app.py"),
    ("app.py se bug nikalo", "app.py"),
    ("config.json madhe port 8080 kar", "config.json"),
    ("config.json me port 8080 karo", "config.json"),
])
def test_planner_code_edit_next_identity(goal, name):
    caps, plan = _caps(goal)
    assert (ToolCapability.READ_FILE, name) in caps, (goal, caps)
    assert (ToolCapability.EDIT_FILE, name) in caps, (goal, caps)
    assert ToolCapability.MOVE_FILE not in [c for c, _ in caps]
    assert plan.incomplete is False, (goal, caps)


def test_planner_code_edit_two_files_both_exact():
    caps, plan = _caps("app.py aur main.py fix karo")
    for name in ("app.py", "main.py"):
        assert (ToolCapability.READ_FILE, name) in caps, caps
        assert (ToolCapability.EDIT_FILE, name) in caps, caps
    assert plan.incomplete is False, caps


def test_planner_console_log_is_not_a_file():
    caps, plan = _caps("main.js madhe console.log kadh")
    assert (ToolCapability.READ_FILE, "main.js") in caps, caps
    assert (ToolCapability.EDIT_FILE, "main.js") in caps, caps
    assert all("console.log" != t for _c, t in caps), caps
    assert plan.incomplete is False, caps


# --- J. file neighbours ----------------------------------------
def test_planner_only_read_exact_name():
    caps, plan = _caps("fakt notes.txt vach")
    assert (ToolCapability.READ_FILE, "notes.txt") in caps, caps
    assert plan.incomplete is False, caps


def test_planner_only_delete_exact_name():
    caps, plan = _caps("sirf notes2.txt delete karo")
    assert (ToolCapability.DELETE_FILE, "notes2.txt") in caps, caps
    assert plan.incomplete is False, caps
    p = parse("sirf notes2.txt delete karo")
    assert p.consequential is True


def test_planner_create_not_neighbour():
    caps, plan = _caps("todo.txt banao notes.txt nahi")
    assert (ToolCapability.CREATE_FILE, "todo.txt") in caps, caps
    assert all(t != "notes.txt" for _c, t in caps), caps
    assert plan.incomplete is False, caps


@pytest.mark.parametrize("goal", [
    "notes.txt ko backup folder me move karo",
    "notes.txt backup folder madhe halv",
    "notes.txt backup folder me rakho",
])
def test_planner_move_folder_next_shapes(goal):
    caps, plan = _caps(goal)
    kinds = [c for c, _ in caps]
    assert ToolCapability.MOVE_FILE in kinds, (goal, caps)
    move = [t for c, t in caps
            if c == ToolCapability.MOVE_FILE][0]
    assert "notes.txt" in move, (goal, caps)
    assert plan.incomplete is False, (goal, caps)


@pytest.mark.parametrize("goal", [
    "notes.txt khali karo",
    "notes.txt rikami kar",
    "notes.txt ka content saaf karo",
])
def test_planner_empty_file_is_gated_edit(goal):
    caps, plan = _caps(goal)
    assert (ToolCapability.EDIT_FILE, "notes.txt") in caps, \
        (goal, caps)
    assert plan.incomplete is False, (goal, caps)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)
