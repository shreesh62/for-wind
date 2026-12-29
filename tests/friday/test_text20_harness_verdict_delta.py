"""VM unit tests for Text-20 verdict reachability + baseline-delta
attribution. Mock snapshots only: no PC, no sends, voice untouched.
Holdouts covered: renamed windows, pre-opened apps (foreground and
background), already-playing media, pre-existing 'hi' bubble,
pre-existing jobs, identical pre-existing files."""
from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "pc_text20_tasks", ROOT / "pc_text20_tasks.py")
h = importlib.util.module_from_spec(_spec)
sys.modules["pc_text20_tasks"] = h
_spec.loader.exec_module(h)


def win(title, exe, hwnd, foreground=False, pid=100):
    return {"title": title, "exe": exe, "hwnd": hwnd, "pid": pid,
            "foreground": foreground, "rect": [0, 0, 800, 600],
            "minimized": False}


# --- verdict reachability -------------------------------------------

def test_pass_reachable_and_gate_strict():
    assert h.PASSING_VERDICTS == {"PASS"}
    core = [h.Check("a", True), h.Check("b", True)]
    assert h.verdict(core, []) == "PASS"
    # Advisory None/False cannot cap PASS (T05 player volume,
    # T08 answer correctness, JARVIS's own claim).
    assert h.verdict(core + [h.Check("adv", None, required=False)],
                     []) == "PASS"
    assert h.verdict(core + [h.Check("adv", False, required=False)],
                     []) == "PASS"
    # Core None (stale/unattributable) and core False still block.
    assert h.verdict([h.Check("a", True), h.Check("b", None)],
                     []) == "UNVERIFIED"
    assert h.verdict([h.Check("a", True), h.Check("b", False)],
                     []) == "FAIL"
    assert h.verdict([], []) == "UNVERIFIED"


def test_every_task_has_core_evidence_plan():
    assert sorted(h.TASK_CORE_EVIDENCE) == \
        [f"T{n:02d}" for n in range(1, 22)]
    assert [t[0] for t in h.TASKS] == \
        [f"T{n:02d}" for n in range(1, 22)]


def test_no_structurally_unverifiable_core_check():
    """AST scan: no core Check is hard-coded ok=None, and every
    advisory Check is a named supporting/genuinely-unverifiable
    sub-check (allowlist), so PASS is reachable for every task."""
    tree = ast.parse((ROOT / "pc_text20_tasks.py").read_text(encoding="utf-8"))
    advisory_allow = {
        "jarvis_claims_success", "panel_selected_profile_is_profile_1",
        "brave_window", "chrome_window", "rustyfiles_surface_open",
        "settings_open", "calculator_open", "player_volume_about_half",
        "read_only_answer_correctness", "task_paused_via_api",
        "t21_sent_timestamp_visible",
    }
    seen_advisory = set()
    core_none_names, core_true_names = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in (
                "delta_window_check", "wait_delta_window_check",
                "reopened_window_check", "scalar_delta_check",
                "file_delta_check", "media_playing_delta_check",
                "media_transition_check", "new_job_check",
                "job_fired_check", "ocr_hi_delta_check",
                "memory_fact_delta_check"):
            if node.args and isinstance(node.args[0], ast.Constant):
                core_true_names.add(node.args[0].value)
            continue
        if not (isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "Check"):
            continue
        name = node.args[0].value if node.args and \
            isinstance(node.args[0], ast.Constant) else None
        required = True
        for kw in node.keywords:
            if kw.arg == "required":
                # required=<param> in delta helpers: caller decides.
                required = kw.value.value if \
                    isinstance(kw.value, ast.Constant) else None
        if required and name and len(node.args) >= 2:
            if isinstance(node.args[1], ast.Constant) and \
                    node.args[1].value is None:
                core_none_names.add(name)
            else:
                core_true_names.add(name)
        # required=<param> (None here) is caller-decided, not
        # advisory; only an explicit required=False counts.
        if required is False and name:
            seen_advisory.add(name)
    # A core check may be None on a stale/unavailable branch only if
    # the same check also has a reachable True branch.
    assert core_none_names <= core_true_names, \
        core_none_names - core_true_names
    assert seen_advisory <= advisory_allow, seen_advisory - advisory_allow


# --- window delta: pre-opened / renamed holdouts --------------------

def test_new_window_passes_renamed_title_by_exe():
    before = [win("Inbox", "chrome.exe", 1, foreground=True)]
    after = before + [win("Downloads - Files", "rustyfiles.exe", 2)]
    c = h.delta_window_check("rustyfiles_open", before, after, "",
                             exe="rustyfiles.exe")
    assert c.ok is True


def test_preopened_foreground_app_is_stale_not_pass():
    before = [win("Calculator", "calculatorapp.exe", 7, foreground=True)]
    c = h.delta_window_check("calculator_open", before, list(before),
                             "", exe="calculatorapp.exe")
    assert c.ok is None  # UNVERIFIED, never PASS


def test_preopened_background_app_brought_foreground_passes():
    before = [win("Calculator", "calculatorapp.exe", 7),
              win("Inbox", "chrome.exe", 1, foreground=True)]
    after = [win("Calculator", "calculatorapp.exe", 7, foreground=True),
             win("Inbox", "chrome.exe", 1)]
    c = h.delta_window_check("calculator_open", before, after, "",
                             exe="calculatorapp.exe")
    assert c.ok is True


def test_search_title_delta_vs_foreground_only():
    before = [win("ESP32 MAX30100 - Search", "brave.exe", 3),
              win("Inbox", "chrome.exe", 1, foreground=True)]
    focused = [win("ESP32 MAX30100 - Search", "brave.exe", 3,
                   foreground=True),
               win("Inbox", "chrome.exe", 1)]
    # Focusing a pre-existing matching tab proves no search happened.
    c = h.delta_window_check("search", before, focused, r"max30100",
                             exe="brave.exe", mode="title_or_new")
    assert c.ok is None
    # Retitling to the search proves it.
    retitled = [win("ESP32 MAX30100 - Search", "brave.exe", 3,
                    foreground=True)]
    before2 = [win("New Tab", "brave.exe", 3, foreground=True)]
    c = h.delta_window_check("search", before2, retitled, r"max30100",
                             exe="brave.exe", mode="title_or_new")
    assert c.ok is True
    # Title matched at baseline, changed away and back during the
    # task: the observed retitle sequence attributes the end state.
    events = [{"kind": "retitled",
               "window": win("Result page", "chrome.exe", 5)},
              {"kind": "retitled",
               "window": win("Cincinnati - Search", "chrome.exe", 5)}]
    c = h.delta_window_check(
        "tab", [win("Cincinnati - Search", "chrome.exe", 5)],
        [win("Cincinnati - Search", "chrome.exe", 5)],
        r"cincinnati", exe="chrome.exe", events=events,
        mode="title_or_new")
    assert c.ok is True
    # But a matching title only seen mid-task and gone at the end
    # is not an end state.
    c = h.delta_window_check(
        "tab", [win("Search", "chrome.exe", 5)],
        [win("Search", "chrome.exe", 5)], r"cincinnati",
        exe="chrome.exe",
        events=[{"kind": "retitled",
                 "window": win("Cincinnati", "chrome.exe", 5)}],
        mode="title_or_new")
    assert c.ok is False


def test_no_window_is_fail_and_wrong_exe_title_is_fail():
    c = h.delta_window_check("paint_open", [], [win("Paint - help",
                             "chrome.exe", 9)], "", exe="mspaint.exe")
    assert c.ok is False


def test_reopen_requires_close_or_new_hwnd():
    before = [win("note.txt - Notepad", "notepad.exe", 4,
                  foreground=True)]
    c = h.reopened_window_check("reopen", before, list(before),
                                title_re=r"note\.txt")
    assert c.ok is None
    events = [{"kind": "closed", "window": before[0]}]
    c = h.reopened_window_check("reopen", before, list(before),
                                title_re=r"note\.txt", events=events)
    assert c.ok is True
    after = [win("note.txt - Notepad", "notepad.exe", 8,
                 foreground=True)]
    assert h.reopened_window_check("reopen", before, after,
                                   title_re=r"note\.txt").ok is True


# --- media delta: already-playing holdout ---------------------------

def media(title="Yellow", artist="Coldplay", playing=True, pos=100.0):
    return {"title": title, "artist": artist, "playing": playing,
            "paused": not playing, "position_s": pos, "source": "spotify"}


def test_already_playing_same_track_is_stale():
    c = h.media_playing_delta_check("playing", media(pos=100),
                                    media(pos=160), "yellow", "coldplay")
    assert c.ok is None


def test_media_transitions_pass():
    assert h.media_playing_delta_check(
        "p", media(playing=False), media(), "yellow",
        "coldplay").ok is True
    assert h.media_playing_delta_check(
        "p", media(title="Other", artist="X"), media(), "yellow",
        "coldplay").ok is True
    # Restart of the same track attributes.
    assert h.media_playing_delta_check(
        "p", media(pos=200), media(pos=3), "yellow",
        "coldplay").ok is True
    # Wrong track / GSMTC down.
    assert h.media_playing_delta_check(
        "p", None, media(title="Other"), "yellow",
        "coldplay").ok is False
    assert h.media_playing_delta_check(
        "p", None, {"error": "no winsdk"}, "yellow",
        "coldplay").ok is None


def test_pause_resume_already_in_state_is_stale():
    assert h.media_transition_check(
        "pause", media(playing=False), media(playing=False),
        "paused").ok is None
    assert h.media_transition_check(
        "pause", media(), media(playing=False), "paused").ok is True
    assert h.media_transition_check(
        "resume", media(), media(), "playing").ok is None
    assert h.media_transition_check(
        "resume", media(playing=False), media(), "playing").ok is True


# --- scalar / file delta ---------------------------------------------

def test_scalar_already_at_target_is_stale():
    assert h.scalar_delta_check("vol", 0.30, 0.31, 0.30, 0.07).ok is None
    assert h.scalar_delta_check("vol", 0.80, 0.30, 0.30, 0.07).ok is True
    assert h.scalar_delta_check("vol", 0.80, 0.60, 0.30, 0.07).ok is False
    assert h.scalar_delta_check("vol", 0.80, None, 0.30, 0.07).ok is None


def test_file_identical_preexisting_is_stale():
    state = {"exists": True, "size": 5, "sha256": "abc",
             "text": "token"}
    assert h.file_delta_check("f", state, dict(state),
                              contains="token").ok is None
    assert h.file_delta_check("f", {"exists": False}, state,
                              contains="token").ok is True
    changed = dict(state, sha256="def")
    assert h.file_delta_check("f", state, changed,
                              contains="token").ok is True
    assert h.file_delta_check("f", {"exists": False},
                              {"exists": False}).ok is False


# --- jobs / memory delta ----------------------------------------------

def test_new_job_and_fired_specific_job():
    before = {"jobs": [{"id": 1, "text": "old", "state": "done"}]}
    created = {"jobs": [{"id": 1, "text": "old", "state": "done"},
                        {"id": 2, "text": "drink water",
                         "state": "pending"}]}
    assert h.new_job_check("job", before, created,
                           ["water"]).ok is True
    # Pre-existing matching job does not count.
    assert h.new_job_check("job", created, created,
                           ["water"]).ok is False
    # Firing is judged on the new job, not any 'done' in the blob:
    # job 2 still pending despite job 1 being done.
    assert h.job_fired_check("fired", before, created, created,
                             ["water"]).ok is False
    later = {"jobs": [{"id": 1, "text": "old", "state": "done"},
                      {"id": 2, "text": "drink water",
                       "state": "done"}]}
    assert h.job_fired_check("fired", before, created, later,
                             ["water"]).ok is True
    gone = {"jobs": [{"id": 1, "text": "old", "state": "done"}]}
    assert h.job_fired_check("fired", before, created, gone,
                             ["water"]).ok is True


# --- T21 hi-bubble delta ----------------------------------------------

def test_hi_bubble_must_be_new():
    assert h.ocr_hi_delta_check("hi", "Shreesh!\nhi\n",
                                "Shreesh!\nhi\nhi\n").ok is True
    # Older 'hi' already there, count unchanged: stale.
    assert h.ocr_hi_delta_check("hi", "Shreesh!\nhi\n",
                                "Shreesh!\nhi\n").ok is None
    assert h.ocr_hi_delta_check("hi", None,
                                "Shreesh!\nhi\n").ok is None
    assert h.ocr_hi_delta_check("hi", "Shreesh!\n",
                                "Shreesh!\n").ok is False
    assert h.ocr_hi_delta_check("hi", "x", None).ok is None


def test_fresh_timestamp_window():
    # Started 14:05, now 14:09.
    assert h.ocr_fresh_timestamp("hi 2:07 PM", 845, 849)
    assert h.ocr_fresh_timestamp("hi 14:07", 845, 849)
    assert not h.ocr_fresh_timestamp("hi 1:30 PM", 845, 849)
    assert not h.ocr_fresh_timestamp("hi 2:07 AM", 845, 849)
    assert not h.ocr_fresh_timestamp(None, 845, 849)
    assert not h.ocr_fresh_timestamp("no time here", 845, 849)


# --- common checks core -----------------------------------------------

def test_common_checks_core_and_pointer_unknown():
    res = h.CmdResult(text="Open Calculator",
                      response={"status": "done"}, http=200,
                      progress_ids=["t1"], cursor_seen=True,
                      cursor_labels=["Opening Calculator"],
                      overlay_frames_at_cursor=5,
                      overlay_frames_last=9)
    checks = {c.name: c for c in h.common_checks(res)}
    assert checks["progress_card_created"].ok is True
    assert checks["virtual_cursor_shown"].required is True
    assert checks["overlay_service_rendered_frames"].ok is True
    # Pointer position unknown is unverifiable, not a free pass.
    assert checks["real_pointer_not_moved_or_returned"].ok is None
    assert h.verdict(list(checks.values()), [res]) == "UNVERIFIED"
    res.pointer_start, res.pointer_end = [10, 10], [11, 9]
    checks = {c.name: c for c in h.common_checks(res)}
    assert h.verdict(list(checks.values()), [res]) == "PASS"
