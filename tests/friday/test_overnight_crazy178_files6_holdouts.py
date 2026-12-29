"""crazy178 files round 6 holdouts.

Unseen neighbours of crazy162 round 5. Probed red at base
b2f308ab: overwrite tails ("replace if exists", "replace
the old one", extract "overwriting existing files") were
swallowed as destination names; HI/MR reported speech
("usne kaha report.pdf delete karo") planned a delete of
a garbage name; same-name disambiguation ("in Downloads
not Documents", "Documents wala report.pdf kholo", "the
Downloads report.pdf") opened garbage/app identities and
"open both/every report.pdf" invented one file; locate/
dhundo-verb-first/show-me, copy-kar-do, se/madhun source
folders, rename-as/naam-do/naav-de/naam-badal-kar, zip-me-
daalo/bana-do, archive kholo/ughad with a named folder,
trash/kachra delete spellings, duplicate question forms,
sabse-naye recent, dry-run bulk preview and Devanagari/
quoted file names were unplanned; system-path mutations
planned. API: copying/moving an unreadable (locked)
source leaked a raw PermissionError with an absolute
path instead of the named FileMutationError. Tmp/fakes
only; recycle is a fake; nothing permanent, no PC, no
sends, RustyFiles rule untouched.
"""
from __future__ import annotations

import errno
import json
import os
import unicodedata
import zipfile
from unittest import mock

import pytest

from friday.brain.planner import GoalPlanner
from friday.human import file_ops
from friday.human.file_mutation import FileMutationError, mutate_file
from friday.human.file_ops import FileOpsError

@pytest.fixture()
def needs_perms(tmp_path):
    probe = tmp_path / "perm-probe"
    probe.write_text("x", encoding="utf-8")
    os.chmod(probe, 0)
    try:
        probe.read_text(encoding="utf-8")
    except PermissionError:
        return
    finally:
        os.chmod(probe, 0o644)
    pytest.skip("chmod locks do not bind this user")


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


def one(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None and len(p.steps) == 1, (text, p)
    return p.steps[0]


def assert_honest_no_plan(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is None or p.steps == [], (text, p)
    if p is not None:
        assert p.source == "none", (text, p)


# -- planner: find / open identity EN/HI/MR/Devanagari -----

@pytest.mark.parametrize("text,root", [
    ("Locate report.pdf in Documents", "Documents"),
    ("report.pdf dhundo Downloads me", "Downloads"),
    ("Show me report.pdf in Downloads", "Downloads"),
    ("report.pdf dikhao Downloads me", "Downloads"),
    ("Downloads madhe report.pdf shodha", "Downloads"),
])
def test_find_locate_show_identity(text, root):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == root
    assert json.loads(step.text) == {
        "query": "report.pdf", "mode": "name"}


@pytest.mark.parametrize("text,target", [
    ("Open report.pdf in Downloads not Documents",
     "~/Downloads/report.pdf"),
    ("Open the Downloads report.pdf",
     "~/Downloads/report.pdf"),
    ("Documents wala report.pdf kholo",
     "~/Documents/report.pdf"),
    ("Documents madhil report.pdf ughad",
     "~/Documents/report.pdf"),
    ("दस्तावेज़ वाली report.pdf खोलो",
     "~/Documents/report.pdf"),
    ("Open रिपोर्ट.pdf in Documents",
     "~/Documents/रिपोर्ट.pdf"),
    ("Open 'my report final.pdf' in Documents",
     "~/Documents/my report final.pdf"),
])
def test_open_same_name_disambiguation(text, target):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "open", target, "")


@pytest.mark.parametrize("text", [
    "Open both report.pdf files",
    "Open every report.pdf",
    "Delete both report.pdf files",
    "Delete report.pdf in Downloads, not the one in "
    "Documents and not the one in Desktop",
])
def test_ambiguous_multi_identity_declines(text):
    # The last shape names two exclusions; only the single
    # exclusion below is owned, the rest must not guess.
    if "Desktop" in text:
        assert_honest_no_plan(text)
    else:
        assert_honest_no_plan(text)


def test_delete_not_the_other_twin_identity():
    step = one("Delete report.pdf in Downloads, not the "
               "one in Documents")
    assert (step.action, step.target) == (
        "delete_file", "Downloads/report.pdf")


# -- planner: copy/move/rename vocab ------------------------

@pytest.mark.parametrize("text,action,src,dest", [
    ("report.pdf ko Downloads me copy kar do",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf Downloads la copy kar",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf Documents se Downloads me le jao",
     "move_file", "Documents/report.pdf", "Downloads"),
    ("report.pdf Documents madhun Downloads madhe halav",
     "move_file", "Documents/report.pdf", "Downloads"),
    ("दस्तावेज़ से report.pdf डाउनलोड में ले जाओ",
     "move_file", "Documents/report.pdf", "Downloads"),
    ("Copy मेरा-नोट.txt to Downloads",
     "copy_file", "मेरा-नोट.txt", "Downloads"),
    ("Rename report.pdf as final.pdf",
     "rename_file", "report.pdf", "final.pdf"),
    ("report.pdf ko final.pdf naam do",
     "rename_file", "report.pdf", "final.pdf"),
    ("report.pdf la final.pdf naav de",
     "rename_file", "report.pdf", "final.pdf"),
    ("report.pdf ka naam badal kar final.pdf karo",
     "rename_file", "report.pdf", "final.pdf"),
    ("report.pdf का नाम बदलकर final.pdf करो",
     "rename_file", "report.pdf", "final.pdf"),
])
def test_mutation_vocab_round6(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


# -- planner: zip / extract vocab, preview gating -----------

@pytest.mark.parametrize("text,src", [
    ("report.pdf ko zip me daalo", "report.pdf"),
    ("Projects folder ko zip bana do", "Projects"),
    ("Projects folder zip bana do", "Projects"),
])
def test_compress_daalo_bana_do(text, src):
    step = one(text)
    assert step.action == "compress_archive"
    assert step.target == src


@pytest.mark.parametrize("text", [
    "bundle.zip kholo Documents me",
    "bundle.zip ughad Documents madhe",
    "bundle.zip खोलो दस्तावेज़ में",
    "bundle.zip ko khol kar Documents me rakho",
])
def test_extract_kholo_named_folder(text):
    step = one(text)
    assert step.action == "extract_archive"
    assert step.target == "bundle.zip"
    assert json.loads(step.text) == {
        "dest": "Documents/bundle"}


@pytest.mark.parametrize("text", [
    "Zip all pdf files in Documents",
    "Zip report.pdf and summary.pdf",
    "Extract bundle.zip here",
    "Extract bundle.zip to Documents overwriting "
    "existing files",
    "Zip report.pdf to bundle.zip overwriting it",
])
def test_archive_ambiguous_or_overwrite_declines(text):
    assert_honest_no_plan(text)


def test_dry_run_bulk_is_preview_only():
    step = one("Dry run rename all txt files in Downloads "
               "with prefix x-")
    assert step.action == "preview_bulk_rename"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "prefix": "x-", "extensions": [".txt"]}


def test_preview_deleting_duplicates_is_report_only():
    step = one("Preview deleting duplicate files in "
               "Downloads")
    assert (step.action, step.target) == (
        "find_duplicates", "Downloads")


# -- planner: overwrite conflict never silent ----------------

@pytest.mark.parametrize("text", [
    "Copy report.pdf to Downloads, replace if exists",
    "Move report.pdf to Downloads, replace the old one",
    "Copy report.pdf to Downloads overwriting the "
    "existing file",
    "report.pdf Downloads me copy karo, purani wali "
    "hata do",
    "Copy report.pdf to Downloads and delete the "
    "existing one first",
    "Rename report.pdf to final.pdf, replace final.pdf "
    "if it exists",
])
def test_overwrite_conflict_declines(text):
    assert_honest_no_plan(text)


# -- planner: trash-only delete, permanent declines ----------

@pytest.mark.parametrize("text", [
    "Send report.pdf to trash",
    "report.pdf ko trash me daalo",
    "report.pdf kachryat tak",
    "report.pdf कचरे में डालो",
])
def test_trash_spellings_are_recycle_delete(text):
    step = one(text)
    assert (step.action, step.target) == (
        "delete_file", "report.pdf")


@pytest.mark.parametrize("text", [
    "Permanently delete report.pdf",
    "Delete report.pdf forever",
    "report.pdf hamesha ke liye hata do",
    "report.pdf kayamche delete kar",
    "Empty the recycle bin",
    "Trash khali karo",
    "Delete all files in Downloads",
    "Delete everything in Documents",
    "Sab files delete karo Downloads me",
    "Downloads madhil saglya files delete kar",
])
def test_permanent_and_bulk_delete_declines(text):
    assert_honest_no_plan(text)


# -- planner: protected/system roots refuse ------------------

@pytest.mark.parametrize("text", [
    "Delete C:\\Windows\\system32\\config",
    "Move report.pdf to C:\\Windows",
    "Copy report.pdf to System32",
    "Delete the Windows folder",
])
def test_system_root_mutation_declines(text):
    assert_honest_no_plan(text)


# -- planner: duplicates / recent / downloads identity -------

@pytest.mark.parametrize("text", [
    "Downloads me duplicate files kaunsi hain",
    "Which files are duplicated in Downloads",
    "Show duplicates in Downloads with sizes",
])
def test_duplicates_question_forms(text):
    step = one(text)
    assert (step.action, step.target) == (
        "find_duplicates", "Downloads")


@pytest.mark.parametrize("text", [
    "Downloads ke sabse naye files dikhao",
    "Downloads madhil sarvat naveen files dakhav",
    "सबसे नई फ़ाइलें डाउनलोड में दिखाओ",
])
def test_recent_newest_vocab(text):
    step = one(text)
    assert step.action == "list_recent_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {"limit": 20}


@pytest.mark.parametrize("text", [
    "Show files downloaded today",
    "Aaj download hui files dikhao",
    "Show yesterday's downloads",
    "Open the latest file in Downloads",
    "Latest download kholo",
    "Sabse recent file kholo Downloads me",
    "Show what would be deleted from Downloads",
    "Downloads me kya delete hoga dikhao",
])
def test_date_scoped_and_latest_identity_declines(text):
    assert_honest_no_plan(text)


# -- planner: conditional / reported / inert -----------------

@pytest.mark.parametrize("text", [
    "If report.pdf exists in Downloads, delete it",
    "Agar report.pdf Downloads me hai to delete karo",
    "Jar report.pdf Downloads madhe asel tar delete kar",
    "He said delete report.pdf",
    "Usne kaha report.pdf delete karo",
    "Tyaane sangitla report.pdf delete kar",
    "Should I delete report.pdf?",
    "Kya report.pdf delete karu?",
    "report.pdf delete karu ka?",
    "Maybe delete report.pdf later",
    "Kal report.pdf delete karna",
    "Tomorrow delete report.pdf",
    "Don't delete report.pdf",
    "report.pdf delete mat karo",
    "report.pdf delete karu nako",
    "Why did you delete report.pdf?",
])
def test_conditional_reported_inert(text):
    assert_honest_no_plan(text)


# -- API: same-name identity, overwrite twins ----------------

def test_same_name_twins_stay_separate(home):
    doc(home, "report.pdf", "doc")
    (home / "Downloads/report.pdf").write_text(
        "dl", encoding="utf-8")
    out = file_ops.search_files(
        "Downloads", "report.pdf", home=home, mode="exact")
    assert [m["path"] for m in out["matches"]] == [
        "~/Downloads/report.pdf"]
    out = file_ops.recent_files("Downloads", home=home)
    assert [f["path"] for f in out["files"]] == [
        "~/Downloads/report.pdf"]
    mutate_file("delete", "Downloads/report.pdf", home=home,
                confirmed=True, recycle=lambda p: p.unlink())
    assert (home / "Documents/report.pdf").read_text(
        encoding="utf-8") == "doc"
    assert not (home / "Downloads/report.pdf").exists()


def test_case_and_unicode_twin_overwrite_refused(home):
    doc(home, "report.pdf", "one")
    (home / "Downloads/REPORT.PDF").write_text(
        "two", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/report.pdf",
                    "Downloads", home=home)
    assert (home / "Downloads/REPORT.PDF").read_text(
        encoding="utf-8") == "two"
    nfc = unicodedata.normalize("NFC", "café.txt")
    nfd = unicodedata.normalize("NFD", "café.txt")
    doc(home, nfc, "one")
    (home / "Downloads" / nfd).write_text(
        "two", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{nfc}",
                    "Downloads", home=home)
    assert len(list((home / "Downloads").iterdir())) == 2


def test_rename_same_case_only_and_self_copy(home):
    doc(home, "a.txt", "x")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/a.txt", "a.txt",
                    home=home)
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt",
                    "Documents/./a.txt", home=home)
    mutate_file("rename", "Documents/a.txt", "A.txt",
                home=home)
    assert [p.name for p in
            (home / "Documents").iterdir()] == ["A.txt"]


def test_move_folder_into_itself_refused(home):
    (home / "Documents/Proj").mkdir()
    with pytest.raises(FileMutationError):
        mutate_file("move", "Documents/Proj",
                    "Documents/Proj/Sub", home=home)
    assert (home / "Documents/Proj").is_dir()


# -- API: symlink / junction escape --------------------------

def test_symlink_file_and_dir_escape_refused(home, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s", encoding="utf-8")
    os.symlink(outside / "secret.txt",
               home / "Documents/link.txt")
    doc(home, "a.txt", "x")
    os.symlink(outside, home / "Downloads/linkdir")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/link.txt",
                    "Downloads", home=home)
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt",
                    "Downloads/linkdir", home=home)
    assert sorted(p.name for p in outside.iterdir()) == [
        "secret.txt"]
    assert list((home / "Downloads").iterdir()) == [
        home / "Downloads/linkdir"]


def test_extract_symlink_archive_and_member_refused(home):
    archive = home / "Downloads/real.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("a.txt", "hi")
    os.symlink(archive, home / "Downloads/link.zip")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/link.zip", "Downloads/out", home=home)
    evil = home / "Downloads/evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        info = zipfile.ZipInfo("evil-link")
        info.external_attr = 0o120777 << 16
        z.writestr(info, "/etc/passwd")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/evil.zip", "Downloads/out2", home=home)
    assert not (home / "Downloads/out").exists()
    assert not (home / "Downloads/out2").exists()


# -- API: long / unicode / reserved names --------------------

@pytest.mark.parametrize("name", [
    "CON.txt", "aux", "report.pdf.", "report.pdf ",
    "a:b.txt", "a*b.txt", "b" * 300 + ".txt",
])
def test_reserved_and_long_names_refused(home, name):
    doc(home, "a.txt", "x")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/a.txt", name,
                    home=home)
    assert (home / "Documents/a.txt").exists()


def test_unicode_name_roundtrip_and_mkdir_identity(home):
    doc(home, "रिपोर्ट.pdf", "data")
    mutate_file("copy", "Documents/रिपोर्ट.pdf",
                "Downloads", home=home)
    assert (home / "Downloads/रिपोर्ट.pdf").read_text(
        encoding="utf-8") == "data"
    with pytest.raises(FileMutationError):
        mutate_file("mkdir", "Documents/" + "b" * 300,
                    home=home)
    doc(home, "blocker", "f")
    with pytest.raises(FileMutationError):
        mutate_file("mkdir", "Documents/blocker", home=home)


# -- API: locked / corrupt honesty ---------------------------

def test_unreadable_source_named_not_raw(home, needs_perms):
    doc(home, "a.txt", "x")
    os.chmod(home / "Documents/a.txt", 0)
    try:
        for op in ("copy", "move"):
            with pytest.raises(FileMutationError) as caught:
                mutate_file(op, "Documents/a.txt",
                            "Downloads", home=home)
            assert str(home) not in str(caught.value)
    finally:
        os.chmod(home / "Documents/a.txt", 0o644)
    assert (home / "Documents/a.txt").exists()
    assert list((home / "Downloads").iterdir()) == []


def test_readonly_folder_mutations_honest(home, needs_perms):
    doc(home, "a.txt", "x")
    os.chmod(home / "Downloads", 0o555)
    try:
        with pytest.raises(FileMutationError):
            mutate_file("copy", "Documents/a.txt",
                        "Downloads", home=home)
    finally:
        os.chmod(home / "Downloads", 0o755)
    assert list((home / "Downloads").iterdir()) == []
    os.chmod(home / "Documents", 0o555)
    try:
        with pytest.raises(FileMutationError):
            mutate_file("rename", "Documents/a.txt",
                        "b.txt", home=home)
        with pytest.raises(FileMutationError):
            mutate_file("delete", "Documents/a.txt",
                        home=home, confirmed=True,
                        recycle=lambda p: p.unlink())
    finally:
        os.chmod(home / "Documents", 0o755)
    assert (home / "Documents/a.txt").exists()


def test_corrupt_archives_named_partial_removed(home):
    bad = home / "Downloads/bad.zip"
    bad.write_bytes(b"PK\x03\x04garbage")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/bad.zip", "Downloads/out", home=home)
    crc = home / "Downloads/crc.zip"
    with zipfile.ZipFile(crc, "w") as z:
        z.writestr("a.txt", "hello world hello")
    data = bytearray(crc.read_bytes())
    data[-30] ^= 0xFF
    crc.write_bytes(bytes(data))
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/crc.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()
    empty = home / "Downloads/empty.zip"
    with zipfile.ZipFile(empty, "w"):
        pass
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/empty.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()


def test_archive_conflicts_never_overwrite(home):
    doc(home, "a.txt", "hello")
    (home / "Downloads/a.zip").write_text(
        "existing", encoding="utf-8")
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/a.txt", "Downloads/a.zip", home=home)
    assert (home / "Downloads/a.zip").read_text(
        encoding="utf-8") == "existing"
    ok = home / "Downloads/ok.zip"
    with zipfile.ZipFile(ok, "w") as z:
        z.writestr("a.txt", "hi")
    (home / "Downloads/out").mkdir()
    (home / "Downloads/out/a.txt").write_text(
        "old", encoding="utf-8")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/ok.zip", "Downloads/out", home=home)
    assert (home / "Downloads/out/a.txt").read_text(
        encoding="utf-8") == "old"
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/ok.zip", "Downloads/x/y/out",
            home=home)


def test_compress_folder_link_or_secret_refused(home,
                                                 tmp_path):
    proj = home / "Documents/Proj"
    proj.mkdir()
    (proj / "a.txt").write_text("x", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "s.txt").write_text("s", encoding="utf-8")
    os.symlink(outside / "s.txt", proj / "link.txt")
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()
    (proj / "link.txt").unlink()
    (proj / ".env").write_text("KEY=1", encoding="utf-8")
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()


def test_move_cross_device_fallback_verified(home):
    doc(home, "a.txt", "hello")

    def exdev(a, b, *args, **kwargs):
        raise OSError(errno.EXDEV, "cross-device")

    with mock.patch("os.rename", exdev):
        mutate_file("move", "Documents/a.txt", "Downloads",
                    home=home)
    assert not (home / "Documents/a.txt").exists()
    assert (home / "Downloads/a.txt").read_text(
        encoding="utf-8") == "hello"


# -- API: duplicate report / recent identity -----------------

def test_duplicate_report_shape_and_hardlinks(home):
    doc(home, "a.txt", "same")
    os.link(home / "Documents/a.txt",
            home / "Documents/b.txt")
    doc(home, "c.txt", "same")
    doc(home, "empty1.txt", "")
    doc(home, "empty2.txt", "")
    out = file_ops.find_duplicates("Documents", home=home)
    assert len(out["groups"]) == 1
    group = out["groups"][0]
    assert group["size"] == 4
    assert group["paths"] == [
        "~/Documents/a.txt", "~/Documents/c.txt"]
    assert out["hardlink_aliases"] == 1
    assert out["complete"] is True


def test_duplicate_unreadable_incomplete_not_absent(home, needs_perms):
    doc(home, "a.txt", "same")
    doc(home, "b.txt", "same")
    os.chmod(home / "Documents/b.txt", 0)
    try:
        out = file_ops.find_duplicates("Documents", home=home)
    finally:
        os.chmod(home / "Documents/b.txt", 0o644)
    assert out["groups"] == []
    assert out["skipped"]["unreadable"] == 1
    assert out["complete"] is False


def test_recent_ties_future_and_limit_strictness(home):
    for name in ("a.txt", "b.txt", "c.txt"):
        doc(home, name, "x")
        os.utime(home / "Documents" / name,
                 (1000000, 1000000))
    out = file_ops.recent_files("Documents", home=home)
    assert [f["path"] for f in out["files"]] == [
        "~/Documents/a.txt", "~/Documents/b.txt",
        "~/Documents/c.txt"]
    os.utime(home / "Documents/a.txt",
             (9999999999, 9999999999))
    out = file_ops.recent_files(
        "Documents", home=home, now=2000000)
    assert out["files"][0]["future"] is True
    for limit in (0, -1, True, 2.5, "5"):
        with pytest.raises(FileOpsError):
            file_ops.recent_files(
                "Documents", home=home, limit=limit)


def test_search_unreadable_and_binary_incomplete(home, needs_perms):
    (home / "Documents/sub").mkdir()
    doc(home, "sub/a.txt", "x")
    os.chmod(home / "Documents/sub", 0)
    try:
        out = file_ops.search_files(
            "Documents", "a.txt", home=home)
    finally:
        os.chmod(home / "Documents/sub", 0o755)
    assert out["matches"] == []
    assert out["skipped"]["unreadable"] == 1
    assert out["complete"] is False
    (home / "Documents/bin.dat").write_bytes(
        b"\x00\x01needle\x00")
    doc(home, "t.txt", "needle here")
    out = file_ops.search_files(
        "Documents", "needle", home=home, mode="content")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/t.txt"]
    assert out["skipped"]["binary"] == 1
    assert out["complete"] is False


# -- API: preview-bound applies refuse drift -----------------

def test_bulk_apply_refuses_changed_or_appeared(home):
    doc(home, "a.txt", "one")
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-")
    doc(home, "a.txt", "changed-longer")
    with pytest.raises(FileOpsError):
        file_ops.apply_bulk_rename(plan, confirmed=True)
    assert (home / "Documents/a.txt").exists()
    doc(home, "a.txt", "one")
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-",
        extensions=[".txt"])
    doc(home, "x-a.txt", "victim")
    with pytest.raises(FileOpsError):
        file_ops.apply_bulk_rename(plan, confirmed=True)
    assert (home / "Documents/x-a.txt").read_text(
        encoding="utf-8") == "victim"
    assert (home / "Documents/a.txt").exists()


def test_empty_cleanup_refuses_appeared_file(home):
    (home / "Documents/empty").mkdir()
    plan = file_ops.preview_empty_folders(
        "Documents", home=home)
    doc(home, "empty/new.txt", "x")
    with pytest.raises(FileOpsError):
        file_ops.apply_empty_cleanup(
            plan, confirmed=True, recycle=lambda p: p.rmdir())
    assert (home / "Documents/empty/new.txt").exists()


# -- API: protected roots ------------------------------------

def test_protected_roots_write_refused_copy_out_ok(home):
    vault = home / "Documents/Vault"
    vault.mkdir()
    (vault / "v.txt").write_text("v", encoding="utf-8")
    doc(home, "a.txt", "x")
    for call in (
            lambda: mutate_file(
                "copy", "Documents/a.txt", "Documents/Vault",
                home=home, protected_roots=[vault]),
            lambda: mutate_file(
                "delete", "Documents/Vault/v.txt", home=home,
                confirmed=True, recycle=lambda p: p.unlink(),
                protected_roots=[vault]),
            lambda: mutate_file(
                "rename", "Documents/Vault/v.txt", "w.txt",
                home=home, protected_roots=[vault])):
        with pytest.raises(FileMutationError):
            call()
    mutate_file("copy", "Documents/Vault/v.txt",
                "Downloads", home=home,
                protected_roots=[vault])
    assert sorted(p.name for p in vault.iterdir()) == ["v.txt"]
    assert (home / "Downloads/v.txt").exists()
