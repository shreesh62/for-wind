"""crazy114 text-edit/clipboard/forms round 2 (VM only, fakes).

Base defects probed at d6c6a1a6: save-as pressed Ctrl+S then
Ctrl+A + filename + Enter + blind Yes (on a named file that
selects the document and types the filename over it, and the
overwrite Yes was pre-clicked); "copy selection and paste it
in notepad" typed the word "selection"; "select all and
delete" opened an app named delete; "search box clear karo"
googled "box clear karo"; "type hello in notepad and save as
notes.txt" wrote the content "hello in notepad and";
"type hello and send it" / "hello mat likho" typed the
instruction/negation tail; insert-at-cursor, replace/delete
selection, select word/line, cursor line/word moves, field
fill/clear, amount and autocomplete shapes planned nothing
or typed the whole instruction; plain-paste/redo chords were
missing from the desktop allowlist; backspace verified on
text that GREW; Ctrl+S on an Untitled document "saved";
"do not save but keep the file open" clicked Don't Save;
grouped/currency amounts (1,000 / Rs 1,000) read back as
unreadable; "Enter a valid email address" was not a
validation error.

General rules: instruction words are never content, exact
read-back decides, overwrite/discard/secret-paste are never
blind, replace-all without preview+count+confirm is an
honest decline, cursor/selection keys are preparatory (their
effect is verified by following steps, never claimed alone).
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import (
    HumanOperator, _consequential_form_step,
    _secret_form_target)
from friday.human.forms import (
    judge_numeric_value, validation_errors, verify_form_expect)
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep
from friday.human.surfaces import DesktopSurface


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def steps(text):
    p = plan(text)
    assert p is not None and p.steps, text
    return p.steps


def typed(text):
    return [s.text for s in steps(text) if s.action == "type"]


def keys(text):
    return [str(s.target) for s in steps(text)
            if s.action == "key"]


def no_plan(text):
    p = plan(text)
    assert p is None or not p.steps, (text, p.steps if p else None)


# -- exact type / dictation / instruction tails --------------------

@pytest.mark.parametrize("text,want", [
    ("type the word comma", "comma"),
    ("type the phrase good morning", "good morning"),
    ("type नमस्कार मित्रांनो", "नमस्कार मित्रांनो"),
    ("mera naam Shreesh hai likho", "mera naam Shreesh hai"),
    ("aaj khup changla divas aahe liha",
     "aaj khup changla divas aahe"),
    ("insert done here", "done"),
    ("type done at the cursor", "done"),
    ("yahan done likho", "done"),
    ("cursor par done likho", "done"),
])
def test_type_exact_content_only(text, want):
    assert typed(text) == [want]


@pytest.mark.parametrize("text,want", [
    ("dictate: hello comma world period", ["hello, world."]),
    ("dictate: ready question mark", ["ready?"]),
    ("dictate: first line new line second line",
     ["first line", "second line"]),
    # Without the explicit dictation frame, punctuation words
    # are literal content, never silently converted.
    ("type hello comma world", ["hello comma world"]),
])
def test_dictation_punctuation_only_when_explicit(text, want):
    assert typed(text) == want


@pytest.mark.parametrize("text", [
    "type hello and send it",
    "type hello and send",
    "hello likho aur bhejo",
    "type hello but cancel",
    "hello mat likho",
    "type hello mat karo",
    "paste in password field",
    "otp field me paste karo",
    "paste the otp in chrome",
])
def test_send_cancel_negation_secret_never_typed(text):
    no_plan(text)


def test_type_and_save_compound_exact():
    ss = steps("type hello and save it")
    assert [s.text for s in ss if s.action == "type"] == ["hello"]
    assert keys("type hello and save it") == ["ctrl+s"]


def test_type_save_close_compound_not_typed():
    text = "type hello, save and close"
    assert typed(text) == ["hello"]
    assert keys(text) == ["ctrl+s", "alt+f4"]


def test_type_in_editor_save_as_content_exact():
    ss = steps("type hello in notepad and save as notes.txt")
    assert [(s.action, s.target, s.text) for s in ss] == [
        ("write_file", "notes.txt", "hello")]


# -- selection / cursor / delete-replace selection -----------------

@pytest.mark.parametrize("text,want_keys", [
    ("sab select karo", ["ctrl+a"]),
    ("select the current word", ["ctrl+left", "ctrl+shift+right"]),
    ("current word select karo", ["ctrl+left", "ctrl+shift+right"]),
    ("select this line", ["home", "shift+end"]),
    ("ye line select karo", ["home", "shift+end"]),
    ("select first line", ["ctrl+home", "home", "shift+end"]),
    ("pehli line select karo", ["ctrl+home", "home", "shift+end"]),
    ("select to end of line", ["shift+end"]),
    ("move cursor to start of line", ["home"]),
    ("move cursor to end of line", ["end"]),
    ("line ke aakhir me jao", ["end"]),
    ("cursor ko line ke end par le jao", ["end"]),
    ("move cursor one word left", ["ctrl+left"]),
    ("move cursor one word right", ["ctrl+right"]),
    ("ek word peeche jao", ["ctrl+left"]),
    ("ek word aage jao", ["ctrl+right"]),
    ("delete the selected text", ["backspace"]),
    ("selected text mita do", ["backspace"]),
    ("selection delete karo", ["backspace"]),
    ("delete last character", ["backspace"]),
    ("last character mita do", ["backspace"]),
    ("select all and delete", ["ctrl+a", "backspace"]),
    ("sab select karke mita do", ["ctrl+a", "backspace"]),
    ("press delete", ["delete"]),
    ("press ctrl+left", ["ctrl+left"]),
    ("press shift+end", ["shift+end"]),
    ("backspace dabao", ["backspace"]),
])
def test_selection_cursor_key_shapes(text, want_keys):
    assert keys(text) == want_keys
    assert typed(text) == []
    assert not any(s.action == "open" for s in steps(text))


@pytest.mark.parametrize("text,want", [
    ("replace selected text with done", "done"),
    ("replace selection with done", "done"),
    ("selected text ko done se badlo", "done"),
    ("selected text ki jagah done likho", "done"),
])
def test_replace_selection_types_replacement_only(text, want):
    assert typed(text) == [want]


@pytest.mark.parametrize("text", [
    "select this paragraph",
    "paragraph select karo",
    "replace hello with hi",
    "replace all hello with hi",
    "replace the second hello with hi",
    "hello ko hi se badlo sab jagah",
    "find hello and replace with hi",
    "discard changes",
    "cancel save",
])
def test_no_preview_replace_and_dialog_only_shapes_decline(text):
    # Replace needs preview+count+confirm (or exact occurrence
    # proof) which plain keys cannot honour; discard/cancel
    # only mean something inside their dialog.
    no_plan(text)


@pytest.mark.parametrize("text", [
    "document me hello dhundho",
    "document madhe hello shodha",
    "find hello",
])
def test_find_in_document_reads_back(text):
    ss = steps(text)
    assert keys(text) == ["ctrl+f", "enter"]
    assert typed(text) == ["hello"]
    assert any(s.action == "read" for s in ss)


def test_occurrence_count_reads_never_guesses():
    # Find-box count lane: the term is typed into find, the
    # count is read back -- never guessed from the goal.
    text = "how many times does hello appear in this document"
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == ["hello"]
    assert "ctrl+f" in keys(text)


# -- copy / cut / paste referential vs literal ---------------------

def test_copy_selection_paste_app_is_clipboard_not_typed():
    ss = steps("copy selection and paste it in notepad")
    assert typed("copy selection and paste it in notepad") == []
    assert keys("copy selection and paste it in notepad") == [
        "ctrl+c", "ctrl+v"]
    assert any(s.action == "open" for s in ss)


def test_cut_selection_paste_app_is_clipboard_not_typed():
    text = "cut the selected text and paste it in notepad"
    assert typed(text) == []
    assert keys(text) == ["ctrl+x", "ctrl+v"]


@pytest.mark.parametrize("text,want_keys", [
    ("selected text cut karo", ["ctrl+x"]),
    ("yahan paste karo", ["ctrl+v"]),
    ("paste the clipboard contents", ["ctrl+v"]),
    ("clipboard wala paste karo", ["ctrl+v"]),
    ("paste it twice", ["ctrl+v", "ctrl+v"]),
    ("do baar paste karo", ["ctrl+v", "ctrl+v"]),
])
def test_paste_cut_shapes(text, want_keys):
    assert keys(text) == want_keys
    assert typed(text) == []


def test_secret_paste_step_gated_in_executor():
    step = RoutineStep("key", "ctrl+v", aria_label="password")
    assert _secret_form_target(step) is True
    step = RoutineStep("key", "ctrl+v", aria_label="search box")
    assert _secret_form_target(step) is False


def test_desktop_chords_cover_editing_keys():
    for chord in (("ctrl", "shift", "v"), ("ctrl", "shift", "z"),
                  ("ctrl", "shift", "s"), ("ctrl", "left"),
                  ("ctrl", "right"),
                  ("ctrl", "shift", "right"),
                  ("shift", "home"), ("shift", "end")):
        assert chord in DesktopSurface._CHORDS, chord


# -- save / save-as / dialogs ---------------------------------------

def test_save_as_uses_save_as_chord_no_blind_overwrite():
    ss = steps("save as report final.docx")
    assert keys("save as report final.docx")[0] == "ctrl+shift+s"
    assert "ctrl+s" not in keys("save as report final.docx")
    assert typed("save as report final.docx") == [
        "report final.docx"]
    assert not any(s.action == "click" and s.target == "Yes"
                   for s in ss)


def test_save_as_then_close_compound_not_filename():
    text = "save as notes2.docx and close"
    assert typed(text) == ["notes2.docx"]
    assert "alt+f4" in keys(text)


@pytest.mark.parametrize("text", [
    "save changes", "changes save karo", "save it",
])
def test_save_changes_shapes(text):
    assert keys(text) == ["ctrl+s"]


def _obs(text="", title="Notes", elements=()):
    return Observation("desktop", title, "", tuple(elements), text)


def _field(value, label="editor"):
    return Element("e1", "textbox", label, "", value)


def _verify(step, before, after, output="key sent"):
    return HumanOperator._verify(step, before, after, output)


def test_save_untitled_is_not_saved():
    same = _obs("hi", "Untitled - Notepad", [_field("hi")])
    ok, why = _verify(RoutineStep("key", "ctrl+s"), same, same)
    assert ok is False and "untitled" in why.lower()


def test_save_named_clean_still_passes():
    same = _obs("hi", "notes.txt - Notepad", [_field("hi")])
    ok, _why = _verify(RoutineStep("key", "ctrl+s"), same, same)
    assert ok is True


def _dialog(goal, title="Notepad", texts=None, buttons=None):
    snap = DialogSnapshot(
        title=title,
        texts=texts or ["Do you want to save changes to notes.txt?"],
        buttons=buttons or ["Save", "Don't Save", "Cancel"])
    return classify_dialog(snap, goal=goal, purpose="close")


@pytest.mark.parametrize("goal", [
    "do not save but keep the file open",
    "keep the document open",
    "file khuli rakho, band mat karo",
    "band mat karo",
    "keep editing",
])
def test_save_dialog_keep_open_wins_cancel(goal):
    d = _dialog(goal)
    assert d.action == "click" and d.button == "cancel", (goal, d)


def test_overwrite_dialog_still_human_even_when_asked():
    d = _dialog(
        "save as notes.txt overwrite karo",
        title="Confirm Save As",
        texts=["notes.txt already exists. "
               "Do you want to replace it?"],
        buttons=["Yes", "No", "Cancel"])
    assert d.action == "human"


def test_readonly_save_dialog_human():
    d = _dialog(
        "save the document", title="Save As",
        texts=["This file is read-only. "
               "Save with a different name?"],
        buttons=["OK", "Cancel"])
    assert d.action == "human"


# -- form field fill / clear / amount / autocomplete ----------------

@pytest.mark.parametrize("text,field,value", [
    ("fill name with Aarav Sharma", "name", "Aarav Sharma"),
    ("name field me Aarav Sharma likho", "name", "Aarav Sharma"),
    ("email field me test@example.com daal do",
     "email", "test@example.com"),
    ("fill the amount field with 1000", "amount", "1000"),
    ("set amount to Rs 1000", "amount", "1000"),
    ("price 1,000.50 daal do", "price", "1000.50"),
])
def test_field_fill_exact_value(text, field, value):
    ss = steps(text)
    assert typed(text) == [value]
    assert ss[-1].expect == f"form:field:{field}={value}"


@pytest.mark.parametrize("text,field", [
    ("clear the email field", "email"),
    ("email field clear karo", "email"),
    ("name field saaf karo", "name"),
    ("clear search box", "search"),
    ("search box clear karo", "search"),
])
def test_field_clear_exact_empty(text, field):
    ss = steps(text)
    assert typed(text) == []
    assert "ctrl+a" in keys(text) and "backspace" in keys(text)
    assert ss[-1].expect == f"form:field:{field}="
    assert not any(s.action == "open" for s in ss)


def test_clear_field_step_is_consequential():
    step = RoutineStep("key", "backspace",
                       expect="form:field:email=")
    assert _consequential_form_step(step) is True
    step = RoutineStep("type", "amount", text="1000",
                       expect="form:field:amount=1000")
    assert _consequential_form_step(step) is True


@pytest.mark.parametrize("text", [
    "select Mumbai from suggestions",
    "suggestion me se Mumbai chuno",
    "autocomplete me Mumbai select karo",
    "city field me Mumbai select karo",
])
def test_autocomplete_exact_option(text):
    ss = steps(text)
    click = [s for s in ss if s.action == "click"][-1]
    assert click.target == "Mumbai" and click.exact is True
    assert click.expect == "form:option=Mumbai"


def test_autocomplete_type_prefix_then_exact_pick():
    text = "type Mum in the city field and select Mumbai"
    ss = steps(text)
    assert typed(text) == ["Mum"]
    click = [s for s in ss if s.action == "click"][-1]
    assert click.target == "Mumbai"
    assert click.expect == "form:option=Mumbai"


def _form_obs(elements, text=""):
    return Observation("browser", "Form", "https://x.test/",
                       tuple(elements), text)


def _el(ref, role, name, value="", attrs=None):
    return Element(ref, role, name, "", value, True, None,
                   attrs or {})


@pytest.mark.parametrize("want,read,verdict", [
    (1000, "1,000", "exact"),
    (1000, "Rs 1,000", "exact"),
    (1000, "₹1,000.00", "exact"),
    (100000, "1,00,000", "exact"),      # Indian grouping
    (1000.5, "1,000.50", "exact"),
    (1000, "10,000", "mismatch"),
    (1000, "1,00", "unreadable"),       # broken grouping
    (1000, "1000 rupees only", "unreadable"),
])
def test_numeric_grouped_currency_readback(want, read, verdict):
    assert judge_numeric_value(want, read) == verdict


def test_field_verify_formatted_amount_and_clear():
    ok, _ = verify_form_expect(
        "form:field:amount=1000", "",
        _form_obs([_el("e1", "textbox", "Amount", "₹1,000.00")]))
    assert ok is True
    ok, _ = verify_form_expect(
        "form:field:amount=1000", "",
        _form_obs([_el("e1", "textbox", "Amount", "10000")]))
    assert ok is False
    ok, _ = verify_form_expect(
        "form:field:email=", "",
        _form_obs([_el("e1", "textbox", "Email", "")]))
    assert ok is True
    ok, _ = verify_form_expect(
        "form:field:email=", "",
        _form_obs([_el("e1", "textbox", "Email", "a@b.co")]))
    assert ok is False
    # A different field holding the value is not this field.
    ok, _ = verify_form_expect(
        "form:field:email=a@b.co", "",
        _form_obs([_el("e1", "textbox", "Backup", "a@b.co")]))
    assert ok is False


def test_validation_error_exact_text_read_back():
    after = _form_obs([
        _el("e1", "textbox", "Email", "bad",
            attrs={"aria-invalid": "true"}),
        _el("e2", "alert", "Enter a valid email address"),
    ], text="Enter a valid email address")
    errors = validation_errors(after)
    assert "Enter a valid email address" in errors


# -- executor exactness: shrink, cursor, partial, unicode ----------

@pytest.mark.parametrize("key,before,after,ok", [
    ("backspace", "hello", "hell", True),
    ("backspace", "hello", "hello world", False),
    ("backspace", "hello", "hello", False),
    ("delete", "hello", "ello", True),
    ("delete", "hello", "helloo", False),
    ("ctrl+backspace", "hello world", "hello ", True),
    ("ctrl+x", "hello world", "hello", True),
    ("ctrl+x", "hello", "hello world", False),
])
def test_delete_keys_require_shrink(key, before, after, ok):
    got, _why = _verify(
        RoutineStep("key", key),
        _obs(before, elements=[_field(before)]),
        _obs(after, elements=[_field(after)]))
    assert got is ok


@pytest.mark.parametrize("key", [
    "home", "end", "ctrl+left", "ctrl+right",
    "shift+home", "shift+end", "ctrl+home", "ctrl+end",
])
def test_cursor_selection_keys_preparatory_not_claimed(key):
    same = _obs("hello", elements=[_field("hello")])
    ok, why = _verify(RoutineStep("key", key), same, same)
    assert ok is True
    assert "following steps" in why


@pytest.mark.parametrize("want,landed", [
    ("cafe\u0301", "caf\u00e9"),       # combining vs precomposed
    ("a\u200db", "ab"),                 # ZWJ dropped
    ("hello\u00a0world", "hello world"),  # NBSP collapsed
    ("hello  world", "hello world"),    # double space collapsed
    ("שלום", "םולש"),                   # RTL reversed
    ("hello, world.", "hello, world"),  # trailing period lost
])
def test_unicode_mangling_not_typed(want, landed):
    ok, _why = _verify(
        RoutineStep("type", "", text=want),
        _obs("", elements=[_field("")]),
        _obs(landed, elements=[_field(landed)]),
        output="")
    assert ok is False


def test_partial_type_cancel_is_not_typed():
    # Cancel mid-type leaves a prefix: exact read-back fails,
    # the partial is never claimed as the whole dictation.
    ok, _why = _verify(
        RoutineStep("type", "", text="hello world"),
        _obs("", elements=[_field("")]),
        _obs("hello wo", elements=[_field("hello wo")]),
        output="")
    assert ok is False
