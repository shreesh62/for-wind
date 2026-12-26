"""crazy342 files round 16 holdouts.

Unseen neighbours of crazy306/324 rounds 14-15, probed red
at base 5fe1b12e: agdi-tech-nav / tech-nav-pahije /
bilkul-wahi-naam-chahiye / naam-me-badlav-nahi / navat-
badal-nako / jasa-ahe-tasach / jaisa-hai-waisa / verbatim /
letter-for-letter / akshar-n-akshar / tyach-navane-fakt
exact tails and sirf-X-naam were searched as query text,
jpg-prakarchi searched garbage, Devanagari bilkul-wahi /
agdi-tech nav tails likewise; destination-first theva /
ana / ghya / pathva / lao nako twins and EN move/take/
put/bring-to-from-not planned nothing or swallowed the
source into the destination; chya-sarva-files and files-
list-kara terminal listings and ext-files-list-kara /
list-ext-files-madhe / chi-yadi-kara planned nothing;
fakt-dakhavna dry-run planned a copy, permanent-delete /
shift-delete-hyphen / newest-pdf fell through; sapadla-
tarach conditional and aai-mhante / mummy-bolti-hai /
baba-mhanale / teacher-mhanale plus Devanagari mummy-ne-
bola reported shapes fired as garbage deletes; dhakka-
lavu-naka / haath-mat-lagao / asel-tar-sodun / existing-
asel-badlu / juni-badlu-naka / var-lihaycha-nahi / upar-
mat-likho overwrite tails swallowed the destination or
dropped the transfer; folder-banva-X-ani-mag-tyat-copy
planned nothing; upi / account-number / passport /
voter-id / driving-licence / ration-card files planned
open/copy and the API copied/searched them, while guide/
notes/shop neighbours stay ordinary. API pins: Cf names
stay refused, ZWNJ legal and trash picks its twin, NFC/
NFD and NBSP exact twins stay distinct, content search
casefolds ß while exact/sibling identity does not.
Tmp/fakes only; recycle is a fake; nothing permanent.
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


def one(text, planner=None):
    p = (planner or GoalPlanner()).heuristic_plan(text)
    assert p is not None and len(p.steps) == 1, (text, p)
    return p.steps[0]


def steps(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None, text
    return [(s.action, s.target, s.text) for s in p.steps
            if s.action != "wait"]


def assert_explicit_no_plan(text, planner=None):
    p = (planner or GoalPlanner()).heuristic_plan(text)
    assert p is not None and p.steps == [], (text, p)
    assert p.source == "none", (text, p)


# -- planner: exact / extension named file -------------------

@pytest.mark.parametrize("text,query,mode", [
    ("Downloads madhe report.pdf agdi tech nav shodha",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf tech nav pahije shodha",
     "report.pdf", "exact"),
    ("Downloads me report.pdf bilkul wahi naam chahiye dhundo",
     "report.pdf", "exact"),
    ("Downloads me report.pdf naam me koi badlav nahi dhundo",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf navat kahich badal nako shodha",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf nav jasa ahe tasach shodha",
     "report.pdf", "exact"),
    ("Downloads me report.pdf jaisa naam hai waisa hi dhundo",
     "report.pdf", "exact"),
    ("find report.pdf verbatim in Downloads",
     "report.pdf", "exact"),
    ("search Downloads for report.pdf letter for letter",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf akshar n akshar tech shodha",
     "report.pdf", "exact"),
    ("Downloads में report.pdf बिल्कुल वही नाम ढूंढो",
     "report.pdf", "exact"),
    ("Downloads मध्ये report.pdf अगदी तेच नाव शोधा",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf tyach navane fakt shodha",
     "report.pdf", "exact"),
    ("Downloads me sirf report.pdf naam wali file dhundo",
     "report.pdf", "exact"),
    ("Downloads madhe jpg prakarchi file shodha",
     ".jpg", "name"),
])
def test_find_exact_extension_round16(text, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


# -- planner: destination-first nako twins -------------------

@pytest.mark.parametrize("text,src,dest", [
    ("Pictures madhe Downloads cha report.pdf theva "
     "Documents cha nako", "Downloads/report.pdf", "Pictures"),
    ("Pictures madhe Downloads madhil report.pdf ana "
     "Documents madhil nako", "Downloads/report.pdf",
     "Pictures"),
    ("move report.pdf to Pictures from Downloads not Documents",
     "Downloads/report.pdf", "Pictures"),
    ("take report.pdf to Pictures from Downloads not Documents",
     "Downloads/report.pdf", "Pictures"),
    ("put report.pdf in Pictures from Downloads not Documents",
     "Downloads/report.pdf", "Pictures"),
    ("bring report.pdf to Pictures from Downloads not Documents",
     "Downloads/report.pdf", "Pictures"),
    ("Pictures la Downloads madhun report.pdf ana "
     "Documents madhun nako", "Downloads/report.pdf",
     "Pictures"),
    ("Documents madhe Downloads cha report.pdf ghya "
     "Pictures cha nako", "Downloads/report.pdf", "Documents"),
    ("Documents me Downloads wala report.pdf lao "
     "Pictures wala nahi", "Downloads/report.pdf", "Documents"),
    ("Documents madhe Downloads chi report.pdf pathva "
     "Pictures chi nako", "Downloads/report.pdf", "Documents"),
    ("Pictures madhe theva Downloads madhil report.pdf "
     "Documents madhil nako", "Downloads/report.pdf",
     "Pictures"),
    ("ana report.pdf Documents madhe Downloads madhun "
     "Pictures madhun nako", "Downloads/report.pdf",
     "Documents"),
])
def test_destination_first_twin_round16(text, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "move_file", src, dest)


# -- planner: list terminal / extension list order -----------

@pytest.mark.parametrize("text", [
    "Downloads chya sarva files dakhav",
    "Downloads files list kara",
    "Downloads madhil files dakhav",
    "show all files in Downloads",
])
def test_list_files_terminal_round16(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None, text
    kinds = [(s.action, s.target) for s in p.steps]
    assert kinds[0] == ("open", "powershell"), (text, kinds)
    typed = [s.text for s in p.steps if s.action == "type"]
    assert len(typed) == 1, (text, p.steps)
    assert "Get-ChildItem" in typed[0], typed
    assert "'Downloads'" in typed[0], typed
    assert "JARVIS_LIST_OK Downloads" in typed[0], typed


@pytest.mark.parametrize("text,ext", [
    ("pdf files Downloads madhe list kara", ".pdf"),
    ("list jpg files Downloads madhe", ".jpg"),
    ("Downloads madhe png files chi yadi kara", ".png"),
    ("Downloads madhe xlsx files dakhav", ".xlsx"),
    ("show xlsx files in Downloads", ".xlsx"),
])
def test_list_extension_files_round16(text, ext):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "query": ext, "mode": "name"}


# -- planner: honest no-plan ---------------------------------

@pytest.mark.parametrize("text", [
    "copy report.pdf to Documents fakt dakhavna karu naka",
    "permanent delete report.pdf",
    "shift-delete report.pdf",
    "newest pdf in Downloads ughda",
    "oldest file in Downloads ughda",
    "how many files are in Downloads",
    "empty the trash",
    "restore report.pdf from trash",
])
def test_no_lane_declines_round16(text):
    assert_explicit_no_plan(text)


# -- planner: inert conditional / reported / UNC -------------

@pytest.mark.parametrize("text", [
    "report.pdf sapadla tarach delete kara",
    "aai mhante report.pdf copy kar Documents madhe",
    "mummy bolti hai report.pdf delete karo",
    "baba mhanale report.pdf delete kar",
    "teacher mhanale report.pdf delete kara",
    "मम्मी ने बोला report.pdf delete करो",
    r"copy \\nas\share\report.pdf to Documents",
    r"open \\server\share\report.pdf",
    "agar report.pdf mile to Documents me copy karo",
    "papa ne kaha report.pdf delete karo",
])
def test_inert_guard_round16(text):
    assert_explicit_no_plan(text)


# -- planner: overwrite negation is plain copy/move ----------

@pytest.mark.parametrize("text,action,dest", [
    ("copy report.pdf to Downloads junya file la dhakka "
     "lavu naka", "copy_file", "Downloads"),
    ("copy report.pdf to Downloads purani file ko haath "
     "mat lagao", "copy_file", "Downloads"),
    ("copy report.pdf to Downloads asel tar sodun dya",
     "copy_file", "Downloads"),
    ("copy report.pdf to Downloads existing asel tar "
     "badlu naka", "copy_file", "Downloads"),
    ("Downloads madhe report.pdf theva juni badlu naka",
     "move_file", "Downloads"),
    ("copy report.pdf to Downloads var lihaycha nahi",
     "copy_file", "Downloads"),
    ("copy report.pdf to Downloads upar mat likho",
     "copy_file", "Downloads"),
    ("copy report.pdf to Downloads juni file badlaychi nahi",
     "copy_file", "Downloads"),
])
def test_no_overwrite_plain_round16(text, action, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, "report.pdf", dest)


# -- planner: compounds then-bind ----------------------------

@pytest.mark.parametrize("text,expected", [
    ("folder banva Archive ani mag report.pdf tyat copy kara",
     [("create_folder", "Archive", ""),
      ("copy_file", "report.pdf", "Archive")]),
    ("Reports folder banva mag report.pdf tyat theva",
     [("create_folder", "Reports", ""),
      ("move_file", "report.pdf", "Reports")]),
    ("copy notes.txt to Documents then rename it to final.txt",
     [("copy_file", "notes.txt", "Documents"),
      ("rename_file", "~/Documents/notes.txt", "final.txt")]),
    ("archive.zip kadha mag report.pdf ughda",
     [("extract_archive", "archive.zip",
       '{"dest": "archive"}'),
      ("open", "report.pdf", "")]),
])
def test_compound_then_bind_round16(text, expected):
    assert steps(text) == expected


# -- planner: secret identity denylist vs ordinary -----------

@pytest.mark.parametrize("text", [
    "copy upi.txt to Downloads",
    "copy account-number.txt to Downloads",
    "copy passport.txt to Downloads",
    "copy voter-id.txt to Downloads",
    "copy driving-licence.txt to Downloads",
    "copy ration-card.txt to Downloads",
    "rename report.pdf to passport.txt",
    "copy report.pdf to upi.txt",
])
def test_secret_identity_declines_round16(text):
    assert_explicit_no_plan(text)


@pytest.mark.parametrize("text", [
    "copy passport-guide.txt to Downloads",
    "copy upi-guide.txt to Downloads",
    "copy account-notes.txt to Downloads",
    "copy driving-guide.txt to Downloads",
    "copy ration-shop.txt to Downloads",
    "open guide.txt",
])
def test_ordinary_neighbours_round16(text):
    step = one(text)
    assert step.action in ("copy_file", "open"), text


# -- planner: generic file manager is profile RustyFiles -----

def test_file_manager_rustyfiles_round16():
    planner = GoalPlanner(
        preferred_apps={"file_manager": "RustyFiles"})
    for text, folder in (
            ("Pictures file manager me dikhao", "pictures"),
            ("file manager madhe Documents dakhav", "documents"),
            ("Documents फाइल मॅनेजर मध्ये दाखवा", "documents")):
        step = one(text, planner)
        assert (step.action, step.target, step.text) == (
            "open", folder, "open-with:rustyfiles"), text
    assert_explicit_no_plan(
        "report.pdf file manager me dikhao", planner)


# -- API: secret identity denylist ---------------------------

@pytest.mark.parametrize("name", [
    "upi.txt", "account-number.txt", "passport.txt",
    "voter-id.txt", "driving-licence.txt", "ration-card.txt",
])
def test_secret_identity_api_refusals_round16(home, name):
    doc(home, name, "s")
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{name}",
                    "Downloads", home=home)
    out = file_ops.search_files(
        "Documents", name, home=home, mode="exact")
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 1


def test_secret_identity_zip_bulk_round16(home):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("passport.txt", "x")
        z.writestr("ok.txt", "ok")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()
    for name in ("a.pdf", "passport.pdf", "upi.pdf"):
        doc(home, name)
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-",
        extensions=[".pdf"])
    assert plan.preview_lines() == ["a.pdf -> x-a.pdf"]


# -- API pins: ß / Cf / ZWNJ / NFC-NFD / NBSP twins ----------

def test_content_casefold_ss_exact_distinct_round16(home):
    doc(home, "a.txt", "STRASSE")
    doc(home, "b.txt", "straße")
    doc(home, "STRASSE.txt", "u")
    doc(home, "c.txt", "c")
    out = file_ops.search_files(
        "Documents", "strasse", home=home, mode="content")
    assert sorted(m["path"] for m in out["matches"]) == [
        "~/Documents/a.txt", "~/Documents/b.txt"]
    mutate_file("rename", "Documents/c.txt", "straße.txt",
                home=home)
    assert (home / "Documents/STRASSE.txt").exists()
    assert (home / "Documents/straße.txt").exists()


@pytest.mark.parametrize("cp", [0x200B, 0x2063, 0x202E])
def test_invisible_format_names_refused_round16(home, cp):
    doc(home, "c.txt")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/c.txt",
                    f"a{chr(cp)}b.txt", home=home)
    assert (home / "Documents/c.txt").exists()


def test_zwnj_legal_trash_twin_round16(home):
    a = doc(home, "ab.txt", "plain")
    b = doc(home, "a\u200cb.txt", "zwnj")
    recycled = []

    def fake_recycle(path):
        recycled.append(path)
        path.unlink()

    mutate_file("delete", "Documents/a\u200cb.txt", "",
                home=home, confirmed=True,
                recycle=fake_recycle)
    assert recycled == [b.resolve()] or recycled == [b]
    assert a.exists() and not b.exists()


def test_nfc_nfd_nbsp_exact_twins_round16(home):
    nfc = unicodedata.normalize("NFC", "café.txt")
    nfd = unicodedata.normalize("NFD", "café.txt")
    doc(home, nfc, "nfc")
    doc(home, nfd, "nfd")
    doc(home, "a b.txt", "space")
    doc(home, "a\u00a0b.txt", "nbsp")
    for query in (nfc, nfd, "a b.txt", "a\u00a0b.txt"):
        out = file_ops.search_files(
            "Documents", query, home=home, mode="exact")
        assert [m["path"] for m in out["matches"]] == [
            f"~/Documents/{query}"], query
