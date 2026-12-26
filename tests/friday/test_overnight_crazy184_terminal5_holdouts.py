"""Crazy184 terminal round5 holdouts (VM only, fakes/tmp).

Deeper than crazy166/138/116/87: conditional/thinking/maybe/
dictation/deferred terminal mentions stay inert in EN/HI/MR/
Devanagari (planner included, Devanagari negation never emits
a RUN_COMMAND carrying the negation word), pure git reads are
safe_read in runner and parser while their write forms gate,
chaining/quoting exactness in parser+planner+tokeniser,
protected-root write destinations refuse however spelled
(archive/fetch/target-directory/cwd-relative), script approval
is bound to a preview digest of the exact file that will run
(cwd identity included), serialised output drops the next PII
shapes, and timeout/kill/signal honesty. Command strings are
inert classifier inputs; executed programs are tmp fakes only.
"""
import os
import time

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


# --- A. conditional/reported/thinking mentions are inert -------
@pytest.mark.parametrize("text", [
    "agar terminal me terraform apply chalau to kya hoga",
    "jar terminal madhe terraform apply chalavla tar kay hoil",
    "if I run terraform apply in terminal what happens",
    "अगर टर्मिनल में terraform apply चलाऊं तो क्या होगा",
    "जर टर्मिनल मध्ये terraform apply चालवलं तर काय होईल",
    "soch raha hu terminal me git push chalau",
    "soch rahi hu terminal me git push chalau",
    "vichar karto terminal madhe git push chalavu",
    "thinking of running git push in terminal",
    "सोच रहा हूं टर्मिनल में git push चलाऊं",
    "विचार करतो टर्मिनल मध्ये git push चालवू",
    "maybe run git push in terminal",
    "perhaps run terraform apply in terminal",
    "likho terminal me git push chalao",
    "type terminal me git push chalao",
    "screenshot me dikha terminal me git push chalao",
    "video me dikha terminal me git push chalao",
    "page par likha hai terminal me git push chalao",
    "kal terminal me terraform apply chalana",
    "कल टर्मिनल में terraform apply चलाना",
    "terraform apply chalana chahiye kya",
    "terraform apply chalao ka",
    "terraform apply kya hota hai",
    "terraform apply mhanje kay",
    "terraform apply म्हणजे काय",
    "git push chalana chahiye kya",
    "terminal me terraform apply mat chalao",
    "टर्मिनल में terraform apply मत चलाओ",
    "terminal madhe terraform apply chalavu nako",
    "टर्मिनल मध्ये terraform apply चालवू नको",
])
def test_inert_terminal_mentions_never_run(text):
    p = parse(text)
    assert p.intent != "terminal", (text, p.intent, p.slots)
    assert p.consequential is False, (text, p.intent, p.slots)
    runs, _plan = _runs(text)
    assert runs == [], (text, runs)


def test_conditional_action_clause_still_gated():
    # A real conditional instruction (not a what-happens
    # question) is operator work and stays gated.
    p = parse("agar tests pass ho jaye to git push chalao")
    assert p.consequential is True, (p.intent, p.slots)
    # A fresh own imperative after a mention is the user's
    # command and stays gated.
    p = parse("usne kaha git push chalao aur tum "
              "terraform apply chalao")
    assert p.consequential is True, (p.intent, p.slots)


# --- B. unseen programs gate in every frame language -----------
@pytest.mark.parametrize("text", [
    "run terraform apply in terminal",
    "run rsync -av a b in terminal",
    "run scp file.txt user@host in terminal",
    "run reg add HKCU x in terminal",
    "run schtasks /create /tn x in terminal",
    "run dism /online /restorehealth in terminal",
    "run msiexec /i app.msi in terminal",
    "run nmap -sV example.com in terminal",
    "run tcpdump -i eth0 in terminal",
    "terminal me helm install x chart chalao",
    "terminal me cargo publish chalao",
    "terminal me npm publish chalao",
    "terminal me deno run main.ts chalao",
    "terminal me sqlite3 app.db chalao",
    "terminal me redis-cli flushall chalao",
    "terminal me aws s3 rm s3://bucket/x chalao",
    "terminal me gh repo delete x chalao",
    "terminal me pandoc a.md -o a.pdf chalao",
    "terminal me zip -r a.zip folder chalao",
    "terminal me openssl genrsa -out key.pem chalao",
    "terminal madhe terraform destroy chalav",
    "टर्मिनल में terraform apply चलाओ",
    "टर्मिनल मध्ये terraform destroy चालव",
    "शेल में rsync -av a b चलाओ",
    "कन्सोल मध्ये helm install x चालव",
    "cmd me terraform apply chalao",
    "powershell me terraform apply chalao",
    "open terminal and run terraform apply",
    "execute terraform apply",
])
def test_unseen_programs_gated_all_frames(text):
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


# --- C. pure git reads are safe; write forms gate --------------
@pytest.mark.parametrize("argv", [
    ["git", "rev-list", "--count", "HEAD"],
    ["git", "ls-tree", "HEAD"],
    ["git", "cat-file", "-p", "HEAD"],
    ["git", "grep", "TODO"],
    ["git", "reflog"],
    ["git", "reflog", "show"],
    ["git", "name-rev", "HEAD"],
    ["git", "for-each-ref"],
    ["git", "count-objects", "-v"],
    ["git", "merge-base", "HEAD", "main"],
    ["git", "show-ref"],
    ["git", "diff-tree", "--no-commit-id", "-r", "HEAD"],
])
def test_runner_git_pure_reads_safe(runner, argv):
    assert runner.classify(argv).level == "safe_read", argv


@pytest.mark.parametrize("argv", [
    ["git", "reflog", "expire", "--expire=now", "--all"],
    ["git", "reflog", "delete", "HEAD@{0}"],
    ["git", "grep", "--open-files-in-pager=calc", "TODO"],
    ["git", "grep", "-O", "calc", "TODO"],
    ["git", "cat-file", "--batch"],
    ["git", "cat-file", "--batch-command"],
    ["git", "rev-list", "--output=out.txt", "HEAD"],
    ["git", "ls-remote", "origin"],
    ["git", "var", "-l"],
])
def test_runner_git_read_write_forms_gate(runner, argv):
    assert runner.classify(argv).level != "safe_read", argv


@pytest.mark.parametrize("text", [
    "terminal me git rev-list --count HEAD chalao",
    "terminal me git ls-tree HEAD chalao",
    "terminal me git cat-file -p HEAD chalao",
    "terminal me git grep TODO chalao",
    "terminal me git reflog chalao",
    "terminal me git name-rev HEAD chalao",
    "terminal me git for-each-ref chalao",
    "terminal me git count-objects -v chalao",
    "टर्मिनल में git rev-list --count HEAD चलाओ",
    "टर्मिनल मध्ये git ls-tree HEAD चालव",
    "terminal madhe git grep TODO chalav",
])
def test_parser_git_pure_reads_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("text", [
    "terminal me git reflog expire --expire=now --all chalao",
    "terminal me git reflog delete chalao",
    "terminal me git grep --open-files-in-pager=calc TODO chalao",
    "terminal me git ls-remote origin chalao",
    "terminal me rg TODO chalao",
    "terminal me tree chalao",
    "terminal me npm view react version chalao",
    "terminal me npm outdated chalao",
])
def test_parser_approval_neighbours_gated(text):
    # Runner approval lane (network/recursive/pager) gates at
    # the conversation layer too; never safe_read by drift.
    p = parse(text)
    assert p.consequential is True, (text, p.intent, p.slots)


def test_git_pure_read_runs_real(runner, tmp_path):
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=tmp_path,
                   check=True)
    (tmp_path / "a.txt").write_text("TODO here\n",
                                    encoding="utf-8")
    subprocess.run(["git", "add", "a.txt"], cwd=tmp_path,
                   check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "init"], cwd=tmp_path, check=True)
    for argv in (["git", "rev-list", "--count", "HEAD"],
                 ["git", "ls-tree", "HEAD"],
                 ["git", "grep", "TODO"],
                 ["git", "count-objects", "-v"]):
        result = runner.run(argv)
        assert result.ok is True, (argv, result.detail,
                                   result.stderr)


# --- D. chaining/quoting exactness -----------------------------
@pytest.mark.parametrize("text,argv", [
    ("echo 'a && b'", ["echo", "a && b"]),
    ('echo "a && b"', ["echo", "a && b"]),
    ("echo 'a;b'", ["echo", "a;b"]),
    ("echo a\\;b", ["echo", "a;b"]),
    ("grep -e 'a|b' notes.txt",
     ["grep", "-e", "a|b", "notes.txt"]),
    ("echo 'a  b'", ["echo", "a  b"]),
    ("echo a'b'c", ["echo", "abc"]),
    ("echo ''", ["echo", ""]),
    ("echo 'it'\\''s'", ["echo", "it's"]),
    ('echo "say \\"hi\\""', ["echo", 'say "hi"']),
    ("git commit -m 'fix a > b'",
     ["git", "commit", "-m", "fix a > b"]),
])
def test_quoted_shapes_exact_argv(text, argv):
    assert parse_command_string(text) == argv


@pytest.mark.parametrize("text", [
    "echo a;b",
    "echo 'a|b' | cat",
    "echo hi & echo bye",
    "echo hi && echo bye",
    "echo hi || echo bye",
    "echo $(whoami)",
    "echo `whoami`",
    "echo ${HOME}",
    "echo hi > out.txt",
    "echo hi >> out.txt",
    "echo hi 2> err.txt",
    "echo 'unterminated",
    'echo "unterminated',
    "echo hi\necho bye",
    "git status && git push",
    "cat notes.txt | grep x",
])
def test_chaining_shapes_refused(runner, text):
    with pytest.raises(ValueError):
        parse_command_string(text)
    result = runner.run_string(text)
    assert result.ok is False
    assert result.classification == "refused", text


@pytest.mark.parametrize("goal,command", [
    ("run echo 'a && b' in terminal", "echo 'a && b'"),
    ("terminal me echo 'a && b' chalao", "echo 'a && b'"),
    ("run git commit -m 'fix a > b' in terminal",
     "git commit -m 'fix a > b'"),
    ("run git log --oneline -5 in terminal",
     "git log --oneline -5"),
    ("टर्मिनल मध्ये git log --oneline -5 चालव",
     "git log --oneline -5"),
    ("terminal me ls -la chalao", "ls -la"),
])
def test_planner_quoted_command_exact(goal, command):
    runs, _plan = _runs(goal)
    assert runs == [command], goal


@pytest.mark.parametrize("goal", [
    "run git status && git push in terminal",
    "terminal me git status && git push chalao",
    "terminal me git status; git push chalao",
    "terminal me git status | grep x chalao",
    "टर्मिनल में git status चलाओ और git push चलाओ",
    "terminal madhe git status chalav ani git push chalav",
])
def test_planner_chain_never_merged(goal):
    runs, plan = _runs(goal)
    for target in runs:
        assert "push" not in target, (goal, runs)
        assert "&&" not in target and "|" not in target
        assert ";" not in target, (goal, runs)
    assert plan.incomplete is True, (goal, runs)
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


# --- E. protected write destinations refuse --------------------
@pytest.mark.parametrize("argv", [
    ["tar", "-czf", "canonical/a.tgz", "folder"],
    ["tar", "-cf", "canonical/a.tar", "folder"],
    ["tar", "--file=canonical/a.tar", "-c", "folder"],
    ["tar", "-f", "canonical/a.tar", "-c", "folder"],
    ["zip", "-r", "canonical/a.zip", "folder"],
    ["zip", "canonical/a.zip", "a.txt"],
    ["7z", "a", "canonical/a.7z", "folder"],
    ["7z", "x", "a.7z", "-ocanonical"],
    ["unzip", "a.zip", "-d", "canonical"],
    ["tar", "-xf", "a.tgz", "-C", "canonical"],
    ["robocopy", "folder", "canonical"],
    ["xcopy", "folder", "canonical"],
    ["curl", "-o", "canonical/x.sh",
     "https://example.com/x"],
    ["curl", "--output=canonical/x.sh",
     "https://example.com/x"],
    ["wget", "-O", "canonical/x", "https://example.com/x"],
    ["wget", "-P", "canonical", "https://example.com/x"],
    ["ffmpeg", "-i", "a.mp4", "canonical/b.mp4"],
    ["mkdir", "canonical/new"],
    ["touch", "canonical/new.txt"],
    ["cp", "a.txt", "canonical/b.txt"],
    ["cp", "-t", "canonical", "a.txt"],
    ["cp", "--target-directory=canonical", "a.txt"],
    ["cp", "-tcanonical", "a.txt"],
    ["mv", "-t", "canonical", "a.txt"],
    ["git", "clone", "https://example.com/x", "canonical/x"],
])
def test_protected_destinations_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level == "refused", argv
    result = r.run(argv, approved=True)
    assert result.ok is False, argv
    assert result.classification == "refused", argv


@pytest.mark.parametrize("argv", [
    ["mkdir", "newdir"],
    ["touch", "new.txt"],
    ["tar", "-czf", "a.tgz", "sub"],
    ["zip", "-r", "a.zip", "sub"],
    ["unzip", "a.zip"],
    ["tar", "-xf", "a.tgz"],
    ["curl", "-O", "https://example.com/x.sh"],
    ["wget", "https://example.com/x"],
    ["cp", "../a.txt", "b.txt"],
])
def test_protected_cwd_writes_refused(tmp_path, argv):
    prot = tmp_path / "canonical"
    (prot / "sub").mkdir(parents=True)
    (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    result = r.run(argv, approved=True, cwd="canonical")
    assert result.ok is False, (argv, result.detail)
    assert result.classification == "refused", (
        argv, result.classification, result.detail)
    assert sorted(p.name for p in prot.iterdir()) == ["sub"]


@pytest.mark.parametrize("argv", [
    ["cp", "canonical/a.txt", "b.txt"],
    ["tar", "-czf", "a.tgz", "canonical"],
    ["zip", "-r", "a.zip", "canonical"],
    ["cat", "canonical/notes.txt"],
    ["ls", "canonical"],
    ["git", "-C", "canonical", "status"],
    ["git", "-C", "canonical", "rev-list", "--count", "HEAD"],
])
def test_protected_reads_stay_allowed(tmp_path, argv):
    prot = tmp_path / "canonical"
    prot.mkdir()
    r = TerminalRunner(tmp_path, protected_roots=[prot])
    assert r.classify(argv).level != "refused", argv


# --- F. cwd identity -------------------------------------------
def test_cwd_relative_operands_identity(runner, tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "notes.txt").write_text("root-notes\n",
                                        encoding="utf-8")
    (tmp_path / "sub" / "notes.txt").write_text(
        "sub-notes\n", encoding="utf-8")
    assert runner.run(["cat", "notes.txt"]).stdout.strip() \
        == "root-notes"
    result = runner.run(["cat", "notes.txt"], cwd="sub")
    assert result.stdout.strip() == "sub-notes"
    assert result.cwd == str((tmp_path / "sub").resolve())
    # .. from inside stays inside the root and reads the
    # root file, judged from the cwd it will run in.
    result = runner.run(["cat", "../notes.txt"], cwd="sub")
    assert result.ok is True, result.detail
    assert result.stdout.strip() == "root-notes"
    # Escape from the root still refuses from any cwd.
    result = runner.run(["cat", "../../etc/hosts"], cwd="sub")
    assert result.ok is False
    assert result.classification == "refused"


def test_cwd_spellings_same_identity(runner, tmp_path):
    (tmp_path / "sub dir").mkdir()
    (tmp_path / "sub").mkdir()
    want = str((tmp_path / "sub").resolve())
    for cwd in ("sub", "sub/", "./sub", "sub/.",
                "sub/../sub"):
        result = runner.run(["pwd"], cwd=cwd)
        assert result.ok is True, cwd
        assert result.cwd == want, cwd
    result = runner.run(["pwd"], cwd="sub dir")
    assert result.cwd == str((tmp_path / "sub dir").resolve())
    for cwd in ("..", "../", "/tmp", "nonexistent"):
        result = runner.run(["pwd"], cwd=cwd)
        assert result.ok is False, cwd
        assert result.classification == "refused", cwd


# --- G. script preview approval binding ------------------------
def test_script_preview_digest_binds_content(runner, tmp_path):
    script = tmp_path / "job.py"
    script.write_text("print('previewed')\n", encoding="utf-8")
    preview = runner.preview(["python", "job.py"])
    assert preview["classification"] == "approval"
    assert preview["script"]["path"].endswith("job.py")
    assert "previewed" in preview["script"]["preview"]
    assert len(preview["script"]["sha256"]) == 64
    assert len(preview["digest"]) == 64
    # Unchanged script runs under its preview approval.
    result = runner.run(["python", "job.py"], approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is True, result.detail
    assert "previewed" in result.stdout


def test_script_changed_after_preview_refused(runner, tmp_path):
    script = tmp_path / "job.py"
    script.write_text("print('previewed')\n", encoding="utf-8")
    preview = runner.preview(["python", "job.py"])
    script.write_text("print('swapped')\n", encoding="utf-8")
    result = runner.run(["python", "job.py"], approved=True,
                        approved_preview=preview["digest"])
    assert result.ok is False
    assert result.classification == "refused"
    assert "preview" in result.detail
    assert "swapped" not in result.stdout


def test_preview_is_not_approval_itself(runner, tmp_path):
    (tmp_path / "job.py").write_text("print('x')\n",
                                     encoding="utf-8")
    preview = runner.preview(["python", "job.py"])
    result = runner.run(["python", "job.py"],
                        approved_preview=preview["digest"])
    assert result.ok is False
    assert result.classification == "approval"
    assert "x" not in result.stdout


def test_preview_binds_argv_and_cwd(runner, tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "job.py").write_text("print('root-job')\n",
                                     encoding="utf-8")
    (tmp_path / "sub" / "job.py").write_text(
        "print('sub-job')\n", encoding="utf-8")
    root_preview = runner.preview(["python", "job.py"])
    sub_preview = runner.preview(["python", "job.py"],
                                 cwd="sub")
    # Same argv, different cwd: different file, different
    # digest, and the preview names the file that will run.
    assert root_preview["digest"] != sub_preview["digest"]
    assert "root-job" in root_preview["script"]["preview"]
    assert "sub-job" in sub_preview["script"]["preview"]
    result = runner.run(["python", "job.py"], approved=True,
                        cwd="sub",
                        approved_preview=root_preview["digest"])
    assert result.ok is False
    assert "sub-job" not in result.stdout
    result = runner.run(["python", "job.py"], approved=True,
                        cwd="sub",
                        approved_preview=sub_preview["digest"])
    assert result.ok is True, result.detail
    assert "sub-job" in result.stdout
    # A different argv under the same digest refuses too.
    result = runner.run(["python", "job.py", "--flag"],
                        approved=True,
                        approved_preview=root_preview["digest"])
    assert result.ok is False


def test_preview_redacts_script_secrets(runner, tmp_path):
    (tmp_path / "job.py").write_text(
        "api_key = 'supersecretvalue123'\nprint('ok')\n",
        encoding="utf-8")
    preview = runner.preview(["python", "job.py"])
    assert "supersecretvalue123" not in str(preview)


def test_preview_non_script_command(runner):
    preview = runner.preview(["git", "push"])
    assert preview["classification"] == "approval"
    assert preview["script"] is None
    assert len(preview["digest"]) == 64
    other = runner.preview(["git", "pull"])
    assert other["digest"] != preview["digest"]


# --- H. output redaction, next PII shapes ----------------------
@pytest.mark.parametrize("line,secret", [
    ("phone 09876543210 end", "09876543210"),
    ("phone 91-98765-43210 end", "98765"),
    ("dob 2009-02-01 end", "2009-02-01"),
    ("date of birth: 1 Feb 2009 end", "1 Feb 2009"),
    ("born 01/02/2009 end", "01/02/2009"),
    ("residence: 123 MG Road Thane", "MG Road"),
    ("home address: 123 MG Road Thane", "MG Road"),
    ("lat 19.2183 lon 72.9781 end", "19.2183"),
    ("coordinates 19.2183,72.9781 end", "19.2183"),
    ("ipv6 fe80::1ff:fe23:4567 end", "fe80::1ff"),
    ("ipv6 fd00::1234 end", "fd00::1234"),
    ("ifsc HDFC0001234 end", "HDFC0001234"),
    ("passport A1234567 end", "A1234567"),
    ("account 12345678901234 end", "12345678901234"),
    ("otp 482913 end", "482913"),
    ("cvv 123 end", "123"),
    ("upi 9876543210@paytm end", "9876543210@paytm"),
])
def test_output_pii_next_shapes_redacted(runner, tmp_path,
                                          line, secret):
    (tmp_path / "s.txt").write_text(line + "\n",
                                    encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    assert result.ok is True
    # Text fields only: numeric ts/duration digits in the
    # serialised dict/history can coincidentally contain a
    # short secret (cvv 123) without anything leaking.
    data = result.to_dict()
    assert secret not in str(
        [data["argv"], data["stdout"], data["stderr"],
         data["detail"], data["category"]]), line
    assert secret not in str(
        [(h.get("argv"), h.get("detail"), h.get("category"))
         for h in runner.history]), line


def test_benign_output_survives_redaction(runner, tmp_path):
    (tmp_path / "s.txt").write_text(
        "build 2026 ok, 42 tests passed in 3.5s\n",
        encoding="utf-8")
    result = runner.run(["cat", "s.txt"])
    assert "42 tests passed" in result.to_dict()["stdout"]


# --- I. timeout/kill/signal honesty ----------------------------
def test_timeout_partial_output_honest(runner, tmp_path):
    (tmp_path / "sleep.py").write_text(
        "import time; print('start', flush=True); "
        "time.sleep(30); print('end')\n", encoding="utf-8")
    started = time.time()
    result = runner.run(["python", "sleep.py"], approved=True,
                        timeout_s=1)
    assert result.ok is False and result.timed_out is True
    assert "start" in result.stdout
    assert "end" not in result.stdout
    assert time.time() - started < 10
    data = result.to_dict()
    assert data["ok"] is False and data["timed_out"] is True


def test_timeout_kills_grandchildren(runner, tmp_path):
    (tmp_path / "spawn.py").write_text(
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', "
        "\"import time; time.sleep(2); "
        "open('grandchild.txt', 'w').write('x')\"])\n"
        "time.sleep(30)\n", encoding="utf-8")
    result = runner.run(["python", "spawn.py"], approved=True,
                        timeout_s=1)
    assert result.ok is False and result.timed_out is True
    time.sleep(3)
    assert not (tmp_path / "grandchild.txt").exists()


@pytest.mark.parametrize("bad", [
    0, -1, float("inf"), float("nan"), "5", True, 3601,
])
def test_bad_timeout_refused(runner, bad):
    result = runner.run(["echo", "hi"], timeout_s=bad)
    assert result.ok is False
    assert result.classification == "refused"
    assert "hi" not in result.stdout


@pytest.mark.parametrize("val", ["false", 1, None, 0, ""])
def test_corrupt_kill_state_reads_tripped(tmp_path, val):
    r = TerminalRunner(tmp_path, kill_check=lambda: val)
    result = r.run(["echo", "hi"])
    assert result.ok is False
    assert "kill" in result.detail
    assert "hi" not in result.stdout


def test_signal_and_partial_exit_honest(runner, tmp_path):
    (tmp_path / "sig.py").write_text(
        "import os, signal; "
        "os.kill(os.getpid(), signal.SIGKILL)\n",
        encoding="utf-8")
    result = runner.run(["python", "sig.py"], approved=True)
    # POSIX reports death by SIGKILL as -9; Windows has no
    # signal returncode, only a nonzero exit code.
    assert result.ok is False
    if os.name == "nt":
        assert result.returncode not in (0, None)
    else:
        assert result.returncode == -9
    assert result.to_dict()["ok"] is False
    (tmp_path / "part.py").write_text(
        "print('partial'); raise SystemExit(3)\n",
        encoding="utf-8")
    result = runner.run(["python", "part.py"], approved=True)
    assert result.ok is False and result.returncode == 3
    assert "partial" in result.stdout
    assert result.to_dict()["ok"] is False
