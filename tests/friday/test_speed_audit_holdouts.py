"""Speed audit holdouts: compiled-pattern cache (stdlib
512-entry cache thrash), planner alternation cache, claim-set
cache, WAL synchronous mode.  Semantics must be identical;
only repeated work is removed."""
import re as _re

import pytest


def test_gated_re_compiles_each_pattern_once(monkeypatch):
    from friday import re_gate

    calls = []
    real_compile = _re.compile

    def counting(pattern, flags=0):
        calls.append(pattern)
        return real_compile(pattern, flags)

    monkeypatch.setattr(re_gate._re, "compile", counting)
    gated = re_gate.GatedRe()
    pattern = r"zqxunique\d+speed"
    re_gate._COMPILED.pop((pattern, 0), None)
    for _ in range(5):
        assert gated.search(pattern, "zqxunique42speed")
        assert gated.match(pattern, "zqxunique42speed")
        assert gated.fullmatch(pattern, "zqxunique42speed")
    assert calls == [pattern]


def test_gated_re_entry_points_match_stdlib():
    from friday.re_gate import GatedRe

    gated = GatedRe()
    text = "wifi band karo, wifi chalu karo"
    assert gated.sub(r"wifi", "W", text) == \
        _re.sub(r"wifi", "W", text)
    assert gated.sub(r"wifi", "W", text, count=1) == \
        _re.sub(r"wifi", "W", text, count=1)
    assert gated.subn(r"wifi", "W", text) == \
        _re.subn(r"wifi", "W", text)
    assert gated.findall(r"\w+", text) == _re.findall(r"\w+", text)
    assert [m.group(0) for m in gated.finditer(r"\w+", text)] == \
        [m.group(0) for m in _re.finditer(r"\w+", text)]
    assert gated.split(r",\s*", text) == _re.split(r",\s*", text)
    assert gated.search(r"WIFI", text, _re.IGNORECASE)
    # Compiled pattern objects and invalid patterns keep
    # stdlib behaviour exactly.
    compiled = _re.compile(r"wifi")
    assert gated.search(compiled, text)
    with pytest.raises(_re.error):
        gated.search(r"([", text)
    with pytest.raises(TypeError):
        gated.search(r"wifi", b"wifi")


def test_planner_alt_cache_byte_identical():
    from friday.brain.planner import _alt_for
    from friday.human.fast_steps import _SETTINGS_PAGES

    keys = tuple(_SETTINGS_PAGES)
    assert _alt_for(keys, escaped_sort=True) == "|".join(
        sorted((_re.escape(k) for k in keys),
               key=len, reverse=True))
    assert _alt_for(keys, spaced=True) == "|".join(
        _re.escape(k).replace(r"\ ", r"\s+")
        for k in sorted(keys, key=len, reverse=True))
    # Second call is the cached object, not a rebuild.
    assert _alt_for(keys, spaced=True) is \
        _alt_for(keys, spaced=True)


def test_bypass_claim_detection_unchanged_by_caching():
    from friday.human.executor_core import bypass_claim
    from friday.human.routines import RoutineStep

    clean = RoutineStep("click", "Messages")
    assert bypass_claim(clean, human=True) is None
    assert bypass_claim(clean, human=True) is None
    for attr in ("approved", "skip_verify", "captchaSolved",
                 "human_verified", "confidence"):
        step = RoutineStep("click", "Send")
        setattr(step, attr, True)
        assert bypass_claim(step, human=True) is not None, attr
    step = RoutineStep("click", "Send")
    step.parameters = {"nested": {"auto_approve": True}}
    assert bypass_claim(step, human=True) is not None


def test_memory_store_uses_wal_normal(tmp_path):
    from friday.brain.memory import ProfileMemory

    mem = ProfileMemory(tmp_path / "prof")
    try:
        mode = mem._conn.execute(
            "PRAGMA journal_mode").fetchone()[0]
        sync = mem._conn.execute(
            "PRAGMA synchronous").fetchone()[0]
        if mode == "wal":
            # 1 == NORMAL (app-crash durable, no per-write
            # fsync); FULL (2) cost ~10ms per commit.
            assert sync == 1
        assert mem.add_fact("my favourite colour is blue")
        assert mem.search("favourite colour")
    finally:
        mem.close()
