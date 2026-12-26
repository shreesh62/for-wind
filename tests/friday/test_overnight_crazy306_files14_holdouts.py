"""crazy306 files round 14 holdouts.

Unseen neighbours of crazy273/289 rounds 12-13, probed red
at base ba18fc44: exact-nav-asleli / tyach-exact-navachi /
naam-bilkul-wahi and Devanagari tantotant/hubahuu exact
tails were searched as query text, txt-extension-chya
searched garbage, lapleli-file/chhupi named files planned
nothing or searched the adjective; bring/ana/theva moves
and destination-first theva/pathva planned nothing;
list-pdf-files / show-me-the-files / files-list-kara
planned nothing and list-in-my-Downloads typed a literal
home path; count-pdfs / kiti-pdf / newest-file / fakt-
dakhav-dry-run / trash-empty / restore-kara / kayamcha /
shift-delete / delete-from-trash fell through or planned
garbage; //server/share and a drive-absolute open fell
through or opened literal, sapadla-ki / jab-mile-tab /
sapadli-tar / disla-ki conditionals and Devanagari
reported shapes fired or fell through; overwrite-naka /
badli-nako tails dropped a plain copy/move;
create-folder-then-copy-into-it, ani-mag-nav-badla /
tyala-nav-dya and archive-kadha-ani-mag-open swallowed
tails or planned nothing; credit/debit-card, atm-pin,
card-number/details and cvv files planned open/copy and
the API copied/searched/extracted/bulk-renamed them;
nako-twin copy planned nothing; generic file-manager
folder opens (profile RustyFiles) planned nothing and
show-file-in-file-manager planned a reveal open.
API guards: exact search stays case-folded (both case
twins match) except ß never folds to ss, Cf format names
stay refused while ZWJ/ZWNJ names are legal, mixed
backslash zip traversal stays refused, trash picks the
NBSP twin. Tmp/fakes only; recycle is a fake; nothing
permanent, no PC, no sends.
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
    ("Downloads madhe report.pdf exact nav asleli file shodha",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf tyach exact navachi file "
     "shodha", "report.pdf", "exact"),
    ("Downloads me report.pdf naam bilkul wahi dhundo",
     "report.pdf", "exact"),
    ("Downloads madhe report.pdf तंतोतंत त्याच नावाने शोधा",
     "report.pdf", "exact"),
    ("Downloads में report.pdf हूबहू उसी नाम से ढूंढो",
     "report.pdf", "exact"),
    ("Downloads madhe txt extension chya files shodha",
     ".txt", "name"),
    ("Downloads madhe lapleli file notes.txt shodha",
     "notes.txt", "name"),
    ("Downloads me chhupi notes.txt dhundo",
     "notes.txt", "name"),
])
def test_find_exact_extension_hidden_round14(text, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


# -- planner: bring/ana/theva = move, destination-first ------

@pytest.mark.parametrize("text,src,dest", [
    ("bring report.pdf to Documents", "report.pdf", "Documents"),
    ("bring report.pdf into Documents", "report.pdf", "Documents"),
    ("bring report.pdf to Documents folder",
     "report.pdf", "Documents"),
    ("report.pdf Documents la ana", "report.pdf", "Documents"),
    ("Documents madhe report.pdf ana", "report.pdf", "Documents"),
    ("ana report.pdf Documents madhe", "report.pdf", "Documents"),
    ("report.pdf Documents madhe ana", "report.pdf", "Documents"),
    ("theva report.pdf Documents madhe",
     "report.pdf", "Documents"),
    ("Documents madhe report.pdf theva",
     "report.pdf", "Documents"),
    ("Documents madhe theva Downloads madhil report.pdf",
     "Downloads/report.pdf", "Documents"),
    ("in Documents put report.pdf from Downloads",
     "Downloads/report.pdf", "Documents"),
    ("Documents la report.pdf pathva Downloads madhun",
     "Downloads/report.pdf", "Documents"),
])
def test_bring_ana_theva_move_round14(text, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "move_file", src, dest)


# -- planner: list files terminal / extension list -----------

@pytest.mark.parametrize("text", [
    "show me the files in Downloads",
    "Downloads madhe files list kara",
    "list files Downloads madhe",
    "list files in my Downloads folder",
])
def test_list_files_terminal_round14(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None, text
    kinds = [(s.action, s.target) for s in p.steps]
    assert kinds[0] == ("open", "powershell"), (text, kinds)
    typed = [s.text for s in p.steps if s.action == "type"]
    assert len(typed) == 1, (text, p.steps)
    assert "Get-ChildItem" in typed[0], typed
    assert "'Downloads'" in typed[0], typed
    assert "my Downloads" not in typed[0], typed
    assert "JARVIS_LIST_OK Downloads" in typed[0], typed


@pytest.mark.parametrize("text", [
    "list pdf files in Downloads",
    "list the pdfs in Downloads",
    "list txt files in Downloads",
])
def test_list_extension_files_round14(text):
    step = one(text)
    ext = ".txt" if "txt" in text else ".pdf"
    assert step.action == "search_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {
        "query": ext, "mode": "name"}


# -- planner: oldest/count/dry-run/empty/restore/permanent ---

@pytest.mark.parametrize("text", [
    "how many pdfs are in Downloads",
    "Downloads madhe kiti pdf ahet",
    "Downloads me kitne pdf hai",
    "count pdfs in Downloads",
    "Downloads madhe pdf count kara",
    "newest file in Downloads ughda",
    "Downloads madhil sarvat navi file ughda",
    "copy report.pdf to Documents fakt dakhav karu nako",
    "trash empty kara",
    "report.pdf restore kara",
    "report.pdf kayamcha delete kara",
    "shift delete report.pdf",
    "report.pdf kayamswarupi delete kara",
    "delete report.pdf from trash",
    "trash madhun report.pdf delete kara",
])
def test_no_lane_declines_round14(text):
    assert_explicit_no_plan(text)


# -- planner: inert env/UNC/absolute/conditional/reported ----

@pytest.mark.parametrize("text", [
    "copy //server/share/report.pdf to Downloads",
    r"open C:\Users\shreesh\report.pdf",
    "report.pdf sapadla ki delete kara",
    "jab report.pdf mile tab delete karo",
    "sapadli tar report.pdf delete kara",
    "report.pdf disla ki delete kara",
    "आईने सांगितलं report.pdf delete कर",
    "बाबा म्हणाले report.pdf delete कर",
])
def test_inert_guard_round14(text):
    assert_explicit_no_plan(text)


# -- planner: overwrite negation is plain copy/move ----------

@pytest.mark.parametrize("text,action", [
    ("copy report.pdf to Downloads overwrite karu naka",
     "copy_file"),
    ("copy report.pdf to Documents overwrite naka",
     "copy_file"),
    ("Downloads madhe report.pdf copy kara badli nako",
     "copy_file"),
    ("Downloads madhe report.pdf copy kara asel tar badli nako",
     "copy_file"),
    ("report.pdf copy kara Documents madhe badli nako",
     "copy_file"),
    ("Downloads madhe report.pdf theva overwrite nako",
     "move_file"),
])
def test_no_overwrite_plain_round14(text, action):
    step = one(text)
    dest = "Documents" if "Documents" in text else "Downloads"
    assert (step.action, step.target, step.text) == (
        action, "report.pdf", dest)


# -- planner: compounds then-bind ----------------------------

@pytest.mark.parametrize("text,expected", [
    ("create folder Reports and copy report.pdf into it",
     [("create_folder", "Reports", ""),
      ("copy_file", "report.pdf", "Reports")]),
    ("create folder Reports then copy report.pdf into Reports",
     [("create_folder", "Reports", ""),
      ("copy_file", "report.pdf", "Reports")]),
    ("Reports folder banva ani tyat report.pdf copy kara",
     [("create_folder", "Reports", ""),
      ("copy_file", "report.pdf", "Reports")]),
    ("Reports navacha folder banva ani tyamadhe report.pdf theva",
     [("create_folder", "Reports", ""),
      ("move_file", "report.pdf", "Reports")]),
    ("create folder Reports ani mag tyat notes.txt copy kara",
     [("create_folder", "Reports", ""),
      ("copy_file", "notes.txt", "Reports")]),
    ("copy report.pdf to Downloads ani mag tyala final.pdf "
     "nav dya",
     [("copy_file", "report.pdf", "Downloads"),
      ("rename_file", "~/Downloads/report.pdf", "final.pdf")]),
    ("copy report.pdf to Documents ani mag nav badla final.pdf",
     [("copy_file", "report.pdf", "Documents"),
      ("rename_file", "~/Documents/report.pdf", "final.pdf")]),
    ("archive.zip kadha ani mag report.pdf ughda",
     [("extract_archive", "archive.zip",
       '{"dest": "archive"}'),
      ("open", "report.pdf", "")]),
])
def test_compound_then_bind_round14(text, expected):
    assert steps(text) == expected


# -- planner: secret card denylist ---------------------------

@pytest.mark.parametrize("text", [
    "open credit-card.txt",
    "copy debit-card.txt to Downloads",
    "copy atm-pin.txt to Downloads",
    "open card-number.txt",
    "copy card-details.txt to Downloads",
    "open cvv.txt",
    "rename report.pdf to cvv.txt",
    "copy report.pdf to card-details.txt",
])
def test_secret_card_declines_round14(text):
    assert_explicit_no_plan(text)


# -- planner: nako-twin copy binding -------------------------

@pytest.mark.parametrize("text,src", [
    ("Downloads cha report.pdf nako Documents cha Pictures "
     "madhe copy kara", "Documents/report.pdf"),
    ("Downloads madhil report.pdf Pictures madhe copy kara "
     "Documents madhil nako", "Downloads/report.pdf"),
    ("copy Downloads report.pdf not Documents one to Pictures",
     "Downloads/report.pdf"),
])
def test_twin_copy_binding_round14(text, src):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "copy_file", src, "Pictures")


# -- planner: generic file manager is profile RustyFiles -----

def test_file_manager_rustyfiles_round14():
    planner = GoalPlanner(
        preferred_apps={"file_manager": "RustyFiles"})
    for text in ("show Downloads in file manager",
                 "open Downloads in file manager",
                 "Downloads file manager madhe ughda",
                 "file manager madhe Downloads ughda",
                 "Downloads file manager me kholo"):
        step = one(text, planner)
        assert (step.action, step.target, step.text) == (
            "open", "downloads", "open-with:rustyfiles"), text
    for text in ("show report.pdf in file manager",
                 "report.pdf file manager madhe dakhav"):
        assert_explicit_no_plan(text, planner)


# -- API: secret card denylist -------------------------------

@pytest.mark.parametrize("name", [
    "cvv.txt", "card-details.txt", "credit-card.txt",
    "debit-card.txt", "atm-pin.txt", "card-number.txt",
])
def test_secret_card_api_refusals_round14(home, name):
    doc(home, name, "s")
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{name}",
                    "Downloads", home=home)
    out = file_ops.search_files(
        "Documents", name, home=home, mode="exact")
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 1


def test_secret_card_zip_bulk_round14(home):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("cvv.txt", "x")
        z.writestr("ok.txt", "ok")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()
    for name in ("a.pdf", "cvv.pdf", "card-details.pdf"):
        doc(home, name)
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-",
        extensions=[".pdf"])
    assert plan.preview_lines() == ["a.pdf -> x-a.pdf"]


# -- API guards: exact case-fold / ß / invisible / zip -------

def test_search_exact_casefold_ss_round14(home):
    doc(home, "Report.pdf", "A")
    doc(home, "report.pdf", "B")
    doc(home, "straße.txt", "s")
    out = file_ops.search_files(
        "Documents", "REPORT.PDF", home=home, mode="exact")
    _twins = sorted(
        f"~/Documents/{p.name}"
        for p in (home / "Documents").iterdir()
        if p.name.lower() == "report.pdf")
    assert sorted(m["path"] for m in out["matches"]) == _twins
    for query in ("STRASSE.txt", "strasse.txt"):
        out = file_ops.search_files(
            "Documents", query, home=home, mode="exact")
        assert out["matches"] == [], (query, out)
    out = file_ops.search_files(
        "Documents", "STRAßE.txt", home=home, mode="exact")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/straße.txt"]


@pytest.mark.parametrize("cp", [0x2060, 0x2066, 0x00AD])
def test_invisible_format_names_refused_round14(home, cp):
    doc(home, "c.txt")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/c.txt",
                    f"a{chr(cp)}b.txt", home=home)
    assert (home / "Documents/c.txt").exists()


@pytest.mark.parametrize("name", [
    "a\u200cb.txt", "a\u200db.txt", "क्ष\u200dत्र.txt",
])
def test_zwj_zwnj_names_legal_round14(home, name):
    doc(home, "c.txt")
    mutate_file("rename", "Documents/c.txt", name, home=home)
    assert (home / "Documents" / name).exists()


@pytest.mark.parametrize("member", [
    "sub/../../evil.txt", "..\\evil.txt",
    "a/..\\..\\evil.txt",
])
def test_zip_traversal_refused_round14(home, member):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr(member, "x")
        z.writestr("ok.txt", "ok")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()


def test_trash_nbsp_twin_identity_round14(home):
    a = doc(home, "a b.txt", "space")
    b = doc(home, "a\u00a0b.txt", "nbsp")
    recycled = []

    def fake_recycle(path):
        recycled.append(path)
        path.unlink()

    mutate_file("delete", "Documents/a\u00a0b.txt", "",
                home=home, confirmed=True,
                recycle=fake_recycle)
    assert recycled == [b.resolve()] or recycled == [b]
    assert a.exists() and not b.exists()
