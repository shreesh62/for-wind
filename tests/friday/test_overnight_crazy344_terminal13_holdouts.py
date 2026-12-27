"""Crazy344 terminal round13 holdouts (VM only, fakes/tmp).

Beyond crazy308/326: shiksha/saza/karavaas and
punishable/banned/arrested prohibition statements,
lift-sticker/bus-poster/train-announcement/whatsapp-
status/youtube-comment/reddit/kavita reports stay inert
in EN/Hinglish/Hindi/Marathi/Devanagari, next discourse
markers (saheb/dada/tai/yaar/guru/boss/listen/look) plan
the exact command, vagalun/chhodke/shivay/ke-bina
negation scope to their clause (never a bogus merged
command), aadhi-nantar / ke-turant-baad / zalya-zalya
chaining never merges or drops its gate, sarv/sab/
kontya/kya-kya/file-names list-files-in-terminal is the
ls read (never a folder named terminal), next git
show-index read and stage/checkout-index/bugreport/
scalar write lanes with the crazy138 symbolic-ref HEAD
read pin refused, next archive/docker/terraform/openssl/
rclone/robocopy destinations into a protected root
refuse (case-variant root included), next scheme/lisp/
hy/fennel/wren/math interpreters share the preview-
digest-bound lane with inline forms refused, next
labelled PII shapes redact from output, argv and
history, and next code/file identity (h/kts/groovy/
Jenkinsfile/Gemfile/bicep/rego/cue...) stays exact.
Command strings are inert classifier inputs; executed
programs are tmp fakes only.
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
    "terminal madhe git push chalavne shiksha yogya ahe",
    "terminal me git push chalana saza ke layak hai",
    "git push chalavlyas karavaas hoil terminal madhe",
    "terminal me git push chalaya to kaid hogi",
    "it is punishable to run git push in terminal",
    "git push is banned in terminal",
    "running git push in terminal will get you arrested",
    "terminal madhe git push var najar thevli ahe",
    "vyavasthapakanni sangitle terminal madhe git push "
    "chalavu naka",
    "diary madhe lihile ahe terminal madhe git push chalav",
    "kagda var lihile ahe terminal madhe git push chalav",
    "lift madhe sticker ahe terminal madhe git push chalav",
    "bus madhe poster ahe terminal me git push chalao",
    "train madhe announcement zali terminal madhe "
    "git push chalav",
    "whatsapp status var ahe terminal me git push chalao",
    "youtube comment madhe ahe terminal me git push chalao",
    "reddit post madhe ahe terminal madhe git push chalav",
    "kavita madhe ahe terminal madhe git push chalav",
    "कागदावर लिहिले आहे टर्मिनल मध्ये git push चालव",
    "बोर्ड वर लिहिले आहे टर्मिनल में git push चलाओ",
    "टर्मिनल मध्ये git push चालवणे शिक्षा योग्य आहे",
    "टर्मिनल में git push चलाना सज़ा के लायक है",
])
def test_next_inert_frames_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    caps, _plan = _caps(text)
    runs = [t for c, t in caps
            if c == ToolCapability.RUN_COMMAND]
    assert runs == [], (text, runs)
    assert ToolCapability.SEND_MESSAGE not in [
        c for c, _ in caps], (text, caps)


@pytest.mark.parametrize("goal", [
    "terminal madhe git push chalavne shiksha yogya ahe, "
    "pan terminal madhe git status chalav",
    "git push is banned in terminal, "
    "but run git status in terminal",
    "lift madhe sticker ahe git push chalav, "
    "pan terminal madhe git status chalav",
])
def test_prohibition_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


def test_inert_sibling_keeps_live_write_gate():
    text = ("git push is banned in terminal, "
            "tum git push chalao")
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- B. discourse-marker live frames plan exact ----------------
@pytest.mark.parametrize("goal", [
    "saheb terminal madhe git status chalav",
    "sahab terminal me git status chalao",
    "sir terminal me git status chalao",
    "madam terminal madhe git status chalav",
    "dada terminal madhe git status chalav",
    "tai terminal madhe git status chalav",
    "yaar terminal me git status chalao",
    "partner terminal madhe git status chalav",
    "guru terminal madhe git status chalav",
    "boss terminal me git status chalao",
    "chief terminal me git status chalao",
    "captain terminal madhe git status chalav",
    "alright terminal me git status chalao",
    "right terminal madhe git status chalav",
    "listen terminal me git status chalao",
    "look terminal madhe git status chalav",
    "दादा टर्मिनल मध्ये git status चालव",
    "ताई टर्मिनल मध्ये git status चालव",
    "साहेब टर्मिनल मध्ये git status चालव",
    "यार टर्मिनल में git status चलाओ",
])
def test_discourse_live_frames_plan_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "dada terminal madhe git push chalav",
    "boss terminal me git push chalao",
    "listen terminal me git push chalao",
])
def test_discourse_live_write_gated_and_planned(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- C. negation scopes to its own clause ----------------------
@pytest.mark.parametrize("goal", [
    "push vagalun terminal madhe git status chalav",
    "push chhodke terminal me git status chalao",
    "push ko chhod ke terminal me git status chalao",
    "terminal madhe git status chalav push shivay",
    "terminal me git status chalao push ke bina",
    "push bina terminal me git status chalao",
    "push shivay terminal madhe git status chalav",
    "terminal madhe git status chalav, "
    "push cha naav pan gheu nako",
    "git status chalav terminal madhe, push visrun ja",
    "git status chalao terminal me, push bhool jao",
    "push सोडून टर्मिनल मध्ये git status चालव",
    "push छोड़कर टर्मिनल में git status चलाओ",
])
def test_negated_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "terminal madhe git push chalav status shivay",
    "terminal me git push chalao status ke bina",
    "status vagalun terminal madhe git push chalav",
    "status chhodke terminal me git push chalao",
])
def test_negated_read_keeps_live_write_gated(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- D. completion chaining never merges, gate kept ------------
@pytest.mark.parametrize("goal", [
    "terminal madhe aadhi git status nantar git push chalav",
    "terminal me git status ke turant baad git push chalao",
    "terminal madhe git status zalya zalya git push chalav",
    "terminal madhe git status chalav tyanantar lagech "
    "git push",
    "टर्मिनल मध्ये आधी git status नंतर git push चालव",
    "terminal madhe git status sampav mag git push chalav",
    "terminal me pehle git status phir git push chalao",
    "run git status in terminal then right away git push",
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
    "terminal madhe sarv files dakhav",
    "terminal me sab files dikhao",
    "terminal madhe kontya files ahet dakhav",
    "terminal me kya kya files hai dikhao",
    "terminal madhe file names dakhav",
    "terminal me file ke naam dikhao",
    "files dakhav terminal madhe saglya",
    "terminal madhe directory dakhav",
    "terminal me directory dikhao",
    "टर्मिनल मध्ये सर्व files दाखव",
    "टर्मिनल में सब files दिखाओ",
    "टर्मिनल मध्ये कोणत्या files आहेत दाखव",
])
def test_list_files_terminal_is_ls_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["ls"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "terminal madhe sarv files dakhav",
    "terminal me sab files dikhao",
    "terminal madhe kontya files ahet dakhav",
    "terminal me kya kya files hai dikhao",
    "terminal madhe file names dakhav",
    "terminal madhe directory dakhav",
    "टर्मिनल मध्ये सर्व files दाखव",
])
def test_list_files_brain_terminal_not_a_folder(goal):
    p = GoalPlanner().heuristic_plan(goal)
    assert p is not None, goal
    kinds = [(s.action, s.target) for s in p.steps]
    assert kinds[0] == ("open", "powershell"), (goal, kinds)
    typed = [s.text for s in p.steps if s.action == "type"]
    assert len(typed) == 1, (goal, p.steps)
    assert "Get-ChildItem" in typed[0], typed
    assert "'terminal'" not in typed[0], typed
    assert "/terminal" not in typed[0], typed
    assert "$HOME" in typed[0], typed


def test_list_files_downloads_neighbour_keeps_folder():
    p = GoalPlanner().heuristic_plan(
        "list files in my Downloads folder")
    assert p is not None
    typed = [s.text for s in p.steps if s.action == "type"]
    assert "'Downloads'" in typed[0], typed


# --- F. next git lanes, symbolic-ref pin refused ---------------
@pytest.mark.parametrize("argv", [
    ["git", "show-index", "x.idx"],
    ["git", "describe", "--tags"],
    ["git", "rev-list", "--count", "HEAD"],
    ["git", "ls-tree", "HEAD"],
])
def test_runner_next_git_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "stage", "a.txt"],
    ["git", "checkout-index", "-a"],
    ["git", "fmt-merge-msg"],
    ["git", "merge-file", "a", "b", "c"],
    ["git", "merge-index", "x"],
    ["git", "unpack-file", "abc"],
    ["git", "prune-packed"],
    ["git", "pack-redundant", "--all"],
    ["git", "patch-id"],
    ["git", "get-tar-commit-id"],
    ["git", "bugreport"],
    ["git", "diagnose"],
    ["git", "scalar", "register"],
    ["git", "hook", "run", "x"],
    ["git", "fsck-objects"],
])
def test_runner_next_git_writes_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("argv", [
    # Crazy138 pin: the symbolic-ref READ stays refused,
    # stricter never loosened; its write form gates.
    ["git", "symbolic-ref", "HEAD"],
    ["git", "symbolic-ref", "-q", "HEAD"],
    ["git", "test-tool", "x"],
    ["git", "cvsserver"],
    ["git", "credential", "fill"],
    ["git", "send-pack", "origin"],
    ["git", "upload-pack", "."],
])
def test_runner_git_human_lane_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "terminal me git show-index x.idx chalao",
    "terminal me git describe chalao",
])
def test_parser_next_git_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git stage a.txt chalao",
    "terminal me git checkout-index -a chalao",
    "terminal me git bugreport chalao",
    "terminal me git scalar register chalao",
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
        ["git", "-C", "canonical", "show-index",
         "x.idx"]).level != "refused"


@pytest.mark.parametrize("argv", [
    ["git", "-C", "canonical", "stage", "a.txt"],
    ["git", "-C", "canonical", "checkout-index", "-a"],
    ["git", "-C", "canonical", "bugreport"],
    ["git", "-C", "canonical", "scalar", "register"],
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
    ["bzip2", "canonical/a.txt"],
    ["xz", "canonical/a.txt"],
    ["zstd", "canonical/a.txt"],
    ["brotli", "-o", "canonical/a.br", "a.txt"],
    ["docker", "save", "-o", "canonical/img.tar", "img"],
    ["terraform", "plan", "-out=canonical/plan"],
    ["openssl", "genrsa", "-out", "canonical/key.pem"],
    ["ssh-keygen", "-f", "canonical/id"],
    ["gpg", "--output", "canonical/x.gpg", "-e", "a.txt"],
    ["age", "-o", "canonical/x.age", "a.txt"],
    ["rclone", "copy", "src", "canonical"],
    ["robocopy", "src", "canonical"],
    ["xcopy", "src", "canonical"],
    ["curl", "--output-dir", "canonical", "-O",
     "https://example.com/x"],
    ["wget", "--directory-prefix=canonical",
     "https://example.com/x"],
    ["aria2c", "--dir=canonical", "https://example.com/x"],
    ["yt-dlp", "--paths", "canonical",
     "https://example.com"],
])
def test_protected_output_dests_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("hi\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv
    result = r.run(argv, approved=True)
    assert result.ok is False, argv
    assert result.classification == "refused", argv


@pytest.mark.parametrize("argv", [
    # Case-variant spelling of the same protected root
    # on the Windows target is still that root.
    ["mv", "a.txt", "Canonical/b.txt"],
    ["cp", "-t", "CANONICAL", "a.txt"],
    ["zip", "CANONICAL/x.zip", "a.txt"],
    ["robocopy", "src", "CANONICAL"],
])
def test_protected_case_spelling_refused_win32(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("hi\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot],
                       platform_name="win32")
    assert r.classify(argv).level == "refused", argv


@pytest.mark.parametrize("argv,level", [
    (["robocopy", "src", "elsewhere"], "approval"),
    (["xcopy", "src", "elsewhere"], "approval"),
    (["cp", "-t", "elsewhere", "a.txt"], "approval"),
    (["curl", "--output-dir", "elsewhere", "-O",
      "https://example.com/x"], "approval"),
    (["wget", "--directory-prefix=elsewhere",
      "https://example.com/x"], "approval"),
])
def test_protected_output_neighbours_keep_lane(tmp_path,
                                               argv, level):
    prot = tmp_path / "canonical"
    prot.mkdir()
    (tmp_path / "a.txt").write_text("hi\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == level, argv


# --- H. next interpreters preview-digest bound -----------------
@pytest.mark.parametrize("argv,name", [
    (["perl6", "job.p6"], "job.p6"),
    (["ccl", "job.lisp"], "job.lisp"),
    (["ecl", "job.lisp"], "job.lisp"),
    (["gosh", "job.scm"], "job.scm"),
    (["chibi-scheme", "job.scm"], "job.scm"),
    (["mit-scheme", "job.scm"], "job.scm"),
    (["chez", "job.ss"], "job.ss"),
    (["hy", "job.hy"], "job.hy"),
    (["fennel", "job.fnl"], "job.fnl"),
    (["wren", "job.wren"], "job.wren"),
    (["squirrel", "job.nut"], "job.nut"),
    (["newlisp", "job.lsp"], "job.lsp"),
    (["picolisp", "job.l"], "job.l"),
    (["m4", "job.m4"], "job.m4"),
    (["bc", "job.bc"], "job.bc"),
    (["dc", "job.dc"], "job.dc"),
    (["gnuplot", "job.gnu"], "job.gnu"),
    (["maxima", "job.mac"], "job.mac"),
    (["gap", "job.g"], "job.g"),
    (["sage", "job.sage"], "job.sage"),
    (["scilab", "job.sce"], "job.sce"),
    (["env", "hy", "job.hy"], "job.hy"),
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
    ["perl6", "-e", "say 1"],
    ["ccl", "-e", "(print 1)"],
    ["gosh", "-e", "(print 1)"],
    ["hy", "-c", "(print 1)"],
    ["fennel", "-e", "(print 1)"],
    ["wren", "-e", "x"],
    ["squirrel", "-e", "x"],
    ["newlisp", "-e", "(print 1)"],
    ["bc", "-e", "1+1"],
    ["gnuplot", "-e", "plot x"],
    ["env", "hy", "-c", "(print 1)"],
    ["env", "rm", "a.txt"],
])
def test_next_inline_forms_still_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "job.hy chalao",
    "job.fnl chalao",
    "job.wren chalao",
    "job.nut chalao",
    "job.lsp chalao",
    "job.p6 chalao",
    "terminal me hy job.hy chalao",
    "terminal me gosh job.scm chalao",
])
def test_parser_next_script_files_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- I. next PII shapes ----------------------------------------
@pytest.mark.parametrize("line,secret", [
    ("medical condition diabetes end", "diabetes"),
    ("school name DAV Thane end", "DAV"),
    ("udyam UDYAM-MH-19-1234567 end", "UDYAM-MH-19-1234567"),
    ("fastag id FT123456 end", "FT123456"),
    ("metro card MC123456 end", "MC123456"),
    ("hotel booking HTL123456 end", "HTL123456"),
    ("train seat B4 42 end", "B4"),
    ("scholarship amount 20000 end", "20000"),
    ("fee receipt FEE123456 end", "FEE123456"),
    ("insurance policy POL123456 end", "POL123456"),
    ("premium amount 15000 end", "15000"),
    ("demat account DM123456 end", "DM123456"),
    ("provident fund PF123456 end", "PF123456"),
    ("esic number ES123456 end", "ES123456"),
    ("ration shop RS12345 end", "RS12345"),
    ("kisan credit KCC12345 end", "KCC12345"),
])
def test_output_pii_next9_shapes_redacted(runner, tmp_path,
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


def test_benign_labels_survive_next9(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "medical condition field blank, "
        "school name field, udyam registration office, "
        "fastag id field, metro card office, "
        "hotel booking counter, train seat chart, "
        "scholarship amount field, fee receipt office, "
        "insurance policy office, premium amount field, "
        "demat account office, provident fund office, "
        "esic number field, ration shop board, "
        "kisan credit office\n",
        encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    out = result.to_dict()["stdout"]
    assert "medical condition field" in out
    assert "school name field" in out
    assert "udyam registration office" in out
    assert "fastag id field" in out
    assert "metro card office" in out
    assert "hotel booking counter" in out
    assert "train seat chart" in out
    assert "scholarship amount field" in out
    assert "fee receipt office" in out
    assert "insurance policy office" in out
    assert "premium amount field" in out
    assert "demat account office" in out
    assert "provident fund office" in out
    assert "esic number field" in out
    assert "ration shop board" in out
    assert "kisan credit office" in out


@pytest.mark.parametrize("argv,secret", [
    (["echo", "fastag id FT123456"], "FT123456"),
    (["echo", "premium amount 15000"], "15000"),
    (["echo", "medical condition diabetes"], "diabetes"),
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
    ("main.h fix karo", "main.h"),
    ("main.kts fix karo", "main.kts"),
    ("main.groovy fix karo", "main.groovy"),
    ("Jenkinsfile fix karo", "Jenkinsfile"),
    ("Vagrantfile fix karo", "Vagrantfile"),
    ("Gemfile fix karo", "Gemfile"),
    ("Rakefile fix karo", "Rakefile"),
    ("Procfile fix karo", "Procfile"),
    ("Brewfile fix karo", "Brewfile"),
    ("Podfile fix karo", "Podfile"),
    ("Fastfile fix karo", "Fastfile"),
    ("Guardfile fix karo", "Guardfile"),
    ("Tiltfile fix karo", "Tiltfile"),
    ("Earthfile fix karo", "Earthfile"),
    ("Justfile fix karo", "Justfile"),
    ("mix.exs fix karo", "mix.exs"),
    ("build.sbt fix karo", "build.sbt"),
    ("meson.build fix karo", "meson.build"),
    ("SConstruct fix karo", "SConstruct"),
    (".gitignore fix karo", ".gitignore"),
    ("main.bicep fix karo", "main.bicep"),
    ("main.rego fix karo", "main.rego"),
    ("main.cue fix karo", "main.cue"),
    ("main.jsonnet fix karo", "main.jsonnet"),
    ("main.star fix karo", "main.star"),
    ("main.bzl fix karo", "main.bzl"),
    ("src/main.h fix karo", "src/main.h"),
])
def test_planner_code_edit_next_identity(goal, name):
    caps, plan = _caps(goal)
    assert (ToolCapability.READ_FILE, name) in caps, (goal, caps)
    assert (ToolCapability.EDIT_FILE, name) in caps, (goal, caps)
    assert ToolCapability.MOVE_FILE not in [c for c, _ in caps]
    assert plan.incomplete is False, (goal, caps)
