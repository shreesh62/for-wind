"""Overlay61 holdouts: Windows typed-command argv + cmd builtins.

Overlay60 PC installer failed 4 terminal tests on Windows:
shlex posix=False kept quotes in argv, and dir/mkdir are cmd.exe
builtins with no executable to spawn.  Unseen variations here,
not the failing test strings.
"""
import pytest

from friday.terminal import TerminalRunner, parse_command_string

W = {"windows": True}


@pytest.mark.parametrize("text,argv", [
    ('git commit -m "fix the parser today"',
     ["git", "commit", "-m", "fix the parser today"]),
    (r'python "C:\My Projects\app\run.py" --fast',
     ["python", r"C:\My Projects\app\run.py", "--fast"]),
    (r'dir C:\Users\Public\Documents',
     ["dir", r"C:\Users\Public\Documents"]),
    (r'git log --grep="a \"quoted\" word"',
     ["git", "log", '--grep=a "quoted" word']),
    ('echo "" done', ["echo", "", "done"]),
    ('echo a"b c"d', ["echo", "ab cd"]),
    (r'copy "in dir\a.txt" "out dir\\"', None),  # see below
    ("winget   list\t--name  Git", ["winget", "list", "--name",
                                      "Git"]),
    ('grep -e "two words" notes.txt',
     ["grep", "-e", "two words", "notes.txt"]),
])
def test_windows_argv(text, argv):
    if argv is None:
        # Trailing \\ before closing quote: one literal backslash,
        # quote still closes (MSVC rule).
        argv = ["copy", r"in dir\a.txt", "out dir\\"]
    assert parse_command_string(text, **W) == argv


@pytest.mark.parametrize("text,argv", [
    # Single quotes group on Windows too: quoted metachars are
    # argv data, exactly as on POSIX (windows run2 cluster B).
    ("echo 'a; b'", ["echo", "a; b"]),
    ("echo 'a && b'", ["echo", "a && b"]),
    ("grep '>' notes.txt", ["grep", ">", "notes.txt"]),
    ("grep '|' notes.txt", ["grep", "|", "notes.txt"]),
    ("git commit -m 'fix a > b'",
     ["git", "commit", "-m", "fix a > b"]),
    ("echo 'a  b'", ["echo", "a  b"]),
    ("echo a'b'c", ["echo", "abc"]),
    ("echo ''", ["echo", ""]),
    (r"echo 'it'\''s'", ["echo", "it's"]),
    (r"echo a\;b", ["echo", "a;b"]),
    # Backslashes inside single quotes / before ordinary
    # characters stay literal path separators.
    (r"echo 'C:\My Docs\a;b.txt'",
     ["echo", r"C:\My Docs\a;b.txt"]),
    # A single quote inside double quotes is literal data.
    ('echo "it\'s > fine"', ["echo", "it's > fine"]),
])
def test_windows_single_quoted_metachars_are_data(text, argv):
    assert parse_command_string(text, **W) == argv


def test_windows_unquoted_chaining_still_refused_beside_quotes():
    # Quoting one metachar never licenses an unquoted twin.
    for text in ("echo 'a|b' | cat", "echo > '>'",
                 "echo ';' ; rm x", r"echo a\\;b",
                 "echo 'unterminated"):
        with pytest.raises(ValueError):
            parse_command_string(text, **W)


def test_windows_unterminated_quote_refused():
    with pytest.raises(ValueError):
        parse_command_string('git commit -m "never ends', **W)
    with pytest.raises(ValueError):
        # \" is a literal quote, so this never closes either.
        parse_command_string(r'echo "ends with slash\"', **W)


def test_windows_chaining_still_refused():
    for text in ('dir & del x', 'dir ; del x', 'echo hi > f.txt',
                 'echo $(whoami)'):
        with pytest.raises(ValueError):
            parse_command_string(text, **W)


def test_posix_quotes_unchanged():
    assert parse_command_string(
        "git commit -m 'hello world'", windows=False) == \
        ["git", "commit", "-m", "hello world"]


@pytest.fixture()
def runner(tmp_path):
    (tmp_path / "note.txt").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    return TerminalRunner(tmp_path)


def test_builtin_dir_and_type(runner):
    r = runner.run(["dir"])
    assert r.ok and "note.txt" in r.stdout, r
    r = runner.run(["dir", "/b"])
    assert r.ok and "note.txt" in r.stdout.splitlines()
    r = runner.run(["type", "note.txt"])
    assert r.ok and "beta" in r.stdout
    r = runner.run(["echo", "hello", "there"])
    assert r.ok and r.stdout.strip() == "hello there"
    assert runner.run(["pwd"]).ok
    assert runner.run(["ver"]).ok


def test_builtin_mkdir_copy_move_ren(runner, tmp_path):
    r = runner.run(["mkdir", "made"])
    assert r.classification == "approval" and not r.ok
    assert not (tmp_path / "made").exists()
    r = runner.run(["mkdir", "made"], approved=True)
    assert r.ok and (tmp_path / "made").is_dir(), r
    r = runner.run(["copy", "note.txt", "made/copy.txt"],
                   approved=True)
    assert r.ok and (tmp_path / "made/copy.txt").is_file()
    r = runner.run(["ren", "made/copy.txt", "made/renamed.txt"],
                   approved=True)
    assert r.ok and (tmp_path / "made/renamed.txt").is_file()
    r = runner.run(["move", "made/renamed.txt", "moved.txt"],
                   approved=True)
    assert r.ok and (tmp_path / "moved.txt").is_file()


def test_builtin_never_overwrites_or_escapes(runner, tmp_path):
    (tmp_path / "other.txt").write_text("keep me\n", encoding="utf-8")
    r = runner.run(["copy", "note.txt", "other.txt"],
                   approved=True)
    assert not r.ok
    assert (tmp_path / "other.txt").read_text(encoding="utf-8") == "keep me\n"
    r = runner.run(["mkdir", "../outside61"], approved=True)
    assert not r.ok
    assert not (tmp_path.parent / "outside61").exists()
    r = runner.run(["type", "../outside61.txt"])
    assert not r.ok
    r = runner.run(["dir", ".."])
    assert not r.ok


def test_builtin_secret_paths_still_refused(runner, tmp_path):
    (tmp_path / ".env").write_text("X=1\n", encoding="utf-8")
    assert runner.run(["type", ".env"]).classification == "refused"
    r = runner.run(["copy", ".env", "leak.txt"], approved=True)
    assert r.classification == "refused"
    assert not (tmp_path / "leak.txt").exists()


def test_run_string_windows_style_end_to_end(runner, tmp_path):
    # Typed form through the same parse the panel uses; on POSIX
    # this exercises shlex, the windows=True cases above pin the
    # Windows tokeniser itself.
    r = runner.run_string('echo "two words"')
    assert r.ok and "two words" in r.stdout
