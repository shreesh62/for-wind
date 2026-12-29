"""crazy289 files round 13 holdouts.

Unseen neighbours of crazy214/234/250/268/273 rounds 8-12,
probed red at base 545b7eaf: exact-navanach / bilkul-exact /
agdi-tyach-navane / hubahub and Devanagari exact tails were
searched as query text, pdf-walya and .docx-asalelya-dakhav
searched garbage or nothing, a hidden named file with
dakhav/dikhao planned nothing; destination-first binding
(Documents madhe Downloads madhil X, to-Documents copy
from-Downloads, Documents la Downloads cha X pathva,
madhun-madhe halva, copy-as-final) planned garbage or
nothing and rename-to-Y-X / Y-nav-X-la-dya planned nothing;
$HOME/${HOME}/extended-UNC/drive-relative paths, aslyas/
sapadlyas/mil-jaye/when-appears conditionals, Devanagari
reported/deferred/question shapes fell through or fired;
overwrite-nako / badli-karu-nako / asel-tar-badlu-nako
tails dropped a plain copy/move; ani-mag-tyache-nav,
rename-ani-mag-copy, move-ani-mag-te-ughda, phir-use-kholo,
create-folder-then-open, compress/extract-then-open and
copy-then-copy swallowed tails or opened garbage;
authenticator/passkey/webauthn/fido2/yubikey/security-key/
hardware-key/wpa-key/hmac-key credential files planned
open/copy and the API copied/searched/extracted them;
bulk-zip/sagle-delete/pratyek-copy/print/email/share/
upload/download shapes fell through (upload typed the
name); navin-folder-tayar, haal-ki-files, disk-jagah,
Devanagari kachryat-taka, recycle-bin-la-pathva,
fakt/sirf-open and nako-first twin planned garbage or
nothing. API: Cf format names beyond the enumerated list
(LRM/RLM, shorthand/musical format, braille blank, object
replacement) were created beside visible twins.
Tmp/fakes only; recycle is a fake; nothing permanent,
no PC, no sends, RustyFiles rule untouched.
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


# -- planner: exact / extension / hidden named file ----------

@pytest.mark.parametrize("text,root,query,mode", [
    ("Downloads madhe report.pdf exact navanach shodha",
     "Downloads", "report.pdf", "exact"),
    ("Downloads me report.pdf bilkul exact naam se dhundo",
     "Downloads", "report.pdf", "exact"),
    ("Downloads madhe report.pdf agdi tyach navane shodha",
     "Downloads", "report.pdf", "exact"),
    ("Downloads madhe report.pdf हुबेहूब नावाने शोधा",
     "Downloads", "report.pdf", "exact"),
    ("Downloads मध्ये report.pdf अगदी त्याच नावाने शोधा",
     "Downloads", "report.pdf", "exact"),
    ("Downloads में report.pdf बिल्कुल उसी नाम से ढूंढो",
     "Downloads", "report.pdf", "exact"),
    ("Downloads madhe report.pdf exact spelling ne shodha",
     "Downloads", "report.pdf", "exact"),
    ("search Downloads for report.pdf exact name only",
     "Downloads", "report.pdf", "exact"),
    ("Downloads madhe pdf walya files shodha",
     "Downloads", ".pdf", "name"),
    ("Downloads madhe .docx asalelya files dakhav",
     "Downloads", ".docx", "name"),
    ("Downloads madhe lapleli notes.txt dakhav",
     "Downloads", "notes.txt", "name"),
    ("Downloads me chhupi hui notes.txt dikhao",
     "Downloads", "notes.txt", "name"),
])
def test_find_exact_extension_hidden_round13(
        text, root, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == root
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


# -- planner: destination-first / copy-as / rename binding ---

@pytest.mark.parametrize("text,action,src,dest", [
    ("Documents madhe Downloads madhil report.pdf copy kara",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("Documents me Downloads wali report.pdf copy karo",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("to Documents copy report.pdf from Downloads",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("copy to Documents report.pdf from Downloads",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("move to Documents report.pdf from Downloads",
     "move_file", "Downloads/report.pdf", "Documents"),
    ("Documents la Downloads cha report.pdf pathva",
     "move_file", "Downloads/report.pdf", "Documents"),
    ("Downloads madhun Documents madhe report.pdf halva",
     "move_file", "Downloads/report.pdf", "Documents"),
    ("Documents madhe report.pdf Downloads madhun copy kara",
     "copy_file", "Downloads/report.pdf", "Documents"),
    ("Documents madhe final.pdf navane report.pdf copy kara",
     "copy_file", "report.pdf", "Documents/final.pdf"),
    ("copy report.pdf as final.pdf into Documents",
     "copy_file", "report.pdf", "Documents/final.pdf"),
    ("Documents madhe report.pdf final.pdf mhanun copy kara",
     "copy_file", "report.pdf", "Documents/final.pdf"),
    ("rename to final.pdf report.pdf in Downloads",
     "rename_file", "Downloads/report.pdf", "final.pdf"),
    ("final.pdf nav report.pdf la dya",
     "rename_file", "report.pdf", "final.pdf"),
])
def test_destination_first_binding_round13(
        text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


# -- planner: env/UNC/conditional/reported inert -------------

@pytest.mark.parametrize("text", [
    r"copy $HOME\Documents\report.pdf to Downloads",
    r"copy ${HOME}/report.pdf to Downloads",
    r"open $HOME/report.pdf",
    r"copy \\?\C:\Users\x\report.pdf to Downloads",
    r"copy C:report.pdf to Downloads",
    "report.pdf aslyas delete kara",
    "report.pdf sapadlyas delete kara",
    "report.pdf mil jaye to delete kar do",
    "when report.pdf appears delete it",
    "आई म्हणाली report.pdf delete कर",
    "माँ ने कहा report.pdf delete करो",
    "report.pdf delete करू का",
    "should I delete report.pdf",
    "पुढच्या आठवड्यात report.pdf delete करा",
])
def test_inert_env_conditional_reported_round13(text):
    assert_explicit_no_plan(text)


# -- planner: overwrite negation is plain copy/move ----------

@pytest.mark.parametrize("text,action", [
    ("copy report.pdf to Downloads overwrite nako",
     "copy_file"),
    ("Downloads madhe report.pdf copy kara badli karu nako",
     "copy_file"),
    ("report.pdf Downloads madhe halva, asel tar badlu nako",
     "move_file"),
])
def test_no_overwrite_plain_round13(text, action):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, "report.pdf", "Downloads")


# -- planner: compounds then-bind ----------------------------

@pytest.mark.parametrize("text,expected", [
    ("copy report.pdf to Documents ani mag tyache nav "
     "final.pdf kara",
     [("copy_file", "report.pdf", "Documents"),
      ("rename_file", "~/Documents/report.pdf", "final.pdf")]),
    ("rename report.pdf to final.pdf ani mag Documents "
     "madhe copy kara",
     [("rename_file", "report.pdf", "final.pdf"),
      ("copy_file", "final.pdf", "Documents")]),
    ("move report.pdf to Documents ani mag te ughda",
     [("move_file", "report.pdf", "Documents"),
      ("open", "~/Documents/report.pdf", "")]),
    ("copy report.pdf to Documents phir use kholo",
     [("copy_file", "report.pdf", "Documents"),
      ("open", "~/Documents/report.pdf", "")]),
    ("create folder Reports then open it",
     [("create_folder", "Reports", ""),
      ("open", "Reports", "")]),
    ("Reports navacha folder banva ani ughda",
     [("create_folder", "Reports", ""),
      ("open", "Reports", "")]),
    ("compress report.pdf then open it",
     [("compress_archive", "report.pdf", ""),
      ("open", "report.pdf.zip", "")]),
    ("report.pdf cha zip banva ani ughda",
     [("compress_archive", "report.pdf", ""),
      ("open", "report.pdf.zip", "")]),
    ("extract archive.zip then open it",
     [("extract_archive", "archive.zip",
       '{"dest": "archive"}'),
      ("open", "archive", "")]),
    ("copy report.pdf to Documents then copy notes.txt "
     "to Documents",
     [("copy_file", "report.pdf", "Documents"),
      ("copy_file", "notes.txt", "Documents")]),
])
def test_compound_then_bind_round13(text, expected):
    assert steps(text) == expected


# -- planner: secret denylist --------------------------------

@pytest.mark.parametrize("text", [
    "open authenticator.txt",
    "copy passkey.json to Downloads",
    "open webauthn.json",
    "copy fido2.json to Downloads",
    "rename report.pdf to passkey.json",
    "copy report.pdf to authenticator.txt",
])
def test_secret_authenticator_passkey_declines_round13(text):
    assert_explicit_no_plan(text)


# -- planner: bulk / no-lane explicit ------------------------

@pytest.mark.parametrize("text", [
    "trash madhun sagle restore kara",
    "sagle pdf zip kara",
    "Downloads madhle sagle pdf zip kara",
    "Downloads madhle sagle delete kara",
    "pratyek pdf Documents madhe copy kara",
    "report.pdf print kara",
    "print report.pdf",
    "report.pdf email kara",
    "share report.pdf",
    "report.pdf share kara",
    "upload report.pdf",
    "download report.pdf",
    "report.pdf download kara",
])
def test_no_lane_declines_round13(text):
    assert_explicit_no_plan(text)


# -- planner: create/list/recent/disk/trash/twin vocab -------

def test_create_folder_tayar_devanagari_round13():
    for text in ("Reports navacha navin folder tayar kara",
                 "नवीन folder Reports बनवा"):
        step = one(text)
        assert (step.action, step.target) == (
            "create_folder", "Reports"), text


def test_recent_disk_vocab_round13():
    step = one("Downloads me haal ki files dikhao")
    assert (step.action, step.target) == (
        "list_recent_files", "Downloads")
    for text in ("disk var kiti jagah urli",
                 "kitni jagah bachi hai disk par"):
        step = one(text)
        assert step.action == "check_disk_space", text


@pytest.mark.parametrize("text", [
    "report.pdf कचऱ्यात टाका",
    "report.pdf recycle bin la pathva",
])
def test_trash_vocab_round13(text):
    step = one(text)
    assert (step.action, step.target) == (
        "delete_file", "report.pdf")


@pytest.mark.parametrize("text,target", [
    ("fakt report.pdf ughda", "report.pdf"),
    ("report.pdf ughda delete karu nako", "report.pdf"),
    ("report.pdf delete nako fakt ughda", "report.pdf"),
    ("sirf report.pdf kholo delete mat karo", "report.pdf"),
    ("Documents madhil report.pdf nako Downloads madhil "
     "ughda", "~/Downloads/report.pdf"),
    ("open Downloads report.pdf not Documents one",
     "~/Downloads/report.pdf"),
])
def test_open_negation_twin_round13(text, target):
    step = one(text)
    assert (step.action, step.target) == ("open", target)


def test_compress_into_root_round13():
    step = one("report.pdf cha zip Documents madhe banva")
    assert step.action == "compress_archive"
    assert step.target == "report.pdf"
    assert json.loads(step.text) == {
        "dest": "Documents/report.pdf.zip"}


# -- API: secret denylist ------------------------------------

@pytest.mark.parametrize("name", [
    "authenticator.txt", "passkey.json", "passkeys.txt",
    "webauthn.json", "fido2.json", "yubikey.txt",
    "security-key.txt", "hardware-key.json",
    "authenticator-codes.txt", "wpa-key.txt",
    "hmac-key.txt",
])
def test_secret_api_refusals_round13(home, name):
    doc(home, name, "s")
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{name}",
                    "Downloads", home=home)
    out = file_ops.search_files(
        "Documents", name, home=home, mode="exact")
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 1


def test_secret_zip_members_refused_round13(home):
    for member in ("authenticator.txt", "passkey.json"):
        with zipfile.ZipFile(
                home / "Downloads/x.zip", "w") as z:
            z.writestr(member, "x")
            z.writestr("ok.txt", "ok")
        with pytest.raises(FileOpsError):
            file_ops.extract_archive(
                "Downloads/x.zip", "Downloads/out",
                home=home)
        assert not (home / "Downloads/out").exists()


# -- API: invisible format names -----------------------------

@pytest.mark.parametrize("cp", [
    0x200E, 0x200F, 0x1BCA0, 0x1D173, 0x2800, 0xFFFC,
])
def test_invisible_format_names_refused_round13(home, cp):
    doc(home, "c.txt")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/c.txt",
                    f"a{chr(cp)}b.txt", home=home)
    assert (home / "Documents/c.txt").exists()


# -- API guards: exact twins, trash, bulk, symlink, zip ------

def test_search_exact_twins_round13(home):
    nfc = unicodedata.normalize("NFC", "café.txt")
    nfd = unicodedata.normalize("NFD", "café.txt")
    for name in (nfc, nfd, "a b.txt", "a\u00a0b.txt",
                 "straße.txt", "STRASSE.txt", "अहवाल.pdf",
                 "क़िला.txt", "किला.txt", "ﬁle.txt",
                 "file.txt"):
        doc(home, name, name)
    for query in (nfc, nfd, "a b.txt", "a\u00a0b.txt",
                  "straße.txt", "अहवाल.pdf", "क़िला.txt",
                  "किला.txt", "ﬁle.txt", "file.txt"):
        out = file_ops.search_files(
            "Documents", query, home=home, mode="exact")
        assert [m["path"] for m in out["matches"]] == [
            f"~/Documents/{query}"], (query, out)


def test_trash_case_twin_identity_round13(home):
    a = doc(home, "Report.pdf", "A")
    b = doc(home, "report.pdf", "B")
    if len([p for p in (home / "Documents").iterdir()
            if p.name.lower() == "report.pdf"]) < 2:
        pytest.skip("case-insensitive filesystem cannot "
                    "hold case twins")
    recycled = []

    def fake_recycle(path):
        recycled.append(path)
        path.unlink()

    mutate_file("delete", "Documents/report.pdf", "",
                home=home, confirmed=True,
                recycle=fake_recycle)
    assert recycled == [b.resolve()] or recycled == [b]
    assert a.exists() and not b.exists()


def test_bulk_preview_excludes_secret_symlink_round13(home):
    for name in ("a.pdf", "b.pdf", "authenticator.pdf",
                 "passkey.pdf", "c.txt"):
        doc(home, name)
    os.symlink(home / "Documents/a.pdf",
               home / "Documents/link.pdf")
    plan = file_ops.preview_bulk_rename(
        "Documents", home=home, prefix="x-",
        extensions=[".pdf"])
    assert plan.preview_lines() == [
        "a.pdf -> x-a.pdf", "b.pdf -> x-b.pdf"]


def test_symlink_dest_folder_refused_round13(home, tmp_path):
    doc(home, "real.txt")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, home / "Downloads/linkdir",
               target_is_directory=True)
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/real.txt",
                    "Downloads/linkdir", home=home)
    assert list(outside.iterdir()) == []


def test_zip_unicode_members_extract_round13(home):
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("दस्तावेज़/अहवाल.pdf", "x")
        z.writestr("straße.txt", "y")
    out = file_ops.extract_archive(
        "Downloads/x.zip", "Downloads/out", home=home)
    assert out["verified"] is True
    assert (home / "Downloads/out/दस्तावेज़/अहवाल.pdf"
            ).exists()
    assert (home / "Downloads/out/straße.txt").exists()
