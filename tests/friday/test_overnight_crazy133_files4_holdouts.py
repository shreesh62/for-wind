"""crazy133 files/RustyFiles round 4 holdouts.

Unseen neighbours of files25/crazy54/fileops55/crazy75/
crazy109/crazy119. Probed red at base a4e84e52: "Search
Documents for invoice" (and contents/AppData/computer
spellings) went to Google, "search files for X in ROOT"
searched the literal "files for X"; copy/move "as <name>",
"from ROOT to ROOT", rename/delete "in/from ROOT" were
unplanned or polluted the destination ("Documents as
summary.pdf", "Documents tomorrow", "Documents without
overwriting", move-but-keep-original); delete/copy/compress
of two named files invented one file named "a and b";
"Open Downloads with RustyFiles", manager-first Marathi and
folder-in-manager shapes dropped the manager identity or
invented an app; Hindi bulk-rename without an extension
planned Spotify; show/list empty folders, ke/ki recent,
ki properties and Hindi disk-in-root were unplanned;
recent_files accepted now=nan/inf and called files
not-future; properties of a file inside a hidden folder
said hidden=False; bulk extensions accepted a bare string
(silently matching nothing), an empty list and a compound
".tar.gz" that matched nothing, recursive="yes" coerced;
search query kept surrounding spaces as literal identity;
delete's recycle backend leaked a raw PermissionError and
extract ENOSPC said only "(OSError)". Tmp/fakes only;
recycle is a fake; nothing permanent, no PC, no sends.
"""
from __future__ import annotations

import errno
import json
import os
import unicodedata
import zipfile
from pathlib import Path
from unittest import mock

import pytest

from friday.brain.planner import GoalPlanner
from friday.human import file_ops
from friday.human.file_mutation import FileMutationError, mutate_file
from friday.human.file_ops import FileOpsError


@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "home"
    for name in ("Desktop", "Documents", "Downloads",
                 "Pictures", "Music", "Videos"):
        (h / name).mkdir(parents=True)
    return h


def doc(home, name, content="x"):
    p = home / "Documents" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def one(text):
    p = plan(text)
    assert p is not None and len(p.steps) == 1, (text, p)
    return p.steps[0]


def assert_honest_no_plan(text):
    p = plan(text)
    assert p is None or p.steps == [], (text, p)
    if p is not None:
        assert p.source == "none", (text, p)


# -- planner: local search is never web ---------------------------

@pytest.mark.parametrize("text,query,mode", [
    ("Search Documents for invoice", "invoice", "name"),
    ("Search Downloads for pdf files", ".pdf", "name"),
    ("Search contents of Documents for invoice",
     "invoice", "content"),
    ("Search Documents contents for invoice",
     "invoice", "content"),
    ("Search for invoice inside Documents", "invoice", "name"),
    ("Look in Documents for invoice", "invoice", "name"),
    ("Find in Documents for invoice", "invoice", "name"),
    ("Search files for invoice in Documents",
     "invoice", "name"),
    ("Documents ke andar invoice dhundo", "invoice", "name"),
])
def test_search_root_for_shapes_stay_local(text, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == "Documents" or \
        step.target == "Downloads"
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


@pytest.mark.parametrize("text", [
    "Search Documents for hidden files",
    "Search AppData for invoice",
    "Search my computer for invoice",
    "Search the computer for report.pdf",
    "Find report.pdf on my computer",
    "Search Documents for files larger than 100 MB",
])
def test_search_unowned_local_shapes_decline_not_web(text):
    assert_honest_no_plan(text)


# -- planner: copy/move/rename/delete identity --------------------

@pytest.mark.parametrize("text,action,src,dest", [
    ("Copy report.pdf to Documents as summary.pdf",
     "copy_file", "report.pdf", "Documents/summary.pdf"),
    ("Move report.pdf to Documents as summary.pdf",
     "move_file", "report.pdf", "Documents/summary.pdf"),
    ("Copy report.pdf from Documents to Downloads",
     "copy_file", "Documents/report.pdf", "Downloads"),
    ("Move report.pdf from Documents to Downloads",
     "move_file", "Documents/report.pdf", "Downloads"),
    ("Move report.pdf from Documents to Downloads "
     "as summary.pdf",
     "move_file", "Documents/report.pdf",
     "Downloads/summary.pdf"),
    ("Rename report.pdf in Documents to summary.pdf",
     "rename_file", "Documents/report.pdf", "summary.pdf"),
    ("Delete report.pdf from Documents",
     "delete_file", "Documents/report.pdf", ""),
    ("Delete report.pdf in Documents",
     "delete_file", "Documents/report.pdf", ""),
])
def test_mutation_from_as_in_identity(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


@pytest.mark.parametrize("text,action,dest", [
    ("Copy report.pdf to Documents without overwriting",
     "copy_file", "Documents"),
    ("Copy report.pdf to Documents, don't overwrite",
     "copy_file", "Documents"),
    ("Copy report.pdf to Documents but do not overwrite",
     "copy_file", "Documents"),
    ("Copy report.pdf to Documents only if it does not exist",
     "copy_file", "Documents"),
    ("Copy report.pdf to Documents and keep the original",
     "copy_file", "Documents"),
])
def test_no_overwrite_constraint_preserved_not_dest(text, action,
                                                   dest):
    # The lane never overwrites, so the constraint is the
    # plan's own semantics; it must not become a folder name.
    step = one(text)
    assert step.action == action and step.text == dest


@pytest.mark.parametrize("text", [
    "Move report.pdf to Documents but keep the original",
    "Copy report.pdf to Documents tomorrow",
    "Move report.pdf to Documents later",
    "Delete report.pdf and notes.txt",
    "Copy report.pdf and notes.txt to Downloads",
    "Move report.pdf and notes.txt to Documents",
    "Compress report.pdf and notes.txt into bundle.zip",
    "Create folder Projects and Reports in Documents",
    "Create a file notes.txt in Documents",
    "Documents madhe notes.txt file banav",
    # Devanagari mkdir planned since crazy162 (was an
    # absent-lane decline here).
    "report.pdf हटव",
])
def test_contradictory_deferred_multi_absent_decline(text):
    assert_honest_no_plan(text)


# -- planner: RustyFiles vs Explorer identity ---------------------

@pytest.mark.parametrize("text,target,manager", [
    ("Open Downloads with RustyFiles",
     "downloads", "rustyfiles"),
    ("Open Downloads with Explorer", "downloads", "explorer"),
    ("Open Downloads folder with RustyFiles",
     "downloads", "rustyfiles"),
    ("Show Downloads with RustyFiles",
     "downloads", "rustyfiles"),
    ("Downloads RustyFiles me kholo",
     "downloads", "rustyfiles"),
    ("Downloads Explorer madhe ughad",
     "downloads", "explorer"),
    ("RustyFiles madhe Downloads ughad",
     "downloads", "rustyfiles"),
    ("Explorer madhe Downloads ughad",
     "downloads", "explorer"),
    ("Open Documents/Proj in RustyFiles",
     "~/Documents/Proj", "rustyfiles"),
    ("Open Documents/Proj with Explorer",
     "~/Documents/Proj", "explorer"),
])
def test_manager_identity_every_spelling(text, target, manager):
    step = one(text)
    assert step.action == "open"
    assert step.target.lower() == target.lower()
    assert step.text == f"open-with:{manager}"


@pytest.mark.parametrize("text", [
    "Open AppData in RustyFiles",
    "Open AppData with Explorer",
    "Open report.pdf with RustyFiles",
    "Show report.pdf in RustyFiles",
])
def test_manager_unknown_root_and_reveal_decline(text):
    assert_honest_no_plan(text)


# -- planner: bulk/empty/recent/properties/disk HI-MR -------------

@pytest.mark.parametrize("text", [
    "Downloads ke sab files ke naam ke aage x- lagao",
    "Downloads ki sab files ke naam ke aage x- lagao",
])
def test_bulk_hindi_no_extension_is_preview_not_spotify(text):
    step = one(text)
    assert step.action == "preview_bulk_rename"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {"prefix": "x-"}


@pytest.mark.parametrize("text", [
    "Show empty folders in Downloads",
    "List empty folders in Downloads",
    "Downloads me khali folder dikhao",
    "Downloads madhe rikame folder dakhav",
])
def test_show_empty_folders_is_preview_only(text):
    step = one(text)
    assert step.action == "preview_empty_folders"
    assert step.target == "Downloads"


@pytest.mark.parametrize("text", [
    "Confirm empty folders cleanup",
    "Confirm the empty folder deletion",
])
def test_confirm_empty_cleanup_spellings(text):
    assert one(text).action == "confirm_empty_cleanup"


@pytest.mark.parametrize("text,action,target,spec", [
    ("Downloads ke recent files dikhao",
     "list_recent_files", "Downloads", {"limit": 20}),
    ("Downloads ki recent files dikhao",
     "list_recent_files", "Downloads", {"limit": 20}),
    ("Show recent 5 files in Downloads",
     "list_recent_files", "Downloads", {"limit": 5}),
    ("report.pdf ki properties dikhao",
     "file_properties", "report.pdf", None),
    ("Documents me disk space kitna bacha hai",
     "check_disk_space", "Documents", None),
    ("Disk space Documents me kitna hai",
     "check_disk_space", "Documents", None),
])
def test_recent_properties_disk_hi_shapes(text, action, target,
                                         spec):
    step = one(text)
    assert step.action == action and step.target == target
    if spec is not None:
        assert json.loads(step.text) == spec


# -- API: exact read-back, no-overwrite, twins --------------------

def test_mkdir_existing_folder_vs_file_vs_twin(home):
    doc(home, "x.txt")
    with pytest.raises(FileMutationError):
        mutate_file("mkdir", "Documents/x.txt", home=home)
    with pytest.raises(FileMutationError):
        mutate_file("mkdir", "Documents/X.TXT", home=home)
    out = mutate_file("mkdir", "Documents/Proj", home=home)
    assert "verified" in out
    assert (home / "Documents/Proj").is_dir()


def test_copy_folder_preserves_empty_subfolder(home):
    doc(home, "Proj/a.txt", "aa")
    (home / "Documents/Proj/empty").mkdir()
    mutate_file("copy", "Documents/Proj", "Downloads",
                home=home)
    assert (home / "Downloads/Proj/empty").is_dir()
    assert (home / "Downloads/Proj/a.txt").read_text(
        encoding="utf-8") == "aa"


def test_hardlink_alias_never_overwritten_delete_one_name(home):
    src = doc(home, "a.txt", "same")
    os.link(src, home / "Documents/b.txt")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt",
                    "Documents/b.txt", home=home)
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/a.txt", "b.txt",
                    home=home)
    mutate_file("delete", "Documents/a.txt", home=home,
                confirmed=True, recycle=lambda p: p.unlink())
    assert (home / "Documents/b.txt").read_text(
        encoding="utf-8") == "same"


@pytest.mark.parametrize("confirmed", [1, "yes", None])
def test_delete_confirmation_is_exact(home, confirmed):
    doc(home, "a.txt")
    with pytest.raises(FileMutationError):
        mutate_file("delete", "Documents/a.txt", home=home,
                    confirmed=confirmed,
                    recycle=lambda p: p.unlink())
    assert (home / "Documents/a.txt").exists()


def test_delete_recycle_locked_is_named_not_raw(home):
    doc(home, "a.txt")

    def locked(_p):
        raise OSError(errno.EACCES, "locked")

    with pytest.raises(FileMutationError) as caught:
        mutate_file("delete", "Documents/a.txt", home=home,
                    confirmed=True, recycle=locked)
    assert "locked" in str(caught.value)
    assert (home / "Documents/a.txt").exists()


def test_delete_recycle_cancel_propagates(home):
    doc(home, "a.txt")

    def cancel(_p):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        mutate_file("delete", "Documents/a.txt", home=home,
                    confirmed=True, recycle=cancel)
    assert (home / "Documents/a.txt").exists()


def test_move_folder_cross_device_verified(home):
    doc(home, "Proj/a.txt", "a")
    doc(home, "Proj/sub/b.txt", "bb")
    from friday.human import file_mutation

    def exdev(_s, _d):
        raise OSError(errno.EXDEV, "cross-device")

    with mock.patch.object(file_mutation, "_rename_noreplace",
                           exdev):
        out = mutate_file("move", "Documents/Proj",
                          "Downloads", home=home)
    assert "verified" in out
    assert not (home / "Documents/Proj").exists()
    assert (home / "Downloads/Proj/sub/b.txt").read_text(
        encoding="utf-8") == "bb"


def test_unicode_devanagari_names_roundtrip(home):
    name = "दस्तावेज़-रिपोर्ट.txt"
    doc(home, name, "नमस्ते")
    mutate_file("copy", f"Documents/{name}", "Downloads",
                home=home)
    assert (home / "Downloads" / name).read_text(
        encoding="utf-8") == "नमस्ते"
    out = file_ops.search_files(
        "Documents", "नमस्ते", home=home, mode="content")
    assert [m["path"] for m in out["matches"]] == [
        f"~/Documents/{name}"]
    assert out["complete"] is True


def test_search_literal_regex_and_casefold(home):
    doc(home, "a.txt", "Straße needle.* [x]\n")
    for query in ("STRASSE", "needle.*", "[x]"):
        out = file_ops.search_files(
            "Documents", query, home=home, mode="content")
        assert len(out["matches"]) == 1, query
    out = file_ops.search_files(
        "Documents", "needle.+", home=home, mode="content")
    assert out["matches"] == [] and out["complete"] is True


def test_search_query_surrounding_space_is_not_identity(home):
    doc(home, "a.txt", "needle")
    out = file_ops.search_files(
        "Documents", "  needle  ", home=home, mode="content")
    assert len(out["matches"]) == 1
    assert out["query"] == "needle"


def test_search_special_file_incomplete_not_absent(home):
    if not hasattr(os, "mkfifo"):
        pytest.skip("POSIX fifo inapplicable here")
    os.mkfifo(home / "Documents/pipe")
    out = file_ops.search_files("Documents", "pipe", home=home)
    assert out["matches"] == []
    assert out["skipped"]["special"] == 1
    assert out["complete"] is False


# -- API: bulk/empty plan strictness ------------------------------

def test_bulk_extensions_type_and_compound_identity(home):
    (home / "Downloads/a.tar.gz").write_text(
        "x", encoding="utf-8")
    (home / "Downloads/b.gz").write_text("x", encoding="utf-8")
    (home / "Downloads/c.txt").write_text("x", encoding="utf-8")
    plan_obj = file_ops.preview_bulk_rename(
        "Downloads", home=home, prefix="x-",
        extensions=[".tar.gz"])
    assert plan_obj.preview_lines() == [
        "a.tar.gz -> x-a.tar.gz"]
    with pytest.raises(FileOpsError):
        file_ops.preview_bulk_rename(
            "Downloads", home=home, prefix="x-",
            extensions="tar.gz")
    with pytest.raises(FileOpsError):
        file_ops.preview_bulk_rename(
            "Downloads", home=home, prefix="x-",
            extensions=[])
    with pytest.raises(FileOpsError):
        file_ops.preview_bulk_rename(
            "Downloads", home=home, prefix="x-",
            recursive="yes")


def test_bulk_staging_name_victim_kept_counts_exact(home):
    for name in ("a.txt", "b.txt"):
        (home / "Downloads" / name).write_text(
            name, encoding="utf-8")
    plan_obj = file_ops.preview_bulk_rename(
        "Downloads", home=home, prefix="x-")
    victim = home / "Downloads" / (
        f".jarvis-rename-{plan_obj.token[:8]}-1.tmp")
    victim.write_text("victim", encoding="utf-8")
    with pytest.raises(FileOpsError) as caught:
        file_ops.apply_bulk_rename(plan_obj, confirmed=True)
    assert "0 of 2" in str(caught.value)
    assert victim.read_text(encoding="utf-8") == "victim"
    assert (home / "Downloads/a.txt").exists()
    assert (home / "Downloads/b.txt").exists()


def test_empty_cleanup_cancel_counts_in_notes(home):
    (home / "Downloads/a/b").mkdir(parents=True)
    (home / "Downloads/c").mkdir()
    plan_obj = file_ops.preview_empty_folders(
        "Downloads", home=home)
    calls = []

    def recycle(path):
        calls.append(path.name)
        if len(calls) == 2:
            raise KeyboardInterrupt
        path.rmdir()

    with pytest.raises(KeyboardInterrupt) as caught:
        file_ops.apply_empty_cleanup(
            plan_obj, confirmed=True, recycle=recycle)
    notes = " ".join(
        getattr(caught.value, "__notes__", []))
    assert "1 of 3" in notes
    assert (home / "Downloads/c").is_dir()


def test_empty_cleanup_noop_recycle_counts_zero(home):
    (home / "Downloads/a").mkdir()
    (home / "Downloads/b").mkdir()
    plan_obj = file_ops.preview_empty_folders(
        "Downloads", home=home)
    with pytest.raises(FileOpsError) as caught:
        file_ops.apply_empty_cleanup(
            plan_obj, confirmed=True, recycle=lambda p: None)
    assert "0 of 2" in str(caught.value)


# -- API: recent/properties/disk honesty --------------------------

@pytest.mark.parametrize("now", [float("nan"), float("inf"),
                                 float("-inf")])
def test_recent_nonfinite_now_refused(home, now):
    doc(home, "a.txt")
    with pytest.raises(FileOpsError):
        file_ops.recent_files("Documents", home=home, now=now)


def test_properties_hidden_ancestor_and_compound_ext(home):
    doc(home, ".hiddenDir/f.txt", "x")
    out = file_ops.file_properties(
        "Documents/.hiddenDir/f.txt", home=home)
    assert out["hidden"] is True
    doc(home, "archive.tar.gz", "1234")
    out = file_ops.file_properties(
        "Documents/archive.tar.gz", home=home)
    assert out["extension"] == ".gz" and out["size"] == 4
    assert out["hidden"] is False


@pytest.mark.parametrize("usage", [
    (1000.0, 0, 1000), (1000, 0, "x"), (1000, -1, 0),
    (0, 0, 0), {"total": 1},
])
def test_disk_malformed_figures_refused(home, usage):
    with pytest.raises(FileOpsError):
        file_ops.disk_space(
            "Documents", home=home, usage=lambda p: usage)


def test_properties_fifo_refused(home):
    if not hasattr(os, "mkfifo"):
        pytest.skip("POSIX fifo inapplicable here")
    os.mkfifo(home / "Documents/pipe")
    with pytest.raises(FileOpsError):
        file_ops.file_properties("Documents/pipe", home=home)


# -- API: archive strictness --------------------------------------

def _zip(home, members, name="Downloads/a.zip"):
    archive = home / name
    with zipfile.ZipFile(archive, "w") as z:
        for member, content in members:
            z.writestr(member, content)
    return archive


def test_extract_uppercase_and_dot_members(home):
    _zip(home, [("./x.txt", "hi"), ("y//z.txt", "yo")],
         name="Downloads/A.ZIP")
    out = file_ops.extract_archive(
        "Downloads/A.ZIP", "Documents/out", home=home)
    assert out["verified"] is True and out["files"] == 2
    assert (home / "Documents/out/x.txt").read_text(
        encoding="utf-8") == "hi"
    assert (home / "Documents/out/y/z.txt").read_text(
        encoding="utf-8") == "yo"


def test_extract_unicode_twin_members_refused(home):
    nfc = unicodedata.normalize("NFC", "café.txt")
    nfd = unicodedata.normalize("NFD", "café.txt")
    _zip(home, [(nfc, "1"), (nfd, "2")])
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/a.zip", "Documents/out", home=home)
    assert not (home / "Documents/out").exists()


@pytest.mark.parametrize("member", [
    "sub\\.env", ".../x.txt", "x.txt/..", "./.env",
])
def test_extract_spelling_members_refused(home, member):
    _zip(home, [(member, "hi"), ("ok.txt", "ok")])
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/a.zip", "Documents/out", home=home)
    assert not (home / "Documents/out").exists()


def test_extract_enospc_named_and_partial_removed(home):
    _zip(home, [("x.txt", "hello")])
    real_open = Path.open

    def enospc(self, *a, **k):
        if a and a[0] == "xb":
            raise OSError(errno.ENOSPC, "full")
        return real_open(self, *a, **k)

    with mock.patch.object(Path, "open", enospc):
        with pytest.raises(FileOpsError) as caught:
            file_ops.extract_archive(
                "Downloads/a.zip", "Documents/out", home=home)
    assert "disk full" in str(caught.value)
    assert not (home / "Documents/out").exists()


def test_compress_empty_file_and_dest_identity(home):
    doc(home, "empty.txt", "")
    out = file_ops.compress_archive(
        "Documents/empty.txt", "Downloads/e.zip", home=home)
    assert out["verified"] is True and out["bytes"] == 0
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/empty.txt", "Downloads/e.tar.gz",
            home=home)
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/empty.txt", "Documents/nope/a.zip",
            home=home)


# -- API: protected roots, copy-out allowed -----------------------

def test_protected_copy_out_reads_allowed_writes_refused(home):
    vault = home / "Documents/Vault"
    vault.mkdir()
    (vault / "a.txt").write_text("x", encoding="utf-8")
    doc(home, "b.txt", "y")
    roots = [vault]
    mutate_file("copy", "Documents/Vault/a.txt", "Downloads",
                home=home, protected_roots=roots)
    assert (home / "Downloads/a.txt").exists()
    # Reads of the protected tree stay allowed.
    out = file_ops.search_files(
        "Documents/Vault", "a", home=home)
    assert len(out["matches"]) == 1
    assert file_ops.file_properties(
        "Documents/Vault/a.txt", home=home)["size"] == 1
    for op, src, dest in (
            ("copy", "Documents/b.txt", "Documents/Vault"),
            ("move", "Documents/Vault/a.txt", "Downloads"),
            ("rename", "Documents/Vault/a.txt", "c.txt"),
            ("mkdir", "Documents/Vault/new", "")):
        with pytest.raises(FileMutationError):
            mutate_file(op, src, dest, home=home,
                        confirmed=True, protected_roots=roots)
    with pytest.raises(FileMutationError):
        mutate_file("delete", "Documents/Vault/a.txt",
                    home=home, confirmed=True,
                    recycle=lambda p: p.unlink(),
                    protected_roots=roots)
    assert (vault / "a.txt").exists()
