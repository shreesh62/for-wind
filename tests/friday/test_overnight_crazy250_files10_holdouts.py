"""crazy250 files round 10 holdouts.

Unseen neighbours of crazy162/178/196/214/234 rounds 5-9,
probed red at base a2ed5b27: locate-under / talaash /
sapadla-ka / dhoondh-ke-dikhao / check-if / mila-kya find
shapes planned nothing, search-for-the-file-named/called
and navachi/naam-ki searched the whole phrase as the
query, fakta/sirf-before-name searched "fakta report.pdf"
as a name instead of exact identity; the-Downloads-one
opened two apps, folder-se/madhun twins and file-first
se/madhun opens invented app names; pathva / ko-bhej-do /
kade-pathav, ki-ek-copy / chi-copy-thev and Devanagari
prat-thev, naam-badal-ke, navin-folder-first, phenk/taak
trash, ko-zip-kar/bana and khol-ke/ughadun extract, and
yadi/list/sarva/saari listing planned nothing. Dangerous:
"Clear trash" planned click trash + ctrl+a + backspace,
preview/negation/compound tails were swallowed as the
destination folder ("Downloads, just preview", "Downloads
then delete it", "Downloads but do not replace anything"),
delete-then-open named one garbage file, kadachit/shayad/
agle-hafte/pudhchya-aathvadyat prefixes became part of
the file name, and api_keys/vault/private_keys planned
open/copy (the denylist knew only singular key shapes).
Oldest/count/dry-run-copy/empty-trash/overwrite-confirm
shapes returned no heuristic at all, so a fallback could
resurrect them; they must decline explicitly. API: exact
search conflated NFC/NFD, case and NBSP/space twins when
both existed, and plural-key/vault secrets were copied,
searched, compressed and extracted. Tmp/fakes only;
recycle is a fake; nothing permanent, no PC, no sends,
RustyFiles rule untouched.
"""
from __future__ import annotations

import json
import unicodedata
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


def assert_explicit_no_plan(text):
    # No-lane shapes decline explicitly (source "none", no
    # steps) so no web/LLM/app fallback resurrects them;
    # a bare None is not an honest decline here.
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None and p.steps == [], (text, p)
    assert p.source == "none", (text, p)


# -- planner: find / exact identity --------------------------

@pytest.mark.parametrize("text,query,mode", [
    ("Locate report.pdf under Downloads", "report.pdf", "name"),
    ("Downloads ke andar report.pdf talaash karo",
     "report.pdf", "name"),
    ("Downloads madhe report.pdf sapadla ka bagh",
     "report.pdf", "name"),
    ("डाउनलोडमध्ये report.pdf सापडला का बघ",
     "report.pdf", "name"),
    ("Downloads me report.pdf dhoondh ke dikhao",
     "report.pdf", "name"),
    ("Search Downloads for the file named report.pdf",
     "report.pdf", "name"),
    ("Search Downloads for the file called report.pdf",
     "report.pdf", "name"),
    ("Downloads madhe fakta report.pdf shodha",
     "report.pdf", "exact"),
    ("Downloads me sirf report.pdf dhundo",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf navachi file shodha",
     "report.pdf", "name"),
    ("Downloads me report.pdf naam ki file dhundo",
     "report.pdf", "name"),
    ("report.pdf Downloads madhe sapadla ka",
     "report.pdf", "name"),
    ("Downloads me report.pdf mila kya", "report.pdf", "name"),
    ("Check if report.pdf is in Downloads",
     "report.pdf", "name"),
    ("Downloads madhe report.pdf ahe ka te bagh",
     "report.pdf", "name"),
    ("Downloads me report.pdf hai ya nahi batao",
     "report.pdf", "name"),
])
def test_find_talaash_sapadla_exact_identity(text, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


# -- planner: twin identity ----------------------------------

@pytest.mark.parametrize("text", [
    "Open the Downloads one, report.pdf",
    "Downloads folder se report.pdf kholo",
    "Downloads folder madhun report.pdf ughad",
    "report.pdf Downloads madhun ughad",
    "report.pdf Downloads se kholo",
])
def test_open_twin_round10(text):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "open", "~/Downloads/report.pdf", "")


# -- planner: vocab ------------------------------------------

@pytest.mark.parametrize("text,action,src,dest", [
    ("report.pdf Downloads la pathva",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf ko Downloads bhej do",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf Downloads kade pathav",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf ची प्रत Downloads मध्ये ठेव",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf ki ek copy Downloads me rakho",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf chi copy Downloads madhe thev",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf ka naam badal ke final.pdf kar do",
     "rename_file", "report.pdf", "final.pdf"),
    ("report.pdf ko trash me phenk do",
     "delete_file", "report.pdf", ""),
    ("report.pdf kachryat taak",
     "delete_file", "report.pdf", ""),
    ("report.pdf dustbin madhe taak",
     "delete_file", "report.pdf", ""),
    ("report.pdf trash madhe phenk",
     "delete_file", "report.pdf", ""),
    ("Projects ko zip kar do",
     "compress_archive", "Projects", ""),
    ("Projects ko zip bana do",
     "compress_archive", "Projects", ""),
])
def test_mutation_vocab_round10(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


def test_create_folder_navin_first_devanagari():
    step = one("नवीन Projects फोल्डर Documents मध्ये बनव")
    assert (step.action, step.target) == (
        "create_folder", "Documents/Projects")


@pytest.mark.parametrize("text", [
    "bundle.zip ko khol ke Downloads me rakho",
    "bundle.zip ughadun Downloads madhe thev",
])
def test_extract_kholke_ughadun_named_folder(text):
    step = one(text)
    assert step.action == "extract_archive"
    assert step.target == "bundle.zip"
    assert json.loads(step.text) == {
        "dest": "Downloads/bundle"}


@pytest.mark.parametrize("text", [
    "Downloads chi files yadi dakhav",
    "Downloads ki file list dikhao",
    "List everything in Downloads",
    "Downloads madhe sarva files dakhav",
    "Downloads me saari files dikhao",
    "Show all files in Downloads",
])
def test_list_files_yadi_sarva(text):
    got = steps(text)
    assert any("JARVIS_LIST_OK Downloads" in t
               for _a, _t, t in got), got
    assert not any(a in ("delete_file", "copy_file",
                         "move_file") for a, _t, _x in got)


# -- planner: oldest / count / preview / empty-trash ---------
# -- overwrite-confirm decline explicitly --------------------

@pytest.mark.parametrize("text", [
    "Sabse purani file Downloads me dikhao",
    "Downloads madhil sarvat juni file dakhav",
    "Show 5 oldest files in Downloads",
    "Downloads madhe sarvat junya 5 files dakhav",
    "Downloads me kitni files hain gin ke batao",
    "Count files in Downloads",
    "Count the files in Downloads",
    "Downloads madhe files moja",
    "Downloads madhe kiti files ahet sanga",
    "Dry run copy report.pdf to Downloads",
    "Preview copying report.pdf to Downloads",
    "Dry run: copy report.pdf to Downloads",
    "Preview: move report.pdf to Downloads",
    "Copy report.pdf to Downloads, just preview",
    "Show me what will happen if I copy report.pdf to "
    "Downloads",
    "report.pdf Downloads madhe copy karaycha preview dakhav",
    "report.pdf delete karne se pehle preview dikhao",
    "Recycle bin saaf kar do",
    "Trash saaf kar do",
    "कचरापेटी रिकामी कर",
    "Clear the recycle bin",
    "Clear trash",
    "Purge trash",
    "Bin khali kar do",
    "Dustbin rikama kar",
    "Wipe the trash",
    "Copy report.pdf to Downloads, overwrite confirmed",
    "Copy report.pdf to Downloads and replace the old "
    "one, I confirm",
    "report.pdf Downloads me copy karo, purani wali "
    "replace kar do confirm hai",
    "Copy report.pdf to Downloads, keep both if exists",
])
def test_no_lane_declines_explicitly_round10(text):
    assert_explicit_no_plan(text)


# -- planner: negation overwrite scope stays plain -----------

@pytest.mark.parametrize("text,action,dest", [
    ("Copy report.pdf to Downloads but never replace "
     "existing", "copy_file", "Downloads"),
    ("report.pdf Downloads madhe copy kar pan juni badlu "
     "nako", "copy_file", "Downloads"),
    ("Overwrite mat karo, report.pdf Downloads me copy karo",
     "copy_file", "Downloads"),
    ("Move report.pdf to Downloads, bina kuch overwrite "
     "kiye", "move_file", "Downloads"),
    ("Copy report.pdf to Downloads but do not replace "
     "anything", "copy_file", "Downloads"),
    ("report.pdf Downloads madhe copy kar, kahihi badlu nako",
     "copy_file", "Downloads"),
    ("report.pdf Downloads me copy karo, kuch bhi overwrite "
     "mat karo", "copy_file", "Downloads"),
    ("Move report.pdf to Downloads, purani file ko mat chhuo",
     "move_file", "Downloads"),
    ("Copy report.pdf to Downloads without touching "
     "existing files", "copy_file", "Downloads"),
])
def test_no_overwrite_scope_round10(text, action, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, "report.pdf", dest)


# -- planner: secret identities / benign neighbours ----------

@pytest.mark.parametrize("text", [
    "Open api_keys.txt in Documents",
    "Copy vault.txt to Downloads",
    "Delete api_keys.txt in Documents",
    "Copy private_keys.txt to Downloads",
    "Open my-vault.txt in Documents",
    "Delete signing_keys.json in Documents",
])
def test_secret_plural_vault_declines_round10(text):
    assert_explicit_no_plan(text)


@pytest.mark.parametrize("text,action,target", [
    ("Open key-concepts.pdf in Documents",
     "open", "~/Documents/key-concepts.pdf"),
    ("Copy secret-recipe.txt to Downloads",
     "copy_file", "secret-recipe.txt"),
])
def test_benign_compounds_stay_planned_round10(
        text, action, target):
    step = one(text)
    assert (step.action, step.target) == (action, target)


# -- planner: compounds bind the destination -----------------

def test_copy_then_delete_it_binds_destination():
    assert steps(
        "Copy report.pdf to Downloads then delete it") == [
        ("copy_file", "report.pdf", "Downloads"),
        ("delete_file", "~/Downloads/report.pdf", "")]


def test_copy_and_rename_it_binds_destination():
    assert steps(
        "Copy report.pdf to Downloads and rename it to "
        "final.pdf") == [
        ("copy_file", "report.pdf", "Downloads"),
        ("rename_file", "~/Downloads/report.pdf",
         "final.pdf")]


def test_move_then_rename_it_binds_destination():
    assert steps(
        "Move report.pdf to Downloads then rename it "
        "final.pdf") == [
        ("move_file", "report.pdf", "Downloads"),
        ("rename_file", "~/Downloads/report.pdf",
         "final.pdf")]


def test_rename_then_copy_it_binds_new_name():
    assert steps(
        "Rename report.pdf to final.pdf then copy it to "
        "Downloads") == [
        ("rename_file", "report.pdf", "final.pdf"),
        ("copy_file", "final.pdf", "Downloads")]


def test_copy_and_open_the_copy_binds_destination():
    assert steps(
        "Copy report.pdf to Downloads and open the copy") == [
        ("copy_file", "report.pdf", "Downloads"),
        ("open", "~/Downloads/report.pdf", "")]


def test_copy_aur_copy_kholo_binds_destination():
    assert steps(
        "report.pdf Downloads me copy karo aur copy kholo") \
        == [("copy_file", "report.pdf", "Downloads"),
            ("open", "~/Downloads/report.pdf", "")]


def test_delete_then_open_named_sibling():
    assert steps("Delete report.pdf then open final.pdf") == [
        ("delete_file", "report.pdf", ""),
        ("open", "final.pdf", "")]


def test_delete_mag_open_named_sibling():
    assert steps(
        "report.pdf delete kar mag final.pdf ughad") == [
        ("delete_file", "report.pdf", ""),
        ("open", "final.pdf", "")]


@pytest.mark.parametrize("text,expected", [
    ("Don't delete report.pdf, copy it to Downloads",
     [("copy_file", "report.pdf", "Downloads")]),
    ("report.pdf delete karu nako, Downloads madhe copy kar",
     [("copy_file", "report.pdf", "Downloads")]),
    ("report.pdf copy karu nako, Downloads madhe halav",
     [("move_file", "report.pdf", "Downloads")]),
    ("report.pdf delete nako karu, fakta khol",
     [("open", "report.pdf", "")]),
    ("Copy report.pdf to Downloads, don't open it",
     [("copy_file", "report.pdf", "Downloads")]),
    ("report.pdf Downloads me copy karo, kholo mat",
     [("copy_file", "report.pdf", "Downloads")]),
    ("Open report.pdf but don't delete it",
     [("open", "report.pdf", "")]),
])
def test_negation_sibling_scope_round10(text, expected):
    assert steps(text) == expected


# -- planner: maybe / deferred prefixes are inert ------------

@pytest.mark.parametrize("text", [
    "Kadachit report.pdf delete kar",
    "Shayad report.pdf kholo",
    "Kadachit report.pdf ughad",
    "Agle hafte report.pdf Downloads me copy karo",
    "Pudhchya aathvadyat report.pdf Downloads madhe copy kar",
    "Udya report.pdf Downloads madhe copy kar",
    "Maybe delete report.pdf",
])
def test_maybe_deferred_inert_round10(text):
    assert_explicit_no_plan(text)


# -- API: exact twins prefer the exact spelling --------------

def test_search_exact_prefers_nfc_spelling_twin(home):
    nfc = unicodedata.normalize("NFC", "café.txt")
    nfd = unicodedata.normalize("NFD", "café.txt")
    doc(home, nfc, "nfc")
    doc(home, nfd, "nfd")
    for query, want in ((nfc, nfc), (nfd, nfd)):
        out = file_ops.search_files(
            "Documents", query, home=home, mode="exact")
        assert [m["path"] for m in out["matches"]] == [
            f"~/Documents/{want}"], (query, out)


def test_search_exact_prefers_case_and_space_twin(home):
    doc(home, "Report.pdf")
    doc(home, "report.pdf")
    doc(home, "a b.txt")
    doc(home, "a\u00a0b.txt")
    # Case stays folded: both case twins are exact matches.
    out = file_ops.search_files(
        "Documents", "Report.pdf", home=home, mode="exact")
    _twins = sorted(
        f"~/Documents/{p.name}"
        for p in (home / "Documents").iterdir()
        if p.name.lower() == "report.pdf")
    assert sorted(m["path"] for m in out["matches"]) == _twins
    out = file_ops.search_files(
        "Documents", "a b.txt", home=home, mode="exact")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/a b.txt"]
    out = file_ops.search_files(
        "Documents", "a\u00a0b.txt", home=home, mode="exact")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/a\u00a0b.txt"]


# -- API: plural-key / vault secret denylist -----------------

@pytest.mark.parametrize("name", [
    "api_keys.txt", "apikeys.txt", "private_keys.txt",
    "vault.txt", "my-vault.txt", "signing_keys.json",
])
def test_secret_plural_vault_api_refusals(home, name):
    doc(home, name, "s")
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{name}",
                    "Downloads", home=home)
    out = file_ops.search_files(
        "Documents", name, home=home, mode="exact")
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 1
    assert out["complete"] is False


def test_compress_and_extract_plural_secret_refused(home):
    doc(home, "Proj/ok.txt", "ok")
    doc(home, "Proj/api_keys.txt", "s")
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("vault.txt", "s")
        z.writestr("ok.txt", "ok")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()
