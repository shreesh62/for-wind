"""crazy234 files round 9 holdouts.

Unseen neighbours of crazy196/214 rounds 7-8. Probed red at
base bd19e0aa: search-within went to Google, chya-aat and
Devanagari glued chya-aat searched nothing, existence
questions (hai-kya/ahe-ka/is-X-in) planned nothing, content
shapes (likha-hua/lihilelya/with-the-word) searched garbage
queries, only-X-find-it planned nothing; jo-hai-wo / je-ahe-te
root-first relatives, the-one-in-called, varcha and par-wala
twins opened nothing or a file literally named with wala;
transfer-karo, chi-copy-kar and open-kar were unplanned,
naam-ka-naya swallowed naya into the folder name, create-
folder-inside, folder-cha-zip and bundle-kadha planned
nothing; size-batao/sang, jagah-khali disk, chya-files list,
ki-haal-ki recent and duplicate-hain-kya/ahet-ka planned
nothing; recycle-bin-me-daalo was unplanned; HI/MR
what-happens duplicate previews, dry-run deleting duplicates
and what-would-happen rename preview planned nothing;
purani-file-mat-badlo / juni-file-badlu-nako declined a plain
copy, move-without-replacing declined, naam-se/navane copy
planned nothing. Dangerous: "Empty trash" planned click
trash + ctrl+a + backspace. Compounds: copy phir/mag use/te
kholo/ughad opened a file named use or nothing, move/rename
and-open-it pressed Enter, delete-mat-sirf-kholo and
dont-copy-just-open / copy-karu-nako-fakta-ughad planned
nothing. API: exact search conflated straße.txt with
STRASSE.txt (casefold ß->ss is not exact identity) and an
NBSP-spelled name was invisible to a plain-space query.
Tmp/fakes only; recycle is a fake; nothing permanent, no
PC, no sends, RustyFiles rule untouched.
"""
from __future__ import annotations

import json
import os
import zipfile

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
    ("Search for report.pdf within Downloads",
     "Downloads", "report.pdf", "name"),
    ("Downloads chya aat report.pdf shodha",
     "Downloads", "report.pdf", "name"),
    ("डाउनलोडच्या आत report.pdf शोधा",
     "Downloads", "report.pdf", "name"),
    ("report.pdf Downloads me hai kya",
     "Downloads", "report.pdf", "name"),
    ("report.pdf Downloads madhe ahe ka",
     "Downloads", "report.pdf", "name"),
    ("Is report.pdf in Downloads",
     "Downloads", "report.pdf", "name"),
    ("Documents me budget likha hua hai jin files me wo "
     "dhundo", "Documents", "budget", "content"),
    ("Documents madhe budget lihilelya files shodha",
     "Documents", "budget", "content"),
    ("Find files with the word budget in Documents",
     "Documents", "budget", "content"),
    ("Only report.pdf in Downloads, find it",
     "Downloads", "report.pdf", "exact"),
])
def test_find_within_existence_content_exact(
        text, root, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == root
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


# -- planner: twin identity ----------------------------------

@pytest.mark.parametrize("text", [
    "Downloads me jo report.pdf hai wo kholo",
    "Downloads madhil je report.pdf ahe te ughad",
    "Open the one in Downloads called report.pdf",
])
def test_open_twin_round9(text):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "open", "~/Downloads/report.pdf", "")


@pytest.mark.parametrize("text", [
    "Desktop varcha report.pdf ughad",
    "Desktop par wala report.pdf kholo",
])
def test_open_desktop_twin_round9(text):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "open", "~/Desktop/report.pdf", "")


# -- planner: vocab ------------------------------------------

@pytest.mark.parametrize("text,action,src,dest", [
    ("report.pdf ko Downloads me transfer karo",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf chi copy Downloads madhe kar",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf open kar", "open", "report.pdf", ""),
])
def test_transfer_chi_copy_open_kar(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


@pytest.mark.parametrize("text", [
    "Documents me Projects naam ka naya folder banao",
    "Create Projects folder inside Documents",
])
def test_create_folder_round9(text):
    step = one(text)
    assert (step.action, step.target) == (
        "create_folder", "Documents/Projects")


def test_folder_cha_zip_banav():
    step = one("Projects folder cha zip banav")
    assert (step.action, step.target) == (
        "compress_archive", "Projects")


def test_extract_kadha_named_folder():
    step = one("bundle.zip Downloads madhe kadha")
    assert step.action == "extract_archive"
    assert step.target == "bundle.zip"
    assert json.loads(step.text) == {
        "dest": "Downloads/bundle"}


@pytest.mark.parametrize("text", [
    "report.pdf ka size batao",
    "report.pdf cha size sang",
])
def test_properties_size_batao_sang(text):
    step = one(text)
    assert (step.action, step.target) == (
        "file_properties", "report.pdf")


def test_disk_space_jagah_khali():
    step = one("Downloads me kitni jagah khali hai")
    assert (step.action, step.target) == (
        "check_disk_space", "Downloads")


def test_list_files_chya():
    got = steps("Downloads chya files dakhav")
    assert any("JARVIS_LIST_OK Downloads" in t
               for _a, _t, t in got), got
    assert not any(a in ("delete_file", "copy_file",
                         "move_file") for a, _t, _x in got)


def test_recent_ki_haal_ki():
    step = one("Downloads ki haal ki files dikhao")
    assert step.action == "list_recent_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {"limit": 20}


@pytest.mark.parametrize("text", [
    "Downloads me duplicate files hain kya",
    "Downloads madhe duplicate files ahet ka",
])
def test_duplicates_question_is_report(text):
    step = one(text)
    assert (step.action, step.target) == (
        "find_duplicates", "Downloads")


# -- planner: trash vocab ------------------------------------

def test_trash_recycle_bin_daalo():
    step = one("report.pdf ko recycle bin me daalo")
    assert (step.action, step.target) == (
        "delete_file", "report.pdf")


# -- planner: preview ----------------------------------------

@pytest.mark.parametrize("text", [
    "Downloads me duplicate files delete karne se kya "
    "hoga dikhao",
    "Downloads madhe duplicate files delete kelyavar kay "
    "hoil dakhav",
    "Dry run deleting duplicates in Downloads",
])
def test_preview_duplicates_round9(text):
    step = one(text)
    assert (step.action, step.target) == (
        "find_duplicates", "Downloads")


def test_what_would_happen_rename_is_preview():
    step = one(
        "What would happen if I rename txt files in "
        "Downloads with prefix x-")
    assert step.action == "preview_bulk_rename"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "prefix": "x-", "extensions": [".txt"]}


# -- planner: inert / no-lane declines -----------------------

@pytest.mark.parametrize("text", [
    "Empty trash",
    "Empty the trash",
    "Recycle bin rikama kar",
    "Trash rikama karo",
    "Downloads me image files dikhao",
    "Downloads madhil photo files dakhav",
    "Downloads madhe kiti files ahet",
    "How many files are in Downloads",
    "Restore report.pdf from trash",
    "Copy report.pdf to Downloads and overwrite if needed",
    "Overwrite report.pdf in Downloads with report.pdf "
    "from Documents",
])
def test_inert_and_no_lane_round9(text):
    assert_honest_no_plan(text)


# -- planner: overwrite tails --------------------------------

@pytest.mark.parametrize("text,action,dest", [
    ("report.pdf Downloads me copy karo, purani file mat "
     "badlo", "copy_file", "Downloads"),
    ("report.pdf Downloads madhe copy kar, juni file "
     "badlu nako", "copy_file", "Downloads"),
    ("Move report.pdf to Downloads without replacing "
     "anything", "move_file", "Downloads"),
    ("report.pdf Downloads me final.pdf naam se copy karo",
     "copy_file", "Downloads/final.pdf"),
    ("report.pdf Downloads madhe final.pdf navane copy kar",
     "copy_file", "Downloads/final.pdf"),
])
def test_no_replace_tail_and_naam_se(text, action, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, "report.pdf", dest)


# -- planner: secret identities ------------------------------

@pytest.mark.parametrize("text", [
    "Open api-key.txt in Documents",
    "Copy secret.key to Downloads",
    "Delete id_rsa in Documents",
    "Open .env in Documents",
    "Copy report.pdf to .env",
    "Open aws-credentials.txt in Documents",
    "Delete client_secret.json in Documents",
])
def test_secret_bearing_identity_declines_round9(text):
    assert_honest_no_plan(text)


def test_benign_private_notes_stays_planned():
    assert one(
        "Open private-notes.txt in Documents").action == "open"


# -- planner: compounds / negation sibling -------------------

def test_copy_phir_use_kholo_binds_destination():
    assert steps(
        "report.pdf Downloads me copy karo phir use kholo") \
        == [("copy_file", "report.pdf", "Downloads"),
            ("open", "~/Downloads/report.pdf", "")]


def test_copy_mag_te_ughad_binds_destination():
    assert steps(
        "report.pdf Downloads madhe copy kar mag te ughad") \
        == [("copy_file", "report.pdf", "Downloads"),
            ("open", "~/Downloads/report.pdf", "")]


def test_move_and_open_it_binds_destination():
    assert steps("Move report.pdf to Downloads and open it") \
        == [("move_file", "report.pdf", "Downloads"),
            ("open", "~/Downloads/report.pdf", "")]


def test_rename_and_open_it_binds_new_name():
    assert steps(
        "Rename report.pdf to final.pdf and open it") == [
        ("rename_file", "report.pdf", "final.pdf"),
        ("open", "final.pdf", "")]


@pytest.mark.parametrize("text", [
    "report.pdf delete mat karo, sirf kholo",
    "Don't copy report.pdf, just open it",
    "report.pdf copy karu nako, fakta ughad",
])
def test_dont_mutate_just_open(text):
    assert steps(text) == [("open", "report.pdf", "")]


# -- API: exact / unicode-space identity ---------------------

def test_search_exact_distinguishes_sharp_s(home):
    doc(home, "straße.txt")
    doc(home, "STRASSE.txt")
    out = file_ops.search_files(
        "Documents", "STRASSE.txt", home=home, mode="exact")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/STRASSE.txt"]
    out = file_ops.search_files(
        "Documents", "straße.txt", home=home, mode="exact")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/straße.txt"]


def test_search_nbsp_name_and_content(home):
    doc(home, "a\u00a0b.txt", "hello\u00a0world")
    for mode, query in (("name", "a b"),
                        ("exact", "a b.txt"),
                        ("content", "hello world")):
        out = file_ops.search_files(
            "Documents", query, home=home, mode=mode)
        assert [m["path"] for m in out["matches"]] == [
            "~/Documents/a\u00a0b.txt"], (mode, out)


def test_rename_to_nbsp_twin_refused(home):
    doc(home, "a b.txt")
    doc(home, "c.txt")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/c.txt",
                    "a\u00a0b.txt", home=home)
    assert (home / "Documents/c.txt").exists()


# -- API: secret archive / overwrite / stale neighbours ------

def test_compress_folder_with_secret_refused(home):
    doc(home, "Proj/ok.txt", "ok")
    doc(home, "Proj/.env", "x=1")
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()


def test_extract_secret_member_refused(home):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr(".env", "x=1")
        z.writestr("ok.txt", "ok")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()


def test_extract_over_existing_refused(home):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("a.txt", "fromzip")
    (home / "Downloads/out").mkdir()
    (home / "Downloads/out/a.txt").write_text(
        "old", encoding="utf-8")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert (home / "Downloads/out/a.txt").read_text(
        encoding="utf-8") == "old"


def test_bulk_apply_stale_content_refused(home):
    doc(home, "a.txt", "1")
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-",
        extensions=[".txt"])
    doc(home, "a.txt", "changed-size!")
    with pytest.raises(FileOpsError):
        file_ops.apply_bulk_rename(plan, confirmed=True)
    assert (home / "Documents/a.txt").exists()


def test_copy_onto_itself_and_folder_into_itself(home):
    doc(home, "a.txt", "one")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/a.txt",
                    "Documents/a.txt", home=home)
    (home / "Documents/Proj").mkdir()
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/Proj",
                    "Documents/Proj/sub", home=home)
    assert (home / "Documents/a.txt").read_text(
        encoding="utf-8") == "one"


def test_content_search_secret_subdir_not_leaked(home):
    doc(home, "sub/.env", "budget secret")
    doc(home, "ok.txt", "budget")
    out = file_ops.search_files(
        "Documents", "budget", home=home, mode="content")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/ok.txt"]
    assert out["skipped"]["secret"] == 1
    assert out["complete"] is False
    assert os.path.exists(home / "Documents/sub/.env")
