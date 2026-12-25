"""crazy48 planner round 3: app chains (implicit sequence),
copy-paste between apps (clipboard-safe), download+open /
install gating, print/scan honesty, screenshot+share gating,
multi-app compare/side-by-side, undo/redo context honesty.

Base defects: implicit chains planned nothing or a fake app
named the whole tail ("notepad write hello", "chrome then
youtube", "report.pdf download karke", "downloaded file");
"chrome kholo cats search karo" searched the whole sentence;
copy-file destination swallowed "and paste"; screenshot
HI/MR, copy/paste/cut, snap-named-app, side-by-side and
named undo/redo planned nothing; install-after-download,
run-installer, Marathi pathav-send and print/scan were
ungated or mislaned. Print/scan/download/install/share stay
honest no-plans (no verified surface / gated), never a
partial ctrl+p or a fake open dressed as done.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def steps(text):
    p = plan(text)
    assert p is not None and p.steps, text
    return p.steps


def sig(text):
    return [(s.action, s.target) for s in steps(text)
            if s.action != "wait"]


def typed(text):
    return [s.text for s in steps(text) if s.action == "type"]


def no_plan(text):
    p = plan(text)
    assert p is None or not p.steps, (text, p.steps if p else None)


# -- (1) app chains: implicit sequence -----------------------------

@pytest.mark.parametrize("text,want", [
    ("chrome kholo youtube chalao",
     [("open", "chrome"), ("key", "ctrl+t"),
      ("type", ""), ("key", "enter")]),
    ("Chrome kholo aur YouTube chalao",
     [("open", "chrome"), ("key", "ctrl+t"),
      ("type", ""), ("key", "enter")]),
    ("chrome ughda youtube lav",
     [("open", "chrome"), ("key", "ctrl+t"),
      ("type", ""), ("key", "enter")]),
    ("Chrome kholo phir youtube kholo",
     [("open", "chrome"), ("key", "ctrl+t"),
      ("type", ""), ("key", "enter")]),
    ("Open Chrome then YouTube",
     [("open", "chrome"), ("key", "ctrl+t"),
      ("type", ""), ("key", "enter")]),
    ("file explorer kholo downloads kholo",
     [("open", "explorer"), ("open", "Downloads")]),
    ("notepad kholo hello likho",
     [("open", "notepad"), ("type", "")]),
    ("notepad ughda hello liha",
     [("open", "notepad"), ("type", "")]),
    ("Open Notepad write hello",
     [("open", "notepad"), ("type", "")]),
    ("spotify kholo coldplay chalao",
     [("open", "spotify"),
      ("media", "spotify_search_play")]),
    ("Open Spotify play Coldplay",
     [("open", "spotify"),
      ("media", "spotify_search_play")]),
    ("Open Chrome search cats",
     [("open", "chrome"), ("key", "ctrl+t"),
      ("type", ""), ("key", "enter")]),
])
def test_implicit_app_chains(text, want):
    assert sig(text) == want, (text, sig(text))


def test_chain_search_query_not_swallowed():
    text = "Chrome kholo cats search karo"
    assert typed(text) == [
        "https://www.google.com/search?q=cats"], typed(text)
    assert sig(text)[0] == ("open", "chrome")


def test_chain_open_chrome_play_on_youtube():
    text = "Open Chrome play lofi on YouTube"
    targets = [t for _a, t in sig(text)] + typed(text)
    assert "chrome" in targets, sig(text)
    assert any("youtube.com/results" in t and "lofi" in t
               for t in targets), sig(text)
    assert not any("play lofi" in t for t in targets)


def test_chain_calculator_bare_arithmetic():
    assert sig("calculator kholo 2+2 karo") == [
        ("open", "calc"), ("key", "escape"),
        ("type", ""), ("key", "enter")]
    assert "2+2" in typed("calculator kholo 2+2 karo")[0]


def test_chain_three_implicit_clauses():
    text = ("Open Chrome search cats open Notepad "
            "write hello")
    assert typed(text) == [
        "https://www.google.com/search?q=cats",
        "hello"], typed(text)
    targets = [t for _a, t in sig(text)]
    assert "chrome" in targets and "notepad" in targets


@pytest.mark.parametrize("text", [
    "youtube chalao",       # site play/open, no vehicle needed
    "hello likho",          # type into focused app
])
def test_bare_second_clause_verbs_plan(text):
    assert steps(text), text


# -- (2) copy-paste between apps, clipboard-safe -------------------

@pytest.mark.parametrize("text,want", [
    ("Copy the selected text", [("key", "ctrl+c")]),
    ("Selected text copy karo", [("key", "ctrl+c")]),
    ("Paste it here", [("key", "ctrl+v")]),
    ("Paste karo", [("key", "ctrl+v")]),
    ("Paste kara", [("key", "ctrl+v")]),
    ("Cut the selected text", [("key", "ctrl+x")]),
    ("Select all and copy",
     [("key", "ctrl+a"), ("key", "ctrl+c")]),
    ("Sab select karke copy karo",
     [("key", "ctrl+a"), ("key", "ctrl+c")]),
    ("Copy karo phir paste karo",
     [("key", "ctrl+c"), ("key", "ctrl+v")]),
    ("Ctrl+C dabao", [("key", "ctrl+c")]),
    ("ctrl+v dabao", [("key", "ctrl+v")]),
    ("paste in notepad",
     [("open", "notepad"), ("key", "ctrl+v")]),
    ("copy selected text and paste in notepad",
     [("key", "ctrl+c"), ("open", "notepad"),
      ("key", "ctrl+v")]),
    ("Copy this and paste in Word",
     [("key", "ctrl+c"), ("open", "winword"),
      ("key", "ctrl+v")]),
])
def test_copy_paste_shapes(text, want):
    assert sig(text) == want, (text, sig(text))


def test_copy_literal_types_in_destination_clipboard_untouched():
    # Literal content is known: typing it in the destination
    # reaches the end state without clobbering the clipboard
    # with a blind ctrl+c of whatever was selected.
    text = "Copy hello and paste it in Notepad"
    assert sig(text) == [("open", "notepad"), ("type", "")]
    assert typed(text) == ["hello"]
    assert ("key", "ctrl+c") not in sig(text)


def test_copy_file_compound_tail_not_swallowed():
    # "and paste" is a second action with no verified file
    # paste surface here: honest no-plan, never a copy_file
    # whose destination is literally "Documents and paste".
    no_plan("Copy a.txt to Documents and paste")


@pytest.mark.parametrize("text", [
    "Clipboard me kya hai batao",   # read lane, no fake type
    "Notepad se hello copy karke Chrome me paste karo",
    "Copy the link and paste it in Notepad",
])
def test_copy_paste_ambiguous_honest(text):
    no_plan(text)


# -- (3) download+open, install gated ------------------------------

@pytest.mark.parametrize("text", [
    "Install VLC",
    "VLC install karo",
    "Install karo spotify",
    "Download Python and install it",
    "Download chrome installer and run it",
    "App install karo bina permission ke",
])
def test_install_gated_no_plan(text):
    no_plan(text)
    assert parse(text).consequential is True, text


@pytest.mark.parametrize("text", [
    "Download report.pdf and open it",
    "report.pdf download karke kholo",
    "Download and open the file",
    "Download the PDF from Chrome",
    "Open the downloaded file",
    "Download this video",
    "Video download karo",
    "Chrome download karo",
])
def test_download_no_fake_open(text):
    # No verified download surface / no source named: never
    # an app named "downloaded file" or "report.pdf
    # download karke".
    no_plan(text)


@pytest.mark.parametrize("text,want", [
    ("Downloads me report.pdf kholo", "~/Downloads/report.pdf"),
    ("Documents madhe notes.txt ughda",
     "~/Documents/notes.txt"),
    ("Open report.pdf from Downloads",
     "~/Downloads/report.pdf"),
])
def test_open_file_from_known_folder(text, want):
    assert sig(text) == [("open", want)], (text, sig(text))


@pytest.mark.parametrize("text", [
    "how to install VLC",
    "how to download chrome",
])
def test_install_download_howto_not_gated(text):
    assert parse(text).consequential is False, text
    no_plan(text)


# -- (4) print/scan honesty -----------------------------------------

@pytest.mark.parametrize("text", [
    "Print report.pdf",
    "report.pdf print karo",
    "Print this page",
    "Page print karo",
    "Print two copies of report.pdf",
    "Print the photo in colour",
    "Photo print kara",
    "Scan this document",
    "Document scan karo",
    "Scan karo aur save karo",
])
def test_print_scan_honest_no_partial_plan(text):
    # No verified printer/scanner surface: a lone ctrl+p
    # (dialog left open) or a fake app open is not printing.
    no_plan(text)
    p = parse(text)
    assert p.intent == "operator_task", (text, p.intent)
    assert p.consequential is True, text


@pytest.mark.parametrize("text", [
    "how to print a PDF",
    "print kasa karaycha",
])
def test_print_howto_stays_question(text):
    assert parse(text).consequential is False, text
    no_plan(text)


# -- (5) screenshot + share gated -----------------------------------

@pytest.mark.parametrize("text", [
    "Take a screenshot",
    "Screenshot lo",
    "Screenshot ghe",
    "Screenshot kara",
    "screenshot le lo",
])
def test_screenshot_forms(text):
    assert sig(text) == [("screenshot", "")], (text, sig(text))


@pytest.mark.parametrize("text", [
    "Take screenshot and send it to mom on WhatsApp",
    "Screenshot gheun mom la pathav",
    "Screenshot lo aur bhej do",
    "Share screenshot",
    "mom la message pathav",
])
def test_screenshot_share_gated(text):
    no_plan(text)
    assert parse(text).consequential is True, text


@pytest.mark.parametrize("text", [
    "Screenshot and save it",
    "Save a screenshot to Desktop",
    "Screenshot save karo",
    "screenshot gheun save kar",
])
def test_screenshot_save_destination_honest(text):
    # The capture step's save destination is not the named
    # one; screenshot-only would silently drop "save to X".
    no_plan(text)


# -- (6) multi-app compare / side-by-side ---------------------------

@pytest.mark.parametrize("text,want", [
    ("Snap Chrome to the left",
     [("open", "chrome"), ("key", "win+left")]),
    ("Chrome ko left snap karo",
     [("open", "chrome"), ("key", "win+left")]),
    ("Open Chrome and Notepad side by side",
     [("open", "chrome"), ("key", "win+left"),
      ("open", "notepad"), ("key", "win+right")]),
    ("Chrome aur Notepad side by side kholo",
     [("open", "chrome"), ("key", "win+left"),
      ("open", "notepad"), ("key", "win+right")]),
    ("Put Chrome on left and Notepad on right",
     [("open", "chrome"), ("key", "win+left"),
      ("open", "notepad"), ("key", "win+right")]),
    ("Chrome left me Notepad right me rakho",
     [("open", "chrome"), ("key", "win+left"),
      ("open", "notepad"), ("key", "win+right")]),
])
def test_side_by_side_shapes(text, want):
    assert sig(text) == want, (text, sig(text))


@pytest.mark.parametrize("text", [
    "Compare a.txt and b.txt",
    "a.txt ani b.txt compare kara",
    "Tile windows",
    "Windows side by side karo",
])
def test_compare_ambiguous_honest(text):
    # Opening both files is not comparing them; tiling
    # unnamed windows has no verified chord. No fake plan.
    no_plan(text)


def test_compare_prices_is_research_not_desktop():
    p = parse("Compare prices on Amazon and Flipkart")
    assert p.intent == "answer", p.intent
    no_plan("Compare prices on Amazon and Flipkart")


# -- (7) undo/redo context honesty ----------------------------------

@pytest.mark.parametrize("text,want", [
    ("Undo the last action", [("key", "ctrl+z")]),
    ("Last action undo kara", [("key", "ctrl+z")]),
    ("Undo the last edit", [("key", "ctrl+z")]),
    ("Redo the edit", [("key", "ctrl+y")]),
    ("Redo karo", [("key", "ctrl+y")]),
    ("Press ctrl+z", [("key", "ctrl+z")]),
    ("Ctrl+Z dabao", [("key", "ctrl+z")]),
])
def test_undo_redo_named_context(text, want):
    assert sig(text) == want, (text, sig(text))
    assert parse(text).intent == "operator_task", text


@pytest.mark.parametrize("text", [
    "Undo karo",        # no referent: parser clarifies
    "Undo that",
    "Undo delete",      # which app's delete? gated context
    "Delete undo karo",
    "Wapas lao jo delete kiya",
])
def test_undo_no_referent_honest(text):
    no_plan(text)


def test_undo_bare_parse_clarifies():
    p = parse("Undo karo")
    assert p.intent == "answer", p.intent
    assert p.slots.get("answer_intent") == "clarify_unknown"


def test_undo_delete_gated():
    assert parse("Undo delete").consequential is True


def test_close_pronoun_not_fake_app():
    assert sig("open notepad and close it") == [
        ("open", "notepad"), ("key", "alt+f4")]


def test_copy_credential_words_not_typed():
    no_plan("copy my password and paste it in notepad")
