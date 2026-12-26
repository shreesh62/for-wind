"""crazy162 files round 5 holdouts.

Unseen neighbours of files25/crazy54/crazy75/crazy109/
crazy133. Probed red at base 303a0484: Devanagari file
clauses (extract/duplicates/bulk/search/recent/disk/
properties/compress/empty/open-with/copy/move/delete/
rename/mkdir) were unplanned; HI/MR extract-to-root,
compress-to-named-zip, folder compress, jaankari/mahiti
properties, jagah/jaga disk, sabse/sarvat recent and
Hindi bulk suffix (planned Spotify) were unplanned or
wrong; "exact name" search swallowed "exact" into a
substring query; overwrite tails became folder names;
permanent/unconfirmed delete in HI/MR, bare duplicates
(find-in-page), bare recent (an app), numbering without
a format, and "Delete X and confirm" (an app named
confirm) were dishonest; bulk template "{n.txt" silently
became a literal name and compress dest=None silently
meant the default archive. Tmp/fakes only; recycle is a
fake; nothing permanent, no PC, no sends.
"""
from __future__ import annotations

import errno
import json
import os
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


def one(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None and len(p.steps) == 1, (text, p)
    return p.steps[0]


def assert_honest_no_plan(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is None or p.steps == [], (text, p)
    if p is not None:
        assert p.source == "none", (text, p)


# -- planner: archive / duplicates EN/HI/MR/Devanagari -------

@pytest.mark.parametrize("text,dest", [
    ("bundle.zip ko Documents me extract karo",
     "Documents/bundle"),
    ("bundle.zip Documents madhe extract kar",
     "Documents/bundle"),
    ("bundle.zip दस्तावेज़ में निकालो", "Documents/bundle"),
    ("Documents me bundle.zip extract karo",
     "Documents/bundle"),
    ("bundle.zip ko extract karo", "bundle"),
])
def test_extract_hi_mr_devanagari_identity(text, dest):
    step = one(text)
    assert step.action == "extract_archive"
    assert step.target == "bundle.zip"
    assert json.loads(step.text) == {"dest": dest}


@pytest.mark.parametrize("text", [
    "Duplicate files dikhao Downloads me",
    "Downloads duplicate files dikhao",
    "डाउनलोड में डुप्लिकेट फ़ाइलें ढूँढो",
    "Downloads मध्ये डुप्लिकेट फाइल्स शोधा",
])
def test_duplicates_hi_mr_devanagari(text):
    step = one(text)
    assert (step.action, step.target) == (
        "find_duplicates", "Downloads")


@pytest.mark.parametrize("text", [
    "Find duplicates", "Show duplicate files",
    "Show recent files", "Recent files dikhao",
    "Rename all files in Downloads with numbering",
    "Number all files in Downloads",
    "Downloads ke sab files ko number do",
    "Search Documents case sensitive for Report.pdf",
])
def test_bare_or_unowned_shapes_decline(text):
    assert_honest_no_plan(text)


# -- planner: bulk preview ------------------------------------

@pytest.mark.parametrize("text,spec", [
    ("Preview renaming all txt files in Downloads "
     "with prefix x-",
     {"prefix": "x-", "extensions": [".txt"]}),
    ("Downloads ke sab txt files ke naam ke peeche "
     "-old lagao",
     {"suffix": "-old", "extensions": [".txt"]}),
    ("Downloads ke sab files ke naam ke peeche -old lagao",
     {"suffix": "-old"}),
    ("Downloads madhil sarva txt files chya navamage "
     "-old lava",
     {"suffix": "-old", "extensions": [".txt"]}),
    ("Downloads madhil saglya files chya navapudhe x- lava",
     {"prefix": "x-"}),
    ("डाउनलोड की सभी txt फ़ाइलों के नाम के आगे x- लगाओ",
     {"prefix": "x-", "extensions": [".txt"]}),
])
def test_bulk_preview_hi_mr_devanagari(text, spec):
    step = one(text)
    assert step.action == "preview_bulk_rename"
    assert step.target == "Downloads"
    assert json.loads(step.text) == spec


# -- planner: exact search ------------------------------------

@pytest.mark.parametrize("text", [
    "Search Documents for exact name report.pdf",
    "Search Documents for report.pdf exactly",
    "Exact search report.pdf in Documents",
    "Documents me exact report.pdf dhundo",
    "Documents me exact naam report.pdf dhundo",
])
def test_exact_search_is_its_own_mode(text):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == "Documents"
    assert json.loads(step.text) == {
        "query": "report.pdf", "mode": "exact"}


@pytest.mark.parametrize("text,query", [
    ("दस्तावेज़ में report.pdf खोजो", "report.pdf"),
    ("Documents मध्ये report.pdf शोधा", "report.pdf"),
])
def test_search_devanagari_stays_local(text, query):
    step = one(text)
    assert step.action == "search_files"
    assert json.loads(step.text) == {
        "query": query, "mode": "name"}


# -- planner: recent / disk / properties ----------------------

@pytest.mark.parametrize("text,target,limit", [
    ("Show latest files in Documents", "Documents", 20),
    ("Recent files in Downloads", "Downloads", 20),
    ("Downloads recent files dikhao", "Downloads", 20),
    ("Latest 5 files in Downloads dikhao", "Downloads", 5),
    ("Downloads me sabse recent files dikhao",
     "Downloads", 20),
    ("Downloads madhil sarvat recent files dakhav",
     "Downloads", 20),
    ("डाउनलोड की हाल की फ़ाइलें दिखाओ", "Downloads", 20),
    ("Downloads मधील अलीकडील फाइल्स दाखवा",
     "Downloads", 20),
])
def test_recent_latest_hi_mr_devanagari(text, target, limit):
    step = one(text)
    assert step.action == "list_recent_files"
    assert step.target == target
    assert json.loads(step.text) == {"limit": limit}


@pytest.mark.parametrize("text,target", [
    ("Disk space", "home"),
    ("Free space kitna hai", "home"),
    ("Kitna space bacha hai", "home"),
    ("How much free space is on Documents", "Documents"),
    ("Downloads me kitni jagah bachi hai", "Downloads"),
    ("Downloads madhe kiti jaga urli aahe", "Downloads"),
    ("Space kitna bacha hai Downloads me", "Downloads"),
    ("डाउनलोड में कितनी जगह बची है", "Downloads"),
    ("Downloads मध्ये किती जागा शिल्लक आहे", "Downloads"),
])
def test_disk_hi_mr_devanagari(text, target):
    step = one(text)
    assert (step.action, step.target) == (
        "check_disk_space", target)


@pytest.mark.parametrize("text,target", [
    ("report.pdf ki jaankari dikhao", "report.pdf"),
    ("report.pdf chi mahiti dakhav", "report.pdf"),
    ("report.pdf की जानकारी दिखाओ", "report.pdf"),
    ("report.pdf ची माहिती दाखवा", "report.pdf"),
    ("Downloads folder ki properties dikhao", "Downloads"),
    ("Downloads chi properties dakhav", "Downloads"),
])
def test_properties_hi_mr_devanagari(text, target):
    step = one(text)
    assert (step.action, step.target) == (
        "file_properties", target)


# -- planner: compress / empty / open-with --------------------

@pytest.mark.parametrize("text,src,dest", [
    ("Zip the Projects folder in Documents",
     "Documents/Projects", None),
    ("Projects folder zip kar Documents madhe",
     "Documents/Projects", None),
    ("Compress Projects folder", "Projects", None),
    ("Projects ko zip karo", "Projects", None),
    ("Make a zip of report.pdf", "report.pdf", None),
    ("Create zip archive of report.pdf named bundle.zip",
     "report.pdf", "bundle.zip"),
    ("report.pdf ko bundle.zip me compress karo",
     "report.pdf", "bundle.zip"),
    ("report.pdf ला bundle.zip मध्ये compress कर",
     "report.pdf", "bundle.zip"),
    ("report.pdf को bundle.zip में compress करो",
     "report.pdf", "bundle.zip"),
])
def test_compress_folder_and_named_dest(text, src, dest):
    step = one(text)
    assert step.action == "compress_archive"
    assert step.target == src
    if dest:
        assert json.loads(step.text) == {"dest": dest}


@pytest.mark.parametrize("text", [
    "Empty folders in Downloads dikhao",
    "Downloads empty folders delete karo",
    "दस्तावेज़ में खाली फ़ोल्डर दिखाओ",
    "Documents मधील रिकामे फोल्डर दाखवा",
])
def test_empty_preview_verb_final_devanagari(text):
    step = one(text)
    assert step.action == "preview_empty_folders"
    assert step.target in ("Downloads", "Documents")


@pytest.mark.parametrize("text,target,manager", [
    ("Open Downloads using RustyFiles",
     "downloads", "rustyfiles"),
    ("Downloads ko RustyFiles me kholo",
     "downloads", "rustyfiles"),
    ("Open Downloads RustyFiles madhe",
     "downloads", "rustyfiles"),
    ("Downloads RustyFiles मध्ये उघडा",
     "downloads", "rustyfiles"),
])
def test_manager_using_ko_devanagari(text, target, manager):
    step = one(text)
    assert step.action == "open"
    assert step.target == target
    assert step.text == f"open-with:{manager}"


@pytest.mark.parametrize("text,app", [
    ("Open report.pdf using Notepad", "notepad"),
    ("report.pdf ko Notepad me kholo", "notepad"),
    ("report.pdf नोटपैड में खोलो", "notepad"),
])
def test_open_with_app_identity(text, app):
    step = one(text)
    assert step.action == "open"
    assert step.target == "report.pdf"
    assert step.text == f"open-with:{app}"


def test_open_with_default_app_invents_no_app():
    step = one("Open report.pdf with default app")
    assert step.action == "open"
    assert step.target == "report.pdf" and step.text == ""


# -- planner: mutation gating / Devanagari --------------------

@pytest.mark.parametrize("text", [
    "Move report.pdf to Documents and overwrite",
    "Copy report.pdf to Documents and overwrite it",
    "Move report.pdf to Documents overwriting",
    "Copy report.pdf to Documents replacing existing",
    "Rename report.pdf to summary.pdf overwriting",
    "Move report.pdf from Downloads to Documents "
    "and overwrite",
    "Delete report.pdf without confirmation",
    "report.pdf ko hamesha ke liye delete karo",
    "report.pdf कायमचा delete कर",
])
def test_overwrite_permanent_unconfirmed_decline(text):
    assert_honest_no_plan(text)


@pytest.mark.parametrize("text,action,src,dest", [
    ("report.pdf डाउनलोड में कॉपी करो",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf Downloads मध्ये कॉपी कर",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf डाउनलोड में ले जाओ",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf la Documents madhe halav",
     "move_file", "report.pdf", "Documents"),
    ("report.pdf ko Documents me bhejo",
     "move_file", "report.pdf", "Documents"),
    ("report.pdf हटाओ", "delete_file", "report.pdf", ""),
    ("report.pdf काढून टाक", "delete_file", "report.pdf", ""),
    ("Delete report.pdf and confirm",
     "delete_file", "report.pdf", ""),
    ("Confirm delete report.pdf",
     "delete_file", "report.pdf", ""),
    ("report.pdf delete confirm karo",
     "delete_file", "report.pdf", ""),
    ("report.pdf che naav summary.pdf kar",
     "rename_file", "report.pdf", "summary.pdf"),
    ("report.pdf का नाम summary.pdf करो",
     "rename_file", "report.pdf", "summary.pdf"),
    ("Projects naam ka folder banao Documents me",
     "create_folder", "Documents/Projects", ""),
    ("Projects navacha folder banav Documents madhe",
     "create_folder", "Documents/Projects", ""),
    ("दस्तावेज़ में Projects फ़ोल्डर बनाओ",
     "create_folder", "Documents/Projects", ""),
])
def test_mutation_hi_mr_devanagari(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


def test_no_overwrite_tail_still_plans_plain_copy():
    step = one("Copy report.pdf to Downloads as summary.pdf "
               "without overwriting")
    assert (step.action, step.text) == (
        "copy_file", "Downloads/summary.pdf")


# -- API: exact search / strict types -------------------------

def test_search_exact_full_name_only(home):
    for name in ("report.pdf", "myreport.pdf",
                 "report.pdf.bak", "REPORT.PDF"):
        doc(home, name)
    out = file_ops.search_files(
        "Documents", "report.pdf", home=home, mode="exact")
    # Both case twins where the filesystem can hold both;
    # one file where it cannot (Windows default).
    _twins = sorted(
        f"~/Documents/{p.name}"
        for p in (home / "Documents").iterdir()
        if p.name.lower() == "report.pdf")
    assert sorted(m["path"] for m in out["matches"]) == _twins
    assert out["complete"] is True
    with pytest.raises(FileOpsError):
        file_ops.search_files(
            "Documents", "report.pdf", home=home,
            mode="case-sensitive")


def test_bulk_template_unbalanced_braces_refused(home):
    doc(home, "a.txt")
    for template in ("{n.txt", "n}.txt", "{n}}", "{{n}"):
        with pytest.raises(FileOpsError):
            file_ops.preview_bulk_rename(
                "Documents", home=home, template=template)
    assert (home / "Documents/a.txt").exists()


def test_compress_extract_dest_type_strict(home):
    doc(home, "a.txt", "hello")
    for dest in (None, 123, b"a.zip"):
        with pytest.raises(FileOpsError):
            file_ops.compress_archive(
                "Documents/a.txt", dest, home=home)
    assert not (home / "Documents/a.zip").exists()
    archive = home / "Downloads/ok.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("x.txt", "hi")
    for dest in (None, "", 123):
        with pytest.raises(FileOpsError):
            file_ops.extract_archive(
                "Downloads/ok.zip", dest, home=home)


# -- API: neighbours that must keep working -------------------

def test_duplicates_search_recent_disk_neighbours(home):
    doc(home, "a.txt", "same")
    doc(home, "sub/b.txt", "same")
    doc(home, "c.txt", "diff")
    out = file_ops.find_duplicates("Documents", home=home)
    assert len(out["groups"]) == 1
    assert out["complete"] is True
    out = file_ops.recent_files("Documents", home=home, limit=2)
    assert len(out["files"]) == 2 and out["complete"] is True
    out = file_ops.disk_space(
        "Documents", home=home,
        usage=lambda p: (1000, 400, 500))
    assert out["reserved"] == 100 and out["free"] == 500
    out = file_ops.file_properties(
        "Documents/a.txt", home=home)
    assert out["size"] == 4 and out["extension"] == ".txt"


def test_compress_enospc_partial_removed_source_kept(home):
    doc(home, "a.txt", "hello")
    real_open = Path.open

    def enospc(self, *a, **k):
        if a and a[0] == "xb":
            raise OSError(errno.ENOSPC, "full")
        return real_open(self, *a, **k)

    with mock.patch.object(Path, "open", enospc):
        with pytest.raises(FileOpsError) as caught:
            file_ops.compress_archive(
                "Documents/a.txt", "Downloads/a.zip",
                home=home)
    assert "disk full" in str(caught.value)
    assert not (home / "Downloads/a.zip").exists()
    assert (home / "Documents/a.txt").exists()


def test_protected_and_symlink_neighbours(home, tmp_path):
    vault = home / "Documents/Vault"
    vault.mkdir()
    (vault / "v.txt").write_text("v", encoding="utf-8")
    (vault / "empty").mkdir()
    doc(home, "a.txt", "hello")
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/a.txt", "Documents/Vault/a.zip",
            home=home, protected_roots=[vault])
    plan = file_ops.preview_bulk_rename(
        "Documents/Vault", home=home, prefix="x-")
    with pytest.raises(FileOpsError):
        file_ops.apply_bulk_rename(
            plan, confirmed=True, protected_roots=[vault])
    eplan = file_ops.preview_empty_folders(
        "Documents/Vault", home=home)
    with pytest.raises(FileOpsError):
        file_ops.apply_empty_cleanup(
            eplan, confirmed=True,
            recycle=lambda p: p.rmdir(),
            protected_roots=[vault])
    assert (vault / "v.txt").exists()
    assert (vault / "empty").is_dir()
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, home / "Documents/linkdir")
    for call in (
            lambda: file_ops.search_files(
                "Documents/linkdir", "x", home=home),
            lambda: file_ops.find_duplicates(
                "Documents/linkdir", home=home),
            lambda: file_ops.recent_files(
                "Documents/linkdir", home=home),
            lambda: file_ops.preview_empty_folders(
                "Documents/linkdir", home=home)):
        with pytest.raises(FileOpsError):
            call()
    assert list(outside.iterdir()) == []


def test_mutation_no_overwrite_and_gated_delete(home):
    doc(home, "a.txt", "one")
    doc(home, "b.txt", "two")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt",
                    "Documents/b.txt", home=home)
    assert (home / "Documents/b.txt").read_text(
        encoding="utf-8") == "two"
    with pytest.raises(FileMutationError):
        mutate_file("delete", "Documents/a.txt", home=home,
                    recycle=lambda p: p.unlink())
    assert (home / "Documents/a.txt").exists()
    mutate_file("delete", "Documents/a.txt", home=home,
                confirmed=True, recycle=lambda p: p.unlink())
    assert not (home / "Documents/a.txt").exists()
