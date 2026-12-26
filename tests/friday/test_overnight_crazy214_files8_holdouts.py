"""crazy214 files round 8 holdouts.

Unseen neighbours of crazy196 round 7. Probed red at base
a6571ac3: locate-inside / kahan-rakha / kuthe-thevla
where-is, shabd-wali content search, exactly/sirf/fakta
exact search and pdf-files listing in HI/MR/Devanagari
searched garbage queries or nothing; the Downloads copy
of X and wala/madhil twins opened/deleted a file literally
named that phrase, jo-padi/je-ahe relatives and
from-the-folder opens planned nothing; put/daal-do/tak/
thev, take/le-jao/gheun-ja and bring/le-aao/gheun-ye
moves, naam-ka folder with the root first or last,
compress-folder-into-zip, details properties, urli disk
space, trash-me-bhejo and Devanagari kachryat/kudedaan
were unplanned or glued to the root name; preview-
renaming/dry-run and HI/MR preview shapes planned
nothing; bina-overwrite / overwrite-mat-karna /
karu-nako tails declined a plain copy while
as-final-(2).pdf swallowed the destination name;
credentials/private.key/passwords/token identities
planned open/copy/rename/delete although the API refuses
them by name; HI/MR aur/ani compounds and copy-and-open-it
planned garbage opens/enters, and do-not-delete-just-open
planned nothing. API neighbours: NFC query against an
NFD name/content missed in name/exact/content search,
locked-subdir scans, bulk-rename chains, unicode
archive members, read-only lanes, secret-name API
refusals, recent ties/future and symlink roots.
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


def steps(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None, text
    return [(s.action, s.target, s.text) for s in p.steps
            if s.action != "wait"]


def assert_honest_no_plan(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is None or p.steps == [], (text, p)
    if p is not None:
        assert p.source == "none", (text, p)


# -- planner: find / exact / content identity ----------------

@pytest.mark.parametrize("text,root,query,mode", [
    ("Locate report.pdf inside Downloads",
     "Downloads", "report.pdf", "name"),
    ("Find report.pdf inside the Downloads folder",
     "Downloads", "report.pdf", "name"),
    ("report.pdf kahan rakha hai Downloads me",
     "Downloads", "report.pdf", "name"),
    ("report.pdf kuthe thevla ahe Downloads madhe",
     "Downloads", "report.pdf", "name"),
    ("report.pdf कहाँ रखा है डाउनलोड में",
     "Downloads", "report.pdf", "name"),
    ("report.pdf कुठे ठेवला आहे डाउनलोडमध्ये",
     "Downloads", "report.pdf", "name"),
    ("Documents me budget shabd wali files dhundo",
     "Documents", "budget", "content"),
    ("budget shabd wali files Documents me dhundo",
     "Documents", "budget", "content"),
    ("Documents madhe budget shabd asalelya files shodha",
     "Documents", "budget", "content"),
    ("दस्तावेज़ में budget शब्द वाली फ़ाइलें ढूंढो",
     "Documents", "budget", "content"),
    ("Find exactly report.pdf in Downloads",
     "Downloads", "report.pdf", "exact"),
    ("Find exactly the file report.pdf in Downloads",
     "Downloads", "report.pdf", "exact"),
    ("Downloads me sirf report.pdf naam ki file dhundo",
     "Downloads", "report.pdf", "exact"),
    ("Downloads madhe fakta report.pdf navachi file shodha",
     "Downloads", "report.pdf", "exact"),
    ("sirf report.pdf Downloads me dhundo",
     "Downloads", "report.pdf", "exact"),
    ("fakta report.pdf Downloads madhe shodha",
     "Downloads", "report.pdf", "exact"),
    ("Downloads me pdf files dikhao",
     "Downloads", ".pdf", "name"),
    ("Downloads madhil pdf files dakhav",
     "Downloads", ".pdf", "name"),
    ("pdf files Downloads me dikhao",
     "Downloads", ".pdf", "name"),
    ("डाउनलोड में pdf फ़ाइलें दिखाओ",
     "Downloads", ".pdf", "name"),
    ("डाउनलोडमधील pdf फाइल्स दाखव",
     "Downloads", ".pdf", "name"),
])
def test_find_inside_wherekept_content_exact_ext(
        text, root, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == root
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


# -- planner: twin identity ----------------------------------

@pytest.mark.parametrize("text", [
    "Open the Downloads copy of report.pdf",
    "Open report.pdf from the Downloads folder",
    "Downloads folder madhil report.pdf ughad",
    "report.pdf jo Downloads me padi hai use kholo",
    "report.pdf jo Downloads me hai use kholo",
    "report.pdf je Downloads madhe ahe te ughad",
    "Downloads madhe padlela report.pdf ughad",
    "Downloads madhe padleli report.pdf ughad",
])
def test_open_twin_round8(text):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "open", "~/Downloads/report.pdf", "")


@pytest.mark.parametrize("text,action,src,dest", [
    ("Copy the Downloads copy of report.pdf to Documents",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("Move the Downloads copy of report.pdf to Documents",
     "move_file", "Downloads/report.pdf", "Documents"),
    ("Rename the Downloads copy of report.pdf to final.pdf",
     "rename_file", "Downloads/report.pdf", "final.pdf"),
    ("Delete the Downloads copy of report.pdf",
     "delete_file", "Downloads/report.pdf", ""),
    ("Downloads wala report.pdf delete karo",
     "delete_file", "Downloads/report.pdf", ""),
    ("Downloads wali report.pdf hata do",
     "delete_file", "Downloads/report.pdf", ""),
    ("Downloads madhil report.pdf delete kar",
     "delete_file", "Downloads/report.pdf", ""),
    ("Downloads madhil report.pdf kadhun tak",
     "delete_file", "Downloads/report.pdf", ""),
    ("Downloads wala report.pdf Documents me copy karo",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("Downloads madhil report.pdf Documents madhe halav",
     "move_file", "Downloads/report.pdf", "Documents"),
])
def test_mutate_twin_round8(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


# -- planner: put / take / bring vocab -----------------------

@pytest.mark.parametrize("text,src,dest", [
    ("Put report.pdf in Downloads", "report.pdf", "Downloads"),
    ("Put report.pdf into the Downloads folder",
     "report.pdf", "Downloads"),
    ("report.pdf Downloads me daal do",
     "report.pdf", "Downloads"),
    ("report.pdf ko Downloads me rakho",
     "report.pdf", "Downloads"),
    ("report.pdf Downloads madhe tak",
     "report.pdf", "Downloads"),
    ("report.pdf Downloads madhe thev",
     "report.pdf", "Downloads"),
    ("report.pdf डाउनलोड में डालो", "report.pdf", "Downloads"),
    ("report.pdf डाउनलोडमध्ये ठेव", "report.pdf", "Downloads"),
    ("Take report.pdf to Downloads",
     "report.pdf", "Downloads"),
    ("report.pdf ko Downloads le jao",
     "report.pdf", "Downloads"),
    ("report.pdf Downloads madhe gheun ja",
     "report.pdf", "Downloads"),
    ("Take report.pdf from Downloads to Documents",
     "Downloads/report.pdf", "Documents"),
    ("Bring report.pdf from Downloads to Documents",
     "Downloads/report.pdf", "Documents"),
    ("Bring report.pdf to Documents from Downloads",
     "Downloads/report.pdf", "Documents"),
    ("report.pdf Downloads se Documents me le aao",
     "Downloads/report.pdf", "Documents"),
    ("report.pdf ko Downloads se Documents le jao",
     "Downloads/report.pdf", "Documents"),
    ("report.pdf Downloads madhun Documents madhe gheun ye",
     "Downloads/report.pdf", "Documents"),
    ("report.pdf Downloads madhun Documents madhe gheun ja",
     "Downloads/report.pdf", "Documents"),
])
def test_put_take_bring_are_move(text, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "move_file", src, dest)


# -- planner: folder / compress / properties / disk ----------

@pytest.mark.parametrize("text,dest", [
    ("Documents me Projects naam ka folder banao",
     "Documents/Projects"),
    ("Projects naam ka folder Documents me banao",
     "Documents/Projects"),
    ("Documents madhe Projects navacha folder banav",
     "Documents/Projects"),
    ("Projects navacha folder Documents madhe banav",
     "Documents/Projects"),
    ("दस्तावेज़ में Projects नाम का फ़ोल्डर बनाओ",
     "Documents/Projects"),
    ("दस्तावेज़मध्ये Projects नावाचा फोल्डर बनव",
     "Documents/Projects"),
])
def test_create_folder_root_identity(text, dest):
    step = one(text)
    assert (step.action, step.target) == (
        "create_folder", dest)


@pytest.mark.parametrize("text,src,dest", [
    ("Compress Projects folder into projects.zip",
     "Projects", "projects.zip"),
    ("Compress the Projects folder to projects.zip",
     "Projects", "projects.zip"),
    ("Projects folder ko projects.zip me compress karo",
     "Projects", "projects.zip"),
    ("Projects folder la projects.zip madhe compress kar",
     "Projects", "projects.zip"),
])
def test_compress_folder_into_zip(text, src, dest):
    step = one(text)
    assert step.action == "compress_archive"
    assert step.target == src
    assert json.loads(step.text) == {"dest": dest}


def test_extract_ko_kholo_named_folder():
    step = one("bundle.zip ko Downloads me kholo")
    assert step.action == "extract_archive"
    assert step.target == "bundle.zip"
    assert json.loads(step.text) == {
        "dest": "Downloads/bundle"}


@pytest.mark.parametrize("text", [
    "report.pdf ki details dikhao",
    "report.pdf chi details dakhav",
    "report.pdf kitna bada hai",
    "report.pdf kiti motha ahe",
])
def test_properties_details_size_question(text):
    step = one(text)
    assert (step.action, step.target) == (
        "file_properties", "report.pdf")


@pytest.mark.parametrize("text", [
    "Downloads madhe kiti jaga urli ahe",
    "Downloads madhe kiti jaga urli",
    "Downloads me kitni jagah bachi hai dikhao",
])
def test_disk_space_urli_bachi(text):
    step = one(text)
    assert (step.action, step.target) == (
        "check_disk_space", "Downloads")


# -- planner: trash vocab ------------------------------------

@pytest.mark.parametrize("text", [
    "report.pdf ko trash me bhejo",
    "report.pdf ko dustbin me bhej do",
    "report.pdf trash madhe tak",
    "report.pdf कचऱ्यात टाक",
    "report.pdf कूड़ेदान में डालो",
])
def test_trash_bhejo_devanagari_recycle(text):
    step = one(text)
    assert (step.action, step.target) == (
        "delete_file", "report.pdf")


# -- planner: preview ----------------------------------------

@pytest.mark.parametrize("text", [
    "Preview renaming txt files in Downloads with prefix x-",
    "Dry run rename txt files in Downloads with prefix x-",
    "Downloads me txt files ke naam ke aage x- lagane ka "
    "preview dikhao",
    "Downloads madhil txt filesna prefix x- lavnyacha "
    "preview dakhav",
])
def test_preview_rename_round8(text):
    step = one(text)
    assert step.action == "preview_bulk_rename"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "prefix": "x-", "extensions": [".txt"]}


def test_show_what_deleting_duplicates_is_report():
    step = one(
        "Show me what deleting duplicates in Downloads "
        "would do")
    assert (step.action, step.target) == (
        "find_duplicates", "Downloads")


# -- planner: list files HI/MR/Devanagari --------------------

@pytest.mark.parametrize("text", [
    "Downloads ki files dikhao",
    "Downloads madhil files dakhav",
    "डाउनलोड की फ़ाइलें दिखाओ",
    "डाउनलोडमधील फाइल्स दाखव",
])
def test_list_files_himr_devanagari(text):
    got = steps(text)
    assert any("JARVIS_LIST_OK Downloads" in t
               for _a, _t, t in got), got
    assert not any(a in ("delete_file", "copy_file",
                         "move_file") for a, _t, _x in got)


# -- planner: inert / no-lane declines -----------------------

@pytest.mark.parametrize("text", [
    "For example, delete report.pdf",
    "Should I delete report.pdf",
    "Kya main report.pdf delete karu",
    "report.pdf delete karu ka",
    "I deleted report.pdf yesterday",
    "Maine kal report.pdf delete kiya tha",
    "Mi kal report.pdf delete kela",
    "Agar report.pdf mile to use delete karo",
    "Jevha report.pdf sapdel tevha delete kar",
    "Never delete report.pdf",
    "report.pdf kabhi delete mat karna",
    "Empty the recycle bin",
    "Trash khali karo",
    "Restore report.pdf from the recycle bin",
    "Downloads ki sabse purani files dikhao",
    "Downloads madhil sarvat junya files dakhav",
    "Show the oldest files in Downloads",
    "Downloads me kitni files hain",
    "Dry run copying report.pdf to Downloads",
    "report.pdf ani notes.txt delete kar",
    "report.pdf aur notes.txt delete karo",
    "Rename report.pdf to final.pdf, if final.pdf exists "
    "delete it first",
])
def test_inert_and_no_lane_round8(text):
    assert_honest_no_plan(text)


# -- planner: overwrite tails --------------------------------

@pytest.mark.parametrize("text,dest", [
    ("Copy report.pdf to Downloads but do not overwrite "
     "anything", "Downloads"),
    ("Copy report.pdf to Downloads without overwriting "
     "anything", "Downloads"),
    ("report.pdf Downloads me copy karo bina overwrite kiye",
     "Downloads"),
    ("report.pdf Downloads me copy karo, overwrite mat karna",
     "Downloads"),
    ("report.pdf Downloads madhe copy kar overwrite na karta",
     "Downloads"),
    ("report.pdf Downloads madhe copy kar, overwrite karu "
     "nako", "Downloads"),
    ("Copy report.pdf to Downloads as final (2).pdf",
     "Downloads/final (2).pdf"),
    ("Copy report.pdf to Downloads as final (2).pdf but do "
     "not overwrite", "Downloads/final (2).pdf"),
])
def test_no_overwrite_tail_and_as_name(text, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "copy_file", "report.pdf", dest)


# -- planner: secret identities ------------------------------

@pytest.mark.parametrize("text", [
    "Delete credentials.json in Documents",
    "Open credentials.json in Documents",
    "Copy private.key to Downloads",
    "Rename passwords.txt to notes.txt",
    "Open token.txt in Documents",
    "Open passwords.txt in Documents",
    "Copy report.pdf to credentials.json",
    "credentials.json kholo Documents me",
])
def test_secret_bearing_identity_declines(text):
    assert_honest_no_plan(text)


@pytest.mark.parametrize("text,action", [
    ("Open secret-recipe.txt in Documents", "open"),
    ("Copy password-policy.pdf to Downloads", "copy_file"),
])
def test_benign_secret_compound_stays_planned(text, action):
    assert one(text).action == action


# -- planner: compounds / negation sibling -------------------

def test_compound_aur_delete_open():
    assert steps(
        "report.pdf delete karo aur notes.txt kholo") == [
        ("delete_file", "report.pdf", ""),
        ("open", "notes.txt", "")]


def test_compound_aur_copy_delete():
    assert steps(
        "report.pdf Downloads me copy karo aur notes.txt "
        "delete karo") == [
        ("copy_file", "report.pdf", "Downloads"),
        ("delete_file", "notes.txt", "")]


def test_compound_ani_delete_open():
    assert steps(
        "report.pdf delete kar ani notes.txt ughad") == [
        ("delete_file", "report.pdf", ""),
        ("open", "notes.txt", "")]


def test_compound_twin_delete_open():
    assert steps(
        "Downloads wala report.pdf delete karo aur "
        "notes.txt kholo") == [
        ("delete_file", "Downloads/report.pdf", ""),
        ("open", "notes.txt", "")]


def test_copy_and_open_it_binds_destination():
    assert steps("Copy report.pdf to Downloads and open it") \
        == [("copy_file", "report.pdf", "Downloads"),
            ("open", "~/Downloads/report.pdf", "")]


def test_copy_aur_use_kholo_binds_destination():
    assert steps(
        "report.pdf Downloads me copy karo aur use kholo") \
        == [("copy_file", "report.pdf", "Downloads"),
            ("open", "~/Downloads/report.pdf", "")]


def test_find_and_delete_it_binds_twin():
    assert steps(
        "Find report.pdf in Downloads and delete it") == [
        ("delete_file", "Downloads/report.pdf", "")]


@pytest.mark.parametrize("text", [
    "Don't delete report.pdf, just open it",
    "report.pdf delete mat karo, use kholo",
    "report.pdf delete karu nako, te ughad",
])
def test_dont_delete_just_open(text):
    assert steps(text) == [("open", "report.pdf", "")]


# -- API: unicode search identity ----------------------------

def test_search_nfc_query_matches_nfd_name_and_content(home):
    name = unicodedata.normalize("NFD", "café.txt")
    doc(home, name, unicodedata.normalize(
        "NFD", "café budget"))
    for mode, query in (
            ("name", unicodedata.normalize("NFC", "café")),
            ("exact", unicodedata.normalize(
                "NFC", "café.txt")),
            ("content", unicodedata.normalize(
                "NFC", "café"))):
        out = file_ops.search_files(
            "Documents", query, home=home, mode=mode)
        assert [m["path"] for m in out["matches"]] == [
            f"~/Documents/{name}"], (mode, out)


def test_search_exact_casefold_and_regex_literal(home):
    doc(home, "Report.PDF")
    doc(home, "a+b.txt")
    doc(home, "aab.txt")
    out = file_ops.search_files(
        "Documents", "report.pdf", home=home, mode="exact")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/Report.PDF"]
    out = file_ops.search_files(
        "Documents", "a+b", home=home)
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/a+b.txt"]


# -- API: locked subdir scans --------------------------------

def test_locked_subdir_scans_incomplete(home, needs_perms):
    (home / "Documents/sub").mkdir()
    doc(home, "sub/a.txt", "same")
    doc(home, "top.txt", "same")
    os.chmod(home / "Documents/sub", 0)
    try:
        for out in (
                file_ops.search_files(
                    "Documents", "a.txt", home=home),
                file_ops.find_duplicates(
                    "Documents", home=home),
                file_ops.recent_files(
                    "Documents", home=home)):
            assert out["skipped"]["unreadable"] == 1, out
            assert out["complete"] is False, out
    finally:
        os.chmod(home / "Documents/sub", 0o755)


# -- API: bulk rename chain / unicode ------------------------

def test_bulk_rename_chain_and_unicode_prefix(home):
    doc(home, "a.txt", "one")
    doc(home, "x-a.txt", "two")
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-")
    out = file_ops.apply_bulk_rename(plan, confirmed=True)
    assert out["renamed"] == 2
    assert (home / "Documents/x-a.txt").read_text(
        encoding="utf-8") == "one"
    assert (home / "Documents/x-x-a.txt").read_text(
        encoding="utf-8") == "two"
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="नया-",
        extensions=[".txt"])
    file_ops.apply_bulk_rename(plan, confirmed=True)
    assert sorted(p.name for p in
                  (home / "Documents").iterdir()) == [
        "नया-x-a.txt", "नया-x-x-a.txt"]


# -- API: unicode archive / read-only / reserved -------------

def test_archive_unicode_members_roundtrip(home):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("रिपोर्ट.txt", "hi")
        z.writestr("sub/नोट.txt", "yo")
    file_ops.extract_archive(
        "Downloads/x.zip", "Downloads/out", home=home)
    assert (home / "Downloads/out/रिपोर्ट.txt").read_text(
        encoding="utf-8") == "hi"
    assert (home / "Downloads/out/sub/नोट.txt").read_text(
        encoding="utf-8") == "yo"
    doc(home, "रिपोर्ट.txt", "hi")
    file_ops.compress_archive(
        "Documents/रिपोर्ट.txt", "Downloads/u.zip", home=home)
    with zipfile.ZipFile(home / "Downloads/u.zip") as z:
        assert z.namelist() == ["रिपोर्ट.txt"]


def test_readonly_copy_rename_recycle(home):
    p = doc(home, "a.txt", "x")
    os.chmod(p, 0o444)
    mutate_file("copy", "Documents/a.txt", "Downloads",
                home=home)
    assert (home / "Downloads/a.txt").exists()
    mutate_file("rename", "Documents/a.txt", "b.txt",
                home=home)
    seen = []
    mutate_file("delete", "Documents/b.txt", home=home,
                confirmed=True,
                recycle=lambda path: (
                    seen.append(path.name),
                    # Shell recycle can remove a read-only
                    # file; plain unlink cannot on Windows.
                    os.chmod(path, 0o644), path.unlink()))
    assert seen == ["b.txt"]


@pytest.mark.parametrize("name", [
    "CON.txt", "AUX.txt", "name.", "name ", "a:b.txt",
    "a?b.txt"])
def test_reserved_trailing_names_refused(home, name):
    doc(home, "a.txt")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/a.txt", name,
                    home=home)
    with pytest.raises(FileMutationError):
        mutate_file("mkdir", f"Documents/{name}", home=home)
    assert (home / "Documents/a.txt").exists()


# -- API: secret names / recent / symlink root ---------------

@pytest.mark.parametrize("name", [
    "credentials.json", "private.key", "passwords.txt",
    "token.txt", "api_key.txt", ".env.local"])
def test_secret_name_api_refusals(home, name):
    doc(home, name, "s")
    with pytest.raises(FileOpsError):
        file_ops.file_properties(f"Documents/{name}",
                                 home=home)
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{name}", "Downloads",
                    home=home)
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            f"Documents/{name}", "Downloads/s.zip", home=home)
    out = file_ops.search_files("Documents", name, home=home)
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 1
    assert out["complete"] is False
    assert list((home / "Downloads").iterdir()) == []


def test_recent_ties_and_future_flag(home):
    for name, when in (("a.txt", 1000), ("b.txt", 1000),
                       ("c.txt", 9999999999)):
        p = doc(home, name)
        os.utime(p, (when, when))
    out = file_ops.recent_files("Documents", home=home,
                                now=2000)
    assert [(f["path"], f["future"]) for f in out["files"]] \
        == [("~/Documents/c.txt", True),
            ("~/Documents/a.txt", False),
            ("~/Documents/b.txt", False)]


def test_symlink_root_refused_every_scan(home):
    doc(home, "a.txt")
    os.symlink(home / "Documents", home / "Downloads/linkdir")
    for call in (
            lambda: file_ops.search_files(
                "Downloads/linkdir", "a", home=home),
            lambda: file_ops.find_duplicates(
                "Downloads/linkdir", home=home),
            lambda: file_ops.recent_files(
                "Downloads/linkdir", home=home),
            lambda: file_ops.file_properties(
                "Downloads/linkdir", home=home)):
        with pytest.raises(FileOpsError):
            call()
