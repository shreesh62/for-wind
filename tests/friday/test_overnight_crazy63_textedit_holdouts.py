"""crazy63 text-editing round: unseen holdouts.

Base defects probed at 3f84b9e4: a type step passed on ANY
surface change (autocorrect/case/emoji/Devanagari mangling all
"typed"); contains() normalises case/whitespace/ZWJ so it is
not exact proof; editing keys (undo/redo/save/bold/paste/cut/
backspace) passed on a bare "sent" with no change, dirty dot
and all; planner typed instruction tails literally ("type
hello but do not press enter", "notepad me hello likho",
"end me done likho", "type 'hello' in notepad" -> "hello'");
"type karo hello" typed "karo hello"; save/bold/append/
replace-all/erase/word-count shapes planned nothing; "show
version history" opened an app of that name; the save-changes
dialog clicked Don't Save on "keep my changes but do not save
yet" and on "save mat karo, discard bhi mat karo"; segmented
confirmed newlines pressed plain Enter even into a chat box
(send); SendInput unicode fallback could not encode astral
emoji (wScan is one UTF-16 unit).

General rules: exact text/state read-back before claiming
typed/saved/undone/formatted; instruction words are never
typed as content; unhonourable shapes (heading/list/table/
comment/version-restore/shared-doc edit) plan nothing rather
than pretend; Don't Save is never blind.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.human.dialogs import DialogSnapshot, classify_dialog
from friday.human.executor import HumanOperator
from friday.human.perception import Element, Observation
from friday.human.routines import RoutineStep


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
    assert p is None or not p.steps, (text, p)


# -- planner: instruction words are not content ---------------------

@pytest.mark.parametrize("text,want", [
    ("hello world type karo", "hello world"),
    ("type karo hello world", "hello world"),
    ("hello type kar do", "hello"),
    ("type hello but do not press enter", "hello"),
    ("type hello, don't send it", "hello"),
    ("type hello in the chat box but do not send", "hello"),
    ("hello likho lekin bhejo mat", "hello"),
    ("type 'hello' in notepad", "hello"),
    ("type the word teh exactly", "teh"),
    ("bol ke hello likho", "hello"),
    ("namaste 🙏 likho", "namaste 🙏"),
    ("नमस्ते दुनिया likho", "नमस्ते दुनिया"),
    ("type exactly: teh quikc 100% {done} ~ok",
     "teh quikc 100% {done} ~ok"),
])
def test_type_content_is_exact_not_instruction(text, want):
    assert typed(text) == [want]
    assert "enter" not in keys(text)


def test_named_editor_location_opens_it_not_typed():
    ss = steps("notepad me hello likho")
    assert [s.text for s in ss if s.action == "type"] == ["hello"]
    assert any(s.action == "open" and "notepad" in str(s.target)
               for s in ss)


@pytest.mark.parametrize("text", [
    # Recipient/surface unproven and Enter sends: never type
    # into whatever happens to be focused.
    "type hello in whatsapp chat",
    "type hello in instagram chat",
    "chat me hello likho",
    # Someone else's / shared document: caution, no blind edit.
    "someone else's document me hello likho",
    "shared document me hello likho",
    "edit the shared document and change the title",
    # Unhonourable-by-plain-keys shapes: honest no-plan.
    "make this a heading",
    "add a bullet list with apples and bananas",
    "make a table with 2 rows and 3 columns",
    "comment on this document saying looks good",
    "suggest an edit instead of editing",
    "show version history",
    "restore yesterday's version",
    "turn off autocorrect",
    "autocorrect band karo",
    "close notepad without saving",
    "close the document and don't save",
    "replace 'cat' with 'dog' everywhere",
    "undo karo",
])
def test_unhonourable_or_consequential_plans_nothing(text):
    no_plan(text)


# -- planner: editing shapes ----------------------------------------

@pytest.mark.parametrize("text,key", [
    ("save the document", "ctrl+s"),
    ("save karo", "ctrl+s"),
    ("document save karo", "ctrl+s"),
    ("document ko save karo", "ctrl+s"),
    ("file save kar do", "ctrl+s"),
    ("make the selected text bold", "ctrl+b"),
    ("selected text bold karo", "ctrl+b"),
    ("selected text italic karo", "ctrl+i"),
    ("underline the selected text", "ctrl+u"),
    ("erase the last word", "ctrl+backspace"),
    ("last word mita do", "ctrl+backspace"),
    ("move cursor to the end of the document", "ctrl+end"),
    ("go to the start of the document", "ctrl+home"),
    ("new line dalo", "shift+enter"),
    ("ek nayi line add karo", "shift+enter"),
])
def test_editing_key_shapes(text, key):
    assert keys(text) == [key]
    assert typed(text) == []


@pytest.mark.parametrize("text", [
    "erase everything", "delete all the text", "clear the document",
    "sab erase karo", "sab mita do", "sagla mita",
    "document khali karo",
])
def test_erase_all_is_select_all_then_backspace(text):
    assert keys(text) == ["ctrl+a", "backspace"]


@pytest.mark.parametrize("text,want", [
    ("select all and replace with hello", "hello"),
    ("replace all the text with hello world", "hello world"),
    ("sab select karke hello likho", "hello"),
    ("pura text badal ke hello likho", "hello"),
])
def test_select_all_replace_proof_shape(text, want):
    ss = steps(text)
    assert keys(text) == ["ctrl+a"]
    assert typed(text) == [want]
    assert ss[0].action == "key"  # selection before typing


@pytest.mark.parametrize("text,want,key", [
    ("append 'more' to the document", "more", "ctrl+end"),
    ("add done at the end", "done", "ctrl+end"),
    ("end me done likho", "done", "ctrl+end"),
    ("add hello at the beginning", "hello", "ctrl+home"),
    ("shuruaat me hello likho", "hello", "ctrl+home"),
])
def test_append_prepend_moves_cursor_first(text, want, key):
    ss = steps(text)
    assert keys(text) == [key]
    assert typed(text) == [want]
    assert ss[0].action == "key"


def test_add_line_at_end_of_document():
    ss = steps("add a line at the end of the document saying done")
    assert keys("add a line at the end of the document saying done") \
        == ["ctrl+end", "enter"]
    assert [s.text for s in ss if s.action == "type"] == ["done"]


@pytest.mark.parametrize("text", [
    "how many words are in this document",
    "document me kitne shabd hai",
    "kitne words hai is document me",
    "how many characters are in this document",
    "word count batao",
])
def test_word_count_reads_back_never_guesses(text):
    ss = steps(text)
    assert any(s.action == "read" for s in ss)
    assert typed(text) == []


def test_multiline_dictation_segments_with_enter():
    text = "type two lines: first line alpha and second line beta"
    assert typed(text) == ["alpha", "beta"]
    assert keys(text) == ["enter"]


# -- executor: exact typed read-back --------------------------------

def obs(text="", title="Notes - Editor", elements=(), **kw):
    return Observation("desktop", title, "", tuple(elements),
                       text, **kw)


def field(value, label="editor"):
    return Element("e1", "textbox", label, "", value)


def verify(step, before, after, output=None):
    return HumanOperator._verify(step, before, after, output)[0]


def type_step(text, **kw):
    return RoutineStep("type", "", text=text, **kw)


@pytest.mark.parametrize("want,landed", [
    ("teh quikc", "the quick"),          # autocorrect
    ("Hello World", "hello world"),      # case changed
    ("a  b", "a b"),                     # whitespace collapsed
    ("namaste 🙏", "namaste "),          # emoji dropped
    ("नमस्ते", "नमस्त"),                 # IME partial composition
    ("ﬁle", "file"),                     # ligature normalised
    ("hello", "hell"),                   # partial typing
    ("hello", "hallo"),                  # spellcheck substitution
])
def test_mangled_typing_is_not_typed(want, landed):
    before = obs(elements=[field("")])
    after = obs(text=landed, elements=[field(landed)])
    assert verify(type_step(want), before, after) is False


@pytest.mark.parametrize("want", [
    "teh quikc", "Hello World", "a  b", "namaste 🙏",
    "नमस्ते दुनिया", "100% {done} ~ok ^x +y (z) [w]",
])
def test_exact_typing_passes(want):
    before = obs(elements=[field("")])
    after = obs(text=want, elements=[field(want)])
    assert verify(type_step(want), before, after) is True


def test_append_into_existing_exact_passes():
    before = obs(text="hello ", elements=[field("hello ")])
    after = obs(text="hello world",
                elements=[field("hello world")])
    assert verify(type_step("world"), before, after) is True


def test_preexisting_text_no_change_is_not_evidence():
    same = obs(text="hello", elements=[field("hello")])
    assert verify(type_step("hello"), same, same) is False


def test_spellcheck_underline_alone_still_exact():
    before = obs(elements=[field("")])
    after = obs(text="teh", elements=[
        field("teh"),
        Element("e2", "text", "misspelled: teh", "teh")])
    assert verify(type_step("teh"), before, after) is True


def test_truncated_inventory_unseen_text_unproven():
    before = obs(elements=[field("")])
    after = obs(text="something else entirely",
                elements=[field("something else")],
                truncated=True)
    assert verify(type_step("hello"), before, after) is False


def test_masked_password_exact_length_passes():
    step = RoutineStep("type", "password", text="hunter2x")
    before = obs(elements=[field("", "password")])
    after = obs(elements=[field("••••••••", "password")])
    assert verify(step, before, after) is True
    short = obs(elements=[field("••••", "password")])
    assert verify(step, before, short) is False


# -- executor: editing-key read-back --------------------------------

@pytest.mark.parametrize("key", [
    "ctrl+z", "ctrl+y", "ctrl+shift+z", "ctrl+b", "ctrl+i",
    "ctrl+u", "ctrl+v", "ctrl+x", "backspace", "delete",
    "ctrl+backspace",
])
def test_editing_key_sent_without_change_fails(key):
    same = obs(text="hello", elements=[field("hello")])
    step = RoutineStep("key", key)
    assert verify(step, same, same,
                  f"key {key} sent to the focused window") is False


@pytest.mark.parametrize("key", ["ctrl+z", "ctrl+b", "ctrl+v"])
def test_editing_key_with_change_passes(key):
    before = obs(text="hello", elements=[field("hello")])
    after = obs(text="hell", elements=[field("hell")])
    step = RoutineStep("key", key)
    assert verify(step, before, after,
                  f"key {key} sent") is True


def test_save_dirty_marker_remaining_fails():
    before = obs(title="*notes.txt - Notepad",
                 elements=[field("hello")])
    after = obs(title="*notes.txt - Notepad (modified)",
                elements=[field("hello")])
    step = RoutineStep("key", "ctrl+s")
    assert verify(step, before, after, "key ctrl+s sent") is False


def test_save_dirty_dot_cleared_passes():
    before = obs(title="● notes.txt - Editor",
                 elements=[field("hello")])
    after = obs(title="notes.txt - Editor",
                elements=[field("hello")])
    step = RoutineStep("key", "ctrl+s")
    assert verify(step, before, after, "key ctrl+s sent") is True


def test_save_autosaved_clean_readback_passes():
    same = obs(title="notes.txt - Editor",
               elements=[field("hello"),
                         Element("e2", "text", "Saved", "Saved")])
    step = RoutineStep("key", "ctrl+s")
    assert verify(step, same, same, "key ctrl+s sent") is True


def test_save_no_observable_document_unproven():
    empty = Observation("desktop", "", "", (), "")
    step = RoutineStep("key", "ctrl+s")
    assert verify(step, empty, empty, "key ctrl+s sent") is False


def test_select_all_copy_stay_preparatory():
    same = obs(text="hello", elements=[field("hello")])
    for key in ("ctrl+a", "ctrl+c"):
        assert verify(RoutineStep("key", key), same, same,
                      f"key {key} sent") is True


# -- executor: chat newline is Shift+Enter, never send --------------

class _LegacySurface:
    """No allow_submit_keys param: executor must segment."""

    def __init__(self):
        self.calls = []

    def type_text(self, element, text):
        self.calls.append(("type", text))

    def press_key(self, key):
        self.calls.append(("key", key))
        return f"key {key} sent"


def _act_type(target, text):
    op = object.__new__(HumanOperator)
    op.surface = _LegacySurface()
    op.last_cursor_error = ""
    op._cursor_to = lambda *a, **k: None
    el = field("", target)
    op._resolve = lambda *a, **k: el
    step = RoutineStep("type", target, text=text,
                       allow_submit_keys=True)
    op._act(step, obs(elements=[el]), fuzzy=False)
    return op.surface.calls


def test_chat_multiline_uses_shift_enter_not_send():
    calls = _act_type("message box", "line one\nline two")
    assert ("key", "shift+enter") in calls
    assert ("key", "Enter") not in calls


def test_editor_multiline_uses_enter():
    calls = _act_type("document editor", "line one\nline two")
    assert ("key", "Enter") in calls


def test_unconfirmed_newline_refused():
    op = object.__new__(HumanOperator)
    op.surface = _LegacySurface()
    op.last_cursor_error = ""
    op._cursor_to = lambda *a, **k: None
    el = field("", "message box")
    op._resolve = lambda *a, **k: el
    step = RoutineStep("type", "message box",
                       text="line one\nline two")
    with pytest.raises(RuntimeError):
        op._act(step, obs(elements=[el]), fuzzy=False)
    assert op.surface.calls == []


# -- surfaces: unicode units + browser fill -------------------------

def test_sendinput_units_surrogate_pairs():
    from friday.human.surfaces import utf16_units
    assert utf16_units("a🙏b") == [0x61, 0xD83D, 0xDE4F, 0x62]
    assert utf16_units("नमस्ते") == [ord(c) for c in "नमस्ते"]
    assert all(u <= 0xFFFF for u in utf16_units("🙏🎉"))


def test_browser_fill_exact_no_enter_synthesised():
    from friday.human.surfaces import BrowserSurface

    class Loc:
        first = None

        def __init__(self):
            self.filled = None
            self.clicked = False
            Loc.first = self

        def count(self):
            return 1

        def click(self):
            self.clicked = True

        def fill(self, text):
            self.filled = text

    class Page:
        def __init__(self):
            self.loc = Loc()
            self.keyboard = self

        def locator(self, selector):
            return self.loc

        def type(self, text):  # pragma: no cover - must not run
            raise AssertionError("keyboard typing synthesises keys")

    page = Page()
    surf = BrowserSurface(page=page)
    el = Element("e1", "textbox", "message", "",
                 attrs={"selector": "#msg"})
    surf.type_text(el, "line one\nline two 🙏")
    assert page.loc.filled == "line one\nline two 🙏"


def test_desktop_chords_allow_editing_keys():
    from friday.human.surfaces import DesktopSurface
    for chord in (("ctrl", "b"), ("ctrl", "i"), ("ctrl", "u"),
                  ("ctrl", "end"), ("ctrl", "home"),
                  ("ctrl", "backspace")):
        assert chord in DesktopSurface._CHORDS


# -- dialogs: unsaved changes never blind ---------------------------

def dialog(goal, purpose="close"):
    snap = DialogSnapshot(
        title="Notepad",
        texts=["Do you want to save changes to notes.txt?"],
        buttons=["Save", "Don't Save", "Cancel"])
    return classify_dialog(snap, goal=goal, purpose=purpose)


@pytest.mark.parametrize("goal", [
    "keep my changes but do not save yet",
    "save mat karo, discard bhi mat karo",
    "save nahi karna, cancel karo",
    "save it later, close now",
    "discard mat karo",
    "close notepad",
])
def test_save_dialog_never_blind_discard(goal):
    d = dialog(goal)
    assert not (d.action == "click"
                and d.button in ("don't save", "do not save",
                                 "discard", "save")), (goal, d)


@pytest.mark.parametrize("goal,button", [
    ("close notepad and save", "save"),
    ("save karo phir band karo", "save"),
    ("close without saving", "don't save"),
    ("don't save, just close", "don't save"),
    ("band karo, save mat karo", "don't save"),
])
def test_save_dialog_explicit_choice_honoured(goal, button):
    d = dialog(goal)
    assert d.action == "click" and d.button == button, (goal, d)
