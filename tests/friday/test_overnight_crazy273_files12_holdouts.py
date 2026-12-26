"""crazy273 files round 12 holdouts.

Unseen neighbours of crazy162/178/196/214/234/250/268
rounds 5-11, probed red at base c6264fda: exact-navane /
exact-naam-se / barobar-navane searched the whole phrase,
pdf-extension-asalelya and .pdf-asalelya searched garbage,
laplelya/chhupi-hui hidden searches searched the adjective
as a name, Devanagari glued documents root and a Devanagari
file name with a roman verb planned nothing; nav-dya /
naam-de-do / rename-to-X-in-root / madhle-che-nav planned
nothing or a garbage source, move/copy-to-X-from-Y swallowed
the source folder into the destination, Downloads-cha/chi/che
twins named a garbage file, env-var/UNC/relative paths fell
through unplanned; mat-overwrite and asel-tar-overwrite-nako /
asel-tar-thamba tails swallowed or dropped a plain copy,
asel-tar/sapadla-tar/mila-to conditionals, mala-vatla /
example-mhanun reported shapes and karu-ka questions fired
or swallowed the tail; find-ani-delete, restore/parat-ana,
bulk sagle-pdf and read/new-file shapes returned no
heuristic so a fallback could resurrect them, saglya-X
deleted a garbage name, trash-madhe-taka typed into trash,
madhun/se delete and chya-aat/ke-andar/inside copy planned
garbage or nothing, donhi opened a garbage name and the
nako-twin planned nothing; copy-ani-mag-ughda opened "mag",
then-open-it / rename-then-open-it swallowed the tail or
pressed Enter. 2fa/mfa/login credential files (denied in
the repair lane) planned open/copy/rename and the API
copied them. API: invisible format/bidi-adjacent names
(U+061C, U+034F, U+2064, U+206A, U+FFF9, U+115F, U+3164,
tag char) were created beside visible twins, and zip
members "~/evil.txt" / "%USERPROFILE%/evil.txt" extracted
into literal home/env-named folders. Tmp/fakes only;
recycle is a fake; nothing permanent, no PC, no sends,
RustyFiles rule untouched (reveal stays explicit no-lane).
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


def assert_explicit_no_plan(text):
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None and p.steps == [], (text, p)
    assert p.source == "none", (text, p)


# -- planner: find exact / extension / hidden / Devanagari ---

@pytest.mark.parametrize("text,root,query,mode", [
    ("Downloads madhe report.pdf exact navane shodha",
     "Downloads", "report.pdf", "exact"),
    ("Downloads madhe report.pdf barobar navane shodha",
     "Downloads", "report.pdf", "exact"),
    ("Downloads me report.pdf exact naam se dhundo",
     "Downloads", "report.pdf", "exact"),
    ("Downloads madhe pdf extension asalelya files shodha",
     "Downloads", ".pdf", "name"),
    ("Downloads madhe .pdf asalelya files shodha",
     "Downloads", ".pdf", "name"),
    ("Downloads madhe lapleli report.pdf shodha",
     "Downloads", "report.pdf", "name"),
    ("दस्तऐवजांमध्ये अहवाल.pdf शोधा",
     "Documents", "अहवाल.pdf", "name"),
    ("Downloads madhe रिपोर्ट.pdf dhundo",
     "Downloads", "रिपोर्ट.pdf", "name"),
    ("रिपोर्ट.pdf Downloads मध्ये शोधा",
     "Downloads", "रिपोर्ट.pdf", "name"),
])
def test_find_exact_extension_devanagari_round12(
        text, root, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == root
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


@pytest.mark.parametrize("text", [
    "Downloads madhe laplelya files shodha",
    "Downloads me chhupi hui files dhundo",
    "Downloads madhe laplelya files dakhav",
])
def test_hidden_collection_declines_round12(text):
    assert_explicit_no_plan(text)


# -- planner: rename / source-dest binding -------------------

@pytest.mark.parametrize("text,src,dest", [
    ("report.pdf la final.pdf nav dya",
     "report.pdf", "final.pdf"),
    ("Downloads madhil report.pdf la final.pdf nav dya",
     "Downloads/report.pdf", "final.pdf"),
    ("Downloads madhle report.pdf che nav final.pdf kara",
     "Downloads/report.pdf", "final.pdf"),
    ("report.pdf ko final.pdf naam de do",
     "report.pdf", "final.pdf"),
    ("rename report.pdf to final.pdf in Downloads",
     "Downloads/report.pdf", "final.pdf"),
])
def test_rename_binding_round12(text, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "rename_file", src, dest)


@pytest.mark.parametrize("text,action,src,dest", [
    ("move report.pdf to Documents from Downloads",
     "move_file", "Downloads/report.pdf", "Documents"),
    ("copy report.pdf to Documents from Downloads",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("Downloads cha report.pdf Documents la pathva",
     "move_file", "Downloads/report.pdf", "Documents"),
    ("Downloads chi report.pdf Documents la pathva",
     "move_file", "Downloads/report.pdf", "Documents"),
    ("Downloads che report.pdf Documents madhe copy kara",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("report.pdf Downloads chya aat copy kara",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf Downloads ke andar copy karo",
     "copy_file", "report.pdf", "Downloads"),
    ("copy report.pdf inside Downloads",
     "copy_file", "report.pdf", "Downloads"),
    ("Downloads chya aat report.pdf theva",
     "move_file", "report.pdf", "Downloads"),
    ("Downloads madhun report.pdf delete kara",
     "delete_file", "Downloads/report.pdf", ""),
    ("Downloads se report.pdf delete karo",
     "delete_file", "Downloads/report.pdf", ""),
    ("trash madhe report.pdf taka",
     "delete_file", "report.pdf", ""),
])
def test_source_dest_binding_round12(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


def test_create_folder_nava_round12():
    step = one("nava folder Reports banva")
    assert (step.action, step.target) == (
        "create_folder", "Reports")


@pytest.mark.parametrize("text", [
    r"copy %USERPROFILE%\Documents\report.pdf to Downloads",
    r"copy \\server\share\report.pdf to Downloads",
    r"copy ..\report.pdf to Downloads",
    "copy report.pdf to ../Downloads",
    r"open \\server\share\report.pdf",
    r"open %USERPROFILE%\report.pdf",
    "copy report.pdf to %DOWNLOADS%",
])
def test_env_unc_relative_paths_decline_round12(text):
    assert_explicit_no_plan(text)


# -- planner: overwrite negation / conditional / reported ----

@pytest.mark.parametrize("text", [
    "copy report.pdf to Downloads mat overwrite karu nako",
    "Downloads madhe report.pdf copy kara, asel tar "
    "overwrite karu nako",
    "Downloads madhe report.pdf copy kara, asel tar thamba",
])
def test_no_overwrite_conditional_tail_plain_copy_round12(text):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "copy_file", "report.pdf", "Downloads")


@pytest.mark.parametrize("text", [
    "asel tar report.pdf delete kara",
    "report.pdf asel tar delete kara",
    "report.pdf sapadla tar delete kara",
    "report.pdf mila to delete karo",
    "Downloads madhe report.pdf asel tar ughda",
    "mala vatla report.pdf delete kara",
    "example mhanun report.pdf delete kara",
    "report.pdf delete karu ka",
    "copy report.pdf to Downloads karu ka",
])
def test_conditional_reported_question_inert_round12(text):
    assert_explicit_no_plan(text)


# -- planner: compounds bind, delete tails gated -------------

@pytest.mark.parametrize("text,expected", [
    ("copy report.pdf to Downloads ani mag ughda",
     [("copy_file", "report.pdf", "Downloads"),
      ("open", "~/Downloads/report.pdf", "")]),
    ("copy report.pdf to Downloads then open it",
     [("copy_file", "report.pdf", "Downloads"),
      ("open", "~/Downloads/report.pdf", "")]),
    ("move report.pdf to Downloads then open it",
     [("move_file", "report.pdf", "Downloads"),
      ("open", "~/Downloads/report.pdf", "")]),
    ("rename report.pdf to final.pdf then open it",
     [("rename_file", "report.pdf", "final.pdf"),
      ("open", "final.pdf", "")]),
    ("report.pdf la final.pdf nav de ani ughda",
     [("rename_file", "report.pdf", "final.pdf"),
      ("open", "final.pdf", "")]),
    ("copy report.pdf to Downloads then delete original",
     [("copy_file", "report.pdf", "Downloads"),
      ("delete_file", "report.pdf", "")]),
    ("Downloads madhe report.pdf dhundo ani ughda",
     [("open", "~/Downloads/report.pdf", "")]),
    ("report.pdf dhundo ani ughda",
     [("open", "report.pdf", "")]),
])
def test_compound_binding_round12(text, expected):
    assert steps(text) == expected


@pytest.mark.parametrize("text", [
    "find report.pdf ani delete kara",
    "Downloads madhe report.pdf shodha ani delete kara",
    "report.pdf shodha ani final.pdf delete kara",
])
def test_find_delete_tail_gated_round12(text):
    assert_explicit_no_plan(text)


# -- planner: restore / bulk / read / new-file / twins -------

@pytest.mark.parametrize("text", [
    "restore report.pdf from trash",
    "trash madhun report.pdf parat ana",
    "recycle bin madhun report.pdf parat ana",
    "delete keleli report.pdf parat ana",
    "Downloads madhle sagle pdf delete kara",
    "saglya report.pdf delete kara",
    "sagle pdf Downloads madhun delete kara",
    "copy all pdfs to Documents",
    "Downloads madhle sagle pdf Documents madhe copy kara",
    "read report.pdf",
    "report.pdf vacha",
    "report.pdf vachun sanga",
    "notes.txt navachi navi file banva",
    "new file notes.txt banva",
    "create a new file notes.txt",
    "donhi report.pdf ughda",
    "Downloads ani Documents donhi madhle report.pdf ughda",
    "report.pdf RustyFiles madhe dakhav",
    "extract archive.zip to Downloads overwrite karu nako",
    "archive.zip Downloads madhe kadha overwrite karu nako",
])
def test_no_lane_declines_round12(text):
    assert_explicit_no_plan(text)


def test_twin_nako_picks_named_round12():
    step = one(
        "Downloads madhil report.pdf ughda, "
        "Documents madhil nako")
    assert (step.action, step.target) == (
        "open", "~/Downloads/report.pdf")


def test_zip_folder_identity_round12():
    step = one("zip Downloads folder")
    assert step.action == "compress_archive"
    assert step.target == "Downloads"
    step = one("Downloads folder cha zip banva")
    assert step.action == "compress_archive"
    assert step.target == "Downloads"


# -- planner + API: 2fa/mfa/login credential identities ------

@pytest.mark.parametrize("text", [
    "open 2fa.txt",
    "copy login.json to Downloads",
    "open mfa.json",
    "rename report.pdf to 2fa.txt",
    "copy report.pdf to login.json",
])
def test_secret_2fa_mfa_login_declines_round12(text):
    assert_explicit_no_plan(text)


@pytest.mark.parametrize("name", [
    "2fa.txt", "mfa.json", "login.json", "logins.txt",
])
def test_secret_2fa_mfa_login_api_refusals_round12(home, name):
    doc(home, name, "s")
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{name}",
                    "Downloads", home=home)
    out = file_ops.search_files(
        "Documents", name, home=home, mode="exact")
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 1


# -- API: invisible names, zip home/env members --------------

@pytest.mark.parametrize("cp", [
    0x061C, 0x034F, 0x2064, 0x206A, 0x206F, 0xFFF9,
    0x115F, 0x3164, 0xE0001, 0x17B4,
])
def test_invisible_format_names_refused_round12(home, cp):
    doc(home, "c.txt")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/c.txt",
                    f"a{chr(cp)}b.txt", home=home)
    assert (home / "Documents/c.txt").exists()


@pytest.mark.parametrize("member", [
    "~/evil.txt", "%USERPROFILE%/evil.txt",
    "sub/~/evil.txt", "$HOME/evil.txt",
])
def test_zip_home_env_members_refused_round12(home, member):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr(member, "x")
        z.writestr("ok.txt", "ok")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()


# -- API guards: exact twins, trash identity, symlink --------

def test_search_exact_unicode_twins_round12(home):
    for name in ("straße.txt", "STRASSE.txt", "अहवाल.pdf",
                 "README", "archive.tar.gz", ".hidden.txt",
                 "hidden.txt"):
        doc(home, name)
    for query in ("straße.txt", "STRASSE.txt", "अहवाल.pdf",
                  "README", "archive.tar.gz", ".hidden.txt"):
        out = file_ops.search_files(
            "Documents", query, home=home, mode="exact")
        assert [m["path"] for m in out["matches"]] == [
            f"~/Documents/{query}"], (query, out)


def test_trash_same_name_twins_identity_round12(home):
    a = doc(home, "report.pdf", "doc")
    b = home / "Downloads/report.pdf"
    b.write_text("dl", encoding="utf-8")
    recycled = []

    def fake_recycle(path):
        recycled.append(path)
        path.unlink()

    mutate_file("delete", "Downloads/report.pdf", "",
                home=home, confirmed=True,
                recycle=fake_recycle)
    assert recycled == [b.resolve()] or recycled == [b]
    assert a.exists() and not b.exists()
    mutate_file("delete", "Documents/report.pdf", "",
                home=home, confirmed=True,
                recycle=fake_recycle)
    assert not a.exists()


def test_symlink_source_refused_round12(home):
    real = doc(home, "real.txt", "real")
    link = home / "Documents/link.txt"
    os.symlink(real, link)
    for op, dest in (("copy", "Downloads"),
                     ("move", "Downloads"),
                     ("rename", "new.txt"),
                     ("delete", "")):
        with pytest.raises(FileMutationError):
            mutate_file(op, "Documents/link.txt", dest,
                        home=home, confirmed=True,
                        recycle=lambda p: p.unlink())
    assert real.exists() and link.is_symlink()


def test_bulk_preview_counts_round12(home):
    for name in ("a.pdf", "b.pdf", "c.txt"):
        doc(home, name)
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-",
        extensions=[".pdf"])
    assert len(plan.entries) == 2
    assert plan.preview_lines() == [
        "a.pdf -> x-a.pdf", "b.pdf -> x-b.pdf"]
    assert (home / "Documents/a.pdf").exists()
