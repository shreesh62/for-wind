"""Run49 fix lane C holdouts: panel first-action latency.

Unseen shapes pinning the fast paths added for the
Windows run49 first-action budget failures.  No budget
or batch count changed; the work removed was repeated
work with identical verdicts:

- desktop matcher memo (pure in its arguments): repeat
  commands skip ~1000 anchored regexes, caller mutation
  cannot poison the cache, preferred-apps/chrome-dir
  changes are different keys, secret-shaped text is
  never cached;
- settings-page patterns precompiled + "setting"
  literal gate: page verdicts identical, bare nouns
  still land without the word settings;
- memory list/get redact each row once, printable
  ASCII skips the strip classes, corrupt/secret rows
  still quarantined/redacted;
- preference frame prefilters: triggerless facts skip
  the battery, real frames still parse;
- interprocess lock fd cache: no reopen per command,
  threads still serialise, replaced/symlinked sidecar
  still detected, cross-process exclusion intact;
- GatedRe flags-0 cache key: same compiled pattern,
  flags variants stay distinct.
"""
import os
import threading
import time

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")

import pytest


def test_desktop_memo_repeat_mutation_and_key_isolation():
    from friday.human import desktop_routines as dr

    dr._MATCH_MEMO.clear()
    first = dr.match_desktop_command("please open notepad for me")
    assert first is not None and first.routine == "open_app"
    # Caller mutation must not poison the cached plan.
    first.args["app"] = "mutated"
    first.steps.clear()
    again = dr.match_desktop_command("please open notepad for me")
    assert again is not None
    assert again.args["app"] == "notepad"
    assert again.steps and again.steps[0].target == "notepad"
    # None verdicts cache too, and stay None.
    assert dr.match_desktop_command("jarvis status batao") is None
    assert dr.match_desktop_command("jarvis status batao") is None
    # Preferred apps are part of the key: a folder open in
    # the preferred file manager must not serve the
    # no-preference plan (or vice versa).
    plain = dr.match_desktop_command("open downloads folder")
    pref = dr.match_desktop_command(
        "open downloads folder",
        preferred_apps={"file_manager": "rustyfiles"})
    assert plain is not None and pref is not None
    assert dr.match_desktop_command(
        "open downloads folder").args == plain.args
    assert dr.match_desktop_command(
        "open downloads folder",
        preferred_apps={"file_manager": "rustyfiles"}
    ).args == pref.args
    # Unseen text still goes through the real matcher.
    unseen = dr.match_desktop_command("calculator kholo")
    assert unseen is not None and unseen.routine == "open_app"


def test_desktop_memo_never_caches_secret_shape():
    from friday.human import desktop_routines as dr

    dr._MATCH_MEMO.clear()
    secret = "open notepad my password is hunter2secretvalue"
    dr.match_desktop_command(secret)
    assert all(secret not in key[0]
               for key in dr._MATCH_MEMO)


def test_desktop_memo_bounded():
    from friday.human import desktop_routines as dr

    dr._MATCH_MEMO.clear()
    for i in range(dr._MATCH_MEMO_MAX + 40):
        dr.match_desktop_command(f"jarvis status batao {i}")
    assert len(dr._MATCH_MEMO) <= dr._MATCH_MEMO_MAX


@pytest.mark.parametrize("text,page", [
    ("bluetooth settings kholo", "bluetooth"),
    ("settings kholo bluetooth wali", "bluetooth"),
    ("settings me wifi kholo", "wifi"),
    ("display settings kholo zara", "display"),
    ("open the wifi settings page", "wifi"),
    ("wifi kholo", "wifi"),          # bare noun, no "settings"
    ("display kholo", "display"),    # bare noun
    ("open display", "display"),     # bare noun, open frame
    ("settings kholo", "home"),
    ("open settings", "home"),
])
def test_settings_page_fast_path_verdicts(text, page):
    from friday.human.desktop_routines import (
        _match_settings_page)

    plan = _match_settings_page(text, text)
    assert plan is not None, text
    assert plan.args["page"] == page


@pytest.mark.parametrize("text", [
    "please open notepad for me",
    "calculator kholo zara",
    "jarvis status batao",
    "delete the file notes3.txt",
    "setting kholo",        # singular alone is no page
    "settings wala khana kholo",
])
def test_settings_page_fast_path_negatives(text):
    from friday.human.desktop_routines import (
        _match_settings_page)

    assert _match_settings_page(text, text) is None


def test_memory_list_redacts_once_and_still_quarantines(tmp_path):
    from friday.brain import memory as mem

    store = mem.ProfileMemory(tmp_path)
    try:
        store.add_fact("my favourite colour is teal")
        store.add_fact("project note about electronics")
        # Corrupt/secret legacy row straight into the DB:
        # list must still redact it on the way out.
        with store._lock:
            store._conn.execute(
                "INSERT INTO facts VALUES(?,?,?,?,?,?)",
                ("legacy1", time.time(),
                 "my password is hunter2secretvalue",
                 "user", 1.0, "legacy secret row"))
            store._conn.execute(
                "INSERT INTO facts VALUES(?,?,?,?,?,?)",
                ("legacy2", time.time(), "a\x00b\u200bc note",
                 "user", 1.0, "legacy control row"))
            store._conn.commit()
        calls = []
        real = mem._safe_row_text

        def counting(value, cap=5000):
            calls.append(value)
            return real(value, cap)

        mem._safe_row_text = counting
        try:
            items = store.list_items("fact", limit=100)
        finally:
            mem._safe_row_text = real
        texts = [i["text"] for i in items]
        assert "my favourite colour is teal" in texts
        assert not any("hunter2secretvalue" in t
                       for t in texts)
        assert any("a bc note" in t for t in texts)
        # Each row's text is safe-checked exactly once
        # (source strings are separate small calls).
        fact_calls = [c for c in calls
                      if isinstance(c, str) and len(c) >= 10]
        assert len(fact_calls) == len(set(fact_calls)) == 4
        # get_item agrees and redacts once.
        got = store.get_item("fact", "legacy1")
        assert got is not None
        assert "hunter2secretvalue" not in got["text"]
    finally:
        store.close()


def test_safe_row_text_ascii_and_corrupt_shapes():
    from friday.brain.memory import _safe_row_text

    assert _safe_row_text("plain fact 42!") == "plain fact 42!"
    assert _safe_row_text("a\tb\nc") == "a b c"
    assert _safe_row_text("x\u202ey") == "xy"
    assert _safe_row_text(None) == ""
    assert _safe_row_text(123) == ""


def test_pref_prefilter_frames_and_negatives():
    from friday.conversation.engine import (
        _other_pref_parse, _pref_parse)

    assert _pref_parse("mujhe coffee pasand hai") == \
        ("coffee", "like", "")
    assert _pref_parse("mujhe coffee pasand nahi hai")[1] \
        == "dislike"
    assert _pref_parse("i really like tea") == \
        ("tea", "like", "really")
    assert _pref_parse("i don't like coffee")[1] == "dislike"
    assert _pref_parse(
        "kabhi kabhi chai chalti hai")[1] == "occasional"
    assert _pref_parse("project note about electronics") \
        is None
    assert _pref_parse("my favourite colour is teal") is None
    assert _other_pref_parse(
        "rahul ko coffee pasand hai") == \
        ("rahul", "coffee", "like")
    assert _other_pref_parse("rahul likes coffee") == \
        ("rahul", "coffee", "like")
    assert _other_pref_parse("project note 7") is None


def test_interprocess_lock_fd_cache_and_thread_serialise(tmp_path):
    from friday import atomic_io
    from friday.atomic_io import interprocess_lock

    target = tmp_path / "state.json"
    opens = []
    real_open = os.open

    def counting_open(path, flags, mode=0o777, **kw):
        if str(path).endswith(".lock"):
            opens.append(str(path))
        return real_open(path, flags, mode, **kw)

    os.open = counting_open
    try:
        for _ in range(5):
            with interprocess_lock(target):
                pass
    finally:
        os.open = real_open
    # POSIX: sidecar opened once, then served from the fd
    # cache.  Windows: no cache (run50-fix-b2) -- a cached
    # fd denies delete sharing and kept the sidecar
    # undeletable between acquisitions (WinError 32 at
    # teardown/replacement), so each acquisition opens
    # and closes its own fd.
    assert len(opens) == (5 if os.name == "nt" else 1)
    # Either way the sidecar is deletable once no lock is
    # held, and the next acquisition recreates it.
    atomic_io.close_cached_locks()
    (tmp_path / "state.json.lock").unlink()
    with interprocess_lock(target, timeout_s=2):
        pass
    assert (tmp_path / "state.json.lock").is_file()

    # Threads of this process still serialise even though
    # they share the cached fd (flock alone would not).
    order = []

    def hold(name, delay):
        with interprocess_lock(target, timeout_s=5):
            order.append((name, "in"))
            time.sleep(delay)
            order.append((name, "out"))

    t1 = threading.Thread(target=hold, args=("a", 0.15))
    t2 = threading.Thread(target=hold, args=("b", 0.0))
    t1.start()
    time.sleep(0.03)
    t2.start()
    t1.join(5)
    t2.join(5)
    assert order == [("a", "in"), ("a", "out"),
                     ("b", "in"), ("b", "out")]
    # Reentrancy for the holding thread still works.
    with interprocess_lock(target):
        with interprocess_lock(target):
            pass
    assert atomic_io._IPC_LOCKS == {}


def test_interprocess_lock_replaced_and_symlinked_sidecar(tmp_path):
    from friday.atomic_io import interprocess_lock

    target = tmp_path / "state.json"
    with interprocess_lock(target):
        pass
    lock_path = tmp_path / "state.json.lock"
    # Sidecar replaced between acquisitions: the cached
    # fd guards an orphan inode and must be dropped.
    lock_path.unlink()
    lock_path.write_bytes(b"\0")
    with interprocess_lock(target, timeout_s=2):
        pass
    # Symlinked sidecar is still refused, cache or not.
    lock_path.unlink()
    elsewhere = tmp_path / "elsewhere.lock"
    elsewhere.write_bytes(b"\0")
    try:
        lock_path.symlink_to(elsewhere)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    with pytest.raises(OSError):
        with interprocess_lock(target, timeout_s=2):
            pass


def test_gated_re_flags_zero_key_and_flag_variants():
    import re as _re

    from friday import re_gate

    gated = re_gate.GatedRe()
    pattern = r"zqxrun49fixc\d+"
    re_gate._COMPILED.pop(pattern, None)
    re_gate._COMPILED.pop((pattern, _re.IGNORECASE), None)
    assert gated.search(pattern, "zqxrun49fixc42")
    assert gated.match(pattern, "zqxrun49fixc42")
    assert gated.fullmatch(pattern, "zqxrun49fixc42")
    # Flags variant is a distinct compiled pattern and
    # really is case-insensitive; the plain one is not.
    assert gated.search(r"ZQXRUN49FIXC\d+", "zqxrun49fixc42",
                        _re.IGNORECASE)
    assert not gated.search(r"ZQXRUN49FIXC\d+",
                            "zqxrun49fixc42")
    assert gated.sub(pattern, "X", "zqxrun49fixc42!") == "X!"
