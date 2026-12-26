"""fix98: merge-interaction arithmetic gate + settings_toggle
surface + confined file mutation + terminal read-only listing
+ legacy planner wiring truth.

Base defects: the audit arithmetic gate's hand-copied vocabulary
had no Marathi number/operator words, so pure-Marathi
arithmetic the grammar owns ("Daha gunile daha") never reached
it; settings toggles, file mutation and terminal listing were
honest no-plans (no read-back surface, no verified file step,
no generated listing)."""
from __future__ import annotations

import os

import pytest

from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def steps(text):
    p = plan(text)
    assert p is not None, text
    assert len(p.steps) >= 1, text
    return p.steps


# -- arithmetic gate mechanism ------------------------------------

def test_gate_vocabulary_derived_from_grammar():
    # Mechanism, not a phrase list: every word the verbal
    # grammar can consume must gate arithmetic, by derivation.
    from friday.conversation.parser import (
        _ARITH_GATE_WORDS, _arith_gate_words)
    from friday.human import arithmetic
    from friday.human.arithmetic import vocabulary
    assert vocabulary() <= _arith_gate_words()
    # Derivation, not a count pin (fileops55): the old
    # 267/413 counts drifted to 464/610 as grammar tables
    # grew, and bumping numbers would re-arm the same silent
    # drift. The gate must be exactly legacy UNION derived
    # vocabulary, and vocabulary must cover every word table
    # the arithmetic module can consume (semantic month/unit
    # tables included).
    assert _arith_gate_words() == \
        _ARITH_GATE_WORDS | vocabulary()
    for name in ("_WORD_NUM", "_SCALE", "_DEVANAGARI",
                 "_MONTHS", "_AMT_WORDS", "_SCALE_WORDS",
                 "_UNITS", "_FRACTION_DENOMS"):
        tokens = {tok for word in getattr(arithmetic, name)
                  for tok in str(word).split()}
        assert tokens <= vocabulary(), (name, tokens)
    for name in ("_ADD_WORDS", "_SUB_WORDS", "_MUL_WORDS",
                 "_DIV_WORDS", "_PERCENT_WORDS",
                 "_POSTFIX_WORDS", "_ROOT_WORDS",
                 "_POSSESSIVE_WORDS", "_STRUCTURAL_WORDS",
                 "_FRACTION_WORDS"):
        assert set(getattr(arithmetic, name)) <= vocabulary()
    # The merge-interaction casualties specifically:
    for word in ("daha", "gunile", "saha", "nimma", "baara",
                 "adhik", "satara", "vaja"):
        assert word in _arith_gate_words()


@pytest.mark.parametrize("text,expected", [
    ("Aath gunile nav kiti?", 72.0),
    ("Veess cha nimma kiti?", 10.0),
    ("Pandhra adhik saha kiti?", 21.0),
    ("Daha gunile daha", 100.0),
    ("Saha cha nimma kiti?", 3.0),
])
def test_marathi_arithmetic_reaches_grammar(text, expected):
    p = parse(text)
    assert p.slots.get("answer_intent") == "arithmetic", (
        text, p.intent, p.slots)
    assert p.slots.get("result") == expected


# -- settings toggle surface (fake UIA) ----------------------------

class FakeControl:
    def __init__(self, state, *, flips=True):
        self.state = state
        self.flips = flips
        self.clicks = 0

    def read_state(self):
        return self.state

    def click(self):
        self.clicks += 1
        if self.flips and isinstance(self.state, bool):
            self.state = not self.state


def run_toggle(name, desired, control):
    from friday.human.os_actions import run_settings_toggle
    opened = []
    out = run_settings_toggle(
        name, desired, open_page=opened.append,
        find_control=lambda spec: control,
        attempts=3, sleep=lambda s: None)
    return out, opened


def test_toggle_already_correct_no_click():
    control = FakeControl(False)
    out, opened = run_toggle("wifi", False, control)
    assert control.clicks == 0
    assert out == (
        "evidence: settings toggle wifi=off read-back verified "
        "(already set, no click)")
    assert opened == ["ms-settings:network-wifi"]


def test_toggle_mismatch_clicks_once_and_verifies():
    control = FakeControl(True)
    out, _ = run_toggle("wifi", False, control)
    assert control.clicks == 1
    assert out == (
        "evidence: settings toggle wifi=off read-back verified "
        "(clicked once)")


def test_toggle_indeterminate_refuses_click():
    from friday.human.os_actions import SettingsToggleError
    control = FakeControl(None)
    with pytest.raises(SettingsToggleError):
        run_toggle("bluetooth", True, control)
    assert control.clicks == 0


def test_toggle_click_not_taking_fails_honestly():
    from friday.human.os_actions import SettingsToggleError
    control = FakeControl(True, flips=False)
    with pytest.raises(SettingsToggleError):
        run_toggle("wifi", False, control)
    assert control.clicks == 1  # never blind re-click


def test_toggle_unknown_never_opens_page():
    from friday.human.os_actions import (
        SettingsToggleError, run_settings_toggle)
    opened = []
    with pytest.raises(SettingsToggleError):
        run_settings_toggle(
            "camera", True, open_page=opened.append,
            find_control=lambda spec: FakeControl(False))
    assert opened == []


def test_toggle_pages_are_allowlisted():
    from friday.human.os_actions import SETTINGS_TOGGLES
    from friday.windows.app_launch import protocol_allowed
    from friday.windows.shell import SETTINGS_PAGES
    assert sorted(SETTINGS_TOGGLES) == [
        "airplane_mode", "bluetooth", "dark_mode",
        "do_not_disturb", "night_light", "wifi"]
    for spec in SETTINGS_TOGGLES.values():
        assert spec.page in SETTINGS_PAGES.values(), spec
        assert protocol_allowed(spec.page) is True, spec


@pytest.mark.parametrize("text,name,want", [
    ("Night light band kar", "night_light", "off"),
    ("Flight mode on karo", "airplane_mode", "on"),
    ("Disable bluetooth", "bluetooth", "off"),
    ("Wi-Fi chalu kar", "wifi", "on"),
])
def test_settings_toggle_planner_forms(text, name, want):
    ss = steps(text)
    assert [(s.action, s.target, s.text) for s in ss] == [
        ("settings_toggle", name, want)]


def test_settings_toggle_compound_and_negation():
    ss = steps("Wifi off karo ani dark mode on karo")
    assert [(s.action, s.target) for s in ss
            if s.action == "settings_toggle"] == [
        ("settings_toggle", "wifi"),
        ("settings_toggle", "dark_mode")]
    assert plan("Do not turn wifi off") is None
    assert plan("How to turn wifi off") is None


def test_settings_toggle_verify_strict():
    from friday.human.executor import HumanOperator
    from friday.human.perception import Observation
    from friday.human.routines import RoutineStep
    step = RoutineStep("settings_toggle", "wifi", text="off")
    obs = Observation("fake")
    assert HumanOperator._verify(
        step, obs, obs,
        "evidence: settings toggle wifi=off read-back "
        "verified (clicked once)") == (
        True,
        "evidence: settings toggle wifi=off read-back verified "
        "(clicked once)")
    for bad in (
            "evidence: settings toggle wifi=on read-back "
            "verified (clicked once)",
            "clicked the wifi toggle",
            "evidence: settings toggle bluetooth=off "
            "read-back verified (clicked once)"):
        ok, _ = HumanOperator._verify(step, obs, obs, bad)
        assert ok is False, bad


# -- file mutation (fake home) -------------------------------------

@pytest.fixture()
def home(tmp_path):
    for name in ("Desktop", "Documents", "Downloads",
                 "Pictures", "Music", "Videos"):
        (tmp_path / name).mkdir()
    return tmp_path


def mutate(op, source="", dest="", **kw):
    from friday.human.file_mutation import mutate_file
    return mutate_file(op, source, dest, **kw)


def test_mkdir_and_already_exists(home):
    out = mutate("mkdir", dest="Desktop/Projects", home=home)
    assert (home / "Desktop" / "Projects").is_dir()
    assert out == "evidence: file mkdir ~/Desktop/Projects verified"
    out = mutate("mkdir", dest="Desktop/Projects", home=home)
    assert out == (
        "evidence: file mkdir ~/Desktop/Projects verified "
        "(folder already exists)")


def test_rename_bare_unique_and_copy_move(home):
    (home / "Documents" / "a.txt").write_text("hello", encoding="utf-8")
    out = mutate("rename", "a.txt", "b.txt", home=home)
    assert (home / "Documents" / "b.txt").read_text(encoding="utf-8") == "hello"
    assert not (home / "Documents" / "a.txt").exists()
    assert out == (
        "evidence: file rename ~/Documents/a.txt -> "
        "~/Documents/b.txt verified (sha256 2cf24dba5fb0)")
    mutate("copy", "b.txt", "Downloads", home=home)
    assert (home / "Downloads" / "b.txt").read_text(encoding="utf-8") == "hello"
    assert (home / "Documents" / "b.txt").exists()
    mutate("move", "Documents/b.txt", "Desktop", home=home)
    assert (home / "Desktop" / "b.txt").exists()
    # Ambiguous now (Downloads + Desktop): bare move refuses.
    from friday.human.file_mutation import FileMutationError
    with pytest.raises(FileMutationError):
        mutate("move", "b.txt", "Pictures", home=home)


def test_no_overwrite_ever(home):
    from friday.human.file_mutation import FileMutationError
    (home / "Documents" / "a.txt").write_text("one", encoding="utf-8")
    (home / "Documents" / "b.txt").write_text("two", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate("rename", "a.txt", "b.txt", home=home)
    assert (home / "Documents" / "b.txt").read_text(encoding="utf-8") == "two"
    (home / "Downloads" / "a.txt").write_text("three", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate("copy", "Documents/a.txt", "Downloads",
               home=home)


def test_confinement_and_secret_names(home, tmp_path):
    from friday.human.file_mutation import FileMutationError
    outside = tmp_path.parent / "outside_fix98.txt"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate("copy", str(outside), "Documents", home=home)
    (home / "Documents" / ".env").write_text("SECRET=1", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate("copy", ".env", "Downloads", home=home)
    # Symlinked parent escaping home is an escape.
    link = home / "Documents" / "escape"
    try:
        link.symlink_to(tmp_path.parent, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(FileMutationError):
        mutate("mkdir", dest="Documents/escape/NewFolder",
               home=home)
    with pytest.raises(FileMutationError):
        mutate("delete", "Documents", home=home,
               confirmed=True, recycle=lambda p: None)


def test_delete_confirm_and_recycle(home):
    from friday.human.file_mutation import FileMutationError
    target = home / "Documents" / "temp.txt"
    target.write_text("junk", encoding="utf-8")
    recycled = []
    with pytest.raises(FileMutationError):
        mutate("delete", "temp.txt", home=home,
               recycle=lambda p: recycled.append(p))
    assert target.exists() and not recycled
    out = mutate(
        "delete", "temp.txt", home=home, confirmed=True,
        recycle=lambda p: (recycled.append(p), p.unlink()))
    assert not target.exists()
    assert out == (
        "evidence: file delete ~/Documents/temp.txt "
        "recycled verified")


def test_delete_recycle_failure_leaves_file(home):
    from friday.human.file_mutation import FileMutationError
    target = home / "Documents" / "temp.txt"
    target.write_text("junk", encoding="utf-8")

    def broken(path):
        raise FileMutationError("recycle refused")

    with pytest.raises(FileMutationError):
        mutate("delete", "temp.txt", home=home,
               confirmed=True, recycle=broken)
    assert target.exists()


def test_executable_rename_refused(home):
    from friday.human.file_mutation import FileMutationError
    (home / "Documents" / "a.txt").write_text("x", encoding="utf-8")
    with pytest.raises(FileMutationError):
        mutate("rename", "a.txt", "a.exe", home=home)


def test_file_verify_strict():
    from friday.human.executor import HumanOperator
    from friday.human.perception import Observation
    from friday.human.routines import RoutineStep
    obs = Observation("fake")
    step = RoutineStep("delete_file", "temp.txt")
    ok, _ = HumanOperator._verify(
        step, obs, obs,
        "evidence: file delete ~/Documents/temp.txt "
        "recycled verified")
    assert ok is True
    ok, _ = HumanOperator._verify(
        step, obs, obs,
        "evidence: file delete ~/Documents/temp.txt verified")
    assert ok is False  # no recycle proof
    step = RoutineStep("rename_file", "a.txt", text="b.txt")
    ok, _ = HumanOperator._verify(
        step, obs, obs,
        "evidence: file rename ~/Documents/a.txt -> "
        "~/Documents/c.txt verified (sha256 abc)")
    assert ok is False  # wrong destination name


def test_delete_step_gate_needs_approval(tmp_path):
    # Executor dispatch of delete_file without exact approval
    # must stop at the gate; the surface is never called.
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStep, RoutineStore
    from friday.profile import Profile, ProfileGate

    class Surface:
        name = "desktop"
        calls = []

        def observe(self):
            from friday.human.perception import Observation
            return Observation("desktop")

        def file_mutate(self, *args):
            self.calls.append(args)
            return ("evidence: file delete temp.txt "
                    "recycled verified")

    surface = Surface()
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    op = HumanOperator(surface, ProfileGate(profile),
                       routines=RoutineStore(tmp_path),
                       pace_seconds=0, sleeper=lambda s: None)
    result = op.run("Delete temp.txt", "files",
                    [RoutineStep("delete_file", "temp.txt")])
    assert result.ok is False
    assert surface.calls == []
    result = op.run("Delete temp.txt", "files",
                    [RoutineStep("delete_file", "temp.txt")],
                    preapproved=True)
    assert result.ok is True
    assert len(surface.calls) == 1
    assert surface.calls[0][0] == "delete"


# -- terminal read-only listing ------------------------------------

def test_terminal_command_generated_and_quoted(home):
    from friday.human.os_actions import (
        terminal_listing_command)
    command, marker, display = terminal_listing_command(
        "Documents", home=home)
    assert command == (
        "try { Get-ChildItem -LiteralPath '"
        + str(home / "Documents")
        + "' -Name -ErrorAction Stop; Write-Output "
          "'JARVIS_LIST_OK Documents' } catch { Write-Output "
          "'JARVIS_LIST_FAILED' }")
    assert marker == "JARVIS_LIST_OK Documents"
    assert display == "Documents"
    tricky = home / "O'Brien Docs"
    tricky.mkdir()
    command, marker, display = terminal_listing_command(
        str(tricky), home=home)
    # Quote doubled, inert, in both path and marker.
    assert command == (
        "try { Get-ChildItem -LiteralPath '"
        + str(home).replace("'", "''")
        + os.sep + "O''Brien Docs' -Name -ErrorAction Stop; "
          "Write-Output 'JARVIS_LIST_OK O''Brien Docs' } "
          "catch { Write-Output 'JARVIS_LIST_FAILED' }")
    assert marker == "JARVIS_LIST_OK O'Brien Docs"
    assert display == "O'Brien Docs"


def test_terminal_command_refuses_outside(home):
    from friday.human.os_actions import (
        terminal_listing_command)
    for bad in ("C:\\Windows\\System32", "\\\\server\\share",
                "../etc", "Documents; Remove-Item x"):
        with pytest.raises(ValueError):
            terminal_listing_command(bad, home=home)


def test_terminal_listing_planner_neighbours():
    ss = steps("List files in Downloads")
    assert [(s.action, s.target) for s in ss] == [
        ("open", "powershell"), ("wait", "1.0"), ("type", ""),
        ("key", "enter"), ("wait", "0.8"), ("read", "")]
    assert ss[2].text == (
        "try { Get-ChildItem -LiteralPath (Join-Path $HOME "
        "'Downloads') -Name -ErrorAction Stop; Write-Output "
        "'JARVIS_LIST_OK Downloads' } catch { Write-Output "
        "'JARVIS_LIST_FAILED' }")
    # Dictated shell still plans nothing here.
    assert plan("Open terminal and run rm -rf Documents") is None


# -- model-step validation -----------------------------------------

def test_model_steps_validated():
    from friday.brain.planner import GoalPlanner
    parse_steps = GoalPlanner._parse
    good, _ = parse_steps(
        '{"steps": [{"action": "settings_toggle", '
        '"target": "wifi", "text": "off"}, '
        '{"action": "rename_file", "target": "a.txt", '
        '"text": "b.txt"}]}')
    assert [(s.action, s.target, s.text) for s in good] == [
        ("settings_toggle", "wifi", "off"),
        ("rename_file", "a.txt", "b.txt")]
    bad, _ = parse_steps(
        '{"steps": [{"action": "settings_toggle", '
        '"target": "camera", "text": "off"}, '
        '{"action": "settings_toggle", "target": "wifi", '
        '"text": "maybe"}, '
        '{"action": "delete_file", "target": "../secret"}]}')
    assert bad == []


# -- legacy planner wiring truth -----------------------------------

def test_legacy_planner_trio_wired_not_dead():
    # goal_parser + query_extractor run in OperatorPlanner's
    # no-model fallback; llm_decomposer is constructed when a
    # model router is supplied. Live legacy lane, documented.
    from friday.planner.operator_planner import OperatorPlanner
    planner = OperatorPlanner()
    assert planner._llm_decomposer is None
    plan_obj = planner.plan(
        "research best gaming laptop and make a spreadsheet")
    # Extracted query first, then the fixed legacy lane shape.
    assert [(s.capability.value, s.target)
            for s in plan_obj.steps] == [
        ("search_web", "best gaming laptop"),
        ("extract_web_content", "results"),
        ("generate_text",
         "research best gaming laptop and make a spreadsheet"),
        ("create_file",
         "research best gaming laptop and make a spreadsheet"),
        ("verify_goal",
         "research best gaming laptop and make a spreadsheet")]
    with_router = OperatorPlanner(model_router=object())
    assert type(with_router._llm_decomposer).__name__ == \
        "LLMDecomposer"
