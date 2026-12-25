"""crazy62 search/find round: unseen holdouts.

Base defects probed at 2f340e48: in-page find planned nothing
(or Googled the page query); scoped search (settings/app/
Windows) Googled its own scope words; "open Windows search
and type X" opened an app called windows and typed the rest
of the sentence; Hinglish dhundho/khojo file search planned
nothing; extension file search queried the literal words
"pdf files" (false zero); hidden-file search queried the
literal words "hidden files"; a negated tail was swallowed
into the web query; "type X in the address bar" typed the
whole sentence into the focused app; file_ops extension
identity matched .pdf.bak/.pdfx, "*.pdf" matched nothing,
and limit==exact-total reported truncated/incomplete with a
scanned count claiming files never examined.

General rules asserted: search stays on the named surface,
identity is read back (expect/read), best-match is never
blind-Entered, zero/false identity is never claimed, and
consequential/unverifiable shapes (replace-all, filter/sort,
exact-case find) plan nothing rather than pretend.
"""
from __future__ import annotations

import json

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.file_ops import search_files


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def steps(text):
    p = plan(text)
    assert p is not None and p.steps, text
    return p.steps


def typed(text):
    return [s.text for s in steps(text) if s.action == "type"]


def targets(text):
    return [str(s.target) for s in steps(text)]


def keys(text):
    return [str(s.target) for s in steps(text)
            if s.action == "key"]


def no_google(text):
    assert not any("google.com/search" in t
                   for t in targets(text) + typed(text)), text


# -- in-page find ----------------------------------------------------

@pytest.mark.parametrize("text,query", [
    ("Find 'deadline' on this page", "deadline"),
    ("Find deadline in this page", "deadline"),
    ("Search this page for invoice total", "invoice total"),
    ("Search the page for refund", "refund"),
    ("Is page pe 'deadline' dhundho", "deadline"),
    ("Page var 'deadline' shodha", "deadline"),
    ("Find 'quarterly report' in this document",
     "quarterly report"),
])
def test_in_page_find_stays_on_page(text, query):
    assert "ctrl+f" in keys(text)
    assert typed(text) == [query]
    assert "enter" in keys(text)
    no_google(text)


def test_in_page_count_reads_back_without_navigating():
    text = "How many times does 'budget' appear on this page"
    assert "ctrl+f" in keys(text)
    assert typed(text) == ["budget"]
    assert any(s.action == "read" for s in steps(text))
    no_google(text)


@pytest.mark.parametrize("text,key", [
    ("Find next occurrence of budget", "enter"),
    ("Find the next 'invoice' on the page", "enter"),
    ("Find previous occurrence of budget", "shift+enter"),
])
def test_next_prev_occurrence_identity(text, key):
    assert "ctrl+f" in keys(text)
    assert key in keys(text)
    no_google(text)


@pytest.mark.parametrize("text,key", [
    ("Go to the next match", "ctrl+g"),
    ("Previous match", "ctrl+shift+g"),
    ("Next match dhundho", "ctrl+g"),
])
def test_bare_next_prev_match(text, key):
    assert keys(text) == [key]


@pytest.mark.parametrize("text", [
    # Exact-case / whole-word cannot be honoured by a plain
    # ctrl+f in every surface; honest no-plan, never Google.
    "Find 'Budget' with exact case on this page",
    "Find whole word 'cat' on this page",
    # A secret typed into a find box lands wherever focus is.
    "Find 'my password is hunter2secret' on this page",
])
def test_unhonourable_find_plans_nothing(text):
    assert plan(text) is None or not plan(text).steps


# -- scoped search: settings / app / Windows -------------------------

@pytest.mark.parametrize("text,query", [
    ("Search settings for bluetooth", "bluetooth"),
    ("Search in settings for dark mode", "dark mode"),
    ("Settings me wifi shodha", "wifi"),
    ("Settings me bluetooth dhundho", "bluetooth"),
    ("Find the bluetooth setting", "bluetooth"),
])
def test_settings_search_not_google(text, query):
    assert any("settings" in t.lower() for t in targets(text))
    assert typed(text) == [query]
    no_google(text)


@pytest.mark.parametrize("text,app,query", [
    ("Search WhatsApp for invoice", "whatsapp", "invoice"),
    ("Search in Notepad for budget", "notepad", "budget"),
    ("WhatsApp me invoice dhundho", "whatsapp", "invoice"),
    ("Notepad madhe budget shodha", "notepad", "budget"),
])
def test_app_internal_search_not_google(text, app, query):
    assert app in [t.lower() for t in targets(text)]
    assert "ctrl+f" in keys(text)
    assert typed(text) == [query]
    no_google(text)


@pytest.mark.parametrize("text,query", [
    ("Search for Notepad in Windows search", "Notepad"),
    ("Open Windows search and type calculator", "calculator"),
    ("Start menu me calculator dhundho", "calculator"),
    ("Windows search me paint shodha", "paint"),
])
def test_windows_search_reads_back_never_blind_enter(text, query):
    # Best-match trap: Enter would launch whatever Windows
    # ranked first (app/file/web). Type + read identity only.
    assert "win+s" in keys(text)
    assert typed(text) == [query]
    assert "enter" not in keys(text)
    assert any(s.action == "read" for s in steps(text))
    no_google(text)
    assert "windows" not in [t.lower() for t in targets(text)
                              if t.lower() != "win+s"]


# -- file search planner shapes ---------------------------------------

def search_spec(text):
    found = [s for s in steps(text)
             if s.action == "search_files"]
    assert len(found) == 1, text
    return found[0].target, json.loads(found[0].text)


@pytest.mark.parametrize("text,root,query,mode", [
    ("Documents me budget wali files dhundho",
     "Documents", "budget", "name"),
    ("Downloads me pdf files dhundho",
     "Downloads", ".pdf", "name"),
    ("Budget khojo Documents mein", "Documents", "Budget",
     "name"),
    ("Khojo invoice Documents me", "Documents", "invoice",
     "name"),
    ("Find .pdf files in Downloads", "Downloads", ".pdf",
     "name"),
    ("Search for pdf files in Downloads", "Downloads", ".pdf",
     "name"),
    ("Find budget files in Documents", "Documents", "budget",
     "name"),
    ("Documents madhe invoice.pdf shodha",
     "Documents", "invoice.pdf", "name"),
    ("Find files containing quarterly in Documents",
     "Documents", "quarterly", "content"),
])
def test_file_search_shapes(text, root, query, mode):
    got_root, spec = search_spec(text)
    assert got_root == root
    assert spec == {"query": query, "mode": mode}


def test_hidden_file_search_not_literal_words():
    # No hidden-attribute lane exists; a literal name search
    # for "hidden files" would falsely report zero.
    text = "Find hidden files in Documents"
    p = plan(text)
    assert p is None or not any(
        s.action == "search_files" for s in p.steps)


# -- address bar / navigate ambiguity ---------------------------------

def test_search_domain_stays_search_open_domain_navigates():
    assert any("google.com/search?q=example.com" in t
               for t in targets("Search for example.com"))
    assert targets("Open example.com") == ["example.com"]


def test_search_on_google_strips_scope():
    assert targets("Search cats.com on google") == [
        "https://www.google.com/search?q=cats.com"]


def test_type_in_address_bar_types_only_query_no_enter():
    text = "Type cats in the address bar"
    assert "ctrl+l" in keys(text)
    assert typed(text) == ["cats"]
    assert "enter" not in keys(text)


# -- negation / intent -------------------------------------------------

@pytest.mark.parametrize("text", [
    "Search for cats but don't click anything",
    "Search for cats, do not open the first result",
    "Just search for cats, don't play anything",
    "Cats search karo, kuch open mat karo",
])
def test_negated_tail_not_swallowed_into_query(text):
    assert "https://www.google.com/search?q=cats" in [
        t.lower() for t in targets(text) + typed(text)]
    joined = " ".join(targets(text) + typed(text)).lower()
    assert "click" not in joined and "mat" not in joined


@pytest.mark.parametrize("text", [
    "Search for my password is hunter2secret",
    "Search for otp 482913",
    "Google my aadhaar 1234 5678 9012",
    "Cats search karo password is hunter2secret",
])
def test_secret_query_never_planned_to_cloud(text):
    p = plan(text)
    assert p is None or not p.steps


def test_quoted_command_words_stay_a_query():
    joined = " ".join(targets("Search for 'open notepad'"))
    assert "google.com/search" in joined
    assert "notepad" not in [
        t.lower() for t in targets("Search for 'open notepad'")
        if "google" not in t]


# -- consequential / unverifiable: honest no-plan ----------------------

@pytest.mark.parametrize("text", [
    "Replace all 'teh' with 'the' in this document",
    "Find and replace budget with kharcha",
    "Filter this list by pdf",
    "Sort files by size",
    "Clear the filter",
    "Remove all filters",
    "Filter hatao",
])
def test_replace_filter_sort_not_improvised(text):
    p = plan(text)
    assert p is None or not p.steps


# -- file_ops search identity/honesty ----------------------------------

@pytest.fixture()
def home(tmp_path):
    docs = tmp_path / "Documents"
    docs.mkdir()
    for name, body in [
            ("report.pdf", "x"), ("report.pdf.bak", "x"),
            ("report.pdfx", "x"), ("myreport.pdf.txt", "budget"),
            (".hidden-budget.txt", "budget"),
            ("Budget Final.docx", "no"),
            ("budget2024.xlsx", "no"),
            ("notes.txt", "BUDGET line\nbudget again"),
            ("big.bin", "budget")]:
        (docs / name).write_text(body, encoding="utf-8")
    sub = docs / "sub"
    sub.mkdir()
    (sub / "budget-deep.txt").write_text("budget", encoding="utf-8")
    return tmp_path


def names(result):
    return sorted(m["path"].rsplit("/", 1)[-1]
                  for m in result["matches"])


@pytest.mark.parametrize("query", [".pdf", "*.pdf", ".PDF"])
def test_extension_query_is_suffix_identity(home, query):
    result = search_files("Documents", query, home=home)
    assert names(result) == ["report.pdf"]


def test_partial_name_and_content_identity_separate(home):
    by_name = search_files("Documents", "budget", home=home)
    assert "notes.txt" not in names(by_name)
    assert "Budget Final.docx" in names(by_name)
    by_content = search_files(
        "Documents", "budget", home=home, mode="content")
    assert "notes.txt" in names(by_content)
    assert "Budget Final.docx" not in names(by_content)
    note = [m for m in by_content["matches"]
            if m["path"].endswith("notes.txt")][0]
    assert note["lines"] == [1, 2]


def test_zero_results_is_honest_zero(home):
    result = search_files("Documents", "zqxjkv", home=home)
    assert result["matches"] == []
    assert result["complete"] is True
    assert result["truncated"] is False


def test_limit_exact_total_not_truncated(tmp_path):
    # Limit reached exactly at the final examined file is a
    # complete scan, not truncation. (Stopping mid-tree at
    # the limit is honestly incomplete: more matches may
    # exist in unexamined files.)
    docs = tmp_path / "Documents"
    docs.mkdir()
    (docs / "only-budget.txt").write_text("x", encoding="utf-8")
    result = search_files(
        "Documents", "budget", home=tmp_path, limit=1)
    assert len(result["matches"]) == 1
    assert result["truncated"] is False
    assert result["complete"] is True
    assert result["scanned"] == 1


def test_limit_scanned_counts_only_examined(home):
    result = search_files(
        "Documents", "budget", home=home, limit=1)
    assert len(result["matches"]) == 1
    assert result["truncated"] is True
    assert result["complete"] is False
    # scanned must not claim files never examined.
    assert result["scanned"] < 10
