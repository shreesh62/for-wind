"""Suite20 holdouts: placeholder consumers + watcher cache."""
import os

import pytest


@pytest.mark.parametrize("goal,expected", [
    ("find my password is hunter2x", "my password is"),
    ("search laptops api_key=abc123secret", "laptops"),
    ("search news token=abc123secret", "news"),
    ("search api_key=<redacted>", ""),
    ("find token=<redacted>", ""),
    # Benign literal bracketed term, no secret: kept
    # (run26 semantics; only labelled/redacted-away
    # placeholders are stripped).
    ("research [redacted] cats", "[redacted] cats"),
    ("find best laptops", "best laptops"),
])
def test_query_never_contains_placeholder(goal, expected):
    from friday.planner.query_extractor import extract_search_query
    assert extract_search_query(goal) == expected


@pytest.mark.parametrize("value", [
    "password is hunter2secret",
    "token=<redacted>",
    "api_key=[redacted]",
    "my otp is 482910",
])
def test_failure_field_label_placeholder_wholesale(value):
    from friday.memory.failure_memory import FailureRecord
    assert FailureRecord(requirement=value).requirement == "[redacted]"


def test_failure_field_with_context_collapses_wholesale():
    # Established semantics (pre-placeholder-idempotence
    # and run26): a secret-bearing field collapses
    # wholesale, context included; benign fields keep text.
    from friday.memory.failure_memory import FailureRecord
    rec = FailureRecord(
        requirement="login page rejected password is hunter2secret")
    assert rec.requirement == "[redacted]"


def test_watcher_ctime_settle_still_caches(tmp_path, monkeypatch):
    # Simulate ctime settling during the hash read: the
    # fingerprint must still be cached so a later
    # permission-only change answers from cache.
    from friday.brain import scheduler as sched_mod
    path = tmp_path / "watched.bin"
    path.write_bytes(b"A" * 300000)
    real_stat = type(path).stat
    calls = {"n": 0}

    def flaky_stat(self, *a, **k):
        st = real_stat(self, *a, **k)
        if str(self) == str(path):
            calls["n"] += 1
            if calls["n"] == 2:
                # after-read stat: ctime moved only
                vals = list(st)
                return os.stat_result(
                    vals[:9] + [st.st_ctime + 5])
        return st

    monkeypatch.setattr(type(path), "stat", flaky_stat)
    first = sched_mod._fingerprint(str(path))
    assert sched_mod._fingerprint_cache.get(str(path)) is not None
    monkeypatch.undo()
    path.chmod(0o000)
    try:
        if not os.access(path, os.R_OK):
            assert sched_mod._fingerprint(str(path)) == first
    finally:
        path.chmod(0o644)
