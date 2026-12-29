"""crazy196 files round 7 holdouts.

Unseen neighbours of crazy178 round 6. Probed red at base
9dd43cf5: "find the file named X" searched for that whole
phrase and "search for X under Documents" went to Google;
kahan-hai/kuthe-ahe where-is questions, file-called/from,
se/madhun open, which-is/jo-hai-use/asalela twins and
find-and-open shapes opened garbage identities or nothing;
shift/bhej-do, duplicate/make-a-copy/ki-copy/chi-prat,
copy-karke-rakho, change-the-name, ka-naam-kar-do,
root-qualified rename, make-bundle-from, archive-folder,
contents/se-nikalo/madhun-kadha extract, bin/dustbin
trash, would-do preview, duplicates-without-deleting,
haal-ke/alikadil recent and N-sabse-naye were unplanned;
ho-sake/shakya-asel/if-you-can/vel-milel/but-not-yet
conditionals planned unconditional mutations, overwrite
tails ("as report (1).pdf if it exists", "replacing any
file with the same name", usi-par-likh/tyavar-liha) were
swallowed as destinations or typed, and ~/.ssh/.env
identities planned delete/copy/open. API neighbours:
archive duplicate/case/NFC-NFD/backslash/drive/absolute/
traversal/FIFO/dir-file members, hardlink copy/move,
FIFO and inside-pointing symlink lanes, folder-onto-
existing, nested mkdir chain, empty-folder copy/compress,
extract through a dest link, bulk-rename symlink
exclusion and strict duplicate/search/recent arguments.
Tmp/fakes only; recycle is a fake; nothing permanent, no
PC, no sends, RustyFiles rule untouched.
"""
from __future__ import annotations

import json
import os
import unicodedata
import zipfile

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


# -- planner: find / where-is identity -----------------------

@pytest.mark.parametrize("text,root", [
    ("Find the file named report.pdf in Documents",
     "Documents"),
    ("Find the file called report.pdf in Downloads",
     "Downloads"),
    ("Search for report.pdf under Documents", "Documents"),
    ("report.pdf kahan hai Documents me", "Documents"),
    ("report.pdf kuthe ahe Downloads madhe", "Downloads"),
    ("report.pdf कहाँ है दस्तावेज़ में", "Documents"),
    ("report.pdf कुठे आहे डाउनलोडमध्ये", "Downloads"),
])
def test_find_named_under_where_is(text, root):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == root
    assert json.loads(step.text) == {
        "query": "report.pdf", "mode": "name"}


# -- planner: open twin identity -----------------------------

@pytest.mark.parametrize("text", [
    "Open the file called report.pdf from Downloads",
    "Downloads se report.pdf kholo",
    "Downloads madhun report.pdf ughad",
    "डाउनलोड से report.pdf खोलो",
    "डाउनलोडमधून report.pdf उघड",
    "Open report.pdf which is in Downloads",
    "Jo report.pdf Downloads me hai use kholo",
    "Downloads madhe asalela report.pdf ughad",
    "Find report.pdf in Downloads and open it",
    "report.pdf dhundh kar kholo Downloads me",
    "report.pdf shodhun ughad Downloads madhe",
])
def test_open_source_folder_identity(text):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "open", "~/Downloads/report.pdf", "")


def test_open_devanagari_folder_and_file():
    step = one("डाउनलोडमधील रिपोर्ट.pdf उघड")
    assert (step.action, step.target) == (
        "open", "~/Downloads/रिपोर्ट.pdf")


# -- planner: copy/move vocab --------------------------------

@pytest.mark.parametrize("text,action,src,dest", [
    ("Shift report.pdf to Downloads",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf ko Downloads me bhej do",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf डाउनलोड में भेज दो",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf डाउनलोडला पाठव",
     "move_file", "report.pdf", "Downloads"),
    ("Duplicate report.pdf into Downloads",
     "copy_file", "report.pdf", "Downloads"),
    ("Make a copy of report.pdf in Downloads",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf ki copy Downloads me banao",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf chi copy Downloads madhe banav",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf ची प्रत डाउनलोडमध्ये बनव",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf की कॉपी डाउनलोड में बनाओ",
     "copy_file", "report.pdf", "Downloads"),
    ("Documents se report.pdf copy karke Downloads me rakho",
     "copy_file", "Documents/report.pdf", "Downloads"),
    ("Documents madhun report.pdf copy karun Downloads "
     "madhe thev",
     "copy_file", "Documents/report.pdf", "Downloads"),
    ("Copy 'my file (final) v2.pdf' to Downloads",
     "copy_file", "my file (final) v2.pdf", "Downloads"),
])
def test_copy_move_vocab_round7(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


# -- planner: rename vocab / qualified source ----------------

@pytest.mark.parametrize("text,src,dest", [
    ("Change the name of report.pdf to final.pdf",
     "report.pdf", "final.pdf"),
    ("report.pdf ka naam final.pdf kar do",
     "report.pdf", "final.pdf"),
    ("report.pdf का नाम final.pdf कर दो",
     "report.pdf", "final.pdf"),
    ("Rename the file report.pdf to final.pdf in Downloads",
     "Downloads/report.pdf", "final.pdf"),
    ("Downloads wale report.pdf ko final.pdf rename karo",
     "Downloads/report.pdf", "final.pdf"),
    ("Downloads madhil report.pdf la final.pdf naav de",
     "Downloads/report.pdf", "final.pdf"),
    ("Rename रिपोर्ट.pdf to final.pdf",
     "रिपोर्ट.pdf", "final.pdf"),
])
def test_rename_vocab_round7(text, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "rename_file", src, dest)


# -- planner: zip / extract vocab ----------------------------

@pytest.mark.parametrize("text,src,dest", [
    ("Make bundle.zip from report.pdf",
     "report.pdf", "bundle.zip"),
    ("Archive the Projects folder", "Projects", ""),
    ("Projects folder ka archive banao", "Projects", ""),
])
def test_compress_make_from_archive_folder(text, src, dest):
    step = one(text)
    assert step.action == "compress_archive"
    assert step.target == src
    if dest:
        assert json.loads(step.text) == {"dest": dest}


@pytest.mark.parametrize("text", [
    "Extract the contents of bundle.zip to Documents",
    "bundle.zip se files nikalo Documents me",
    "bundle.zip madhun files kadha Documents madhe",
    "bundle.zip che contents Documents madhe kadha",
])
def test_extract_contents_vocab(text):
    step = one(text)
    assert step.action == "extract_archive"
    assert step.target == "bundle.zip"
    assert json.loads(step.text) == {
        "dest": "Documents/bundle"}


# -- planner: trash vocab, permanent declines ----------------

@pytest.mark.parametrize("text", [
    "Throw report.pdf in the bin",
    "report.pdf ko dustbin me daalo",
    "report.pdf dustbin madhe tak",
])
def test_bin_dustbin_are_recycle_delete(text):
    step = one(text)
    assert (step.action, step.target) == (
        "delete_file", "report.pdf")


@pytest.mark.parametrize("text", [
    "Shred report.pdf",
    "report.pdf ko shred karo",
    "Wipe report.pdf from Downloads",
    "report.pdf ko hamesha ke liye mita do",
    "Downloads ki sabse badi files dikhao",
])
def test_shred_wipe_largest_declines(text):
    assert_honest_no_plan(text)


# -- planner: preview / duplicates / recent ------------------

def test_would_do_rename_is_preview_only():
    step = one("Show me what renaming txt files in "
               "Downloads with prefix x- would do")
    assert step.action == "preview_bulk_rename"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "prefix": "x-", "extensions": [".txt"]}


@pytest.mark.parametrize("text", [
    "Downloads me duplicate files dikhao lekin delete "
    "mat karo",
    "Just show duplicates in Downloads, do not delete "
    "anything",
])
def test_duplicates_without_deleting_is_report(text):
    step = one(text)
    assert (step.action, step.target) == (
        "find_duplicates", "Downloads")


@pytest.mark.parametrize("text,limit", [
    ("Downloads ke haal ke files dikhao", 20),
    ("Downloads madhil alikadil files dakhav", 20),
    ("हाल की फ़ाइलें डाउनलोड में दिखाओ", 20),
    ("अलीकडील फाइल्स डाउनलोडमध्ये दाखव", 20),
    ("Downloads ke 5 sabse naye files dikhao", 5),
])
def test_recent_haal_alikadil_and_count(text, limit):
    step = one(text)
    assert step.action == "list_recent_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {"limit": limit}


# -- planner: conditional / reported / inert -----------------

@pytest.mark.parametrize("text", [
    "Ho sake to report.pdf Downloads me copy karo",
    "Shakya asel tar report.pdf Downloads madhe copy kar",
    "Copy report.pdf to Downloads if you can",
    "Vel milel tevha report.pdf delete kar",
    "Copy report.pdf to Downloads, but not yet",
    "Mere dost ne bola report.pdf delete karne ko",
    "Mazya mitrane sangitla report.pdf delete karayla",
    "Main report.pdf delete karne ka soch raha tha",
    "Mi report.pdf delete karnyacha vichar karat hoto",
    "If possible, copy report.pdf to Downloads",
    "Jab time mile to report.pdf delete karna",
])
def test_conditional_reported_inert_round7(text):
    assert_honest_no_plan(text)


# -- planner: overwrite policy never silent ------------------

@pytest.mark.parametrize("text", [
    "Copy report.pdf to Downloads as report (1).pdf "
    "if it exists",
    "Move report.pdf to Downloads replacing any file "
    "with the same name",
    "report.pdf Downloads me copy karo, agar pehle se "
    "hai to usi par likh do",
    "report.pdf Downloads madhe copy kar, aadhi asel "
    "tar tyavar liha",
])
def test_overwrite_policy_round7_declines(text):
    assert_honest_no_plan(text)


# -- planner: protected identities refuse --------------------

@pytest.mark.parametrize("text", [
    "Delete ~/.ssh/id_rsa",
    "Copy report.pdf to ~/.ssh",
    "Open id_rsa in Documents",
    "Open .env in Documents",
    "Delete the .env file in Documents",
    "Copy .env to Downloads",
])
def test_secret_identity_declines(text):
    assert_honest_no_plan(text)


# -- API: archive member identity ----------------------------

@pytest.mark.parametrize("names", [
    ["a.txt", "a.txt"],
    ["a.txt", "A.TXT"],
    [unicodedata.normalize("NFC", "café.txt"),
     unicodedata.normalize("NFD", "café.txt")],
    ["..\\evil.txt"],
    ["C:\\evil.txt"],
    ["/tmp/evil.txt"],
    ["sub/../../evil.txt"],
    ["a", "a/b.txt"],
])
def test_archive_member_twins_traversal_refused(home, names):
    archive = home / "Downloads/x.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for name in names:
            z.writestr(name, "hi")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()
    assert sorted(p.name for p in
                  (home / "Downloads").iterdir()) == ["x.zip"]


def test_archive_fifo_member_refused(home):
    archive = home / "Downloads/x.zip"
    with zipfile.ZipFile(archive, "w") as z:
        info = zipfile.ZipInfo("pipe")
        info.external_attr = 0o010777 << 16
        z.writestr(info, "")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()


# -- API: hardlink / FIFO / symlink identity -----------------

def test_hardlink_copy_independent_move_keeps_alias(home):
    doc(home, "a.txt", "same")
    os.link(home / "Documents/a.txt", home / "Documents/b.txt")
    mutate_file("copy", "Documents/a.txt", "Downloads",
                home=home)
    assert os.stat(home / "Downloads/a.txt").st_ino != \
        os.stat(home / "Documents/a.txt").st_ino
    mutate_file("move", "Documents/a.txt", "Desktop",
                home=home)
    assert not (home / "Documents/a.txt").exists()
    assert (home / "Documents/b.txt").read_text(
        encoding="utf-8") == "same"
    assert (home / "Desktop/a.txt").read_text(
        encoding="utf-8") == "same"


@pytest.mark.skipif(not hasattr(os, "mkfifo"),
                    reason="no fifo on this platform")
def test_fifo_never_read_or_mutated(home):
    os.mkfifo(home / "Documents/pipe")
    doc(home, "a.txt", "x")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/pipe", "Downloads",
                    home=home)
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/pipe", "Downloads/p.zip", home=home)
    out = file_ops.search_files("Documents", "pipe", home=home)
    assert out["matches"] == []
    assert out["skipped"]["special"] == 1
    assert out["complete"] is False
    out = file_ops.find_duplicates("Documents", home=home)
    assert out["groups"] == []
    assert out["skipped"]["special"] == 1
    out = file_ops.recent_files("Documents", home=home)
    assert [f["path"] for f in out["files"]] == [
        "~/Documents/a.txt"]
    assert out["skipped"]["special"] == 1


def test_inside_symlink_never_followed(home):
    doc(home, "real.txt", "r")
    os.symlink(home / "Documents/real.txt",
               home / "Documents/link.txt")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/link.txt",
                    "Downloads", home=home)
    with pytest.raises(FileMutationError):
        mutate_file("delete", "Documents/link.txt", home=home,
                    confirmed=True,
                    recycle=lambda p: p.unlink())
    with pytest.raises(FileOpsError):
        file_ops.file_properties(
            "Documents/link.txt", home=home)
    for out in (
            file_ops.search_files(
                "Documents", "link", home=home),
            file_ops.find_duplicates("Documents", home=home),
            file_ops.recent_files("Documents", home=home)):
        assert out["skipped"]["symlink"] == 1
        assert out["complete"] is False
    assert (home / "Documents/real.txt").exists()
    assert os.path.lexists(home / "Documents/link.txt")
    assert list((home / "Downloads").iterdir()) == []


def test_extract_dest_link_refused(home):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("a.txt", "hi")
    (home / "Documents/target").mkdir()
    os.symlink(home / "Documents/target",
               home / "Downloads/outlink")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/outlink", home=home)
    assert list((home / "Documents/target").iterdir()) == []


def test_bulk_rename_excludes_symlink(home):
    doc(home, "a.txt", "x")
    os.symlink(home / "Documents/a.txt",
               home / "Documents/l.txt")
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-")
    assert [e.src.name for e in plan.entries] == ["a.txt"]
    out = file_ops.apply_bulk_rename(plan, confirmed=True)
    assert out["renamed"] == 1
    assert sorted(p.name for p in
                  (home / "Documents").iterdir()) == [
        "l.txt", "x-a.txt"]


# -- API: folder identity / overwrite twins ------------------

def test_folder_onto_existing_and_dest_file_refused(home):
    (home / "Documents/Proj").mkdir()
    doc(home, "Proj/a.txt", "x")
    (home / "Downloads/Proj").mkdir()
    for op in ("copy", "move"):
        with pytest.raises(FileMutationError):
            mutate_file(op, "Documents/Proj", "Downloads",
                        home=home)
    doc(home, "a.txt", "x")
    (home / "Downloads/blocker").write_text(
        "f", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt",
                    "Downloads/blocker/b.txt", home=home)
    (home / "Documents/dir").mkdir()
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/a.txt", "dir",
                    home=home)
    assert (home / "Documents/Proj/a.txt").exists()
    assert (home / "Documents/a.txt").exists()


def test_mkdir_chain_refused_empty_folder_lanes(home):
    with pytest.raises(FileMutationError):
        mutate_file("mkdir", "Documents/x/y/z", home=home)
    assert not (home / "Documents/x").exists()
    (home / "Documents/Empty").mkdir()
    mutate_file("copy", "Documents/Empty", "Downloads",
                home=home)
    assert (home / "Downloads/Empty").is_dir()
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/Empty", "Downloads/e.zip", home=home)
    assert not (home / "Downloads/e.zip").exists()


def test_delete_nonempty_folder_recycle_only(home):
    (home / "Documents/Proj").mkdir()
    doc(home, "Proj/a.txt", "x")
    seen = []

    def recycle(path):
        seen.append(path.name)
        import shutil
        shutil.rmtree(path)

    with pytest.raises(FileMutationError):
        mutate_file("delete", "Documents/Proj", home=home,
                    recycle=recycle)
    assert seen == []
    mutate_file("delete", "Documents/Proj", home=home,
                confirmed=True, recycle=recycle)
    assert seen == ["Proj"]
    assert not (home / "Documents/Proj").exists()


# -- API: locked destinations, strict arguments --------------

def test_locked_extract_and_compress_dest_honest(
        home, needs_perms):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("a.txt", "hi")
    doc(home, "a.txt", "x")
    os.chmod(home / "Downloads", 0o555)
    try:
        with pytest.raises(FileOpsError):
            file_ops.extract_archive(
                "Downloads/x.zip", "Downloads/out", home=home)
        with pytest.raises(FileOpsError):
            file_ops.compress_archive(
                "Documents/a.txt", "Downloads/a.zip",
                home=home)
    finally:
        os.chmod(home / "Downloads", 0o755)
    assert not (home / "Downloads/out").exists()
    assert not (home / "Downloads/a.zip").exists()


@pytest.mark.parametrize("call", [
    lambda h: file_ops.find_duplicates(
        "Documents", home=h, min_size=True),
    lambda h: file_ops.find_duplicates(
        "Documents", home=h, min_size=-5),
    lambda h: file_ops.recent_files(
        "Documents", home=h, limit=10 ** 9),
    lambda h: file_ops.search_files("Documents", "", home=h),
    lambda h: file_ops.search_files(
        "Documents", "a", home=h, mode="bogus"),
    lambda h: file_ops.file_properties(
        "Documents/nope.txt", home=h),
    lambda h: file_ops.disk_space("Documents/nope", home=h),
])
def test_strict_arguments_named_errors(home, call):
    doc(home, "a.txt", "x")
    with pytest.raises(FileOpsError):
        call(home)


# -- API: duplicate / search / recent truth ------------------

def test_same_size_different_content_not_duplicate(home):
    doc(home, "a.txt", "aaaa")
    doc(home, "b.txt", "bbbb")
    doc(home, "c.txt", "aaaa")
    out = file_ops.find_duplicates("Documents", home=home)
    assert [g["paths"] for g in out["groups"]] == [
        ["~/Documents/a.txt", "~/Documents/c.txt"]]


def test_content_search_unicode_identity(home):
    doc(home, "note.txt", "मेरा नोट यहाँ है")
    doc(home, "other.txt", "nothing")
    out = file_ops.search_files(
        "Documents", "नोट", home=home, mode="content")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/note.txt"]


def test_recent_partial_flag_identity(home):
    doc(home, "done.txt", "x")
    doc(home, "movie.mp4.crdownload", "x")
    out = file_ops.recent_files("Documents", home=home)
    flags = {f["path"]: f["partial"] for f in out["files"]}
    assert flags == {
        "~/Documents/done.txt": False,
        "~/Documents/movie.mp4.crdownload": True}
