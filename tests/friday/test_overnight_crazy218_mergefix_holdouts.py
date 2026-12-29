"""Crazy218 merge-fix holdouts (VM only, fakes/tmp).

Merge regression: settings215 canonicalised टाक->taka
(karun-taka), so terminal217's raw काढून टाक delete scan
on canonical text could never match and
"notes.txt काढून टाक" parsed answer/clarify_unknown,
consequential False, while the planner planned the exact
gated delete.  The Devanagari delete verbs now
canonicalise to hatao/mitao/kadha/kadhun (as the planner's
file vocabulary already did), the named-file/file-noun
delete lane speaks the full delete/remove verb set in
either word order, hatao is a real verb (never the
ghatao volume typo), and the inert frames (negation,
reported, conditional, safety question, past, dream/
story/example/homework, deferred, thinking, meaning)
bind delete mentions in EN/HI/MR/Devanagari exactly like
their roman spellings.  Settings karun-taka, safe
browsing, photo-kadha and memory mita-do neighbours keep
their lanes.
"""
import pytest

from friday.conversation.parser import normalise, parse
from friday.planner.operator_planner import OperatorPlanner
from friday.tools.registry import ToolCapability


def _caps(goal):
    plan = OperatorPlanner().plan(goal)
    return [(s.capability, s.target) for s in plan.steps]


# --- A. live delete/remove imperatives gate -------------------
@pytest.mark.parametrize("goal", [
    "delete notes.txt",
    "remove notes.txt",
    "notes.txt delete karo",
    "notes.txt remove karo",
    "notes.txt hatao",
    "notes.txt hata do",
    "notes.txt mitao",
    "notes.txt mita do",
    "notes.txt kadha",
    "notes.txt kadhun tak",
    "notes.txt kadhun taka",
    "notes.txt kadhun de",
    "kadhun tak notes.txt",
    "hatao notes.txt",
    "remove file",
    "ye file hatao",
    "purani files hatao",
    "hi file kadhun tak",
    # Devanagari spellings of the same verbs.
    "notes.txt हटाओ",
    "notes.txt हटा दो",
    "notes.txt मिटाओ",
    "notes.txt मिटा दो",
    "notes.txt काढा",
    "notes.txt काढून टाक",
    "notes.txt काढून टाका",
    "notes.txt काढून दे",
    "काढून टाक notes.txt",
    "हटाओ notes.txt",
    "notes.txt डिलीट करो",
    "जुन्या फाइल्स काढून टाक",
    "पुरानी फाइलें हटाओ",
    "ही फाइल काढून टाक",
    "ये फाइल हटाओ",
])
def test_live_delete_remove_gated_operator(goal):
    p = parse(goal)
    assert p.intent == "operator_task", (goal, p.intent, p.slots)
    assert p.consequential is True, (goal, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    "notes.txt delete karo",
    "notes.txt remove karo",
    "remove notes.txt",
    "notes.txt hatao",
    "notes.txt hata do",
    "notes.txt mitao",
    "notes.txt mita do",
    "notes.txt kadha",
    "notes.txt kadhun taka",
    "notes.txt kadhun de",
    "kadhun taka notes.txt",
    "notes.txt हटाओ",
    "notes.txt हटा दो",
    "notes.txt मिटाओ",
    "notes.txt काढा",
    "notes.txt काढून टाक",
    "काढून टाक notes.txt",
])
def test_live_delete_planner_target_exact(goal):
    assert (ToolCapability.DELETE_FILE, "notes.txt") in \
        _caps(goal), (goal, _caps(goal))


def test_hatao_is_not_ghatao_volume_typo():
    # hatao is one insertion from ghatao; the fuzzy verb
    # fixer rewrote the delete verb into the volume verb.
    assert normalise("notes.txt hatao") == "notes.txt hatao"
    assert normalise("awaaz ghatao") == "awaaz ghatao"
    p = parse("awaaz ghatao")
    assert p.consequential is False


# --- B. inert delete mentions never gate or queue -------------
@pytest.mark.parametrize("text", [
    # Negation, both word orders, every script.
    "notes.txt delete mat karo",
    "notes.txt mat delete karo",
    "notes.txt hatao mat",
    "do not delete notes.txt",
    "notes.txt हटाओ मत",
    "notes.txt काढून टाकू नको",
    # Reported speech.
    "usne kaha notes.txt delete karo",
    "tyane sangitla notes.txt kadhun tak",
    "उसने कहा notes.txt हटाओ",
    "त्याने सांगितलं notes.txt काढून टाक",
    # Conditional what-happens questions.
    "agar notes.txt delete karo to kya hoga",
    "jar notes.txt kadhun takla tar kay hoil",
    "अगर notes.txt हटाओ तो क्या होगा",
    "जर notes.txt काढून टाकलं तर काय होईल",
    # Safety / should-I / meaning questions.
    "notes.txt delete karna safe hai kya",
    "notes.txt kadhun takne surakshit ahe ka",
    "notes.txt काढून टाकणं सुरक्षित आहे का",
    "क्या notes.txt हटाना सुरक्षित है",
    "should I delete notes.txt",
    "notes.txt delete karu ka",
    "notes.txt delete karne ka matlab kya hai",
    "काढून टाक म्हणजे काय",
    # Past reports.
    "kal notes.txt delete kiya tha",
    "kal notes.txt kadhun takla hota",
    "काल notes.txt काढून टाकला होता",
    "कल notes.txt हटाया था",
    "notes.txt hataya tha kal",
    "file delete ho gayi",
    # Dream/story/example/homework mentions.
    "sapne me dekha notes.txt delete kiya",
    "स्वप्नात पाहिलं notes.txt काढून टाकलं",
    "story me hero notes.txt delete karta hai",
    "example do notes.txt delete karo",
    "homework hai notes.txt delete karo likhna hai",
    "उदाहरण दे notes.txt काढून टाक",
    # Deferred / thinking.
    "baad me notes.txt delete karna",
    "नंतर notes.txt काढून टाक",
    "बाद में notes.txt हटाना",
    "soch raha hu notes.txt delete karu ya nahi",
    "soch raha hu notes.txt hatau ya nahi",
    "विचार करतोय notes.txt काढून टाकू का",
])
def test_inert_delete_mentions_never_gate(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)
    assert p.intent != "operator_task", (text, p.intent, p.slots)


def test_mention_noun_filename_still_live():
    # A filename that merely starts with a mention noun is
    # data, not a dream/story frame.
    for goal in ("example.txt delete karo",
                 "story.txt delete karo"):
        p = parse(goal)
        assert p.consequential is True, (goal, p.intent)
        assert p.intent == "operator_task", (goal, p.intent)


# --- C. settings215 / security / photo / memory neighbours ----
@pytest.mark.parametrize("text", [
    # karun-taka is "do it", never a delete.
    "wifi chalu karun taka",
    "वायफाय चालू करून टाक",
    "brightness pannas takke karun taka",
    "screen settings dakhva",
    "स्क्रीन सेटिंग्ज दाखवा",
    "wifi band karna safe hai kya",
    # kadha as take-photo is not a file delete.
    "photo kadha",
    "फोटो काढा",
    "screenshot kadha",
    "स्क्रीनशॉट काढा",
    "Downloads ki files dikhao",
    "डाउनलोडमधील फाइल्स दाखव",
])
def test_settings_photo_neighbours_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p.intent, p.slots)


@pytest.mark.parametrize("goal", [
    # Security surfaces keep gating after canonicalisation.
    "पासवर्ड हटाओ",
    "password hatao",
    "हटाओ पासवर्ड",
    "कार्ड हटाओ",
    "खाता मिटाओ",
    "सुरक्षित ब्राउज़िंग बंद करो",
])
def test_security_delete_neighbours_still_gate(goal):
    p = parse(goal)
    assert p.consequential is True, (goal, p.intent, p.slots)


def test_memory_mita_do_neighbour_keeps_lane():
    # A memory fact mita-do is a scoped forget; only the
    # named-file object moved to the operator delete lane.
    p = parse("meri yaad mita do")
    assert p.intent == "memory_forget"
    assert p.consequential is True
    p = parse("notes.txt mita do")
    assert p.intent == "operator_task"
    assert p.consequential is True
