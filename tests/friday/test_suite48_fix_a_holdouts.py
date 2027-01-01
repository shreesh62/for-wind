"""Suite48 fix lane A holdouts (unseen variations).

(1) Privacy: prod11-c public-research branch returned PUBLIC
before the tail/street-address scans and its secret/digit
scans saw only the 8000-char prefix, so personal content
anywhere in a research-shaped goal rode public. Whole-goal
personal-content scans now run before any public return;
benign research about personal-domain topics stays public.
(2) Toast: prod11 exactly-once claim semantics vs the older
in-memory flush contract. The claim rule binds only when a
durable copy would resurrect after restart; never-persisted
entries flush exactly once in memory, honestly reported.
(3) Latency: _strip_url_secrets scheme/host patterns
backtracked quadratically inside one long word (50k-char
page text ~47s per strip); bounded scheme/labels,
lookbehind anchors and literal trigger gates make it
linear, stripping semantics unchanged.
Synthetic data only; no PC/voice/sends/secrets.
"""
from __future__ import annotations

import os
import time
import types

from friday.brain.providers import PrivacyClass, classify_privacy

_PAD = " research history of rome. " * 400  # >8000 chars


# ---------------------------------------------------- privacy
def test_personal_content_anywhere_in_research_goal():
    for goal in (
            "research route to 123 MG Road Thane",
            "explain photosynthesis, I live at 45 Palm Society",
            "compare tablets, deliver to 9 Rose Colony",
            "research kettles, do not save where i live",
            _PAD + " call 98765 43210",
            _PAD + " my email inbox",
            _PAD + " write to someone@example.com",
            _PAD + " password is hunter2secretvalue",
            "research this number 98765 43210",
            "compare phones, my otp is 482910"):
        assert classify_privacy(goal) is PrivacyClass.PERSONAL, \
            goal[:80]


def test_benign_public_research_stays_public():
    for goal in (
            "compare email clients",
            "compare calendar apps for android, which is best",
            "research how banks calculate home loan interest",
            "research best budget smartphones under 20000, "
            "compare cameras",
            "explain how email delivery works, why does "
            "mail bounce",
            "research history of MG Road",
            "research history of Rome " + "x" * 9000,
            "how to write an email",
            "search for kettle care, save tips, do not "
            "send any message"):
        assert classify_privacy(goal) is PrivacyClass.PUBLIC, \
            goal[:80]
    # Whole-goal scans must stay linear on a huge plain
    # research goal (unbounded email regex was quadratic
    # in one long word: 50k chars took ~4.6s).
    started = time.perf_counter()
    assert classify_privacy(
        "research history of Rome " + "x" * 100000) \
        is PrivacyClass.PUBLIC
    assert time.perf_counter() - started < 5.0


# ------------------------------------------------------ toast
def _lane(state, calls, queue_path):
    from friday.toast import ToastLane
    return ToastLane(
        enabled_fn=lambda: state.get("enabled", True),
        paused_fn=lambda: state.get("paused", False),
        backend=lambda t, b, a: calls.append(t)
        or (True, "handed to Windows notification manager"),
        platform="win32", queue_path=queue_path)


def test_never_persisted_toast_flushes_exactly_once(tmp_path):
    # Parent-as-file at boot is no longer never-persisted:
    # prod19-a quarantines the blocker (bytes preserved)
    # and the queue persists durably, so no in-memory-only
    # claim and no resurrection after the flush. The
    # genuine never-persisted shapes (lock sidecar as a
    # folder, parent swapped to a file after boot) flush
    # exactly once in memory (suite56-a holdouts).
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, blocker / "q.json")
    assert lane.state_dir_recovered
    kept = sorted(tmp_path.glob("blocker.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_text(encoding="utf-8") == "x"
    result = lane.send("held")
    assert result.status == "deferred"
    assert "in memory only" not in result.detail
    assert lane.persistence_error == ""
    state["paused"] = False
    assert [r.status for r in lane.flush_deferred()] == [
        "submitted"]
    assert calls == ["held"]
    assert lane.flush_deferred() == []
    assert calls == ["held"]  # exactly once
    lane2 = _lane(state, calls, blocker / "q.json")
    assert lane2.deferred_count == 0  # no resurrection
    assert lane2.flush_deferred() == []
    assert calls == ["held"]


def test_empty_durable_queue_then_unpersisted_entry_flushes(
        tmp_path):
    # Durable queue exists but is EMPTY; the next defer
    # cannot persist (hardlinked queue), so its entry is
    # in-memory only with nothing durable to resurrect.
    queue = tmp_path / "q.json"
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, queue)
    lane.send("first")
    state["paused"] = False
    assert [r.status for r in lane.flush_deferred()] == [
        "submitted"]
    os.link(queue, tmp_path / "alias.json")
    state["paused"] = True
    lane2 = _lane(state, calls, queue)
    assert lane2.send("second").status == "deferred"
    assert "in memory only" in lane2.last_result.detail
    state["paused"] = False
    assert [r.status for r in lane2.flush_deferred()] == [
        "submitted"]
    assert calls == ["first", "second"]
    os.unlink(tmp_path / "alias.json")
    lane3 = _lane(state, calls, queue)
    assert lane3.deferred_count == 0  # no resurrection
    assert lane3.flush_deferred() == []
    assert calls == ["first", "second"]


def test_durable_entry_claim_failure_stays_held(tmp_path):
    # The prod11 side of the line: entry IS durable, claim
    # persist fails, nothing is shown, restart shows once.
    queue = tmp_path / "q.json"
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, queue)
    assert lane.send("held").status == "deferred"
    os.link(queue, tmp_path / "alias.json")
    state["paused"] = False
    lane2 = _lane(state, calls, queue)
    assert [r.status for r in lane2.flush_deferred()] == [
        "deferred"]
    assert calls == []
    os.unlink(tmp_path / "alias.json")
    lane3 = _lane(state, calls, queue)
    assert [r.status for r in lane3.flush_deferred()] == [
        "submitted"]
    assert calls == ["held"]


def test_toggle_off_never_persisted_drop_is_complete(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    calls, state = [], {"paused": True}
    lane = _lane(state, calls, blocker / "q.json")
    lane.send("held")
    state.update(enabled=False, paused=False)
    results = lane.flush_deferred()
    assert [r.status for r in results] == ["disabled"]
    assert "could not be dropped" not in results[0].detail
    assert lane.deferred_count == 0
    assert calls == []


# ------------------------------------------- url-secret strip
def test_strip_url_secrets_long_word_is_linear():
    from friday.browser_unknown import _strip_url_secrets
    for text in ("x" * 50000, "a." * 25000 + "?x",
                 "//a" * 16000, "word " * 10000):
        started = time.perf_counter()
        out = _strip_url_secrets(text)
        elapsed = time.perf_counter() - started
        # Quadratic was ~47s at 50k; linear is milliseconds.
        # Generous bound: load cannot stretch ms to seconds.
        assert elapsed < 5.0, (len(text), elapsed)
        assert out == text


def test_strip_url_secrets_still_strips():
    from friday.browser_unknown import _strip_url_secrets
    cases = [
        ("see https://user:pass@example.com/p?token=abc end",
         ("user", "pass", "abc")),
        ("see example.com/p?token=abc end", ("abc",)),
        ("see a.b.c.d.e.f.g.h.i.j.example.com/p?token=abc",
         ("abc",)),
        ("https%3A%2F%2Fuser%3Apass%40host%3Ftoken%3Dx",
         ("pass",)),
        (r"https:\\user:pass@host\p", ("pass",)),
        ("https://example.com/reset/abc123secret/next",
         ("abc123secret",)),
        ("https://example.com/p;jsessionid=abc123/x",
         ("abc123",)),
        (r"open C:\Users\Alice Smith\Documents\x.txt",
         ("Alice",)),
    ]
    for text, secrets in cases:
        out = _strip_url_secrets(text)
        for secret in secrets:
            assert secret not in out, (text, out)


def test_page_text_long_word_bounded_and_fast():
    from friday.perception.browser import BrowserPerception
    summary = {"text": "x" * 60000}
    perception = BrowserPerception(state_cache=types.SimpleNamespace(
        get_browser_summary=lambda: summary))
    started = time.perf_counter()
    text = perception.get_page_text()
    assert time.perf_counter() - started < 5.0
    assert len(text) == 50000
    assert "truncat" in (perception.last_error or "")
