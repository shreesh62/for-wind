"""Crazy326 terminal round12 holdouts (VM only, fakes/tmp).

Beyond crazy291/308: pabandi/gunha/jurm/dand and
hoarding/shirt/wallpaper/notification/message/forward/
recording/radio/tv/newspaper/blog/tweet reports stay
inert in EN/Hinglish/Hindi/Marathi/Devanagari, next
discourse markers (mitra/dost/kindly/thodasa/quick/hmm)
plan the exact command, hat-lavu and sodun/chhodkar/
vagalta/alawa negation scope to their clause (never a
bogus merged command), karne-ke-baad-turant / once-done /
nantar-lagech chaining never merges or drops its gate,
saglya/saari/yadi/suchi/kay-kay list-files-in-terminal
is the ls read (never a folder named terminal), next
git bundle-verify/lfs/rerere lanes with the crazy138
symbolic-ref HEAD read pin refused, gzip/npm-pack/
pip-wheel destinations into a protected root refuse,
next cmd/wscript/cscript/kotlinc/expect/crystal/nim and
env/command-wrapped scripts share the preview-digest-
bound lane with inline forms refused, next labelled PII
shapes redact from output, argv and history, and next
code/file identity (mts/pyi/nim/sol/tf/Dockerfile...)
stays exact. Command strings are inert classifier
inputs; executed programs are tmp fakes only.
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
    "terminal madhe git push var bandi ahe",
    "terminal me git push par pabandi hai",
    "terminal madhe git push chalavne gunha ahe",
    "terminal me git push chalana jurm hai",
    "git push chalavlyas dand hoil terminal madhe",
    "terminal me git push chalaya to jurmana lagega",
    "it is forbidden to run git push in terminal",
    "git push is strictly prohibited in terminal",
    "running git push in terminal is an offence",
    "terminal madhe git push chalavne kaydyane band ahe",
    "sarkari aadesha nusar terminal madhe git push chalavu naye",
    "court cha aadesh ahe terminal madhe git push chalavu naka",
    "poster var lihile ahe terminal madhe git push chalav",
    "hoarding var ahe terminal me git push chalao",
    "shirt var print ahe terminal madhe git push chalav",
    "wallpaper var ahe terminal madhe git push chalav",
    "notification madhe ala terminal madhe git push chalav",
    "message madhe ala ahe terminal me git push chalao",
    "forward madhe ahe terminal madhe git push chalav",
    "screenshot madhe disla terminal madhe git push chalav",
    "recording madhe aikla terminal madhe git push chalav",
    "radio var aikla terminal me git push chalao",
    "tv var pahila terminal madhe git push chalav",
    "newspaper madhe vachla terminal madhe git push chalav",
    "article madhe lihile ahe terminal me git push chalao",
    "blog madhe ahe terminal madhe git push chalav",
    "tweet madhe ahe terminal me git push chalao",
    "टर्मिनल मध्ये git push वर बंदी आहे",
    "टर्मिनल में git push पर पाबंदी है",
    "टर्मिनल मध्ये git push चालवणे गुन्हा आहे",
    "टर्मिनल में git push चलाना जुर्म है",
    "पोस्टर वर लिहिले आहे टर्मिनल मध्ये git push चालव",
])
def test_next_inert_frames_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    caps, _plan = _caps(text)
    runs = [t for c, t in caps
            if c == ToolCapability.RUN_COMMAND]
    assert runs == [], (text, runs)
    # A reported message is not a send either.
    assert ToolCapability.SEND_MESSAGE not in [
        c for c, _ in caps], (text, caps)


@pytest.mark.parametrize("goal", [
    "terminal madhe git push var bandi ahe, "
    "pan terminal madhe git status chalav",
    "terminal me git push par pabandi hai, "
    "lekin terminal me git status chalao",
    "hoarding var ahe git push chalav, "
    "pan terminal madhe git status chalav",
])
def test_prohibition_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


def test_inert_sibling_keeps_live_write_gate():
    text = ("terminal me git push par pabandi hai, "
            "tum git push chalao")
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- B. discourse-marker live frames plan exact ----------------
@pytest.mark.parametrize("goal", [
    "bhai terminal me git status chalao",
    "mitra terminal madhe git status chalav",
    "dost terminal me git status chalao",
    "please terminal me git status chalao",
    "kindly terminal me git status chalao",
    "jara terminal madhe git status chalav",
    "zara terminal me git status chalao",
    "thoda terminal me git status chalao",
    "thodasa terminal madhe git status chalav",
    "ekda terminal madhe git status chalav",
    "ek baar terminal me git status chalao",
    "jaldi terminal me git status chalao",
    "lavkar terminal madhe git status chalav",
    "quick terminal me git status chalao",
    "hmm terminal me git status chalao",
    "भाई टर्मिनल में git status चलाओ",
    "जरा टर्मिनल मध्ये git status चालव",
    "मित्रा टर्मिनल मध्ये git status चालव",
])
def test_discourse_live_frames_plan_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "mitra terminal madhe git push chalav",
    "kindly terminal me git push chalao",
    "bhai terminal me git push chalao",
])
def test_discourse_live_write_gated_and_planned(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], goal
    assert plan.incomplete is False, goal
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- C. negation scopes to its own clause ----------------------
@pytest.mark.parametrize("goal", [
    "terminal madhe git status chalav, push la hat lavu naka",
    "terminal me git status chalao, push ko touch mat karo",
    "terminal madhe git status chalav, "
    "push cha vichar pan nako",
    "terminal me git status chalao, "
    "push ka sochna bhi mat",
    "terminal madhe push sodun git status chalav",
    "terminal me push ko chhodkar git status chalao",
    "push vagalta terminal madhe git status chalav",
    "push ke alawa terminal me git status chalao",
    "push sodun fakt git status chalav terminal madhe",
    "terminal madhe git status chalav, push ajibat nahi",
    "terminal me git status chalao, push bilkul mat",
    "टर्मिनल मध्ये git status चालव, push ला हात लावू नका",
])
def test_negated_sibling_keeps_live_read_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["git status"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "terminal madhe git push chalav, status la hat lavu naka",
    "terminal me git push chalao, status ko touch mat karo",
    "terminal madhe status sodun git push chalav",
    "terminal me status ko chhodkar git push chalao",
])
def test_negated_read_keeps_live_write_gated(goal):
    runs, plan = _runs(goal)
    assert runs == ["git push"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- D. completion chaining never merges, gate kept ------------
@pytest.mark.parametrize("goal", [
    "terminal madhe git status zale ki mag git push chalav",
    "terminal madhe git status sampale ki mag git push chalav",
    "terminal me git status complete ho jaye to phir "
    "git push chalao",
    "terminal madhe git status done zale ki git push chalav",
    "terminal me git status finish hote hi git push chalao",
    "terminal madhe git status karun zalyavar git push chalav",
    "terminal me git status karne ke baad turant git push chalao",
    "terminal madhe git status nantar lagech git push chalav",
    "run git status in terminal, once done git push",
    "run git status in terminal and after that "
    "immediately git push",
    "terminal madhe git status chalav ani mag lagech "
    "git push chalav",
    "टर्मिनल मध्ये git status झाले की मग git push चालव",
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
    "terminal madhe kay kay files ahet dakhav",
    "terminal me kaunsi files hain dikhao",
    "files chi list terminal madhe de",
    "terminal madhe file list dakhav",
    "list kar files terminal madhe",
    "show all files terminal madhe",
    "terminal madhe saglya files dakhav",
    "terminal me saari files dikhao",
    "terminal madhe files chi yadi dakhav",
    "terminal me files ki suchi dikhao",
    "terminal madhe files dakhav",
    "terminal me files dikhao",
    "टर्मिनल मध्ये सगळ्या files दाखव",
    "टर्मिनल में सारी files दिखाओ",
])
def test_list_files_terminal_is_ls_exact(goal):
    runs, plan = _runs(goal)
    assert runs == ["ls"], (goal, runs)
    assert plan.incomplete is False, (goal, runs)
    p = parse(goal)
    assert p.consequential is False, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "terminal madhe saglya files dakhav",
    "terminal me saari files dikhao",
    "terminal madhe files chi yadi dakhav",
    "terminal madhe kay kay files ahet dakhav",
    "terminal madhe file list dakhav",
    "show all files terminal madhe",
    "टर्मिनल मध्ये सगळ्या files दाखव",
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


# --- F. next git lanes, symbolic-ref pin refused ---------------
@pytest.mark.parametrize("argv", [
    ["git", "bundle", "verify", "out.bundle"],
    ["git", "bundle", "list-heads", "out.bundle"],
    ["git", "rerere", "status"],
    ["git", "rerere", "diff"],
    ["git", "rerere", "remaining"],
    ["git", "lfs", "status"],
    ["git", "lfs", "ls-files"],
    ["git", "shortlog"],
    ["git", "name-rev", "HEAD"],
    ["git", "hash-object", "a.txt"],
    ["git", "replace", "-l"],
    ["git", "notes", "list"],
    ["git", "worktree", "list"],
    ["git", "sparse-checkout", "list"],
    ["git", "stash", "list"],
    ["git", "submodule", "status"],
])
def test_runner_next_git_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "lfs", "pull"],
    ["git", "lfs", "push"],
    ["git", "lfs", "fetch"],
    ["git", "lfs", "install"],
    ["git", "lfs", "env"],
    ["git", "bundle", "create", "out.bundle", "--all"],
    ["git", "archive", "--output=out.tar", "HEAD"],
    ["git", "format-patch", "-o", "out", "-1"],
    ["git", "hash-object", "-w", "a.txt"],
    ["git", "rerere", "gc"],
    ["git", "check-mailmap", "a@b.c"],
    ["git", "var", "GIT_AUTHOR_NAME"],
    ["git", "ls-remote", "origin"],
])
def test_runner_next_git_writes_approval(runner, argv):
    assert runner.classify(argv).level == "approval", argv


@pytest.mark.parametrize("argv", [
    # Crazy138 pin: the symbolic-ref READ stays refused,
    # stricter never loosened; its write form gates.
    ["git", "symbolic-ref", "HEAD"],
    ["git", "credential-manager", "get"],
    ["git", "daemon"],
    ["git", "instaweb"],
    ["git", "send-email", "x.patch"],
    ["git", "imap-send"],
    ["git", "p4", "sync"],
    ["git", "svn", "fetch"],
    ["git", "cvsimport", "x"],
    ["git", "request-pull", "origin", "main"],
    ["git", "filter-branch", "HEAD"],
])
def test_runner_git_human_lane_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "terminal me git bundle verify out.bundle chalao",
    "terminal me git lfs status chalao",
    "terminal me git rerere status chalao",
    "terminal me git shortlog chalao",
])
def test_parser_next_git_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git lfs pull chalao",
    "terminal me git bundle create out.bundle --all chalao",
    "terminal me git gc chalao",
    # Crazy138 pin, parser side.
    "terminal me git symbolic-ref HEAD chalao",
])
def test_parser_next_git_writes_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


@pytest.mark.parametrize("argv", [
    ["git", "-C", "canonical", "bundle", "verify",
     "out.bundle"],
    ["git", "-C", "canonical", "lfs", "status"],
    ["git", "-C", "canonical", "rerere", "status"],
    ["git", "-C", "canonical", "shortlog"],
])
def test_protected_git_next_read_not_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level != "refused", argv


@pytest.mark.parametrize("argv", [
    ["git", "-C", "canonical", "lfs", "pull"],
    ["git", "-C", "canonical", "bundle", "create",
     "out.bundle", "--all"],
    ["git", "-C", "canonical", "symbolic-ref",
     "HEAD", "refs/heads/x"],
    ["git", "archive", "--output=canonical/out.tar",
     "HEAD"],
    ["git", "bundle", "create", "canonical/out.bundle",
     "--all"],
    ["git", "format-patch", "-o", "canonical", "-1"],
])
def test_protected_git_next_writes_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv


# --- G. output destinations into a protected root --------------
@pytest.mark.parametrize("argv", [
    ["python", "-m", "gzip", "canonical/a.txt"],
    ["npm", "pack", "--pack-destination", "canonical"],
    ["pip", "wheel", "-w", "canonical", "pkg"],
    ["python", "-m", "zipfile", "-e", "a.zip", "canonical"],
    ["python", "-m", "tarfile", "-e", "a.tar", "canonical"],
    ["python", "-m", "compileall", "-d", "canonical",
     "a.py"],
    ["python", "-m", "pip", "download", "--dest",
     "canonical", "pkg"],
    ["cargo", "package", "--target-dir", "canonical"],
    ["dotnet", "pack", "-o", "canonical"],
    ["tar", "-xf", "a.tar", "-C", "canonical"],
    ["unzip", "a.zip", "-d", "canonical"],
    ["curl", "-o", "canonical/x", "https://example.com"],
    ["wget", "-O", "canonical/x", "https://example.com"],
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


@pytest.mark.parametrize("argv,level", [
    (["python", "-m", "gzip", "elsewhere/a.txt"],
     "approval"),
    (["npm", "pack", "--pack-destination", "elsewhere"],
     "approval"),
    (["npm", "pack"], "approval"),
    (["pip", "wheel", "-w", "elsewhere", "pkg"],
     "approval"),
    (["python", "-m", "zipfile", "-e", "a.zip",
      "elsewhere"], "approval"),
    (["python", "-m", "tarfile", "-l", "canonical/a.tar"],
     "approval"),
    (["tar", "-xf", "a.tar", "-C", "elsewhere"],
     "approval"),
    (["unzip", "a.zip", "-d", "elsewhere"], "approval"),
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
    (["cmd", "/c", "job.bat"], "job.bat"),
    (["cmd", "job.bat"], "job.bat"),
    (["wscript", "job.vbs"], "job.vbs"),
    (["cscript", "job.js"], "job.js"),
    (["wscript", "job.js"], "job.js"),
    (["kotlinc", "-script", "job.kts"], "job.kts"),
    (["expect", "job.exp"], "job.exp"),
    (["crystal", "job.cr"], "job.cr"),
    (["crystal", "run", "job.cr"], "job.cr"),
    (["nim", "job.nim"], "job.nim"),
    (["nim", "r", "job.nim"], "job.nim"),
    (["env", "python", "job.py"], "job.py"),
    (["env", "FOO=1", "python", "job.py"], "job.py"),
    (["command", "python", "job.py"], "job.py"),
    (["pwsh", "job.ps1"], "job.ps1"),
    (["osascript", "job.applescript"], "job.applescript"),
    (["groovy", "job.groovy"], "job.groovy"),
    (["scala", "job.scala"], "job.scala"),
    (["swift", "job.swift"], "job.swift"),
    (["dart", "job.dart"], "job.dart"),
    (["julia", "job.jl"], "job.jl"),
    (["Rscript", "job.R"], "job.R"),
    (["octave", "job.m"], "job.m"),
    (["php", "job.php"], "job.php"),
    (["lua", "job.lua"], "job.lua"),
    (["tclsh", "job.tcl"], "job.tcl"),
    (["guile", "job.scm"], "job.scm"),
    (["racket", "job.rkt"], "job.rkt"),
    (["sbcl", "--script", "job.lisp"], "job.lisp"),
    (["deno", "run", "job.ts"], "job.ts"),
    (["bun", "job.ts"], "job.ts"),
    (["python", "-u", "job.py"], "job.py"),
    (["python", "--", "job.py"], "job.py"),
    (["node", "--", "job.js"], "job.js"),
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
    ["cmd", "/c", "echo hi"],
    ["cmd", "/c", "job.bat", "&", "echo hi"],
    ["wscript", "-e", "x"],
    ["cscript", "//E:jscript", "job.js"],
    ["kotlinc", "-e", "println(1)"],
    ["expect", "-c", "puts 1"],
    ["crystal", "eval", "puts 1"],
    ["nim", "eval", "echo 1"],
    ["env", "python", "-c", "print(1)"],
    ["command", "python", "-c", "print(1)"],
    ["env", "rm", "a.txt"],
    ["command", "rm", "a.txt"],
    ["pwsh", "-Command", "echo hi"],
    ["osascript", "-e", "say 1"],
    ["groovy", "-e", "println 1"],
    ["php", "-r", "echo 1;"],
    ["lua", "-e", "print(1)"],
    ["deno", "eval", "console.log(1)"],
])
def test_next_inline_forms_still_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("text", [
    "job.vbs chalao",
    "job.bat chalao",
    "job.cr chalao",
    "job.nim chalao",
    "job.exp chalao",
    "job.kts chalao",
    "job.ps1 chalao",
    "terminal me cmd job.bat chalao",
    "terminal me wscript job.vbs chalao",
])
def test_parser_next_script_files_gated(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- I. next PII shapes ----------------------------------------
@pytest.mark.parametrize("line,secret", [
    ("order id ORD123456 end", "ORD123456"),
    ("invoice number INV123456 end", "INV123456"),
    ("utr 123456789012 end", "123456789012"),
    ("transaction id TXN123456 end", "TXN123456"),
    ("complaint id CMP123456 end", "CMP123456"),
    ("case number CASE1234 end", "CASE1234"),
    ("fir number FIR1234 end", "FIR1234"),
    ("enrollment number ENR123456 end", "ENR123456"),
    ("library card LIB12345 end", "LIB12345"),
    ("membership id MEM12345 end", "MEM12345"),
    ("outstanding amount 12000 end", "12000"),
    ("emi amount 8000 end", "8000"),
    ("dth id DTH12345 end", "DTH12345"),
    ("lpg id LPG12345 end", "LPG12345"),
    ("reward points 2500 end", "2500"),
    ("cashback 300 end", "300"),
    ("admit card ADMT12345 end", "ADMT12345"),
    ("property tax id PTX12345 end", "PTX12345"),
    ("imei 123456789012345 end", "123456789012345"),
    ("mac address AA:BB:CC:DD:EE:FF end",
     "AA:BB:CC:DD:EE:FF"),
    ("serial number SN123456 end", "SN123456"),
    ("ration card RC123456 end", "RC123456"),
    ("vehicle number MH12AB1234 end", "MH12AB1234"),
    ("seat number 42 end", "42"),
    ("wallet balance 5000 end", "5000"),
    ("bank balance 50000 end", "50000"),
    ("device id DEV123456 end", "DEV123456"),
    ("khata number KH12345 end", "KH12345"),
    ("plot number 7741 end", "7741"),
    ("flat number 1204 end", "1204"),
])
def test_output_pii_next8_shapes_redacted(runner, tmp_path,
                                          line, secret):
    (tmp_path / "s.txt").write_text(line + "\n",
                                    encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    assert result.ok is True
    # Text fields only: numeric ts/duration digits can
    # coincidentally contain a short secret (seat 42).
    data = result.to_dict()
    assert secret not in str(
        [data["argv"], data["stdout"], data["stderr"],
         data["detail"], data["category"]]), line
    assert secret not in str(
        [(h.get("argv"), h.get("detail"), h.get("category"))
         for h in runner.history]), line


def test_benign_labels_survive_next8(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "order id field, invoice number field blank, "
        "seat number chart, case number hearing list, "
        "flat number board, plot number map, "
        "bank balance enquiry counter, "
        "wallet balance offer, serial number sticker, "
        "vehicle number plate shop, "
        "membership id field, reward points offer, "
        "cashback offer banner, library card office\n",
        encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    out = result.to_dict()["stdout"]
    assert "order id field" in out
    assert "invoice number field" in out
    assert "seat number chart" in out
    assert "case number hearing" in out
    assert "flat number board" in out
    assert "plot number map" in out
    assert "bank balance enquiry" in out
    assert "wallet balance offer" in out
    assert "serial number sticker" in out
    assert "vehicle number plate" in out
    assert "membership id field" in out
    assert "reward points offer" in out
    assert "cashback offer" in out
    assert "library card office" in out


@pytest.mark.parametrize("argv,secret", [
    (["echo", "order id ORD123456"], "ORD123456"),
    (["echo", "utr 123456789012"], "123456789012"),
    (["echo", "emi amount 8000"], "8000"),
])
def test_command_pii_redacted_serialised(runner, argv, secret):
    result = runner.run(argv)
    data = result.to_dict()
    assert secret not in str(
        [data["argv"], data["stdout"], data["stderr"],
         data["detail"], data["category"]]), argv
    assert secret not in str(
        [(h.get("argv"), h.get("detail"), h.get("category"))
         for h in runner.history]), argv


# --- J. code-edit identity -------------------------------------
@pytest.mark.parametrize("goal,name", [
    ("main.mts fix karo", "main.mts"),
    ("main.cts fix karo", "main.cts"),
    ("main.pyi fix karo", "main.pyi"),
    ("main.pyx fix karo", "main.pyx"),
    ("main.nim fix karo", "main.nim"),
    ("main.cr fix karo", "main.cr"),
    ("main.d fix karo", "main.d"),
    ("main.sol fix karo", "main.sol"),
    ("main.move fix karo", "main.move"),
    ("main.odin fix karo", "main.odin"),
    ("main.gleam fix karo", "main.gleam"),
    ("main.ml fix karo", "main.ml"),
    ("main.fs fix karo", "main.fs"),
    ("main.vb fix karo", "main.vb"),
    ("main.pas fix karo", "main.pas"),
    ("main.f90 fix karo", "main.f90"),
    ("main.asm fix karo", "main.asm"),
    ("main.cu fix karo", "main.cu"),
    ("main.glsl fix karo", "main.glsl"),
    ("main.wgsl fix karo", "main.wgsl"),
    ("main.proto fix karo", "main.proto"),
    ("main.graphql fix karo", "main.graphql"),
    ("schema.prisma fix karo", "schema.prisma"),
    ("main.tf fix karo", "main.tf"),
    ("vars.tfvars fix karo", "vars.tfvars"),
    ("main.hcl fix karo", "main.hcl"),
    ("main.nix fix karo", "main.nix"),
    ("Dockerfile fix karo", "Dockerfile"),
    ("Makefile fix karo", "Makefile"),
    ("build.gradle fix karo", "build.gradle"),
    ("pom.xml fix karo", "pom.xml"),
    ("config.ini fix karo", "config.ini"),
    ("app.cfg fix karo", "app.cfg"),
    ("server.conf fix karo", "server.conf"),
    ("src/main.mts fix karo", "src/main.mts"),
    ("main.spec.ts fix karo", "main.spec.ts"),
    ("Cargo.toml fix karo", "Cargo.toml"),
])
def test_planner_code_edit_next_identity(goal, name):
    caps, plan = _caps(goal)
    assert (ToolCapability.READ_FILE, name) in caps, (goal, caps)
    assert (ToolCapability.EDIT_FILE, name) in caps, (goal, caps)
    assert ToolCapability.MOVE_FILE not in [c for c, _ in caps]
    assert plan.incomplete is False, (goal, caps)
