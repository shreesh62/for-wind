"""files25: file/RustyFiles/terminal chaos holdouts.

Base defects probed on 3a96ce8e (tmp dirs/fakes only):
- mutate_file accepted Windows-invalid destinations the file
  tool refuses (con .txt, COM-superscript, trailing dot, ADS
  colon, 8.3 alias, ?*|" names, "..."), silently stripped
  leading/trailing spaces, and created case/unicode-normalisation
  twins of existing files.
- Destination appearing between the no-overwrite check and the
  operation was overwritten by copy/rename/move; a partial copy
  or a source that changed mid-copy left the wrong destination
  behind; copying a folder containing a symlink copied the
  link target's content from outside home into the tree before
  verification failed (and left it there).
- A source/destination spelled through a final-component link
  mutated the link target under the target's identity.
- Editor locked/read-only dialogs were auto-cancelled as
  "informational", silently abandoning the save.
- Terminal classify called quoted drive paths (ls "C:\\Users")
  and device names (type nul, ls CON) safe_read while the
  builtin lane refused them: approver/runner identity mismatch.
- preferred_file_manager accepted "RustyFiles.exe" (identity
  rustyfiles.exe.exe, never matches), "explorer.exe" as a
  preference, and "../../evil" as a spawnable manager.
- open_file on a folder claimed "Opened ... in RustyFiles"
  even when the manager exited nonzero immediately.
"""
from __future__ import annotations

import os
import shutil
import unicodedata
from pathlib import Path
from unittest import mock

import pytest

from friday.actions.file_tool import FileTool
from friday.actions.system import SystemActions
from friday.human import file_mutation
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.file_mutation import FileMutationError, mutate_file
from friday.terminal.runner import TerminalRunner, parse_command_string
from friday.windows.app_launch import preferred_file_manager, resolve_folder


@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "home"
    (h / "Documents").mkdir(parents=True)
    (h / "Documents" / "a.txt").write_text("hello", encoding="utf-8")
    return h


def names(home):
    return sorted(p.name for p in (home / "Documents").iterdir())


# -- (1) path traps --------------------------------------------------

@pytest.mark.parametrize("dest", [
    "con .txt", "COM¹.txt", "lpt²", "b.txt.", "b.txt ", " b.txt",
    "b.txt:evil", "PASSWO~1.txt", "b?.txt", "b*.txt", 'b".txt',
    "b|txt", "b<txt", "...", ".. .txt", "aux .md", "nul.txt ",
])
def test_mutation_refuses_windows_invalid_dest(home, dest):
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/a.txt", dest, home=home)
    assert names(home) == ["a.txt"]
    assert (home / "Documents" / "a.txt").read_text(encoding="utf-8") == "hello"


@pytest.mark.parametrize("dest", [
    "Documents/con .txt", "Documents/b.txt:stream",
    "Documents/sub /b.txt", "Documents/" + "x" * 300 + ".txt",
])
def test_mutation_refuses_invalid_dest_path_components(home, dest):
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt", dest, home=home)
    assert names(home) == ["a.txt"]


def test_mutation_mkdir_refuses_reserved_and_trailing(home):
    for dest in ("Documents/CON", "Documents/newdir.", "Documents/newdir "):
        with pytest.raises(FileMutationError):
            mutate_file("mkdir", dest, home=home)
    assert names(home) == ["a.txt"]


def test_mutation_case_collision_refused_twin_untouched(home):
    (home / "Documents" / "Report.txt").write_text("old", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/a.txt", "report.txt", home=home)
    assert (home / "Documents" / "Report.txt").read_text(encoding="utf-8") == "old"
    assert (home / "Documents" / "a.txt").read_text(encoding="utf-8") == "hello"
    assert "report.txt" not in names(home)


def test_mutation_unicode_normalisation_collision_refused(home):
    nfc = unicodedata.normalize("NFC", "café.txt")
    nfd = unicodedata.normalize("NFD", "café.txt")
    (home / "Documents" / nfc).write_text("cafe", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt", nfd, home=home)
    assert nfd not in names(home)


def test_mutation_case_only_rename_of_same_file_allowed(home):
    out = mutate_file("rename", "Documents/a.txt", "A.txt", home=home)
    assert "verified" in out
    assert names(home) == ["A.txt"]


def test_mutation_source_final_symlink_refused_target_untouched(home):
    (home / "Documents" / "real.txt").write_text("real", encoding="utf-8")
    os.symlink(home / "Documents" / "real.txt",
               home / "Documents" / "link.txt")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/link.txt", "moved.txt", home=home)
    assert (home / "Documents" / "real.txt").read_text(encoding="utf-8") == "real"
    assert (home / "Documents" / "link.txt").is_symlink()


def test_mutation_dest_broken_symlink_not_written_through(home):
    os.symlink(home / "Documents" / "ghost.txt",
               home / "Documents" / "b.txt")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt", "b.txt", home=home)
    assert not (home / "Documents" / "ghost.txt").exists()
    assert (home / "Documents" / "b.txt").is_symlink()


def test_mutation_symlink_parent_escape_still_refused(home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, home / "Documents" / "linkdir")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt",
                    "Documents/linkdir/stolen.txt", home=home)
    assert list(outside.iterdir()) == []


def test_mutation_non_regular_source_refused(home):
    if not hasattr(os, "mkfifo"):
        pytest.skip("POSIX fifo inapplicable here")
    os.mkfifo(home / "Documents" / "pipe")
    with pytest.raises(FileMutationError, match="not a regular|special"):
        mutate_file("copy", "Documents/pipe", "p.txt", home=home)
    assert "p.txt" not in names(home)


def test_mutation_hidden_and_ordinary_neighbours_still_work(home):
    (home / "Documents" / ".hidden.txt").write_text("h", encoding="utf-8")
    out = mutate_file("copy", "Documents/.hidden.txt", "vis.txt", home=home)
    assert "verified" in out
    out = mutate_file("copy", "Documents/a.txt", ".hidden2.txt", home=home)
    assert "verified" in out
    out = mutate_file("rename", "Documents/a.txt",
                      "my notes (final) v2.txt", home=home)
    assert "verified" in out


# -- (2) mutation races ----------------------------------------------

def _victim_during_hash(home, victim="b.txt", content="VICTIM"):
    real = file_mutation._sha256

    def racy(path):
        target = home / "Documents" / victim
        if not target.exists():
            target.write_text(content, encoding="utf-8")
        return real(path)
    return mock.patch.object(file_mutation, "_sha256", racy)


@pytest.mark.parametrize("op", ["copy", "rename", "move"])
def test_dest_appearing_mid_operation_never_overwritten(home, op):
    with _victim_during_hash(home):
        with pytest.raises(FileMutationError):
            mutate_file(op, "Documents/a.txt", "b.txt", home=home)
    assert (home / "Documents" / "b.txt").read_text(encoding="utf-8") == "VICTIM"
    assert (home / "Documents" / "a.txt").read_text(encoding="utf-8") == "hello"


def test_source_changing_mid_copy_cleans_destination(home):
    real = file_mutation._sha256
    state = {"done": False}

    def racy(path):
        digest = real(path)
        if not state["done"]:
            state["done"] = True
            (home / "Documents" / "a.txt").write_text("CHANGED", encoding="utf-8")
        return digest
    with mock.patch.object(file_mutation, "_sha256", racy):
        with pytest.raises(FileMutationError):
            mutate_file("copy", "Documents/a.txt", "b.txt", home=home)
    # No wrong-content destination left behind to block a retry.
    assert "b.txt" not in names(home)
    assert (home / "Documents" / "a.txt").read_text(encoding="utf-8") == "CHANGED"


def test_partial_copy_cleans_destination(home):
    def partial(src, dst, *a, **k):
        dst.write(b"part")
        raise OSError("disk gone")
    with mock.patch.object(shutil, "copyfileobj", partial):
        with pytest.raises(FileMutationError):
            mutate_file("copy", "Documents/a.txt", "b.txt", home=home)
    assert names(home) == ["a.txt"]


def test_partial_folder_copy_cleans_destination(home):
    proj = home / "Documents" / "proj"
    proj.mkdir()
    (proj / "x.txt").write_text("x", encoding="utf-8")

    def partial(src, dst, *a, **k):
        Path(dst).mkdir(exist_ok=True)
        (Path(dst) / "x.txt").write_text("part", encoding="utf-8")
        raise OSError("disk gone")
    with mock.patch.object(shutil, "copytree", partial):
        with pytest.raises(FileMutationError):
            mutate_file("copy", "Documents/proj", "proj2", home=home)
    assert "proj2" not in names(home)
    assert (proj / "x.txt").read_text(encoding="utf-8") == "x"


def test_folder_copy_with_symlink_escape_refused_before_copy(
        home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "s.txt").write_text("SECRET", encoding="utf-8")
    proj = home / "Documents" / "proj"
    proj.mkdir()
    (proj / "ok.txt").write_text("ok", encoding="utf-8")
    os.symlink(outside / "s.txt", proj / "link.txt")
    os.symlink(outside, proj / "linkdir")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/proj", "proj2", home=home)
    # The outside content must not have been copied anywhere.
    assert "proj2" not in names(home)


def test_folder_copy_with_secret_inside_refused(home):
    proj = home / "Documents" / "proj"
    proj.mkdir()
    (proj / "ok.txt").write_text("ok", encoding="utf-8")
    (proj / ".env").write_text("TOKEN=x", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/proj", "proj2", home=home)
    assert "proj2" not in names(home)


def test_folder_rename_with_symlink_inside_still_works(home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    proj = home / "Documents" / "proj"
    proj.mkdir()
    (proj / "ok.txt").write_text("ok", encoding="utf-8")
    os.symlink(outside, proj / "linkdir")
    out = mutate_file("rename", "Documents/proj", "proj2", home=home)
    assert "verified" in out
    assert (home / "Documents" / "proj2" / "linkdir").is_symlink()


def test_mkdir_race_victim_file_preserved(home):
    real_mkdir = Path.mkdir

    def racy(self, *a, **k):
        if self.name == "newdir" and not self.exists():
            self.write_text("VICTIM", encoding="utf-8")
        return real_mkdir(self, *a, **k)
    with mock.patch.object(Path, "mkdir", racy):
        with pytest.raises(FileMutationError):
            mutate_file("mkdir", "Documents/newdir", home=home)
    assert (home / "Documents" / "newdir").read_text(encoding="utf-8") == "VICTIM"


def test_delete_still_recycle_only_and_confirmed(home):
    recycled = []
    with pytest.raises(FileMutationError):
        mutate_file("delete", "Documents/a.txt", home=home,
                    recycle=lambda p: recycled.append(p))
    assert recycled == []
    out = mutate_file(
        "delete", "Documents/a.txt", home=home, confirmed=True,
        recycle=lambda p: (recycled.append(p), p.unlink()))
    assert "recycled verified" in out


# -- file tool neighbours ---------------------------------------------

def test_file_tool_case_and_unicode_twins_refused(tmp_path):
    ft = FileTool(output_dir=tmp_path)
    assert ft.create_file("Report.txt", "old").is_success
    result = ft.create_file("report.txt", "new")
    assert not result.is_success
    assert (tmp_path / "Report.txt").read_text(encoding="utf-8") == "old"
    # Exact listing, not exists(): on a case-insensitive
    # filesystem (Windows default) report.txt IS Report.txt.
    assert [p.name for p in tmp_path.iterdir()] == ["Report.txt"]
    nfc = unicodedata.normalize("NFC", "café.txt")
    nfd = unicodedata.normalize("NFD", "café.txt")
    assert ft.create_file(nfc, "cafe").is_success
    assert not ft.create_file(nfd, "new2").is_success
    names = [p.name for p in tmp_path.iterdir()]
    assert nfc in names and nfd not in names
    assert (tmp_path / nfc).read_text(encoding="utf-8") == "cafe"


def test_file_tool_readonly_overwrite_and_append_honest(tmp_path):
    ft = FileTool(output_dir=tmp_path)
    assert ft.create_file("ro.txt", "v1").is_success
    (tmp_path / "ro.txt").chmod(0o444)
    try:
        result = ft.create_file("ro.txt", "v2", approved=True)
        assert not result.is_success
        assert "read-only" in (result.error or "").lower()
        result = ft.append_file("ro.txt", "x")
        assert not result.is_success
        assert "read-only" in (result.error or "").lower()
        assert (tmp_path / "ro.txt").read_text(encoding="utf-8") == "v1"
    finally:
        (tmp_path / "ro.txt").chmod(0o644)


# -- (3) editor dialogs -----------------------------------------------

@pytest.mark.parametrize("texts,buttons,goal", [
    (["notes.txt is locked by another application"],
     ["Retry", "Cancel"], "save notes.txt"),
    (["This file is read-only. Save under a different name?"],
     ["Save As", "Cancel"], "save notes.txt"),
    (["Cannot save: the file is in use by another process"],
     ["Retry", "Save As", "Cancel"], "save a.txt"),
    (["The file has been modified by another program. "
      "Do you want to reload it?"],
     ["Reload", "Keep Mine", "Cancel"], "edit notes.txt"),
    (["Access is denied. a.txt may be read-only"],
     ["OK"], "save a.txt"),
])
def test_editor_conflict_dialogs_are_human_not_auto_cancel(
        texts, buttons, goal):
    d = classify_dialog(
        DialogSnapshot(title="Editor", texts=texts, buttons=buttons),
        goal=goal)
    assert d.action == "human", d
    assert d.button == ""


def test_unsaved_close_without_saving_button_honours_discard_goal():
    d = classify_dialog(
        DialogSnapshot(
            title="Editor",
            texts=["Unsaved changes will be lost if you close"],
            buttons=["Close Without Saving", "Cancel"]),
        goal="close the editor without saving")
    assert d.action == "click"
    assert d.button == "close without saving"


def test_unsaved_plain_close_still_steps_back():
    d = classify_dialog(
        DialogSnapshot(
            title="Notepad",
            texts=["Do you want to save changes to notes.txt?"],
            buttons=["Save", "Don't Save", "Cancel"]),
        goal="close notepad")
    assert d.action == "click" and d.button == "cancel"


# -- (4) terminal ------------------------------------------------------

@pytest.fixture()
def runner(tmp_path):
    (tmp_path / "a;rm.txt").write_text("quoted-content", encoding="utf-8")
    (tmp_path / "my file.txt").write_text("spaced", encoding="utf-8")
    return TerminalRunner(tmp_path)


@pytest.mark.parametrize("argv", [
    ["ls", "C:\\Users"], ["ls", "C:"], ["dir", "D:\\"],
    ["cat", "CON"], ["type", "nul"], ["ls", "con.txt"],
    ["cat", "aux .txt"], ["ls", "\\\\host\\share"],
    ["copy", "a.txt", "CON"], ["mkdir", "nul"],
])
def test_terminal_drive_and_device_operands_refused(runner, argv):
    assert runner.classify(argv).level == "refused", argv


@pytest.mark.parametrize("cmd", [
    "rm file.txt", "del file.txt", "Remove-Item x", "erase x",
    "rd /s x", "ls ../", "ls ../../etc", "cat ../secret",
    "ls ~", "ls ~/Documents", "find . -delete",
    "powershell -Command \"Remove-Item x\"", "cmd /c del x",
    "git -C ../ status", "ls %USERPROFILE%", "ls $HOME",
])
def test_terminal_destructive_and_escape_shapes_refused(runner, cmd):
    assert runner.classify(parse_command_string(cmd)).level == "refused"


@pytest.mark.parametrize("cmd", [
    "ls -la; rm -rf .", "ls && cat x", "ls | grep x",
    "echo $(whoami)", "echo `id`", "ls > out.txt",
    "git status; git push", "ls\nwhoami",
])
def test_terminal_injection_strings_refused_at_parse(cmd):
    with pytest.raises(ValueError):
        parse_command_string(cmd)


def test_terminal_quoted_args_are_data_not_injection(runner):
    result = runner.run_string('cat "a;rm.txt"')
    assert result.ok and "quoted-content" in result.stdout
    result = runner.run_string('cat "my file.txt"')
    assert result.ok and "spaced" in result.stdout
    result = runner.run_string("echo $HOME %PATH%")
    assert result.ok
    assert "$HOME" in result.stdout  # literal, never expanded


def test_terminal_move_copy_need_approval_not_safe(runner):
    for argv in (["move", "a", "b"], ["copy", "a", "b"],
                 ["ren", "a", "b"]):
        assert runner.classify(argv).level == "approval"


# -- (5) RustyFiles ----------------------------------------------------

@pytest.mark.parametrize("pref,expected", [
    ({"file_manager": "RustyFiles"}, "RustyFiles"),
    ({"file_manager": "RustyFiles.exe"}, "RustyFiles"),
    ({"file_manager": "  RustyFiles  "}, "RustyFiles"),
    ({"apps.file_manager": "RustyFiles"}, "RustyFiles"),
    ("RustyFiles", "RustyFiles"),
    ({"file_manager": "explorer"}, ""),
    ({"file_manager": "explorer.exe"}, ""),
    ({"file_manager": "File Explorer"}, ""),
    ({"file_manager": "../../evil"}, ""),
    ({"file_manager": "C:\\evil\\thing"}, ""),
    ({"file_manager": "rustyfiles; rm"}, ""),
])
def test_preferred_file_manager_validation(pref, expected):
    assert preferred_file_manager(pref) == expected


def test_resolve_folder_identity_is_rustyfiles_not_explorer(tmp_path):
    spec = resolve_folder(
        "Downloads", home=tmp_path,
        preferred_apps={"file_manager": "RustyFiles.exe"})
    assert spec.process_names == ("rustyfiles.exe",)
    assert "explorer" not in spec.process_names[0]


def test_open_folder_manager_exit_nonzero_is_not_success(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    folder = tmp_path / "Downloads"
    folder.mkdir()
    sa = SystemActions(preferred_apps={"file_manager": "RustyFiles"})

    class FakeProc:
        pid = 123

        def poll(self):
            return 1
    if hasattr(os, "startfile"):
        # Windows default lane is ShellExecute; a refusal
        # there is the honest failure (never really open).
        with mock.patch.object(
                os, "startfile",
                side_effect=OSError("shell refused")):
            result = sa.open_file(str(folder))
    else:
        with mock.patch.object(
                SystemActions, "_spawn",
                lambda self, c, a=(): FakeProc()):
            result = sa.open_file(str(folder))
    assert not result.is_success
    assert result.metadata.get("landed") is not True


def test_open_folder_manager_missing_is_honest_not_found(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    folder = tmp_path / "Downloads"
    folder.mkdir()
    sa = SystemActions(preferred_apps={"file_manager": "RustyFiles"})
    with mock.patch.object(
            SystemActions, "_spawn",
            side_effect=FileNotFoundError("no rusty")):
        result = sa.open_file(str(folder))
    assert not result.is_success
    assert result.error_category == "not_found"


def test_open_folder_goes_to_rustyfiles_resolved_path(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    folder = tmp_path / "Downloads"
    folder.mkdir()
    link = tmp_path / "linkfolder"
    os.symlink(folder, link)
    calls = []

    class FakeProc:
        pid = 124

        def poll(self):
            return None
    sa = SystemActions(preferred_apps={"file_manager": "RustyFiles"})
    with mock.patch.object(
            SystemActions, "_spawn",
            lambda self, c, a=(): calls.append((c, a)) or FakeProc()):
        result = sa.open_file(str(link))
    assert result.is_success
    assert calls and calls[0][0] == "rustyfiles"
    # Identity: the manager is handed the real folder, so its
    # window title/proof names Downloads, not the link spelling.
    assert calls[0][1] == (str(folder.resolve()),)
    assert result.evidence.raw.get("file_manager") == "RustyFiles"


def test_launch_explorer_names_profile_manager(tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    sa = SystemActions(preferred_apps={"file_manager": "RustyFiles"})
    result = sa.launch_app("explorer")
    assert result.is_success
    assert result.evidence.raw.get("command") == "rustyfiles"
    assert "RustyFiles" in result.message


def test_mutation_emoji_zwj_dest_allowed_bidi_spoof_refused(home):
    out = mutate_file("copy", "Documents/a.txt",
                      "family \U0001F468\u200d\U0001F469\u200d"
                      "\U0001F467.txt", home=home)
    assert "verified" in out
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt",
                    "notes\u202etxt.exe", home=home)


def test_rename_folder_victim_empty_dir_not_replaced(home):
    proj = home / "Documents" / "proj"
    proj.mkdir()
    (proj / "x.txt").write_text("x", encoding="utf-8")
    real = file_mutation._tree_stats

    def racy(path):
        stats = real(path)
        victim = home / "Documents" / "proj2"
        if not victim.exists():
            victim.mkdir()
        return stats
    with mock.patch.object(file_mutation, "_tree_stats", racy):
        with pytest.raises(FileMutationError):
            mutate_file("rename", "Documents/proj", "proj2",
                        home=home)
    assert (proj / "x.txt").read_text(encoding="utf-8") == "x"
    assert list((home / "Documents" / "proj2").iterdir()) == []


def test_cross_device_move_copies_verifies_then_removes(home):
    import errno as errno_mod

    def exdev(src, dst):
        raise OSError(errno_mod.EXDEV, "cross-device")
    with mock.patch.object(
            file_mutation, "_rename_noreplace", exdev):
        out = mutate_file("move", "Documents/a.txt", "b.txt",
                          home=home)
    assert "verified" in out
    assert not (home / "Documents" / "a.txt").exists()
    assert (home / "Documents" / "b.txt").read_text(encoding="utf-8") == "hello"


def test_terminal_run_string_drive_path_refused_end_to_end(runner):
    result = runner.run_string('ls "C:\\Users"')
    assert not result.ok
    result = runner.run_string("cat CON")
    assert not result.ok


def test_open_folder_default_opener_exit_nonzero_honest(
        tmp_path, monkeypatch):
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    folder = tmp_path / "Downloads"
    folder.mkdir()
    sa = SystemActions()  # no profile manager: OS default

    class FakeProc:
        pid = 125

        def poll(self):
            return 2
    # The exit-code lane is the POSIX opener process; on
    # Windows the default lane is ShellExecute (os.startfile,
    # no exit code) and really opening the folder would be
    # the only outcome. Simulate the opener lane on any host
    # by removing startfile, never really opening anything.
    monkeypatch.delattr(os, "startfile", raising=False)
    with mock.patch.object(
            SystemActions, "_spawn",
            lambda self, c, a=(): FakeProc()):
        result = sa.open_file(str(folder))
    assert not result.is_success
    assert result.metadata.get("landed") is not True


def test_open_folder_shellexecute_refusal_honest(
        tmp_path, monkeypatch):
    # Windows default lane simulated on any host: ShellExecute
    # refusing is a failure, accepting is success with the
    # effect honestly unmeasured.
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    folder = tmp_path / "Downloads"
    folder.mkdir()
    sa = SystemActions()
    monkeypatch.setattr(
        os, "startfile",
        mock.Mock(side_effect=OSError("shell refused")),
        raising=False)
    result = sa.open_file(str(folder))
    assert not result.is_success
    assert result.metadata.get("landed") is not True
    opened = []
    monkeypatch.setattr(
        os, "startfile", lambda p: opened.append(p),
        raising=False)
    result = sa.open_file(str(folder))
    assert result.is_success
    assert opened == [str(folder)]


# -- batch 2: other file lanes, same race shapes ----------------------

def test_file_tool_create_race_victim_preserved(tmp_path):
    ft = FileTool(output_dir=tmp_path / "out")

    def racy(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("VICTIM", encoding="utf-8")
        return None
    with mock.patch.object(
            FileTool, "_sibling_twin", staticmethod(racy)):
        result = ft.create_file("new.txt", "mine")
    assert not result.is_success
    assert (tmp_path / "out" / "new.txt").read_text(encoding="utf-8") == "VICTIM"


def test_file_tool_append_swap_refused(tmp_path):
    ft = FileTool(output_dir=tmp_path)
    assert ft.create_file("app.txt", "orig").is_success

    def swap(path):
        path.write_text("SWAPPED-CONTENT", encoding="utf-8")
        return False
    with mock.patch.object(
            FileTool, "_is_readonly", staticmethod(swap)):
        result = ft.append_file("app.txt", "+mine")
    assert not result.is_success
    assert (tmp_path / "app.txt").read_text(encoding="utf-8") == "SWAPPED-CONTENT"


def test_file_operator_copy_move_race_victim_preserved(tmp_path):
    import friday.windows.shell as shell
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable
    src = tmp_path / "src.txt"
    src.write_text("hello", encoding="utf-8")
    dst = tmp_path / "dst.txt"
    real_fp = shell.tree_fingerprint
    state = {"n": 0}

    def racy_fp(path):
        state["n"] += 1
        if state["n"] == 1 and not dst.exists():
            dst.write_text("VICTIM", encoding="utf-8")
        return real_fp(path)
    with mock.patch.object(shell, "tree_fingerprint", racy_fp):
        with pytest.raises(SurfaceUnavailable):
            FileOperator().copy(src, dst)
    assert dst.read_text(encoding="utf-8") == "VICTIM"
    assert src.read_text(encoding="utf-8") == "hello"
    dst.unlink()
    state["n"] = 0
    with mock.patch.object(shell, "tree_fingerprint", racy_fp):
        with pytest.raises(SurfaceUnavailable):
            FileOperator().move(src, dst)
    assert dst.read_text(encoding="utf-8") == "VICTIM"
    assert src.read_text(encoding="utf-8") == "hello"


def test_file_operator_partial_copy_cleans_destination(tmp_path):
    from friday.windows.shell import FileOperator
    src = tmp_path / "src.txt"
    src.write_text("hello", encoding="utf-8")
    dst = tmp_path / "dst.txt"

    def partial(s, d, *a, **k):
        d.write(b"part")
        raise OSError("disk gone")
    with mock.patch.object(shutil, "copyfileobj", partial):
        with pytest.raises(Exception):
            FileOperator().copy(src, dst)
    assert not dst.exists()
    assert src.read_text(encoding="utf-8") == "hello"


def test_listing_tilde_uses_injected_home_and_quote_escaped(tmp_path):
    from friday.human.os_actions import terminal_listing_command
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    (home / "it's mine").mkdir()
    command, marker, display = terminal_listing_command(
        "~/Documents", home=home)
    assert str(home / "Documents") in command
    command, marker, display = terminal_listing_command(
        "it's mine", home=home)
    # Single quote doubled inside the PowerShell literal; the
    # dictated text never breaks out of the quoted string.
    assert "it''s mine" in command
    for bad in ("Documents; rm", "$(whoami)", "`id`",
                "Documents | Out-File x", "\\\\host\\share"):
        with pytest.raises(ValueError):
            terminal_listing_command(bad, home=home)


def test_desktop_routines_file_manager_preference_validated():
    from friday.human.desktop_routines import (
        _preferred_file_manager, match_desktop_command)
    assert _preferred_file_manager(
        {"file_manager": "RustyFiles"}) == "rustyfiles"
    assert _preferred_file_manager(
        {"file_manager": "RustyFiles.exe"}) == "rustyfiles"
    assert _preferred_file_manager(
        {"file_manager": "../../evil"}) is None
    assert _preferred_file_manager(
        {"file_manager": "explorer.exe"}) is None
    plan = match_desktop_command(
        "open file explorer",
        preferred_apps={"file_manager": "RustyFiles.exe"})
    assert plan is not None
    assert plan.steps[0].target == "rustyfiles"
    assert plan.steps[0].expect == "RustyFiles"


def test_surface_write_file_refuses_link_and_bad_spelling(tmp_path):
    from friday.human.surfaces import (
        DesktopSurface, SurfaceUnavailable)
    surface = DesktopSurface.__new__(DesktopSurface)
    real = tmp_path / "real.txt"
    real.write_text("real", encoding="utf-8")
    link = tmp_path / "link.txt"
    os.symlink(real, link)
    with pytest.raises(SurfaceUnavailable):
        surface.write_file(str(link), "mine")
    assert real.read_text(encoding="utf-8") == "real"
    with pytest.raises(SurfaceUnavailable):
        surface.write_file(str(tmp_path / "notes.txt."), "mine")
    with pytest.raises(SurfaceUnavailable):
        surface.write_file(str(tmp_path / "CON.txt"), "mine")
    with pytest.raises(SurfaceUnavailable):
        surface.write_file(str(tmp_path / "none.txt"), None)
    assert not (tmp_path / "none.txt").exists()


def test_planner_compound_tail_not_silently_dropped():
    from friday.brain.planner import GoalPlanner
    planner = GoalPlanner()
    for text in (
            "list files in Downloads and delete a.txt",
            "copy a.txt to Documents and delete b.txt",
            "create folder Projects and delete a.txt"):
        plan = planner.heuristic_plan(text)
        steps = plan.steps if plan else []
        # Either the whole compound is planned (a delete step
        # exists) or nothing is planned here; never a partial
        # plan that silently drops the second action.
        assert not steps or any(
            s.action == "delete_file" for s in steps), (text, steps)
    plan = planner.heuristic_plan("list files in Downloads")
    assert plan is not None and plan.steps
    plan = planner.heuristic_plan("copy a.txt to Documents")
    assert plan is not None
    assert plan.steps[0].action == "copy_file"


def test_listing_drive_spelling_refused_off_windows(tmp_path):
    import sys
    from friday.human.os_actions import terminal_listing_command
    if sys.platform == "win32":
        pytest.skip("Windows resolves drive paths natively")
    with pytest.raises(ValueError):
        terminal_listing_command(
            "C:\\Windows", home=Path.home())
    with pytest.raises(ValueError):
        terminal_listing_command(
            "C:/Users", home=Path.home())
