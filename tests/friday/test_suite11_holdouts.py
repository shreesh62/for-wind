"""Suite11 holdouts: recurring job belongs to every date its
pattern occurs on (daily 22:00 asked at 23:30 is still today's
schedule), and create-file read-back retries briefly."""
from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

IST = ZoneInfo("Asia/Kolkata")
# Sunday 2026-12-27 23:30 IST: today's 22:00 already passed.
NOW = datetime.datetime(2026, 12, 27, 23, 30,
                        tzinfo=IST).timestamp()


def _panel(tmp_path):
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.conversation.clock = lambda: NOW
    panel.scheduler.clock = lambda: NOW
    return panel


def _answer(out):
    return out.get("answer", "") if isinstance(out, dict) \
        else str(out)


def test_daily_after_time_still_todays_schedule(tmp_path):
    from friday.brain.scheduler import Job
    panel = _panel(tmp_path)
    panel.scheduler.create(Job(
        goal="sone ka reminder", kind="daily",
        daily_time="22:00", toggle="proactive_scheduled",
        created_at=NOW - 86400))
    out = _answer(panel.conversation.handle(
        "mera schedule aaj ka batao", session="s"))
    assert "sone" in out, out


def test_weekly_other_weekday_not_today(tmp_path):
    from friday.brain.scheduler import Job
    panel = _panel(tmp_path)
    # 2026-12-27 is Sunday (weekday 6); Monday job is not today.
    panel.scheduler.create(Job(
        goal="gym reminder", kind="weekly", weekday=0,
        daily_time="07:00", toggle="proactive_scheduled",
        created_at=NOW - 86400))
    out = _answer(panel.conversation.handle(
        "mera schedule aaj ka batao", session="s"))
    assert "gym" not in out, out
    out = _answer(panel.conversation.handle(
        "mera schedule kal ka batao", session="s"))
    assert "gym" in out, out


def test_monthly_pattern_date(tmp_path):
    from friday.brain.scheduler import Job
    panel = _panel(tmp_path)
    panel.scheduler.create(Job(
        goal="bill reminder", kind="monthly", month_day=27,
        daily_time="09:00", toggle="proactive_scheduled",
        created_at=NOW - 40 * 86400))
    out = _answer(panel.conversation.handle(
        "mera schedule aaj ka batao", session="s"))
    assert "bill" in out, out


def test_create_file_readback_retry(tmp_path, monkeypatch):
    """A file momentarily invisible on first read-back but
    present moments later still verifies (no false failure)."""
    import os as _os

    from friday.actions.file_tool import FileTool
    from friday.executor import ExecutionContext, GoalExecutor
    from friday.planner.decomposer import TaskStatus
    from friday.planner.operator_planner import OperatorStep
    from friday.tools.registry import ToolCapability

    ex = GoalExecutor(file_tool=FileTool(output_dir=str(tmp_path)))
    real_getsize = _os.path.getsize
    calls = {"n": 0}

    def flaky(path):
        calls["n"] += 1
        if calls["n"] == 1:
            raise FileNotFoundError(path)
        return real_getsize(path)

    monkeypatch.setattr(_os.path, "getsize", flaky)
    ctx = ExecutionContext(goal="make a file")
    ctx.generated_content = "hello world content"
    step = OperatorStep(
        capability=ToolCapability.CREATE_FILE, tool_name="t",
        target="notes.txt", description="step",
        status=TaskStatus.PENDING, order=0)
    out = ex._execute_step(step, ctx)
    assert out.startswith("Created file:"), out
    assert calls["n"] >= 2
