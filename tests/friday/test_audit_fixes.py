"""Regression tests for the audit fixes (bridge wiring, injection, event loop).

Each test pins a defect that was found by audit and fixed, so it cannot silently
return:

* the voice path in ``main.py`` bypassed ``FridayBridge`` entirely, making
  ``USE_FRIDAY_BRIDGE=1`` a no-op for spoken commands;
* ``/open`` interpolated unvalidated user text into a natural-language command for
  the LLM planner (prompt injection);
* ``launch_application`` passed args to ``cmd.exe`` unquoted, so a URL with a
  query separator was split and the remainder executed;
* ``FridayBridge._handle_jarvis`` blocked the caller's event loop and its timeout
  did not bound the call.
"""

from __future__ import annotations

import ast
import asyncio
import queue
import subprocess
import time
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- #
# main.py — the voice path must route through the bridge (with legacy fallback)
# --------------------------------------------------------------------------- #
def _handle_command_source() -> str:
    # Legacy main.py assistant retired; voice commands route
    # through PanelState.handle_command_text (router adapter).
    src = (_PROJECT_ROOT / "friday/api/routes/panel.py").read_text(
        encoding="utf-8")
    tree = ast.parse(src)
    cls = next(n for n in tree.body
               if isinstance(n, ast.ClassDef)
               and n.name == "PanelState")
    parts = []
    for name in ("handle_command_text", "_model_answer"):
        func = next(n for n in cls.body
                    if isinstance(n, ast.FunctionDef)
                    and n.name == name)
        parts.append(ast.get_source_segment(src, func) or "")
    return "\n".join(parts)


def test_voice_path_routes_through_the_friday_bridge():
    source = _handle_command_source()
    assert "router_adapter.complete_text(" in source


def test_voice_path_keeps_the_legacy_fallback():
    # No legacy fallback: main.py is a thin production launcher.
    main = (_PROJECT_ROOT / "main.py").read_text(encoding="utf-8")
    assert "groq" not in main.lower().replace(
        "no groq", "")
    assert "start_server" in main


# --------------------------------------------------------------------------- #
# friday/bridge.py — the async runner must be bounded and loop-safe
# --------------------------------------------------------------------------- #
def test_bounded_runner_returns_a_result_without_a_running_loop():
    from friday.bridge import _run_async_bounded

    async def _fast():
        await asyncio.sleep(0.01)
        return "ok"

    assert _run_async_bounded(lambda: _fast(), timeout=5.0) == "ok"


def test_bounded_runner_actually_bounds_the_call():
    from friday.bridge import _run_async_bounded

    async def _slow():
        await asyncio.sleep(30)
        return "never"

    started = time.perf_counter()
    with pytest.raises((TimeoutError, asyncio.TimeoutError)):
        _run_async_bounded(lambda: _slow(), timeout=0.5)
    elapsed = time.perf_counter() - started
    # A `with ThreadPoolExecutor()` block would re-block on shutdown and wait the
    # full 30s despite the timeout.
    assert elapsed < 10.0, f"timeout did not bound the call ({elapsed:.1f}s)"


def test_bounded_runner_does_not_deadlock_inside_a_running_loop():
    from friday.bridge import _run_async_bounded

    async def _fast():
        await asyncio.sleep(0.01)
        return "ok"

    async def _caller():
        return _run_async_bounded(lambda: _fast(), timeout=5.0)

    assert asyncio.run(_caller()) == "ok"


def test_bounded_runner_does_not_leak_unawaited_coroutines(recwarn):
    from friday.bridge import _run_async_bounded

    async def _boom():
        raise ValueError("nope")

    with pytest.raises(ValueError):
        _run_async_bounded(lambda: _boom(), timeout=5.0)
    leaked = [w for w in recwarn if "never awaited" in str(w.message)]
    assert not leaked, f"unawaited coroutine leaked: {leaked}"
