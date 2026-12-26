"""Substrate trial behind executor_core (lane A).

Trials the Windows UIA substrate (uiautomation/pywinauto,
the permissive libraries agent-desktop/Cua also build on)
behind the executor_core contract: snapshot desktop
elements, validate a Step IR plan, emit EvidenceVerdict
JSON.  Read-only, no clicks, no sends, voice off.
agent-desktop/Cua binary trial slots in here once a
verified release URL is pinned; never vendored blind.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent))


def assess(result: dict, platform: str) -> bool:
    """Honest gate: on Windows the substrate imports and
    the desktop snapshot must actually work, not just the
    plan contract.  Off Windows this is a contract-only
    check and says so in the result."""
    if not (result.get("plan_ok")
            and result.get("verdict_ok")):
        return False
    if platform != "win32":
        result["substrate_status"] = "not_windows"
        return True
    substrate = result.get("substrate") or {}
    ok = all(
        (substrate.get(name) or {}).get("imported")
        for name in ("uiautomation", "pywinauto"))
    ok = ok and "desktop_children" in result \
        and "desktop_error" not in result
    result["substrate_status"] = \
        "windows_ok" if ok else "windows_failed"
    return ok


def main() -> int:
    from friday.human.executor_core import (
        EvidenceVerdict, validate_plan)
    result = {"substrate": {}, "plan_ok": False,
              "verdict_ok": False}
    for name in ("uiautomation", "pywinauto"):
        try:
            module = __import__(name)
            result["substrate"][name] = {
                "imported": True,
                "version": str(getattr(
                    module, "__version__", "unknown"))}
        except Exception as exc:  # noqa: BLE001
            result["substrate"][name] = {
                "imported": False,
                "error": type(exc).__name__}
    try:
        import uiautomation as auto
        root = auto.GetRootControl()
        children = root.GetChildren()
        result["desktop_children"] = len(children)
        result["desktop_name"] = str(
            getattr(root, "Name", ""))[:80]
    except Exception as exc:  # noqa: BLE001
        result["desktop_error"] = type(exc).__name__
    from friday.human.routines import RoutineStep
    steps = [RoutineStep("read", "desktop")]
    plan, error = validate_plan(steps, source="test")
    result["plan_ok"] = plan is not None and not error
    verdict = EvidenceVerdict(
        action="read",
        effect="confirmed" if result["plan_ok"] else "none",
        evidence="substrate snapshot read-only")
    result["verdict_ok"] = verdict.ok
    ok = assess(result, sys.platform)
    print(json.dumps(result, indent=2, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
