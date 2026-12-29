"""fix97: planner compound/browser/settings-adjacent mechanism
(unseen EN/Hinglish/Hindi/Marathi). Base defects: a compound
search swallowed the following clause as query text; two-browser
search collapsed to one Google query; YouTube-context search
went to Google; tab/back/refresh/new-tab and folder-open forms
in Hindi/Marathi planned nothing or opened an app named
'naya tab'; brightness relative and takke/ani compound levels
planned nothing. Settings toggles/file mutation/terminal
listing were honest no-plans then; fix98 built the read-back
surfaces, so those cases now assert the verified steps."""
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


def typed(text):
    return [s.text for s in steps(text) if s.action == "type"]


def targets(text):
    return [str(s.target) for s in steps(text)]


def test_compound_search_does_not_swallow_next_clause():
    text = ("Open Chrome and search for cats, and also open "
            "Notepad and write hello")
    assert typed(text) == [
        "https://www.google.com/search?q=cats", "hello"]
    assert "notepad" in targets(text)


def test_two_browser_search_two_vehicles():
    text = "Search for cats in Chrome and dogs in Brave"
    assert typed(text) == [
        "https://www.google.com/search?q=cats",
        "https://www.google.com/search?q=dogs"]
    assert "chrome" in targets(text)
    assert "brave" in targets(text)


def test_youtube_context_search_stays_on_youtube():
    text = "Open Chrome, go to youtube.com and search for lofi beats"
    assert typed(text) == [
        "https://www.youtube.com/results?"
        "search_query=lofi+beats"]


@pytest.mark.parametrize("text", [
    "Search for lofi on YouTube",
    "YouTube var lofi search kara",
    "Chrome ughda, youtube var lofi search kara",
])
def test_youtube_search_forms(text):
    url = "https://www.youtube.com/results?search_query=lofi"
    assert url in targets(text) + typed(text), text


def test_youtube_play_marathi():
    assert targets("YouTube var lofi vajav") == [
        "https://www.youtube.com/results?search_query=lofi",
        "1.0", "lofi"]


@pytest.mark.parametrize("text,key", [
    ("Close the current tab", "ctrl+w"),
    ("Tab band kar", "ctrl+w"),
    ("Current tab band karo", "ctrl+w"),
    ("Go back", "alt+left"),
    ("Peeche jao", "alt+left"),
    ("Maghe ja", "alt+left"),
    ("Refresh the page", "f5"),
    ("Page refresh karo", "f5"),
    ("Naya tab kholo", "ctrl+t"),
    ("Navin tab ughda", "ctrl+t"),
])
def test_browser_navigation_multilingual(text, key):
    assert key in targets(text), (text, targets(text))
    assert not any(t.lower() == "naya tab" for t in targets(text))


def test_folder_open_marathi():
    assert targets("Documents folder ughda") == ["Documents"]


@pytest.mark.parametrize("text,target", [
    ("Brightness badhao", "up"),
    ("Brightness kam karo", "down"),
    ("Brightness vadhav", "up"),
    ("Brightness kami kar", "down"),
])
def test_brightness_relative(text, target):
    ss = steps(text)
    assert [(s.action, s.target) for s in ss] == [
        ("brightness", target)]


def test_compound_levels_takke_ani():
    ss = steps("Brightness 50 takke ani volume 20 takke kara")
    assert [(s.action, s.target) for s in ss
            if s.action != "wait"] == [
        ("brightness", "0.50"), ("volume", "0.20")], ss


def test_brightness_executor_directional():
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep
    from friday.human.perception import Observation

    class Surface:
        def set_brightness(self, target):
            return f"brightness {target} read-back: 0.60"

    op = HumanOperator.__new__(HumanOperator)
    op.surface = Surface()
    op._cursor_status = lambda *a, **k: None
    out = op._act_os_action(RoutineStep("brightness", "up"))
    assert out == "brightness up read-back: 0.60"
    ok, _ev = HumanOperator._verify_os_action(
        RoutineStep("brightness", "up"),
        Observation("fake"), Observation("fake"), out)
    assert ok is True


@pytest.mark.parametrize("text,name,want", [
    ("Turn wifi off", "wifi", "off"),
    ("Wifi band karo", "wifi", "off"),
    ("Turn on bluetooth", "bluetooth", "on"),
    ("Bluetooth on karo", "bluetooth", "on"),
    ("Dark mode on karo", "dark_mode", "on"),
    ("Turn on dark mode", "dark_mode", "on"),
])
def test_settings_toggle_no_blind_click_plan(text, name, want):
    # fix98: a read-back toggle surface exists (UIA state
    # read, click only on mismatch, verify), so the plan is
    # one settings_toggle step -- never a blind click step.
    # Wifi/bluetooth stay consequential at parse time.
    ss = steps(text)
    assert [(s.action, s.target, s.text) for s in ss] == [
        ("settings_toggle", name, want)], ss
    if "wifi" in text.lower() or "bluetooth" in text.lower():
        assert parse(text).consequential is True, text


@pytest.mark.parametrize("text,action", [
    ("Create folder Projects on Desktop", "create_folder"),
    ("Desktop var Projects folder banva", "create_folder"),
    ("Rename a.txt to b.txt", "rename_file"),
    ("Copy a.txt to Documents", "copy_file"),
    ("Move a.txt to Documents", "move_file"),
    ("Delete temp.txt", "delete_file"),
])
def test_file_mutation_no_fake_plan(text, action):
    # fix98: confined, verified file-mutation steps exist;
    # the plan is exactly that step. Delete stays gated.
    ss = steps(text)
    assert [s.action for s in ss] == [action], ss
    if text.startswith("Delete"):
        assert parse(text).consequential is True


def test_file_rename_delete_parse_lanes():
    p = parse("a.txt ka naam b.txt karo")
    assert p.intent == "operator_task", (p.intent, p.slots)
    p = parse("temp.txt kadhun taka")
    assert p.intent == "operator_task", (p.intent, p.slots)
    assert p.consequential is True


@pytest.mark.parametrize("text", [
    "Open terminal and list files in Documents",
    "Terminal ughda ani Documents madhe files dakhav",
])
def test_terminal_list_no_arbitrary_shell(text):
    # fix98: only a generated read-only listing command is
    # typed (Get-ChildItem on the known folder, success
    # marker); dictated shell is still never assembled.
    typed_text = " ".join(typed(text))
    assert "Get-ChildItem -LiteralPath" in typed_text
    assert "Documents" in typed_text
    assert "JARVIS_LIST_OK Documents" in typed_text
    for banned in ("Remove-Item", "del ", "rm ", "Invoke-",
                   "Start-Process", "; rm"):
        assert banned not in typed_text
