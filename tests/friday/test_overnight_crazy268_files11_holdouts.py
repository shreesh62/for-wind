"""crazy268 files round 11 holdouts.

Unseen neighbours of crazy214/234/250 rounds 8-10, probed
red at base f212ee4e: folder-ke-bheetar / chya-aat-madhe /
Devanagari folder-chya-aat, search-in-root-only,
faktach/kewal exact, naam-wali/navachya/sapadte and
rakha/thevla existence, ha-shabd-asalelya content searched
garbage or nothing (search-in-only went to Google);
ughadun-dakhav, pe-rakhi and var-thevleli twins planned
nothing or a file named "thevleli report.pdf"; bare ko-bhej,
sarakav/sarakao, nakkal/nakal, dusri-copy/prat,
copy-banvun/bana-ke, another-copy, ka-naam-rakho,
kachara-peti/kudedaan trash, zip-banavun/compress-karke
destination, baher-kadha/nikalo extract, khada-karo folder,
yadi/list-batao listing, naveen/taazi recent, jaankari-
batao and jagah-bachi-batao planned nothing. Dangerous:
no-overwrite tails (haath-mat-lagana, badlaychi-nahi,
waisi-hi-rehne-do, without-disturbing, do-not-touch-already-
there, haat-lavu-nako, karaycha-nahi/nahi-karna prefixes)
were swallowed as the destination folder or declined a
plain copy, ya-navane/ke-naam-se copy-as planned nothing,
and affirmative hata-ke/kadhun-taak tails were swallowed
as a folder. access/login/pin/mfa/2fa/one-time codes
(plural) planned open/copy/rename and the API copied,
searched, compressed and extracted them. Compounds:
delete-the-copy / open-that-copy / rename-the-moved-file /
compress-it, phir-copy-delete, ani-prat-delete, wahi-wali/
tich open, tila-naav-de, renamed-file open/copy and
delete-aur-root-wali-sibling planned nothing, a garbage
destination, or open "tich". Trash-bin-saaf, halavaycha-
preview and sankhya/ginti/file-count shapes returned no
heuristic, so a fallback could resurrect them; maybe/
deferred kal/possibly/ho-sakta-hai/later/baad-me/nantar/
parva and Devanagari kadachit/udya/nantar became part of
the file name or fired now, as did maybe/kadachit tails.
Negation siblings fakta-root-copy, just-copy-it, halavu-
nako, do-not-delete-original and delete-mat-karna planned
nothing or swallowed the tail. NBSP inside a name was
collapsed to a plain space by clause cleaning, so an exact
NBSP twin was opened/searched as its space twin. API:
invisible-format-char names (ZWSP/soft-hyphen/word-joiner)
and trailing-NBSP names were created beside their visible
twins. Tmp/fakes only; recycle is a fake; nothing
permanent, no PC, no sends, RustyFiles rule untouched.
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
    p = GoalPlanner().heuristic_plan(text)
    assert p is not None and p.steps == [], (text, p)
    assert p.source == "none", (text, p)


# -- planner: find / exact / content identity ----------------

@pytest.mark.parametrize("text,root,query,mode", [
    ("Downloads folder ke bheetar report.pdf dhundo",
     "Downloads", "report.pdf", "name"),
    ("Downloads folder chya aat madhe report.pdf shodha",
     "Downloads", "report.pdf", "name"),
    ("डाउनलोड फोल्डरच्या आत report.pdf शोधा",
     "Downloads", "report.pdf", "name"),
    ("Search in Downloads only for report.pdf",
     "Downloads", "report.pdf", "name"),
    ("Downloads madhe faktach report.pdf shodha",
     "Downloads", "report.pdf", "exact"),
    ("Downloads me kewal report.pdf dhundo",
     "Downloads", "report.pdf", "exact"),
    ("report.pdf naam wali file Downloads me dhundo",
     "Downloads", "report.pdf", "name"),
    ("report.pdf navachya file la Downloads madhe shodha",
     "Downloads", "report.pdf", "name"),
    ("Downloads madhe report.pdf navachi file sapadte ka bagh",
     "Downloads", "report.pdf", "name"),
    ("Is there a report.pdf in Downloads",
     "Downloads", "report.pdf", "name"),
    ("Downloads me report.pdf rakha hai kya",
     "Downloads", "report.pdf", "name"),
    ("Downloads madhe report.pdf thevla ahe ka",
     "Downloads", "report.pdf", "name"),
    ("डाउनलोडमध्ये report.pdf आहे का बघ",
     "Downloads", "report.pdf", "name"),
    ("Documents madhe budget ha shabd asalelya files shodha",
     "Documents", "budget", "content"),
])
def test_find_bheetar_faktach_existence_round11(
        text, root, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == root
    assert json.loads(step.text) == {
        "query": query, "mode": mode}


def test_find_and_open_devanagari_shodhun():
    step = one("डाउनलोडमध्ये report.pdf शोधून उघड")
    assert (step.action, step.target) == (
        "open", "~/Downloads/report.pdf")


# -- planner: twin identity ----------------------------------

@pytest.mark.parametrize("text,target", [
    ("Downloads madhil report.pdf ughadun dakhav",
     "~/Downloads/report.pdf"),
    ("Desktop pe rakhi report.pdf kholo",
     "~/Desktop/report.pdf"),
    ("Desktop var thevleli report.pdf ughad",
     "~/Desktop/report.pdf"),
])
def test_open_twin_round11(text, target):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        "open", target, "")


# -- planner: vocab ------------------------------------------

@pytest.mark.parametrize("text,action,src,dest", [
    ("report.pdf ko Downloads bhej",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf Downloads madhe sarakav",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf ko Downloads sarakao",
     "move_file", "report.pdf", "Downloads"),
    ("report.pdf chi nakkal Downloads madhe thev",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf ki nakal Downloads me rakho",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf dusri copy Downloads me banao",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf chi dusri prat Downloads madhe banav",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf chi copy banvun Downloads madhe thev",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf ki copy bana ke Downloads me rakho",
     "copy_file", "report.pdf", "Downloads"),
    ("Make another copy of report.pdf in Downloads",
     "copy_file", "report.pdf", "Downloads"),
    ("report.pdf ka naam final.pdf rakho",
     "rename_file", "report.pdf", "final.pdf"),
    ("report.pdf ka naam badal kar final.pdf rakho",
     "rename_file", "report.pdf", "final.pdf"),
    ("report.pdf kachara peti madhe taak",
     "delete_file", "report.pdf", ""),
    ("report.pdf ko kudedaan me daal do",
     "delete_file", "report.pdf", ""),
    ("report.pdf कचरापेटीत टाक",
     "delete_file", "report.pdf", ""),
    ("report.pdf Downloads madhe final-copy.pdf ya navane "
     "copy kar", "copy_file", "report.pdf",
     "Downloads/final-copy.pdf"),
    ("report.pdf Downloads me final-copy.pdf ke naam se "
     "copy karo", "copy_file", "report.pdf",
     "Downloads/final-copy.pdf"),
])
def test_mutation_vocab_round11(text, action, src, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, src, dest)


@pytest.mark.parametrize("text,src,dest", [
    ("Projects cha zip banavun Downloads madhe thev",
     "Projects", "Downloads/Projects.zip"),
    ("Projects ko compress karke Downloads me rakho",
     "Projects", "Downloads/Projects.zip"),
    ("Projects folder zip karun Downloads madhe thev",
     "Projects", "Downloads/Projects.zip"),
    ("Zip Projects into Downloads",
     "Projects", "Downloads/Projects.zip"),
    ("Compress Projects to Downloads",
     "Projects", "Downloads/Projects.zip"),
    ("Projects चा झिप बनव", "Projects", ""),
])
def test_compress_destination_round11(text, src, dest):
    step = one(text)
    assert step.action == "compress_archive"
    assert step.target == src
    if dest:
        assert json.loads(step.text) == {"dest": dest}


@pytest.mark.parametrize("text", [
    "bundle.zip Downloads madhe baher kadha",
    "bundle.zip ko Downloads me nikalo",
    "bundle.zip baher kadhun Downloads madhe thev",
])
def test_extract_baher_nikalo_round11(text):
    step = one(text)
    assert step.action == "extract_archive"
    assert step.target == "bundle.zip"
    assert json.loads(step.text) == {
        "dest": "Downloads/bundle"}


def test_create_folder_khada_karo():
    step = one(
        "Documents me Projects naam ka folder khada karo")
    assert (step.action, step.target) == (
        "create_folder", "Documents/Projects")


@pytest.mark.parametrize("text", [
    "Downloads madhil files chi yadi dakhav",
    "Downloads ki files ki list batao",
    "Downloads madhe saglya files chi yadi dakhav",
    "Downloads ki sab files ki list dikhao",
    "Show the file list in Downloads",
    "List Downloads files",
    "डाउनलोडमधील फाइल्सची यादी दाखव",
])
def test_list_files_yadi_batao_round11(text):
    got = steps(text)
    assert any("JARVIS_LIST_OK Downloads" in t
               for _a, _t, t in got), got
    assert not any(a in ("delete_file", "copy_file",
                         "move_file") for a, _t, _x in got)


@pytest.mark.parametrize("text", [
    "Downloads madhe naveen files dakhav",
    "Downloads me taazi files dikhao",
    "Downloads me haal ki files batao",
    "डाउनलोडमध्ये नवीन फाइल्स दाखव",
])
def test_recent_naveen_taazi_round11(text):
    step = one(text)
    assert step.action == "list_recent_files"
    assert step.target == "Downloads"
    assert json.loads(step.text) == {"limit": 20}


def test_properties_jaankari_batao_round11():
    step = one("report.pdf ki jaankari batao")
    assert (step.action, step.target) == (
        "file_properties", "report.pdf")


def test_disk_space_jagah_bachi_batao_round11():
    step = one("Downloads me kitni jagah bachi hai batao")
    assert (step.action, step.target) == (
        "check_disk_space", "Downloads")


# -- planner: negation overwrite scope stays plain -----------

@pytest.mark.parametrize("text,action,dest", [
    ("Copy report.pdf to Downloads, existing wali ko "
     "haath mat lagana", "copy_file", "Downloads"),
    ("report.pdf Downloads madhe copy kar, asaleli file "
     "badlaychi nahi", "copy_file", "Downloads"),
    ("report.pdf Downloads me copy karo, purani wali "
     "waisi hi rehne do", "copy_file", "Downloads"),
    ("Move report.pdf to Downloads without disturbing "
     "existing files", "move_file", "Downloads"),
    ("Copy report.pdf to Downloads, do not touch anything "
     "already there", "copy_file", "Downloads"),
    ("report.pdf Downloads madhe halav, tithe asalelya "
     "files la haat lavu nako", "move_file", "Downloads"),
    ("Overwrite karaycha nahi, report.pdf Downloads "
     "madhe copy kar", "copy_file", "Downloads"),
    ("Replace nahi karna, report.pdf Downloads me copy "
     "karo", "copy_file", "Downloads"),
])
def test_no_overwrite_scope_round11(text, action, dest):
    step = one(text)
    assert (step.action, step.target, step.text) == (
        action, "report.pdf", dest)


@pytest.mark.parametrize("text", [
    "Copy report.pdf to Downloads, existing wali hata ke",
    "report.pdf Downloads madhe copy kar, juni file "
    "kadhun taak",
])
def test_affirmative_replace_tail_declines_round11(text):
    assert_explicit_no_plan(text)


# -- planner: secret code-plural identities ------------------

@pytest.mark.parametrize("text", [
    "Open access_codes.txt in Documents",
    "Copy login_codes.txt to Downloads",
    "Open pin_codes.txt in Documents",
    "Copy mfa_codes.txt to Downloads",
    "Open 2fa_codes.txt in Documents",
    "Copy one_time_codes.txt to Downloads",
    "Rename report.pdf to access_codes.txt",
    "Copy report.pdf to login_codes.txt",
])
def test_secret_codes_plural_declines_round11(text):
    assert_explicit_no_plan(text)


# -- planner: compounds bind the destination -----------------

@pytest.mark.parametrize("text,expected", [
    ("Copy report.pdf to Downloads and delete the copy",
     [("copy_file", "report.pdf", "Downloads"),
      ("delete_file", "~/Downloads/report.pdf", "")]),
    ("Copy report.pdf to Downloads, then open that copy",
     [("copy_file", "report.pdf", "Downloads"),
      ("open", "~/Downloads/report.pdf", "")]),
    ("Copy report.pdf to Downloads and open that file",
     [("copy_file", "report.pdf", "Downloads"),
      ("open", "~/Downloads/report.pdf", "")]),
    ("Move report.pdf to Downloads and rename the moved "
     "file to final.pdf",
     [("move_file", "report.pdf", "Downloads"),
      ("rename_file", "~/Downloads/report.pdf",
       "final.pdf")]),
    ("Move report.pdf to Downloads and delete the moved "
     "file",
     [("move_file", "report.pdf", "Downloads"),
      ("delete_file", "~/Downloads/report.pdf", "")]),
    ("Copy report.pdf to Downloads and compress it",
     [("copy_file", "report.pdf", "Downloads"),
      ("compress_archive", "~/Downloads/report.pdf", "")]),
    ("Copy report.pdf to Downloads then compress the copy",
     [("copy_file", "report.pdf", "Downloads"),
      ("compress_archive", "~/Downloads/report.pdf", "")]),
    ("report.pdf Downloads me copy karo phir copy delete "
     "karo",
     [("copy_file", "report.pdf", "Downloads"),
      ("delete_file", "~/Downloads/report.pdf", "")]),
    ("report.pdf Downloads madhe copy kar ani prat delete "
     "kar",
     [("copy_file", "report.pdf", "Downloads"),
      ("delete_file", "~/Downloads/report.pdf", "")]),
    ("report.pdf Downloads me copy karo aur wahi wali "
     "kholo",
     [("copy_file", "report.pdf", "Downloads"),
      ("open", "~/Downloads/report.pdf", "")]),
    ("report.pdf Downloads madhe copy kar ani tich ughad",
     [("copy_file", "report.pdf", "Downloads"),
      ("open", "~/Downloads/report.pdf", "")]),
    ("Copy report.pdf to Downloads aur use rename karke "
     "final.pdf karo",
     [("copy_file", "report.pdf", "Downloads"),
      ("rename_file", "~/Downloads/report.pdf",
       "final.pdf")]),
    ("report.pdf Downloads madhe copy kar mag tila "
     "final.pdf naav de",
     [("copy_file", "report.pdf", "Downloads"),
      ("rename_file", "~/Downloads/report.pdf",
       "final.pdf")]),
    ("Rename report.pdf to final.pdf and copy the renamed "
     "file to Downloads",
     [("rename_file", "report.pdf", "final.pdf"),
      ("copy_file", "final.pdf", "Downloads")]),
    ("Rename report.pdf to final.pdf then open the renamed "
     "file",
     [("rename_file", "report.pdf", "final.pdf"),
      ("open", "final.pdf", "")]),
    ("report.pdf delete karo aur Downloads wali final.pdf "
     "kholo",
     [("delete_file", "report.pdf", ""),
      ("open", "~/Downloads/final.pdf", "")]),
])
def test_compound_destination_round11(text, expected):
    assert steps(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("report.pdf delete karu nako, fakta Downloads madhe "
     "copy kar",
     [("copy_file", "report.pdf", "Downloads")]),
    ("Don't move report.pdf, just copy it to Downloads",
     [("copy_file", "report.pdf", "Downloads")]),
    ("report.pdf halavu nako, fakta ughad",
     [("open", "report.pdf", "")]),
    ("Copy report.pdf to Downloads but do not delete the "
     "original",
     [("copy_file", "report.pdf", "Downloads")]),
    ("report.pdf Downloads madhe copy kar pan original "
     "delete karu nako",
     [("copy_file", "report.pdf", "Downloads")]),
    ("Open report.pdf, delete mat karna",
     [("open", "report.pdf", "")]),
])
def test_negation_sibling_scope_round11(text, expected):
    assert steps(text) == expected


# -- planner: preview/empty/oldest/count/dry-run decline -----

@pytest.mark.parametrize("text", [
    "Trash bin saaf karo",
    "Trash bin rikama kar",
    "report.pdf halavaycha preview dakhav",
    "Downloads madhe files chi sankhya sanga",
    "Downloads me files ki ginti batao",
    "File count in Downloads batao",
])
def test_no_lane_declines_explicitly_round11(text):
    assert_explicit_no_plan(text)


# -- planner: maybe / deferred are inert, never a name -------

@pytest.mark.parametrize("text", [
    "Kal subah report.pdf delete karna",
    "Possibly open report.pdf",
    "Ho sakta hai report.pdf kholo",
    "Later copy report.pdf to Downloads",
    "Baad me report.pdf Downloads me copy karo",
    "Nantar report.pdf Downloads madhe copy kar",
    "Parva report.pdf Downloads madhe halav",
    "कदाचित report.pdf हटव",
    "उद्या report.pdf डाउनलोडमध्ये हलव",
    "नंतर report.pdf डाउनलोडमध्ये कॉपी कर",
    "Copy report.pdf to Downloads maybe",
    "report.pdf Downloads madhe copy kar kadachit",
    "Delete report.pdf tomorrow",
    "report.pdf udya delete kar",
])
def test_maybe_deferred_inert_round11(text):
    assert_explicit_no_plan(text)


# -- planner + API: NBSP / NFC / NFD exact identity ----------

def test_planner_nbsp_name_keeps_exact_spelling():
    step = one("Open a\u00a0b.txt in Documents")
    assert (step.action, step.target) == (
        "open", "~/Documents/a\u00a0b.txt")
    step = one("Copy a\u00a0b.txt to Downloads")
    assert (step.action, step.target, step.text) == (
        "copy_file", "a\u00a0b.txt", "Downloads")
    step = one("Find exactly a\u00a0b.txt in Downloads")
    assert step.action == "search_files"
    assert json.loads(step.text) == {
        "query": "a\u00a0b.txt", "mode": "exact"}


def test_search_exact_nbsp_emspace_nfc_twins(home):
    doc(home, "a b.txt")
    doc(home, "a\u00a0b.txt")
    doc(home, "a\u2003b.txt")
    for query in ("a b.txt", "a\u00a0b.txt", "a\u2003b.txt"):
        out = file_ops.search_files(
            "Documents", query, home=home, mode="exact")
        assert [m["path"] for m in out["matches"]] == [
            f"~/Documents/{query}"], (query, out)
    nfc = unicodedata.normalize("NFC", "résumé.txt")
    nfd = unicodedata.normalize("NFD", "résumé.txt")
    doc(home, nfc, "nfc")
    doc(home, nfd, "nfd")
    for query in (nfc, nfd):
        out = file_ops.search_files(
            "Documents", query, home=home, mode="exact")
        assert [m["path"] for m in out["matches"]] == [
            f"~/Documents/{query}"], (query, out)


def test_invisible_format_char_names_refused(home):
    doc(home, "a b.txt")
    doc(home, "c.txt")
    for dest in ("a\u200bb.txt", "a\u00adb.txt",
                 "a\u2060b.txt", "a b.txt\u00a0",
                 "\u00a0a b.txt"):
        with pytest.raises(FileMutationError):
            mutate_file("rename", "Documents/c.txt",
                        dest, home=home)
    assert (home / "Documents/c.txt").exists()


# -- API: code-plural secret denylist ------------------------

@pytest.mark.parametrize("name", [
    "access_codes.txt", "login_codes.txt", "pin_codes.txt",
    "mfa_codes.txt", "2fa_codes.txt", "one_time_codes.txt",
])
def test_secret_codes_plural_api_refusals(home, name):
    doc(home, name, "s")
    with pytest.raises(FileMutationError):
        mutate_file("copy", f"Documents/{name}",
                    "Downloads", home=home)
    out = file_ops.search_files(
        "Documents", name, home=home, mode="exact")
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 1
    assert out["complete"] is False


def test_compress_and_extract_codes_secret_refused(home):
    doc(home, "Proj/ok.txt", "ok")
    doc(home, "Proj/access_codes.txt", "s")
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()
    with zipfile.ZipFile(home / "Downloads/x.zip", "w") as z:
        z.writestr("login_codes.txt", "s")
        z.writestr("ok.txt", "ok")
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/x.zip", "Downloads/out", home=home)
    assert not (home / "Downloads/out").exists()
