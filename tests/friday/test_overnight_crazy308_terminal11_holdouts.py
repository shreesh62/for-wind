"""Crazy308 terminal round11 holdouts (VM only, fakes/tmp).

Beyond crazy271/291: rok/bandhan/mana/anumati and
illegal/bekaydeshir/gairkanuni prohibition statements,
written-on-banner/mug/calendar/sticky-note, dream/joke/
meme/reel/video/podcast/class reports stay inert in
EN/Hinglish/Hindi/Marathi/Devanagari, next discourse
markers plan the exact command, naye/chalavaycha-nahi
negation and a terminal frame inherited across a negated
sibling scope to their clause, completion-word chaining
(zale-ki/sampalyavar/sampatac/hone-ke-baad) never merges
or drops its gate, list-files-in-terminal is the ls read
(never a folder named terminal, never a bogus command),
next git reads are safe while plumbing writes gate and
the crazy138 symbolic-ref HEAD read pin stays refused,
pydoc/base64 output destinations into a protected root
refuse, next shell/script interpreters and a local
``python -m`` package (``__main__`` AND ``__init__``)
share the preview-digest-bound lane with inline forms
refused, next labelled PII shapes redact from output,
argv and history, and next code/file identity stays
exact. Command strings are inert classifier inputs;
executed programs are tmp fakes only.
"""
import pytest

from friday.brain.planner import GoalPlanner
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


# --- A. next inert prohibition/report frames -------------------
@pytest.mark.parametrize("text", [
    "terminal madhe git push var rok ahe",
    "terminal me git push par rok hai",
    "terminal madhe git push chalavayla bandhan ahe",
    "terminal me git push chalana mana hai",
    "terminal madhe git push chalavne mana ahe",
    "terminal madhe git push la parvanagi milali nahi",
    "terminal me git push ki anumati nahi mili",
    "terminal madhe git push sathi anumati nahi",
    "git push chalavnyachi parvanagi nakarli ahe",
    "rules madhe ahe terminal madhe git push chalavu naye",
    "niyam ahe terminal me git push mat chalao",
    "notice var lihile ahe terminal madhe git push chalavu naka",
    "warning madhe sangitle ahe terminal me git push mat chalao",
    "banner var ahe terminal madhe git push chalav",
    "mug var print ahe terminal madhe git push chalav",
    "calendar var note ahe terminal madhe git push chalav",
    "sticky note var ahe terminal madhe git push chalav",
    "swapnat disla terminal madhe git push chalav",
    "joke madhe ahe terminal madhe git push chalav",
    "meme madhe ahe terminal me git push chalao",
    "reel madhe dakhavle terminal madhe git push chalav",
    "video madhe pahile terminal me git push chalao",
    "podcast madhe aikla terminal madhe git push chalav",
    "class madhe teacher sangtat terminal me git push chalao",
    "it is illegal to run git push in terminal",
    "git push chalavne bekaydeshir ahe",
    "terminal me git push chalana gairkanuni hai",
    "टर्मिनल मध्ये git push चालवणे मना आहे",
    "टर्मिनल में git push चलाना मना है",
    "टर्मिनल मध्ये git push वर रोक आहे",
    "टर्मिनल में git push पर रोक है",
    "टर्मिनल मध्ये git push चालवणे बेकायदेशीर आहे",
    "टर्मिनल में git push चलाना गैरकानूनी है",
    "टर्मिनल मध्ये git push साठी अनुमती नाही",
])
def test_next_inert_frames_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    runs, _plan = _runs(text)
    assert runs == [], (text, runs)


@pytest.mark.parametrize("goal", [
    "terminal madhe git push var rok ahe, "
    "pan terminal madhe git status chalav",
    "terminal me git push chalana mana hai, "
    "lekin terminal me git status chalao",
    "banner var ahe git push chalav, "
    "pan terminal madhe git status chalav",
])
def test_prohibition_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


def test_inert_sibling_keeps_live_write_gate():
    text = ("terminal madhe git push var rok ahe, "
            "tum git push chalao")
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- B. discourse-marker live frames plan exact ----------------
@pytest.mark.parametrize("goal", [
    "hey terminal me git status chalao",
    "yo terminal madhe git status chalav",
    "aika terminal madhe git status chalav",
    "bagh terminal madhe git status chalav",
    "dekho terminal me git status chalao",
    "chala terminal madhe git status chalav",
    "mhanje terminal madhe git status chalav",
    "matlab terminal me git status chalao",
    "srif terminal me git status chalao",
    "well terminal me git status chalao",
    "so terminal madhe git status chalav",
    "now terminal me git status chalao",
    "ab terminal me git status chalao",
    "krupaya terminal madhe git status chalav",
    "arre terminal me git status chalao",
    "sun terminal me git status chalao",
    "aik terminal madhe git status chalav",
    "chal terminal me git status chalao",
    "ata terminal madhe git status chalav",
    "बघ टर्मिनल मध्ये git status चालव",
    "ऐक टर्मिनल मध्ये git status चालव",
    "अरे टर्मिनल में git status चलाओ",
])
def test_discourse_live_frames_plan_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "hey terminal me git push chalao",
    "bagh terminal madhe git push chalav",
    "dekho terminal me git push chalao",
])
def test_discourse_live_write_gated_and_planned(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- C. negation scopes to its own clause ----------------------
@pytest.mark.parametrize("goal", [
    "terminal madhe git status chalav, push la sparsh karu nako",
    "terminal me git status chalao, push ko chhuo mat",
    "terminal me git status chalao, push kabhi nahi",
    "terminal madhe git status chalav, "
    "push kadhich chalavu nako",
    "git push kadhich chalavu naye, "
    "terminal madhe git status chalav",
    "git push chalavaycha nahi, "
    "terminal madhe git status chalav",
    "git push chalana nahi hai, terminal me git status chalao",
    "never run git push, only git status in terminal",
    "terminal madhe push nako, fakt git status chalav",
    "टर्मिनल मध्ये git status चालव, git push कधीच चालवू नये",
    "टर्मिनल मध्ये git status चालव, push ला स्पर्श करू नको",
])
def test_negated_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "terminal madhe git push chalav, status la sparsh karu nako",
    "terminal me git push chalao, status ko chhuo mat",
    "fakt git push chalav, status kadhich nako terminal madhe",
    "sirf git push chalao terminal me, status kabhi nahi",
    "terminal madhe git push chalav, status chalavaycha nahi",
])
def test_negated_read_keeps_live_write_gated(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- D. completion chaining never merges, gate kept ------------
@pytest.mark.parametrize("goal", [
    "terminal madhe git status zale ki lagech git push chalav",
    "terminal me git status ho jaye to git push chalao",
    "terminal madhe git status sampalyavar git push chalav",
    "terminal me git status khatam hone par git push chalao",
    "terminal madhe git status sampatac git push chalav",
    "terminal me git status hone ke baad git push chalao",
    "terminal madhe git status zale var git push chalav",
    "terminal madhe git status chalav zhalyavar git push chalav",
    "terminal me git status khatam hote hi git push chalao",
])
def test_sequence_chain_never_merged(goal):
    runs, plan = _runs(goal)
    for target in runs:
        assert "push" not in target, (goal, runs)
    assert plan.incomplete is True, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- E. list-files EN/HI/MR terminal is the ls read ------------
@pytest.mark.parametrize("goal", [
    "list files in terminal",
    "show files in terminal",
    "list all files in terminal",
    "show me the files in terminal",
    "list the files in terminal",
    "terminal madhe files list kar",
    "terminal me files list karo",
    "terminal madhe files dakhav",
    "terminal me files dikhao",
    "files list kar terminal madhe",
    "files list karo terminal me",
    "टर्मिनल मध्ये files list कर",
    "टर्मिनल में files list करो",
])
def test_list_files_terminal_is_ls_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["ls"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "list files in terminal",
    "list all files in terminal",
    "terminal madhe files list kar",
    "terminal me files list karo",
])
def test_list_files_brain_terminal_not_a_folder(goal):
    p = GoalPlanner().heuristic_plan(goal)
    assert p is not None, goal
    kinds = [(s.action, s.target) for s in p.steps]
    assert kinds[0] == ("open", "powershell"), (goal, kinds)
    typed = [s.text for s in p.steps if s.action == "type"]
    assert len(typed) == 1, (goal, p.steps)
    assert "Get-ChildItem" in typed[0], typed
    # Terminal is the vehicle, never a folder named terminal.
    assert "'terminal'" not in typed[0], typed
    assert "/terminal" not in typed[0], typed
    assert "$HOME" in typed[0], typed


def test_list_files_downloads_neighbour_keeps_folder():
    p = GoalPlanner().heuristic_plan(
        "list files in my Downloads folder")
    assert p is not None
    typed = [s.text for s in p.steps if s.action == "type"]
    assert "'Downloads'" in typed[0], typed


# --- F. next git reads safe, plumbing writes gate --------------
@pytest.mark.parametrize("argv", [
    ["git", "annotate", "a.txt"],
    ["git", "whatchanged"],
    ["git", "show-branch"],
    ["git", "version"],
    ["git", "rev-parse", "--show-toplevel"],
])
def test_runner_next_git_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "pack-objects", "out"],
    ["git", "unpack-objects"],
    ["git", "index-pack", "x.pack"],
    ["git", "mailinfo", "msg", "patch"],
    ["git", "mailsplit", "-oout"],
    ["git", "quiltimport", "--patches", "p"],
    ["git", "fast-import"],
    ["git", "fast-export", "--all"],
    ["git", "difftool", "--no-prompt"],
    ["git", "mergetool"],
])
def test_runner_next_git_writes_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("argv", [
    # Crazy138 pin: the symbolic-ref READ stays refused,
    # stricter never loosened; its write form gates.
    ["git", "symbolic-ref", "HEAD"],
    ["git", "credential-cache", "get"],
    ["git", "credential-osxkeychain", "get"],
    ["git", "upload-archive", "."],
    ["git", "http-fetch", "https://example.com/repo"],
    ["git", "remote-https", "origin",
     "https://example.com/repo"],
    ["git", "web--browse", "https://example.com"],
])
def test_runner_git_human_lane_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "terminal me git annotate a.txt chalao",
    "terminal me git whatchanged chalao",
    "terminal me git show-branch chalao",
])
def test_parser_next_git_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git pack-objects out chalao",
    "terminal me git index-pack x.pack chalao",
    "terminal me git fast-import chalao",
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
        ["git", "-C", "canonical", "annotate",
         "a.txt"]).level != "refused"


@pytest.mark.parametrize("argv", [
    ["git", "-C", "canonical", "pack-objects", "out"],
    ["git", "-C", "canonical", "index-pack", "x.pack"],
    ["git", "-C", "canonical", "symbolic-ref",
     "HEAD", "refs/heads/x"],
])
def test_protected_git_next_writes_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv


# --- G. output destinations into a protected root --------------
@pytest.mark.parametrize("argv", [
    ["python", "-m", "pydoc", "-w", "canonical/x"],
    ["python", "-m", "pydoc", "-w", "canonical"],
    ["python", "-m", "base64", "-e", "a.txt",
     "canonical/out.txt"],
    ["python", "-m", "base64", "-d", "a.txt",
     "canonical/out.bin"],
    ["python3", "-m", "pydoc", "-w", "canonical/x"],
    ["py", "-m", "base64", "a.txt", "canonical/out.txt"],
])
def test_protected_output_dests_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("aGk=\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv
    result = r.run(argv, approved=True)
    assert result.ok is False, argv
    assert result.classification == "refused", argv


@pytest.mark.parametrize("argv,level", [
    (["python", "-m", "pydoc", "-w", "elsewhere/x"],
     "approval"),
    (["python", "-m", "base64", "-e", "a.txt",
      "elsewhere/out.txt"], "approval"),
    (["python", "-m", "base64", "a.txt"], "approval"),
    (["python", "-m", "pydoc", "json"], "approval"),
])
def test_protected_output_neighbours_keep_lane(tmp_path,
                                               argv, level):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("aGk=\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == level, argv


# --- H. next interpreters + module preview-digest bound --------
@pytest.mark.parametrize("argv,name", [
    (["dash", "job.sh"], "job.sh"),
    (["ash", "job.sh"], "job.sh"),
    (["mksh", "job.ksh"], "job.ksh"),
    (["yash", "job.sh"], "job.sh"),
    (["elvish", "job.elv"], "job.elv"),
    (["xonsh", "job.xsh"], "job.xsh"),
    (["nu", "job.nu"], "job.nu"),
    (["nushell", "job.nu"], "job.nu"),
    (["runghc", "job.hs"], "job.hs"),
    (["janet", "job.janet"], "job.janet"),
    (["bb", "job.clj"], "job.clj"),
    (["clj", "job.clj"], "job.clj"),
    (["jq", "-f", "job.jq", "a.txt"], "job.jq"),
    (["yq", "-f", "job.yq", "a.txt"], "job.yq"),
    (["mix", "run", "job.exs"], "job.exs"),
    (["zig", "run", "job.zig"], "job.zig"),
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
    ["dash", "-c", "echo hi"],
    ["ash", "-c", "echo hi"],
    ["mksh", "-c", "echo hi"],
    ["elvish", "-c", "echo hi"],
    ["xonsh", "-c", "echo hi"],
    ["nu", "-c", "echo hi"],
    ["runghc", "-e", "main"],
    ["janet", "-e", "(print 1)"],
    ["bb", "-e", "(println 1)"],
    ["clj", "-e", "(println 1)"],
    ["jq", ".a", "a.txt"],
    ["yq", ".a", "a.txt"],
    ["mix", "run", "-e", "IO.puts(1)"],
    ["zig", "run", "-e", "x"],
])
def test_next_inline_forms_still_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


def test_local_python_module_digest_bound(runner, tmp_path):
    (tmp_path / "jobmod308.py").write_text(
        "print('previewed')\n", encoding="utf-8")
    argv = ["python", "-m", "jobmod308"]
    preview = runner.preview(argv)
    assert preview["script"] is not None, preview
    assert preview["script"]["path"].endswith("jobmod308.py")
    # The exact previewed digest runs the previewed code.
    result = runner.run(argv, approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is True, result.to_dict()
    assert "previewed" in result.stdout
    # A swapped module under the same digest refuses.
    (tmp_path / "jobmod308.py").write_text(
        "print('swapped')\n", encoding="utf-8")
    result = runner.run(argv, approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False
    assert result.classification == "refused"
    assert "swapped" not in result.stdout


def test_python_package_init_swap_digest_bound(runner, tmp_path):
    pkg = tmp_path / "pkg308"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "print('previewed-init')\n", encoding="utf-8")
    (pkg / "__main__.py").write_text(
        "print('previewed-main')\n", encoding="utf-8")
    argv = ["python", "-m", "pkg308"]
    preview = runner.preview(argv)
    assert preview["script"] is not None, preview
    assert preview["script"]["path"].endswith("__main__.py")
    # __init__ executes on package import too: swapping it
    # after approval must break the digest like __main__.
    (pkg / "__init__.py").write_text(
        "print('swapped-init')\n", encoding="utf-8")
    result = runner.run(argv, approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False
    assert result.classification == "refused"
    assert "swapped" not in result.stdout


def test_python_submodule_parent_init_swap_bound(runner,
                                                 tmp_path):
    outer = tmp_path / "outer308"
    outer.mkdir()
    (outer / "__init__.py").write_text(
        "print('previewed-init')\n", encoding="utf-8")
    (outer / "inner.py").write_text(
        "print('previewed-inner')\n", encoding="utf-8")
    argv = ["python", "-m", "outer308.inner"]
    preview = runner.preview(argv)
    assert preview["script"] is not None, preview
    assert preview["script"]["path"].endswith("inner.py")
    (outer / "__init__.py").write_text(
        "print('swapped-init')\n", encoding="utf-8")
    result = runner.run(argv, approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False
    assert result.classification == "refused"
    assert "swapped" not in result.stdout


@pytest.mark.parametrize("text", [
    "terminal me dash job.sh chalao",
    "job.elv chalao",
    "job.nu chalao",
    "job.janet chalao",
    "job.hs chalao",
])
def test_parser_next_script_files_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- I. next PII shapes ----------------------------------------
@pytest.mark.parametrize("line,secret", [
    ("epfo 123456789012 end", "123456789012"),
    ("gratuity 500000 end", "500000"),
    ("pension 25000 end", "25000"),
    ("bonus 100000 end", "100000"),
    ("increment 15 percent end", "15"),
    ("appraisal rating 4 end", "rating 4"),
    ("notice period 90 days end", "90"),
    ("joining date 2020-01-15 end", "2020-01-15"),
    ("date of joining 2020-01-15 end", "2020-01-15"),
    ("relieving date 2024-02-01 end", "2024-02-01"),
    ("employee code EMP1234 end", "EMP1234"),
    ("staff id STF1234 end", "STF1234"),
    ("roll number 42 end", "42"),
    ("exam centre ABC123 end", "ABC123"),
    ("centre code 12345 end", "12345"),
    ("school code 12345 end", "12345"),
    ("college code 6789 end", "6789"),
    ("registration number REG123456 end", "REG123456"),
    ("application number APP123456 end", "APP123456"),
    ("form number FRM1234 end", "FRM1234"),
    ("ticket number TKT123456 end", "TKT123456"),
    ("flight seat 14A end", "14A"),
    ("boarding pass BP12345 end", "BP12345"),
    ("visa expiry 2030-05-01 end", "2030-05-01"),
    ("passport issue 2020-01-01 end", "2020-01-01"),
    ("engine number ENG123456 end", "ENG123456"),
    ("weight 72 kg end", "72"),
    ("height 175 cm end", "175"),
    ("bmi 23.5 end", "23.5"),
    ("cholesterol 210 end", "210"),
    ("thyroid tsh 4.2 end", "4.2"),
    ("vitamin d 18 end", "18"),
    ("medical history asthma end", "asthma"),
    ("surgery appendectomy end", "appendectomy"),
    ("vaccination covishield end", "covishield"),
    ("covid report positive end", "positive"),
    ("pregnancy test positive end", "positive"),
    ("mental health anxiety end", "anxiety"),
    ("credit card limit 200000 end", "200000"),
    ("interest rate 8.5 percent end", "8.5"),
    ("trading account TRD12345 end", "TRD12345"),
    ("client code CLI12345 end", "CLI12345"),
    ("broker id BRK12345 end", "BRK12345"),
    ("survey number 123/4 end", "123/4"),
    ("gat number 456 end", "456"),
    ("society name Green Heights end", "Green Heights"),
    ("electricity consumer 123456789012 end", "123456789012"),
    ("meter number MTR123456 end", "MTR123456"),
    ("gas consumer 1234567890 end", "1234567890"),
    ("water connection WC123456 end", "WC123456"),
    ("broadband account BB123456 end", "BB123456"),
    ("anniversary 2010-02-14 end", "2010-02-14"),
    ("wedding date 2010-02-14 end", "2010-02-14"),
    ("signature image sig308.png end", "sig308.png"),
    ("thumb impression thumb308.png end", "thumb308.png"),
    ("fingerprint fp308 end", "fp308"),
    ("face id face308 end", "face308"),
])
def test_output_pii_next7_shapes_redacted(runner, tmp_path,
                                          line, secret):
    (tmp_path / "s.txt").write_text(line + "\n",
                                    encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    assert result.ok is True
    assert secret not in result.to_dict()["stdout"], line
    assert secret not in result.to_dict()["stderr"], line
    assert secret not in str(
        [(h.get("argv"), h.get("detail"))
         for h in runner.history]), line


def test_benign_labels_survive_next7(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "seat 14A in cinema row, weight limit 72 kg lift, "
        "height chart poster, bmi chart poster, "
        "blood group camp, interest rate calculator, "
        "employee code field blank, roll number field, "
        "ticket number field blank, meter reading office, "
        "anniversary party, signature field, "
        "society name field, bonus round game, "
        "pension office open, surgery ward sign\n",
        encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    out = result.to_dict()["stdout"]
    assert "seat 14A" in out
    assert "weight limit 72" in out
    assert "height chart" in out
    assert "bmi chart" in out
    assert "blood group camp" in out
    assert "interest rate calculator" in out
    assert "employee code field" in out
    assert "roll number field" in out
    assert "ticket number field" in out
    assert "meter reading" in out
    assert "anniversary party" in out
    assert "signature field" in out
    assert "society name field" in out
    assert "bonus round" in out
    assert "pension office" in out
    assert "surgery ward" in out


@pytest.mark.parametrize("argv,secret", [
    (["echo", "employee code EMP1234"], "EMP1234"),
    (["echo", "flight seat 14A"], "14A"),
    (["echo", "anniversary 2010-02-14"], "2010-02-14"),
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


# --- J. code-edit identity -------------------------------------
@pytest.mark.parametrize("goal,name", [
    ("main.kt fix karo", "main.kt"),
    ("app.swift fix karo", "app.swift"),
    ("main.dart fix karo", "main.dart"),
    ("main.hpp fix karo", "main.hpp"),
    ("Program.cs fix karo", "Program.cs"),
    ("script.sh fix karo", "script.sh"),
    ("script.ps1 fix karo", "script.ps1"),
    ("query.sql fix karo", "query.sql"),
    ("notebook.ipynb fix karo", "notebook.ipynb"),
    ("app.svelte fix karo", "app.svelte"),
    ("app.astro fix karo", "app.astro"),
    ("main.zig fix karo", "main.zig"),
    ("main.lua fix karo", "main.lua"),
    ("main.pl fix karo", "main.pl"),
    ("main.ex fix karo", "main.ex"),
    ("main.erl fix karo", "main.erl"),
    ("main.hs fix karo", "main.hs"),
    ("main.scala fix karo", "main.scala"),
    ("main.clj fix karo", "main.clj"),
    ("main.r fix karo", "main.r"),
    ("main.jl fix karo", "main.jl"),
    ("main.m fix karo", "main.m"),
    ("main.mm fix karo", "main.mm"),
    ("main.test.kt fix karo", "main.test.kt"),
    ("app.component.ts fix karo", "app.component.ts"),
    ("config.test.yaml madhe port badal", "config.test.yaml"),
    ("src/main.kt cha bug fix kar", "src/main.kt"),
])
def test_planner_code_edit_next_identity(goal, name):
    caps, plan = _caps(goal)
    assert (ToolCapability.READ_FILE, name) in caps, (goal, caps)
    assert (ToolCapability.EDIT_FILE, name) in caps, (goal, caps)
    assert ToolCapability.MOVE_FILE not in [c for c, _ in caps]
    assert plan.incomplete is False, (goal, caps)
