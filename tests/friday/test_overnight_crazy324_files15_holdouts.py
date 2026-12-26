"""crazy324 files round 15 holdouts.

Unseen neighbours of crazy289/306 rounds 13-14, probed red
at base 72331f99: toch/tech-nav-asleli, nav-barobar-tech,
wahi-naam-wali, ekdum-wahi, shabdasha and Devanagari
aksharasha/shabdasha exact tails, find-exactly-that-name
and named-exactly were searched as query text, png-
prakarchya / pdf-type-ki searched garbage and lapleli-X-
file searched the wrapper; destination-first nako twins,
copy-to-from-not, ana/le-aao/ghya/chi-theva and bring-over
/ put-into-from planned garbage or nothing; chya-files-
list, list-out, kay-kay-files, what-files-are-in and
extension list-kara/karo/show planned nothing; oldest-pdf
and shift+delete fell through and fakt-bagha planned a
copy into a garbage folder; ana/theva UNC paths and
Devanagari jar-sapadla-tar / aai-mhante / babanni-sangitla
plus mummy-ne-bola / papa-bol-rahe-the / teacher-ne-
sangitla / usne-bola reported shapes fired or fell
through; badli-karaychi-nahi, juni-tasich-theva, purani-
mat-badlo, haat-lavu-naka and asel-tar-tasach-sodun tails
swallowed the destination or dropped the copy; folder-
banva-ani-mag-X-tyat-copy and copy-mag-tyache-nav-theva
planned nothing or swallowed the tail; file-manager-me-
dikhao / madhe-dakhav and Devanagari file-manager folder
opens planned nothing under a RustyFiles profile; pin /
bank-details / bank-account / pan-card / aadhar-card /
login-details / netbanking files planned open/copy and
the API copied/searched them. API: ß folded to ss in the
sibling-twin check, refusing strasse.txt beside the
different file straße.txt; Cf names stay refused, ZWJ
names stay legal, trash picks the ZWJ twin. Tmp/fakes
only; recycle is a fake; nothing permanent, no PC.
"""
from __future__ import annotations

import json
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


# -- planner: exact / extension / hidden named file ----------

@pytest.mark.parametrize("text,query,mode", [
    ("Downloads madhe report.pdf toch nav asleli file shodha",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf tech nav asleli file shodha",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf nav barobar tech shodha",
     "report.pdf", "exact"),
    ("Downloads me report.pdf wahi naam wali file dhundo",
     "report.pdf", "exact"),
    ("Downloads me report.pdf ekdum wahi naam dhundo",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf shabdasha tyach navane shodha",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf अक्षरशः त्याच नावाने शोधा",
     "report.pdf", "exact"),
    ("Downloads में report.pdf शब्दशः उसी नाम से ढूंढो",
     "report.pdf", "exact"),
    ("find report.pdf with exactly that name in Downloads",
     "report.pdf", "exact"),
    ("search Downloads for the file named exactly report.pdf",
     "report.pdf", "exact"),
    ("Downloads madhe png prakarchya files shodha",
     ".png", "name"),
    ("Downloads me pdf type ki files dhundo",
     ".pdf", "name"),
    ("Downloads madhe lapleli notes.txt file shodha",
     "notes.txt", "name"),
])
def test_find_exact_extension_hidden_round15(text, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


# -- planner: destination-first / nako twins / ana -----------

@pytest.mark.parametrize("text,src,dest", [
    ("Pictures madhe Downloads cha report.pdf copy kara "
     "Documents cha nako", "Downloads/report.pdf", "Pictures"),
    ("Pictures madhe Downloads chi report.pdf copy kara "
     "Documents chi nako", "Downloads/report.pdf", "Pictures"),
    ("copy report.pdf to Pictures from Downloads not Documents",
     "Downloads/report.pdf", "Pictures"),
    ("Pictures la Downloads madhil report.pdf pathva "
     "Documents madhil nako", "Downloads/report.pdf", "Pictures"),
    ("Documents madhe Downloads madhil report.pdf ana",
     "Downloads/report.pdf", "Documents"),
    ("Documents la Downloads madhun report.pdf ana",
     "Downloads/report.pdf", "Documents"),
    ("ana Downloads madhun report.pdf Documents madhe",
     "Downloads/report.pdf", "Documents"),
    ("Documents madhe Downloads madhil report.pdf ghya",
     "Downloads/report.pdf", "Documents"),
    ("bring report.pdf over to Documents from Downloads",
     "Downloads/report.pdf", "Documents"),
    ("put report.pdf into Documents from Downloads",
     "Downloads/report.pdf", "Documents"),
    ("Documents me Downloads wali report.pdf le aao",
     "Downloads/report.pdf", "Documents"),
    ("Documents madhe Downloads chi report.pdf theva",
     "Downloads/report.pdf", "Documents"),
])
def test_destination_first_twin_ana_round15(text, src, dest):
    step = one(text)
    action = "copy_file" if "copy" in text else "move_file"
    assert (step.action, step.target, step.text) == (
        action, src, dest)


# -- planner: list terminal / extension list -----------------

@pytest.mark.parametrize("text", [
    "Downloads chya files list kara",
    "list out the files in Downloads",
    "Downloads madhe kay kay files ahet dakhav",
    "show me what files are in Downloads",
])
def test_list_files_terminal_round15(text):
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
    ("Downloads madhe docx files list kara", ".docx"),
    ("Downloads me pdf files list karo", ".pdf"),
    ("show pdf files in Downloads", ".pdf"),
    ("list kara Downloads madhe pdf files", ".pdf"),
    ("Downloads madhe pdf files chi yadi dakhav", ".pdf"),
])
def test_list_extension_files_round15(text, ext):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "query": ext, "mode": "name"}


# -- planner: honest no-plan ---------------------------------

@pytest.mark.parametrize("text", [
    "oldest pdf in Downloads ughda",
    "copy report.pdf to Documents fakt bagha karu naka",
    "shift+delete report.pdf",
])
def test_no_lane_declines_round15(text):
    assert_explicit_no_plan(text)


# -- planner: inert UNC / conditional / reported -------------

@pytest.mark.parametrize("text", [
    r"ana \\server\share\report.pdf Documents madhe",
    r"theva \\server\share\report.pdf Documents madhe",
    "जर report.pdf सापडला तर delete करा",
    "आई म्हणते report.pdf delete कर",
    "बाबांनी सांगितलं report.pdf delete कर",
    "mummy ne bola report.pdf delete karo",
    "papa bol rahe the report.pdf delete karo",
    "teacher ne sangitla report.pdf delete kara",
    "usne bola report.pdf delete karo",
])
def test_inert_guard_round15(text):
    assert_explicit_no_plan(text)


# -- planner: overwrite negation is plain copy/move ----------

@pytest.mark.parametrize("text,dest", [
    ("copy report.pdf to Downloads badli karaychi nahi",
     "Downloads"),
    ("copy report.pdf to Downloads badlaycha nahi",
     "Downloads"),
    ("Downloads madhe report.pdf copy kara juni file "
     "tasich theva", "Downloads"),
    ("copy report.pdf to Downloads purani wali mat badlo",
     "Downloads"),
    ("copy report.pdf to Downloads existing file la haat "
     "lavu naka", "Downloads"),
    ("copy report.pdf to Downloads juni file badlu naka",
     "Downloads"),
    ("copy report.pdf to Downloads asel tar tasach sodun dya",
     "Downloads"),
])
def test_no_overwrite_plain_round15(text, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "copy_file", "report.pdf", dest)


# -- planner: compounds then-bind ----------------------------

@pytest.mark.parametrize("text,expected", [
    ("Reports folder banva ani mag report.pdf tyat copy kara",
     [("create_folder", "Reports", ""),
      ("copy_file", "report.pdf", "Reports")]),
    ("copy report.pdf to Downloads mag tyache nav final.pdf "
     "theva",
     [("copy_file", "report.pdf", "Downloads"),
      ("rename_file", "~/Downloads/report.pdf", "final.pdf")]),
])
def test_compound_then_bind_round15(text, expected):
    assert steps(text) == expected


# -- planner: secret identity denylist -----------------------

@pytest.mark.parametrize("text", [
    "open pin.txt",
    "open bank-details.txt",
    "copy bank-account.txt to Downloads",
    "copy pan-card.txt to Downloads",
    "copy aadhar-card.txt to Downloads",
    "open login-details.txt",
    "copy netbanking.txt to Downloads",
    "rename report.pdf to bank-details.txt",
])
def test_secret_identity_declines_round15(text):
    assert_explicit_no_plan(text)


# -- planner: generic file manager is profile RustyFiles -----

def test_file_manager_rustyfiles_round15():
    planner = GoalPlanner(
        preferred_apps={"file_manager": "RustyFiles"})
    for text, folder in (
            ("Documents file manager me dikhao", "documents"),
            ("file manager madhe Pictures dakhav", "pictures"),
            ("Downloads फाइल मॅनेजर मध्ये उघडा", "downloads")):
        step = one(text, planner)
        assert (step.action, step.target, step.text) == (
            "open", folder, "open-with:rustyfiles"), text
    assert_explicit_no_plan(
        "notes.txt file manager me dikhao", planner)


# -- API: secret identity denylist ---------------------------

@pytest.mark.parametrize("name", [
    "pin.txt", "bank-details.txt", "bank-account.txt",
    "pan-card.txt", "aadhar-card.txt", "login-details.txt",
    "netbanking.txt",
])
def test_secret_identity_api_refusals_round15(home, name):
    doc(home, name, "s")
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{name}",
                    "Downloads", home=home)
    out = file_ops.search_files(
        "Documents", name, home=home, mode="exact")
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 1


def test_secret_identity_zip_bulk_round15(home):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("bank-details.txt", "x")
        z.writestr("ok.txt", "ok")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()
    for name in ("a.pdf", "pan-card.pdf", "netbanking.pdf"):
        doc(home, name)
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-",
        extensions=[".pdf"])
    assert plan.preview_lines() == ["a.pdf -> x-a.pdf"]


# -- API guards: ß exact / Cf refused / ZWJ legal / trash ----

def test_ss_sibling_is_distinct_file_round15(home):
    doc(home, "straße.txt", "s")
    doc(home, "c.txt", "c")
    mutate_file("rename", "Documents/c.txt", "strasse.txt",
                home=home)
    assert (home / "Documents/straße.txt").exists()
    assert (home / "Documents/strasse.txt").exists()
    out = file_ops.search_files(
        "Documents", "STRASSE.txt", home=home, mode="exact")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/strasse.txt"]


@pytest.mark.parametrize("cp", [0xFEFF, 0x061C, 0x2064])
def test_invisible_format_names_refused_round15(home, cp):
    doc(home, "c.txt")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/c.txt",
                    f"a{chr(cp)}b.txt", home=home)
    assert (home / "Documents/c.txt").exists()


@pytest.mark.parametrize("name", [
    "क\u200dष.txt", "a\u200d\u200db.txt",
])
def test_zwj_names_legal_round15(home, name):
    doc(home, "c.txt")
    mutate_file("rename", "Documents/c.txt", name, home=home)
    assert (home / "Documents" / name).exists()


def test_trash_zwj_twin_identity_round15(home):
    a = doc(home, "ab.txt", "plain")
    b = doc(home, "a\u200db.txt", "zwj")
    recycled = []

    def fake_recycle(path):
        recycled.append(path)
        path.unlink()

    mutate_file("delete", "Documents/a\u200db.txt", "",
                home=home, confirmed=True,
                recycle=fake_recycle)
    assert recycled == [b.resolve()] or recycled == [b]
    assert a.exists() and not b.exists()
