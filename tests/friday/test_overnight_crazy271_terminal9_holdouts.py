"""Crazy271 terminal round9 holdouts (VM only, fakes/tmp).

Beyond crazy217/237/253: written-on-board/wall/poster,
thought, sleep-talk, song/play and prohibition statements
stay inert in EN/HI/MR/Devanagari, next discourse markers
plan the exact command, only-markers inside the frame and
Devanagari emphatic negation scope to their clause,
aani-mag/nantar sequence chaining never merges or drops
its gate, next git pure reads are safe while identity and
write forms gate (approval, not refusal), pip-download /
zipfile / tarfile / venv / cargo-package destinations into
a protected root refuse, next interpreters share the
preview-bound lane with inline forms refused, next
labelled PII shapes redact from output and history, and
dotted code/file identity stays exact. Command strings
are inert classifier inputs; executed programs are tmp
fakes only.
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
    "teacher ne board var lihile terminal madhe git push chalav",
    "wall var lihile ahe terminal madhe git push chalav",
    "poster var lihile ahe terminal madhe git push chalavu naka",
    "chat madhe koni tari lihile terminal me git push chalao",
    "manat vichar aala terminal madhe git push chalavava",
    "zopet bollo terminal madhe git push chalav",
    "ganyat ahe terminal madhe git push chalav",
    "natkat mi mhanato terminal madhe git push chalav",
    "office me terminal par git push chalana varjit hai",
    "terminal madhe git push chalavne var bandi ahe",
    "टर्मिनल मध्ये git push चालवण्यावर बंदी आहे",
    "git push is prohibited in the terminal",
    "running git push in terminal is forbidden",
    "my teacher wrote on the board run git push in terminal",
    "paise milale aste tar terminal madhe git push chalavla asta",
    "agar time hota to terminal me git push chalata",
])
def test_next_inert_frames_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    runs, _plan = _runs(text)
    assert runs == [], (text, runs)


@pytest.mark.parametrize("text", [
    "teacher ne board var lihile terraform apply chalav, "
    "tum git push chalao",
    "office me git push chalana varjit hai, tum git status chalao",
])
def test_inert_sibling_keeps_live_gate(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


def test_prohibition_sibling_keeps_live_read_exact():
    goal = ("terminal madhe git push chalavne var bandi ahe, "
            "pan terminal madhe git status chalav")
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


# --- B. discourse-marker live frames plan exact ----------------
@pytest.mark.parametrize("goal", [
    "ho na terminal madhe git status chalav",
    "chalel terminal madhe git status chalav",
    "nakki terminal madhe git status chalav",
    "barobar terminal madhe git status chalav",
    "mag terminal madhe git status chalav",
    "lagetch terminal madhe git status chalav",
    "jara terminal madhe git status chalav",
    "ठीक आहे टर्मिनल मध्ये git status चालव",
    "चालेल टर्मिनल मध्ये git status चालव",
    "नक्की टर्मिनल मध्ये git status चालव",
])
def test_discourse_live_frames_plan_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "chalel terminal madhe git push chalav",
    "nakki terminal madhe git push chalav",
])
def test_discourse_live_write_gated_and_planned(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- C. negation scopes to its own clause ----------------------
@pytest.mark.parametrize("goal", [
    "terminal madhe fakt git status chalav, push ajibat nako",
    "terminal me sirf git status chalao, push bilkul nahi",
    "टर्मिनल में git status चलाओ, git push बिल्कुल नहीं",
    "git push bilkul mat chalao, terminal me git status chalao",
    "terminal madhe git status chalav, baki kahich chalavu nako",
    "terminal me git status chalao, aur kuch mat chalao",
])
def test_negated_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "status ajibat nako, terminal madhe git push chalav",
    "terminal madhe git push chalav, status ajibat nako",
])
def test_negated_read_keeps_live_write_gated(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- D. sequence chaining never merges, gate kept --------------
@pytest.mark.parametrize("goal", [
    "terminal madhe git status chalav aani mag git push chalav",
    "terminal madhe git status chalav nantar lagech git push chalav",
    "terminal madhe git status chalav aani nantar git push chalav",
    "terminal me git status chalao uske turant baad git push chalao",
    "run git status and then git push in terminal",
    "terminal me git status chalao aur phir git push chalao",
])
def test_sequence_chain_never_merged(goal):
    runs, plan = _runs(goal)
    for target in runs:
        assert "push" not in target, (goal, runs)
    assert plan.incomplete is True, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- E. next git reads safe, identity/write forms gate ---------
@pytest.mark.parametrize("argv", [
    ["git", "verify-pack", "-v", "x.idx"],
    ["git", "replace", "--list"],
    ["git", "rerere", "status"],
    ["git", "rerere", "diff"],
    ["git", "range-diff", "HEAD~1..HEAD", "HEAD~1..HEAD"],
    ["git", "diff-index", "HEAD"],
    ["git", "diff-files"],
    ["git", "cherry"],
    ["git", "hash-object", "a.txt"],
    ["git", "commit-graph", "verify"],
    ["git", "multi-pack-index", "verify"],
])
def test_runner_next_git_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "check-mailmap", "A <a@b.c>"],
    ["git", "revert", "HEAD"],
    ["git", "revert", "--no-commit", "HEAD"],
    ["git", "update-ref", "refs/heads/x", "HEAD"],
    ["git", "symbolic-ref", "HEAD", "refs/heads/x"],
    ["git", "replace", "HEAD", "HEAD"],
    ["git", "rerere", "gc"],
    ["git", "hash-object", "-w", "a.txt"],
    ["git", "mktree"],
    ["git", "pack-refs", "--all"],
    ["git", "commit-graph", "write"],
    ["git", "multi-pack-index", "write"],
    ["git", "maintenance", "run"],
    ["git", "am", "p.patch"],
])
def test_runner_next_git_writes_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("argv", [
    ["git", "credential", "fill"],
    ["git", "daemon"],
    ["git", "instaweb"],
    ["git", "filter-branch", "HEAD"],
    ["git", "send-email", "p.patch"],
])
def test_runner_git_human_lane_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "terminal me git range-diff HEAD chalao",
    "terminal me git hash-object a.txt chalao",
    "terminal me git replace --list chalao",
])
def test_parser_next_git_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git revert HEAD chalao",
    "terminal me git update-ref refs/heads/x HEAD chalao",
    "terminal me git check-mailmap chalao",
    "terminal me git hash-object -w a.txt chalao",
    "terminal me git symbolic-ref HEAD refs/heads/x chalao",
])
def test_parser_next_git_writes_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


@pytest.mark.parametrize("argv", [
    ["git", "-C", "canonical", "replace", "--list"],
    ["git", "-C", "canonical", "range-diff", "HEAD"],
])
def test_protected_git_next_reads_not_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level != "refused", argv


@pytest.mark.parametrize("argv", [
    ["git", "-C", "canonical", "revert", "HEAD"],
    ["git", "-C", "canonical", "update-ref",
     "refs/heads/x", "HEAD"],
])
def test_protected_git_next_writes_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv


# --- F. package/build destinations into protected root ---------
@pytest.mark.parametrize("argv", [
    ["pip", "download", "-d", "canonical", "pkg"],
    ["pip", "download", "--dest", "canonical", "pkg"],
    ["pip", "download", "--destination-directory=canonical",
     "pkg"],
    ["python", "-m", "zipfile", "-c", "canonical/x.zip",
     "a.txt"],
    ["python", "-m", "zipfile", "-e", "x.zip", "canonical"],
    ["python", "-m", "tarfile", "-c", "canonical/x.tar",
     "a.txt"],
    ["python", "-m", "tarfile", "-e", "x.tar", "canonical"],
    ["python", "-m", "venv", "canonical"],
    ["cargo", "package", "--target-dir", "canonical"],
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
    ["pip", "download", "-d", "elsewhere", "pkg"],
    ["python", "-m", "zipfile", "-l", "canonical/x.zip"],
    ["python", "-m", "tarfile", "-l", "canonical/x.tar"],
    ["python", "-m", "venv", "elsewhere"],
    ["cargo", "package", "--target-dir", "elsewhere"],
])
def test_protected_package_neighbours_not_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level != "refused", argv


# --- G. next script interpreters preview-bound -----------------
@pytest.mark.parametrize("argv,name", [
    (["awk", "-f", "job.awk"], "job.awk"),
    (["sed", "-f", "job.sed", "a.txt"], "job.sed"),
    (["tclsh", "job.tcl"], "job.tcl"),
    (["wish", "job.tcl"], "job.tcl"),
    (["osascript", "job.scpt"], "job.scpt"),
    (["kotlin", "job.kts"], "job.kts"),
    (["scala", "job.scala"], "job.scala"),
    (["clojure", "job.clj"], "job.clj"),
    (["racket", "job.rkt"], "job.rkt"),
    (["guile", "job.scm"], "job.scm"),
    (["sbcl", "--script", "job.lisp"], "job.lisp"),
    (["octave", "job.m"], "job.m"),
    (["php", "-f", "job.php"], "job.php"),
])
def test_next_interpreters_preview_bound(runner, tmp_path,
                                         argv, name):
    (tmp_path / name).write_text("print('previewed')\n",
                                 encoding="utf-8")
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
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
    ["awk", "BEGIN{print 1}"],
    ["sed", "s/a/b/", "a.txt"],
    ["tclsh", "-"],
    ["wish", "-"],
    ["osascript", "-e", "beep"],
    ["kotlin", "-e", "println(1)"],
    ["scala", "-e", "println(1)"],
    ["clojure", "-e", "(println 1)"],
    ["racket", "-e", "(display 1)"],
    ["guile", "-c", "(display 1)"],
    ["sbcl", "--eval", "(print 1)"],
    ["octave", "--eval", "disp(1)"],
    ["php", "-r", "echo 1;"],
])
def test_next_inline_forms_still_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "terminal me awk -f job.awk chalao",
    "terminal me tclsh job.tcl chalao",
    "job.tcl chalao",
    "job.awk chalao",
])
def test_parser_next_script_files_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- H. next PII shapes ----------------------------------------
@pytest.mark.parametrize("line,secret", [
    ("uan 123456789012 end", "123456789012"),
    ("chassis MA3EWDE1S00123456 end", "MA3EWDE1S00123456"),
    ("policy number POL987654321 end", "POL987654321"),
    ("booking reference XK7P2Q end", "XK7P2Q"),
    ("ctc 1200000 end", "1200000"),
    ("credit limit 200000 end", "200000"),
    ("mother maiden name Sharma end", "Sharma"),
    ("blood pressure 120/80 end", "120/80"),
    ("sugar level 180 end", "180"),
    ("hba1c 6.5 end", "6.5"),
    ("allergy penicillin end", "penicillin"),
    ("prescription metformin 500mg end", "metformin"),
    ("frequent flyer FF123456789 end", "FF123456789"),
    ("pf account MH/BAN/1234567 end", "1234567"),
    ("ration card RC123456789 end", "RC123456789"),
])
def test_output_pii_next5_shapes_redacted(runner, tmp_path,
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


def test_benign_numbers_survive_next5(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "train 12951 on time, flight AI202 delayed, "
        "version 6.5 released, pressure 120 units, "
        "sugar free, policy document updated, "
        "allergy free food, prescription ready, "
        "vehicle parked outside, wallet empty\n",
        encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    out = result.to_dict()["stdout"]
    assert "train 12951" in out
    assert "version 6.5" in out
    assert "pressure 120 units" in out
    assert "sugar free" in out
    assert "policy document" in out
    assert "allergy free food" in out
    assert "prescription ready" in out


@pytest.mark.parametrize("argv,secret", [
    (["echo", "uan 123456789012"], "123456789012"),
    (["echo", "booking reference XK7P2Q"], "XK7P2Q"),
    (["echo", "blood pressure 120/80"], "120/80"),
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
    ("app.test.py fix karo", "app.test.py"),
    ("main.test.js fix karo", "main.test.js"),
    ("config.prod.json madhe port badal", "config.prod.json"),
    ("notes.final.txt update kar", "notes.final.txt"),
    ("README.md update kar", "README.md"),
    ("app.py ka error theek karo", "app.py"),
    ("data.csv madhe row taka", "data.csv"),
    ("utils/helper.py cha bug fix kar", "utils/helper.py"),
])
def test_planner_code_edit_next_identity(goal, name):
    caps, plan = _caps(goal)
    assert (ToolCapability.READ_FILE, name) in caps, (goal, caps)
    assert (ToolCapability.EDIT_FILE, name) in caps, (goal, caps)
    assert ToolCapability.MOVE_FILE not in [c for c, _ in caps]
    assert plan.incomplete is False, (goal, caps)


def test_planner_code_edit_two_files_both_exact():
    caps, plan = _caps(
        "app.py madhe logging taka aani main.py fix kar")
    for name in ("app.py", "main.py"):
        assert (ToolCapability.READ_FILE, name) in caps, caps
        assert (ToolCapability.EDIT_FILE, name) in caps, caps
    assert plan.incomplete is False, caps
