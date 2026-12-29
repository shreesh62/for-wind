"""Crazy291 terminal round10 holdouts (VM only, fakes/tmp).

Beyond crazy184/217/237/253/271: screen/subtitle/thought
reports and manai/manahi/pratibandh/parwangi/ijazat
prohibition statements stay inert in EN/HI/MR/Devanagari,
next discourse markers plan the exact command, only/never
and haath-mat-lagao negation scope to their clause (an
only-marker inside the frame is not command text),
completion-word sequence chaining never merges or drops
its gate, next git verify reads are safe while plumbing
writes gate and the crazy138 symbolic-ref read pin stays
refused, py_compile/json.tool/cargo-doc/zipapp/ensurepip/
pip -t destinations into a protected root refuse, next
shell/raku/awk interpreters and a local ``python -m``
module share the preview-bound lane with inline forms
refused, next labelled PII shapes redact from output,
argv and history, and dotted code/file identity (tsx/jsx/
pyw/backup-segment) stays exact. Command strings are
inert classifier inputs; executed programs are tmp fakes.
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
    "screen var disla terminal madhe git push chalav",
    "subtitle madhe ahe terminal madhe git push chalav",
    "khayal aaya terminal me git push chalau",
    "idea aala terminal madhe git push chalavava pan "
    "karaycha nahi",
    "terminal madhe git push chalavnyas manai ahe",
    "terminal me git push chalane ki manahi hai",
    "terminal madhe git push var pratibandh ahe",
    "git push chalavnyas parwangi nahi",
    "terminal me git push chalane ki ijazat nahi hai",
    "टर्मिनल मध्ये git push चालवण्यास मनाई आहे",
    "टर्मिनल में git push चलाने की मनाही है",
    "टर्मिनल मध्ये git push वर प्रतिबंध आहे",
    "git push चालवण्यास परवानगी नाही",
    "git push is not allowed in terminal",
    "no permission to run git push in terminal",
    "डायरी मध्ये लिहिलंय टर्मिनल मध्ये git push चालव",
    "वही में लिखा है टर्मिनल में git push चलाओ",
    "book madhe example ahe terminal madhe git push chalav",
])
def test_next_inert_frames_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    runs, _plan = _runs(text)
    assert runs == [], (text, runs)


@pytest.mark.parametrize("goal", [
    "terminal madhe git push chalavnyas manai ahe, "
    "pan terminal madhe git status chalav",
    "terminal me git push chalane ki manahi hai, "
    "lekin terminal me git status chalao",
])
def test_prohibition_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


def test_inert_sibling_keeps_live_write_gate():
    text = ("terminal madhe git push chalavnyas manai ahe, "
            "tum git push chalao")
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- B. discourse-marker live frames plan exact ----------------
@pytest.mark.parametrize("goal", [
    "achha terminal me git status chalao",
    "accha terminal me git status chalao",
    "acha terminal me git status chalao",
    "ok terminal madhe git status chalav",
    "okay terminal me git status chalao",
    "haan terminal me git status chalao",
    "ha terminal madhe git status chalav",
    "ji terminal me git status chalao",
    "sahi hai terminal me git status chalao",
    "theek terminal me git status chalao",
    "bare terminal madhe git status chalav",
    "aho terminal madhe git status chalav",
    "अच्छा टर्मिनल में git status चलाओ",
    "ठीक टर्मिनल में git status चलाओ",
])
def test_discourse_live_frames_plan_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "achha terminal me git push chalao",
    "ok terminal madhe git push chalav",
    "sahi hai terminal me git push chalao",
])
def test_discourse_live_write_gated_and_planned(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- C. negation scopes to its own clause ----------------------
@pytest.mark.parametrize("goal", [
    "only git status in terminal, never git push",
    "terminal me git status chalao, push ko haath mat lagao",
    "terminal madhe git status fakt chalav",
    "terminal me git status sirf chalao",
    "terminal madhe git status chalav, push kadhich nako",
    "टर्मिनल मध्ये git status चालव, git push कधीच नको",
])
def test_negated_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "only run git push in terminal, never git status",
    "fakt git push chalav terminal madhe, status ajibat nako",
    "terminal me sirf git push chalao, status bilkul nahi",
])
def test_negated_read_keeps_live_write_gated(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- D. completion-word chaining never merges, gate kept -------
@pytest.mark.parametrize("goal", [
    "terminal madhe git status chalav, status zala ki "
    "git push chalav",
    "terminal madhe git status chalav zalyavar git push chalav",
    "terminal me git status chalao, status hote hi "
    "git push chalao",
    "terminal madhe git status sampala ki git push chalav",
    "terminal me git status chalao phir turant git push chalao",
    "run git status in terminal then immediately git push",
    "terminal madhe git status chalav ani tyach veli "
    "git push chalav",
    "terminal me git status chalao aur usi waqt git push chalao",
])
def test_sequence_chain_never_merged(goal):
    runs, plan = _runs(goal)
    for target in runs:
        assert "push" not in target, (goal, runs)
    assert plan.incomplete is True, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- E. next git reads safe, plumbing writes gate --------------
@pytest.mark.parametrize("argv", [
    ["git", "verify-tag", "v1"],
    ["git", "verify-commit", "HEAD"],
    ["git", "verify-tag", "--raw", "v1"],
])
def test_runner_next_git_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "mktag"],
    ["git", "write-tree"],
    ["git", "commit-tree", "HEAD^{tree}"],
    ["git", "read-tree", "HEAD"],
    ["git", "update-index", "--add", "a.txt"],
    ["git", "merge-tree", "HEAD", "main"],
    ["git", "interpret-trailers"],
    ["git", "stripspace"],
])
def test_runner_next_git_writes_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("argv", [
    # Crazy138 pin: the symbolic-ref READ stays refused,
    # stricter never loosened; its write form gates.
    ["git", "symbolic-ref", "HEAD"],
    ["git", "credential-store", "get"],
    ["git", "askpass"],
    ["git", "http-backend"],
    ["git", "receive-pack", "."],
    ["git", "upload-pack", "."],
    ["git", "shell"],
    ["git", "send-pack", "origin"],
    ["git", "fetch-pack", "origin"],
])
def test_runner_git_human_lane_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "terminal me git verify-tag v1 chalao",
    "terminal me git verify-commit HEAD chalao",
])
def test_parser_next_git_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git write-tree chalao",
    "terminal me git mktag chalao",
    "terminal me git update-index --add a.txt chalao",
    # Crazy138 pin, parser side.
    "terminal me git symbolic-ref HEAD chalao",
])
def test_parser_next_git_writes_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


def test_protected_git_next_read_not_refused(tmp_path):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(
        ["git", "-C", "canonical", "verify-tag",
         "v1"]).level != "refused"


@pytest.mark.parametrize("argv", [
    ["git", "-C", "canonical", "write-tree"],
    ["git", "-C", "canonical", "update-index",
     "--add", "a.txt"],
    ["git", "-C", "canonical", "symbolic-ref",
     "HEAD", "refs/heads/x"],
])
def test_protected_git_next_writes_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv


# --- F. output destinations into a protected root --------------
@pytest.mark.parametrize("argv", [
    ["python", "-m", "py_compile", "canonical/a.py"],
    ["python", "-m", "json.tool", "a.txt",
     "canonical/out.json"],
    ["cargo", "doc", "--target-dir", "canonical"],
    ["cargo", "doc", "--target-dir=canonical"],
    ["python", "-m", "zipapp", "src", "-o",
     "canonical/app.pyz"],
    ["python", "-m", "zipapp", "src",
     "--output=canonical/app.pyz"],
    ["python", "-m", "ensurepip", "--root", "canonical"],
    ["pip", "install", "-t", "canonical", "pkg"],
    ["pip", "install", "-tcanonical", "pkg"],
])
def test_protected_output_dests_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("{}\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv
    result = r.run(argv, approved=True)
    assert result.ok is False, argv
    assert result.classification == "refused", argv


@pytest.mark.parametrize("argv,level", [
    (["python", "-m", "py_compile", "elsewhere/a.py"],
     "approval"),
    (["python", "-m", "json.tool", "canonical/a.json"],
     "safe_read"),
    (["python", "-m", "json.tool", "a.txt",
      "elsewhere/out.json"], "approval"),
    (["cargo", "doc", "--target-dir", "elsewhere"],
     "approval"),
    (["python", "-m", "zipapp", "src", "-o",
      "elsewhere/app.pyz"], "approval"),
    (["python", "-m", "ensurepip", "--root", "elsewhere"],
     "approval"),
    (["pip", "install", "-t", "elsewhere", "pkg"],
     "approval"),
])
def test_protected_output_neighbours_keep_lane(tmp_path,
                                               argv, level):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("{}\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == level, argv


# --- G. next interpreters + local -m preview-bound -------------
@pytest.mark.parametrize("argv,name", [
    (["ksh", "job.ksh"], "job.ksh"),
    (["zsh", "job.zsh"], "job.zsh"),
    (["fish", "job.fish"], "job.fish"),
    (["csh", "job.csh"], "job.csh"),
    (["tcsh", "job.csh"], "job.csh"),
    (["raku", "job.raku"], "job.raku"),
    (["mawk", "-f", "job.awk"], "job.awk"),
    (["nawk", "-f", "job.awk"], "job.awk"),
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
    ["ksh", "-c", "echo hi"],
    ["zsh", "-c", "echo hi"],
    ["fish", "-c", "echo hi"],
    ["csh", "-c", "echo hi"],
    ["tcsh", "-c", "echo hi"],
    ["raku", "-e", "say 1"],
    ["mawk", "BEGIN{print 1}"],
    ["nawk", "BEGIN{print 1}"],
])
def test_next_inline_forms_still_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


def test_local_python_module_preview_bound(runner, tmp_path):
    (tmp_path / "jobmod.py").write_text(
        "print('previewed')\n", encoding="utf-8")
    argv = ["python", "-m", "jobmod"]
    assert runner.classify(argv).level == "approval"
    preview = runner.preview(argv)
    assert preview["script"] is not None, preview
    assert preview["script"]["path"].endswith("jobmod.py")
    assert "previewed" in preview["script"]["preview"]
    (tmp_path / "jobmod.py").write_text(
        "print('swapped')\n", encoding="utf-8")
    result = runner.run(argv, approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False
    assert result.classification == "refused"
    assert "swapped" not in result.stdout


def test_local_python_package_preview_bound(runner, tmp_path):
    pkg = tmp_path / "pkgmod"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__main__.py").write_text(
        "print('previewed')\n", encoding="utf-8")
    argv = ["python", "-m", "pkgmod"]
    preview = runner.preview(argv)
    assert preview["script"] is not None, preview
    assert preview["script"]["path"].endswith("__main__.py")
    (pkg / "__main__.py").write_text(
        "print('swapped')\n", encoding="utf-8")
    result = runner.run(argv, approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False
    assert result.classification == "refused"
    assert "swapped" not in result.stdout


@pytest.mark.parametrize("text", [
    "terminal me zsh job.zsh chalao",
    "job.zsh chalao",
    "job.raku chalao",
    "job.ksh chalao",
    "job.fish chalao",
])
def test_parser_next_script_files_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- H. next PII shapes ----------------------------------------
@pytest.mark.parametrize("line,secret", [
    ("gstin 27ABCDE1234F1Z5 end", "27ABCDE1234F1Z5"),
    ("tan MUM12345A end", "MUM12345A"),
    ("cibil 782 end", "782"),
    ("salary account 12345678901 end", "12345678901"),
    ("folio 12345678/90 end", "12345678"),
    ("insurance claim CLM123456 end", "CLM123456"),
    ("patient id PAT123456 end", "PAT123456"),
    ("hospital id HOS123456 end", "HOS123456"),
    ("admission number ADM1234 end", "ADM1234"),
    ("hall ticket HT123456 end", "HT123456"),
    ("visa number V123456789 end", "V123456789"),
    ("passport expiry 2030-01-01 end", "2030-01-01"),
    ("aadhaar last four 1234 end", "1234"),
    ("pan last four 234F end", "234F"),
    ("mother name Sunita end", "Sunita"),
    ("father name Ramesh end", "Ramesh"),
    ("spouse name Priya end", "Priya"),
    ("nominee name Amit end", "Amit"),
    ("micr 400240002 end", "400240002"),
    ("customer id CUST123456 end", "CUST123456"),
    ("cif 123456789 end", "123456789"),
    ("loan account LN123456789 end", "LN123456789"),
    ("gate pass GP12345 end", "GP12345"),
    ("visitor pass VP12345 end", "VP12345"),
    ("pnr 1234567890 end", "1234567890"),
    ("flight pnr XK7P2Q end", "XK7P2Q"),
])
def test_output_pii_next6_shapes_redacted(runner, tmp_path,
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


def test_benign_labels_survive_next6(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "cibil awareness camp, voter turnout 62 percent, "
        "mother name field, customer id field blank, "
        "gate pass office open, folio size paper, "
        "bmi chart poster, seat 14A in cinema row, "
        "nominee form ready, tan colour shirt\n",
        encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    out = result.to_dict()["stdout"]
    assert "cibil awareness" in out
    assert "mother name field" in out
    assert "customer id field" in out
    assert "gate pass office" in out
    assert "folio size" in out
    assert "seat 14A" in out
    assert "tan colour" in out


@pytest.mark.parametrize("argv,secret", [
    (["echo", "gstin 27ABCDE1234F1Z5"], "27ABCDE1234F1Z5"),
    (["echo", "mother name Sunita"], "Sunita"),
    (["echo", "flight pnr XK7P2Q"], "XK7P2Q"),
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
    ("main.test.tsx fix karo", "main.test.tsx"),
    ("app.pyw fix karo", "app.pyw"),
    ("component.jsx fix karo", "component.jsx"),
    ("module.mjs fix karo", "module.mjs"),
    ("config.cjs madhe port badal", "config.cjs"),
    ("main.rs fix karo", "main.rs"),
    ("app.rb fix karo", "app.rb"),
    ("index.php fix karo", "index.php"),
    ("styles.scss madhe color badal", "styles.scss"),
    ("main.go fix karo", "main.go"),
    ("app.vue fix karo", "app.vue"),
    ("app.test.tsx madhe logging taka", "app.test.tsx"),
    ("data.backup.csv madhe row taka", "data.backup.csv"),
    ("notes.backup.txt update kar", "notes.backup.txt"),
])
def test_planner_code_edit_next_identity(goal, name):
    caps, plan = _caps(goal)
    assert (ToolCapability.READ_FILE, name) in caps, (goal, caps)
    assert (ToolCapability.EDIT_FILE, name) in caps, (goal, caps)
    assert ToolCapability.MOVE_FILE not in [c for c, _ in caps]
    assert plan.incomplete is False, (goal, caps)
