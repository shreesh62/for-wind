"""run65 recovery-honesty holdouts (unverified paraphrase ids;
mechanisms probed in real code)."""
from friday.executor import GoalExecutor as Executor, ExecutionContext


class _Browser:
    available = True

    def __init__(self, result):
        self._result = result

    def navigate(self, url):
        return dict(self._result)

    def click(self, target):
        return dict(self._result)

    def read_text(self):
        return "hello world page text"


def _executor(result):
    ex = Executor.__new__(Executor)
    ex._browser = _Browser(result)
    ex._dry_run = True
    return ex


def test_unverified_navigation_mints_no_evidence():
    ex = _executor({"ok": True, "verified": False,
                    "settled": False})
    ctx = ExecutionContext(goal="open example")
    out = ex._dispatch_navigate(
        "https://example.com/a", None, ctx)
    assert "unconfirmed" in out.lower()
    assert Executor._result_failed(out) is True
    assert not ctx.evidence.artifacts


def test_verified_navigation_still_records_evidence():
    ex = _executor({"ok": True, "verified": True,
                    "url": "https://example.com/b"})
    ctx = ExecutionContext(goal="open example")
    out = ex._dispatch_navigate(
        "https://example.com/b", None, ctx)
    assert "Navigated to" in out
    assert ctx.evidence.artifacts


def test_result_failed_catches_not_confirmed_notes():
    assert Executor._result_failed(
        "Navigated (verified: not confirmed)") is True
    assert Executor._result_failed(
        "Clicked (settled: not measured; not confirmed)") is True


def test_scheduled_outcome_landed_unknown_and_fake_done():
    from friday.api.routes.panel import PanelState as Panel
    from friday.human.executor import TaskResult, StepResult
    panel = Panel.__new__(Panel)
    landed = TaskResult(
        "send it", False, [], status="failed",
        detail="step may already have taken effect")
    out = panel._scheduled_outcome(landed)
    assert out["landed_unknown"] is True
    fake = TaskResult(
        "send it", True,
        [StepResult("send", True, "x", effect="unconfirmed")],
        status="done")
    out = panel._scheduled_outcome(fake)
    assert out["status"] == "error"
    honest = TaskResult("noop", True, [], status="done")
    assert panel._scheduled_outcome(honest)["status"] == "done"


def test_profile_notice_never_quarantined_to_none():
    import inspect
    from friday.api.routes import panel as panel_mod
    src = inspect.getsource(panel_mod)
    assert "quarantined to {quarantined}, booted" not in src
    assert "already moved or unresolved" in src
