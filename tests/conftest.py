"""Root pytest configuration — global safety for the ENTIRE test tree.

Forces FRIDAY_DRY_RUN=1 before any test/module imports so NO test (friday or
legacy) can launch a real browser, app, or drive keyboard/mouse. This applies
to `python -m pytest` (whole tree), not just `tests/friday/`.
"""

import faulthandler
import os
import shutil
import sys
import tempfile

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("FRIDAY_REQUIRE_REAL_CHROME", "0")
os.environ.setdefault("AUTO_LAUNCH_CHROME", "0")
os.environ.setdefault("DISABLE_BROWSER_TRACKER", "1")
os.environ.setdefault("DISABLE_MIC", "1")
os.environ.setdefault("DISABLE_WAKE_WORD", "1")

# HERMETICITY: redirect legacy runtime-state files (memory.json, memory.index,
# interaction_log.json — see vector_memory.py / memory_core.py) OUT of the repo
# tree into a temp dir, so tests never mutate tracked worktree state. Set before
# any module import so the modules' import-time path resolution sees it. When we
# own the default location, start each session from a CLEAN slate so state never
# accumulates across runs.
if "FRIDAY_STATE_DIR" not in os.environ:
    _state_dir = os.path.join(tempfile.gettempdir(), "friday_test_state")
    shutil.rmtree(_state_dir, ignore_errors=True)
    os.makedirs(_state_dir, exist_ok=True)
    os.environ["FRIDAY_STATE_DIR"] = _state_dir


# HANG BOUND + EVIDENCE (run39 shard3): a Windows shard hit the 90-min job
# timeout with no pytest summary and a 1.6KB artifact, so the hanging/slow
# test was never named. The workflow's --timeout=600 is per-test, but on
# Windows pytest-timeout's thread method cannot interrupt a main thread
# blocked in a native wait, and nothing dumped a stack before the job was
# cancelled. Two general guards, both env-tunable, neither weakening any
# assertion:
# 1. A per-test timeout marker (default 420s; marker beats the CLI 600)
#    so a Python-level hang fails BY NAME and the rest of the shard still
#    runs and reports. Slowest legitimate test observed: ~250s Windows,
#    229s VM under 8-shard load, so 420 keeps real headroom.
# 2. A faulthandler watchdog per test (default 360s, repeating) dumping
#    all thread stacks to the real stderr, so even a native-wait hang
#    leaves its exact stack in the shard log artifact before any job
#    timeout. Set either env var to 0 to disable that guard.
def _env_seconds(name, default):
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else 0.0


def pytest_collection_modifyitems(items):
    timeout = _env_seconds("JARVIS_TEST_TIMEOUT_SECONDS", 420.0)
    if not timeout:
        return
    import pytest

    for item in items:
        if item.get_closest_marker("timeout") is None:
            item.add_marker(pytest.mark.timeout(timeout))


_watchdog_stream = None


def _watchdog_file():
    # pytest fd-capture replaces fd 2 per test and discards captured
    # output for passing/hung tests, swallowing a stderr watchdog dump
    # exactly when it matters (verified in holdouts). Dump to a real
    # file instead: in the Windows proof the shard-files.txt in cwd is
    # uploaded as an artifact, so appending there preserves the stack;
    # locally fall back to a temp file. Env override wins (holdouts).
    global _watchdog_stream
    if _watchdog_stream is None:
        override = os.environ.get("JARVIS_TEST_WATCHDOG_FILE")
        shard_list = os.path.join(os.getcwd(), "shard-files.txt")
        path = override or (
            shard_list if os.path.exists(shard_list)
            else os.path.join(tempfile.gettempdir(),
                              "jarvis-test-watchdog.log")
        )
        try:
            _watchdog_stream = open(path, "a", encoding="utf-8")
        except OSError:
            _watchdog_stream = sys.__stderr__
    return _watchdog_stream


def pytest_runtest_setup(item):
    watchdog = _env_seconds("JARVIS_TEST_WATCHDOG_SECONDS", 360.0)
    if watchdog:
        faulthandler.dump_traceback_later(
            watchdog, repeat=True, file=_watchdog_file()
        )


def pytest_runtest_teardown(item):
    faulthandler.cancel_dump_traceback_later()
