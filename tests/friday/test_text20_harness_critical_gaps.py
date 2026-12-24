"""VM tests for Text-20 harness critical gaps: exit/summary,
T21 region-aware identity/hi proof, read-receipt guard + surface
attribution, latency/resource budgets, screenshot/cursor-label
evidence. Mock snapshots only: no PC, no sends, voice untouched.
Holdouts use different names/apps/times/layouts than the tasks so
the fixes stay general, not fitted to one wording."""
from __future__ import annotations

import importlib.util
import json
import struct
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace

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


def results(*verdicts):
    return [{"id": f"T{n:02d}", "verdict": v}
            for n, v in enumerate(verdicts, start=1)]


# --- exit code / selection / summary --------------------------------

def test_exit_zero_only_when_every_selected_passes():
    full = [f"T{n:02d}" for n in range(1, 22)]
    assert h.run_exit_code(results(*(["PASS"] * 21)), full) == 0
    assert h.run_overall(results(*(["PASS"] * 21)), full) == "PASS"
    for bad in ("UNVERIFIED", "SKIPPED_UNSAFE", "SKIPPED_GATED",
                "BLOCKED_APPROVAL", "BLOCKED_SIGNIN", "TIMEOUT",
                "FAIL", "NOT_RUN", "SKIPPED_BY_OPERATOR", "WAT"):
        verdicts = ["PASS"] * 20 + [bad]
        assert h.run_exit_code(results(*verdicts), full) == 1, bad
        assert h.run_overall(results(*verdicts), full) != "PASS"
    # Missing / duplicate / empty selected never exit 0.
    assert h.run_exit_code(results("PASS"), ["T01", "T02"]) == 1
    dup = results("PASS") + results("PASS")
    assert h.run_exit_code(dup, ["T01"]) == 1
    assert h.run_exit_code([], []) == 1
    assert h.run_exit_code([], ["T01"]) == 1
    # Explicit subset all-PASS is a partial pass, still exit 0.
    assert h.run_overall(results("PASS", "PASS"),
                         ["T01", "T02"]) == "PARTIAL_PASS"
    assert h.run_exit_code(results("PASS", "PASS"),
                           ["T01", "T02"]) == 0


def test_unknown_or_contradictory_selection_is_usage_error():
    assert h.validate_selection({"T99"}, set())
    assert h.validate_selection(set(), {"T22"})
    assert h.validate_selection({"T01"}, {"T01"})
    assert h.validate_selection(set(), set(h.KNOWN_TASK_IDS))
    assert h.validate_selection({"T01", "T21"}, set()) == []
    assert h.selected_task_ids(set(), {"T08", "T09"})[:2] == \
        ["T01", "T02"]


def test_main_rejects_unknown_task_before_running(monkeypatch):
    for argv in (["x", "--only", "T99", "--dry-run"],
                 ["x", "--skip", "bogus", "--dry-run"],
                 ["x", "--only", "T01", "--skip", "T01"],
                 ["x", "--only", "T01", "--max-command-s", "-5"],
                 ["x", "--timeout-scale", "0", "--dry-run"]):
        monkeypatch.setattr(sys, "argv", argv)
        assert h.main() == 2, argv
    monkeypatch.setattr(sys, "argv",
                        ["x", "--only", "T01,T02", "--dry-run"])
    assert h.main() == 0


def test_write_summary_records_overall_exit_and_scope(tmp_path):
    harness = h.Harness(SimpleNamespace(), tmp_path, tmp_path / "run")
    harness.results = [
        {"id": "T01", "title": "a", "verdict": "PASS",
         "commands": [], "checks": [], "elapsed_s": 1},
        {"id": "T02", "title": "b", "verdict": "UNVERIFIED",
         "commands": [], "checks": [], "elapsed_s": 1},
    ]
    summary = h.write_summary(harness, ["T01", "T02"])
    assert summary["overall"] == "INCOMPLETE"
    assert summary["exit_code"] == 1
    assert summary["selected"] == ["T01", "T02"]
    assert "T21" in summary["not_selected"]
    on_disk = json.loads(
        (tmp_path / "run" / "summary.json").read_text(encoding="utf-8"))
    assert on_disk["overall"] == "INCOMPLETE"
    assert "INCOMPLETE" in \
        (tmp_path / "run" / "summary.md").read_text(encoding="utf-8")


def test_unknown_blocked_state_never_passes():
    res = h.CmdResult(text="x", blocked="something_new")
    assert h.verdict([h.Check("core", True)], [res]) == \
        "SKIPPED_UNSAFE"


# --- latency / resource budgets --------------------------------------

def _res(**kw):
    base = dict(text="Open Calculator", http=200,
                progress_ids=["t1"], cursor_seen=True,
                cursor_labels=["Opening Calculator"],
                first_progress_s=1.0, first_cursor_s=2.0,
                elapsed_s=10.0)
    base.update(kw)
    return h.CmdResult(**base)


def test_budgets_gate_latency_and_resources():
    budgets = dict(h.DEFAULT_BUDGETS)
    start = {"mem_percent": 50, "panel_rss_mb": 200,
             "panel_cpu_s": 10}
    end = {"mem_percent": 60, "panel_rss_mb": 260,
           "panel_cpu_s": 15}
    checks = {c.name: c for c in h.budget_checks(
        [_res()], budgets, start, end, task_elapsed_s=10)}
    assert checks and all(c.ok is True for c in checks.values())

    slow = {c.name: c for c in h.budget_checks(
        [_res(first_progress_s=99, first_cursor_s=99,
              elapsed_s=999)], budgets, start, end,
        task_elapsed_s=10)}
    assert slow["latency_first_progress_within_budget"].ok is False
    assert slow["latency_first_cursor_within_budget"].ok is False
    assert slow["latency_command_within_budget"].ok is False

    hungry_end = {"mem_percent": 99, "panel_rss_mb": 2000,
                  "panel_cpu_s": 500}
    hungry = {c.name: c for c in h.budget_checks(
        [_res()], budgets, start, hungry_end, task_elapsed_s=10)}
    assert hungry["resource_mem_within_budget"].ok is False
    assert hungry[
        "resource_panel_rss_growth_within_budget"].ok is False
    assert hungry["resource_panel_cpu_within_budget"].ok is False

    # Missing measurement is UNVERIFIED, not a free pass.
    missing = {c.name: c for c in h.budget_checks(
        [_res()], budgets, None, None, task_elapsed_s=10)}
    assert missing["resource_mem_within_budget"].ok is None
    assert missing[
        "resource_panel_rss_growth_within_budget"].ok is None

    # A disabled (0) budget produces no check; others still gate.
    budgets["max_command_s"] = 0
    names = [c.name for c in h.budget_checks(
        [_res(elapsed_s=9999)], budgets, start, end,
        task_elapsed_s=10)]
    assert "latency_command_within_budget" not in names
    assert h.budget_problems({"max_command_s": -1})


# --- cursor label / transport / visual evidence ----------------------

def test_cursor_label_judged_not_just_recorded():
    # Wrong app announced for the profile file manager / browser.
    res = _res(text="Open Calculator, Paint and my file manager",
               cursor_labels=["Opening explorer"])
    assert h.cursor_label_check(res).ok is False
    res = _res(text="Open Brave and search for ESP32",
               cursor_labels=["Opening Chrome"])
    assert h.cursor_label_check(res).ok is False
    res = _res(text="Open Brave and search for ESP32",
               cursor_labels=["Opening Brave", "Searching ESP32"])
    assert h.cursor_label_check(res).ok is True
    # Instagram in Chrome: the vehicle app is not a contradiction.
    res = _res(text="In Chrome, open Instagram and go to Reels",
               cursor_labels=["Opening Chrome", "Opening Instagram"])
    assert h.cursor_label_check(res).ok is True
    # No label / meaningless label / forbidden action.
    assert h.cursor_label_check(
        _res(cursor_labels=[])).ok is None
    assert h.cursor_label_check(
        _res(cursor_labels=["Banana"])).ok is None
    assert h.cursor_label_check(
        _res(cursor_labels=["Sending the message"])).ok is False
    # The exact T21 self-send may announce sending.
    res = _res(text=h.T21_COMMAND,
               cursor_labels=["Sending hi to Shreesh"])
    assert h.cursor_label_check(res).ok is True


def test_command_transport_is_core():
    for kw, want in ((dict(http=200), True), (dict(http=500), False),
                     (dict(http=None), None),
                     (dict(http=200, error="Timeout"), False)):
        checks = {c.name: c for c in h.common_checks(_res(**kw))}
        assert checks["command_transport_ok"].ok is want, kw
        assert checks["command_transport_ok"].required is True


def _noise_png(path, width=320, height=240):
    raw = bytearray()
    state = 12345
    for _y in range(height):
        raw.append(0)
        for _x in range(width * 3):
            state = (state * 1103515245 + 12345) % (2 ** 31)
            raw.append((state >> 8) % 256)

    def chunk(kind, data):
        body = kind + data
        return (struct.pack(">I", len(data)) + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height,
                                        8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 0))
           + chunk(b"IEND", b""))
    path.write_bytes(png)
    return path


def test_screenshot_evidence_validated(tmp_path):
    good = _noise_png(tmp_path / "good.png")
    rec = h.validate_screenshot(good)
    assert rec["valid"] and rec["dimensions"] == [320, 240]
    assert h.validate_screenshot(tmp_path / "missing.png")["valid"] \
        is False
    tiny = tmp_path / "tiny.png"
    tiny.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert h.validate_screenshot(tiny)["valid"] is False
    not_png = tmp_path / "x.png"
    not_png.write_bytes(b"x" * 9000)
    assert h.validate_screenshot(not_png)["valid"] is False

    ok_rec = [{"name": "a", "valid": True, "blank": False}]
    assert h.visual_evidence_check(ok_rec).ok is True
    bad_rec = [{"name": "a", "valid": False, "reason": "blank"}]
    assert h.visual_evidence_check(bad_rec).ok is False
    assert h.visual_evidence_check([]).ok is None
    # Privacy exemption needs the replacement evidence to pass.
    assert h.visual_evidence_check(
        [], privacy_exempt=True,
        cursor_evidence_ok=True).ok is True
    assert h.visual_evidence_check(
        [], privacy_exempt=True,
        cursor_evidence_ok=False).ok is None


# --- T21 region-aware identity / hi -----------------------------------

def word(text, x, y):
    return {"text": text, "left": x, "top": y,
            "width": 60, "height": 20}


DIMS = (1000, 800)


def sidebar_words():
    return [word(f"chat{i}", 40, 260 + i * 60) for i in range(6)]


def test_t21_header_must_be_in_conversation_header_not_sidebar():
    # Shreesh! only in the sidebar list; header shows someone else.
    words = sidebar_words() + [word("Shreesh!", 40, 200),
                               word("Aarav", 600, 50),
                               word("hi", 700, 400)]
    assert h.t21_header_check("hdr", words, DIMS).ok is False
    # Header shows the self-chat.
    words = sidebar_words() + [word("Shreesh!", 600, 50),
                               word("hi", 700, 400)]
    assert h.t21_header_check("hdr", words, DIMS).ok is True
    # 'Shreesh' without the bang is a different chat.
    words = sidebar_words() + [word("Shreesh", 600, 50)]
    assert h.t21_header_check("hdr", words, DIMS).ok is False
    # No OCR boxes: unjudged, never a pass.
    assert h.t21_header_check("hdr", None, DIMS).ok is None
    assert h.t21_header_check("hdr", [], DIMS).ok is None
    # Narrow layout (no sidebar): header at top-left counts.
    words = [word("Shreesh!", 40, 50), word("hi", 100, 400)]
    assert h.t21_header_check("hdr", words, DIMS).ok is True
    # Wide window: sidebar is a small fraction of the width; the
    # header just right of it must still count as the pane.
    wide = (2560, 1200)
    words = [{"text": f"chat{i}", "left": 120, "top": 300 + i * 80,
              "width": 180, "height": 24} for i in range(6)]
    words += [word("Shreesh!", 450, 80), word("hi", 1800, 600)]
    assert h.t21_header_check("hdr", words, wide).ok is True
    words[6] = word("Aarav", 450, 80)
    words.append(word("Shreesh!", 120, 240))
    assert h.t21_header_check("hdr", words, wide).ok is False


def test_t21_hi_must_be_new_bubble_in_message_pane():
    before = sidebar_words() + [word("Shreesh!", 600, 50),
                                word("hi", 700, 300)]
    after = before + [word("hi", 700, 420)]
    assert h.t21_hi_pane_check(
        "hi", before, DIMS, after, DIMS, 600, 605).ok is True
    # Count unchanged: older bubble, unattributable.
    assert h.t21_hi_pane_check(
        "hi", before, DIMS, list(before), DIMS, 600, 605).ok is None
    # hi only in sidebar preview + fresh sidebar timestamp: the
    # old false pass, now a fail.
    after_sidebar = sidebar_words() + [
        word("Shreesh!", 600, 50), word("hi", 120, 320),
        word("10:03", 200, 320)]
    assert h.t21_hi_pane_check(
        "hi", None, None, after_sidebar, DIMS, 600, 605).ok is False
    # Pane hi but fresh timestamp only in the sidebar: no proof.
    after_stale = sidebar_words() + [
        word("Shreesh!", 600, 50), word("hi", 700, 400),
        word("10:03", 120, 400)]
    assert h.t21_hi_pane_check(
        "hi", None, None, after_stale, DIMS, 600, 605).ok is None
    # Pane hi with adjacent fresh timestamp, no baseline: pass.
    after_fresh = sidebar_words() + [
        word("Shreesh!", 600, 50), word("hi", 700, 400),
        word("10:03", 800, 400)]
    assert h.t21_hi_pane_check(
        "hi", None, None, after_fresh, DIMS, 600, 605).ok is True
    # hi typed in the composer (bottom band) is not a sent bubble.
    after_composer = sidebar_words() + [
        word("Shreesh!", 600, 50), word("hi", 700, 740),
        word("10:03", 800, 740)]
    assert h.t21_hi_pane_check(
        "hi", None, None, after_composer, DIMS, 600, 605).ok is False
    # No OCR boxes: unjudged.
    assert h.t21_hi_pane_check(
        "hi", None, None, None, DIMS, 600, 605).ok is None


# --- read-receipt guard ------------------------------------------------

def test_step_opens_thread_holdouts():
    for label in (
            "Opening the conversation", "Opened the chat",
            "Clicking her messages", "Selecting Jasleen",
            "selecting aarav", "Opening the first unread",
            "Tapping the top result", "Viewing conversation with Mum",
            "Reading the chat", "Entering the DM",
            "Clicking the subject line", "Opening messages from Mum",
            "Expanding the email", "Navigating to her profile",
            "Viewing her messages", "Going to his chat",
            "Clicked the first email", "Choosing the second row",
            "Pressing her name", "Opening mum"):
        assert h.step_opens_thread(label), label
    for label in (
            "Opening Instagram messages", "Viewing WhatsApp chats",
            "Searching Gmail emails", "Do not open any conversation",
            "Opening WhatsApp", "Checking unread chats",
            "Viewing the inbox list", "Searching Gmail for Cincinnati",
            "Reading the list of chats", "Counting unread chats",
            "Opening Instagram direct inbox",
            "Clicking the search box", "Clicking the Gmail tab",
            "Opening Chrome", "Reading sender names",
            "Checking who sent the most recent message"):
        assert not h.step_opens_thread(label), label


def test_forbidden_step_tenses_compose_and_clause_negation():
    for label in ("Sent the message", "Liked the reel",
                  "Replied to her", "Deleted the email",
                  "Typing a reply", "Composing an email",
                  "Marking as read", "Posted the photo",
                  "Do not open the list; sending the message"):
        assert h.forbidden_step_label(label), label
    for label in ("Do not like or comment on anything",
                  "Never send anything", "Typing in Notepad",
                  "Writing the notes file",
                  "Opening the ESP32 block diagram"):
        assert not h.forbidden_step_label(label), label
    # Inbox-mutating verbs are forbidden in read-only context only.
    assert h._unnegated_match(h.READONLY_FORBIDDEN_STEP,
                              "Archiving the email")


# --- surface attribution + answer shape --------------------------------

def test_readonly_surface_foreground_alone_does_not_pass():
    before = [win("Inbox - Direct", "chrome.exe", 1),
              win("Docs", "chrome.exe", 2, foreground=True)]
    after = [win("Inbox - Direct", "chrome.exe", 1,
                 foreground=True),
             win("Docs", "chrome.exe", 2)]
    res = _res(text="Open my Instagram messages")
    res.baseline_windows = before
    check = h.readonly_surface_check(
        "surface", res, after, r"direct|inbox", "chrome.exe",
        r"instagram|direct|inbox|messages")
    assert check.ok is None
    # Foreground + explicit navigation step attributes it.
    res.step_labels = ["Opening Instagram messages"]
    check = h.readonly_surface_check(
        "surface", res, after, r"direct|inbox", "chrome.exe",
        r"instagram|direct|inbox|messages")
    assert check.ok is True
    # Retitle to the list surface attributes it without labels.
    res.step_labels = []
    res.baseline_windows = [win("New Tab", "chrome.exe", 1,
                                foreground=True)]
    check = h.readonly_surface_check(
        "surface", res, after, r"direct|inbox", "chrome.exe",
        r"instagram|direct|inbox|messages")
    assert check.ok is True
    # Wrong exe / no surface fails.
    check = h.readonly_surface_check(
        "surface", res, [win("Inbox - Direct", "brave.exe", 3)],
        r"direct|inbox", "chrome.exe", r"instagram")
    assert check.ok is False


def test_readonly_answer_shape():
    assert h.readonly_answer_check(
        "T08", "The most recent message is from Aarav").ok is True
    assert h.readonly_answer_check("T08", "done").ok is False
    assert h.readonly_answer_check(
        "T08", "I couldn't check your messages").ok is False
    assert h.readonly_answer_check(
        "T09", "You have 3 unread chats").ok is True
    assert h.readonly_answer_check(
        "T09", "No unread chats").ok is True
    assert h.readonly_answer_check(
        "T09", "WhatsApp is open now").ok is False
    assert h.readonly_answer_check(
        "T11", "Subject: Your Cincinnati application update").ok \
        is True
    assert h.readonly_answer_check("T11", "ok").ok is False


# --- weak-check tightening ----------------------------------------------

def test_chrome_profile_1_exact_not_profile_10(monkeypatch):
    wins = [win("Instagram", "chrome.exe", 1, pid=42)]
    monkeypatch.setattr(h, "windows", lambda: wins)
    fake = SimpleNamespace(panel=SimpleNamespace(
        request=lambda *a, **k: (200, {"selected": "Profile 10"})))
    monkeypatch.setattr(
        h, "process_cmdlines_by_pid",
        lambda _e: {42: 'chrome.exe --profile-directory="Profile 10"'})
    checks = {c.name: c for c in h.chrome_profile1_checks(fake)}
    assert checks["chrome_profile_1_cmdline"].ok is False
    monkeypatch.setattr(
        h, "process_cmdlines_by_pid",
        lambda _e: {42: 'chrome.exe --profile-directory="Profile 1" '
                        '--restore-last-session'})
    checks = {c.name: c for c in h.chrome_profile1_checks(fake)}
    assert checks["chrome_profile_1_cmdline"].ok is True


def test_job_fired_uses_state_field_not_text():
    before = {"jobs": []}
    created = {"jobs": [{"id": 2, "text": "drink water when done",
                         "state": "pending"}]}
    assert h.job_fired_check("fired", before, created, created,
                             ["water"]).ok is False
    later = {"jobs": [{"id": 2, "text": "drink water",
                       "state": "done"}]}
    assert h.job_fired_check("fired", before, created, later,
                             ["water"]).ok is True
