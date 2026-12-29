"""Tests for friday.executor — GoalExecutor with data flow."""

import tempfile
from unittest.mock import MagicMock
import pytest

from friday.executor import GoalExecutor, ExecutionContext
from friday.actions.file_tool import FileTool
from friday.planner.operator_planner import OperatorPlan, OperatorStep
from friday.tools.registry import ToolCapability


@pytest.fixture
def tmp_dir():
    with tempfile.TemporaryDirectory() as d:
        yield d


class TestExecutionContext:
    def test_add_info_accumulates(self):
        ctx = ExecutionContext(goal="test")
        ctx.add_info("fact 1")
        ctx.add_info("fact 2")
        assert ctx.gathered_info == ["fact 1", "fact 2"]
        assert ctx.combined_info == "fact 1\n\nfact 2"

    def test_empty_info_ignored(self):
        ctx = ExecutionContext(goal="test")
        ctx.add_info("")
        ctx.add_info("   ")
        assert ctx.gathered_info == []


class TestFileTool:
    def test_create_text_file(self, tmp_dir):
        tool = FileTool(output_dir=tmp_dir)
        result = tool.create_file("test.txt", "Hello FRIDAY")
        assert result.is_success is True
        assert result.target.replace("\\", "/").endswith(
            "/test.txt")

    def test_create_and_read(self, tmp_dir):
        tool = FileTool(output_dir=tmp_dir)
        tool.create_file("data.txt", "content here")
        result = tool.read_file("data.txt")
        assert result.is_success is True
        assert result.message == "content here"

    def test_read_nonexistent(self, tmp_dir):
        tool = FileTool(output_dir=tmp_dir)
        result = tool.read_file("nope.txt")
        assert result.is_success is False
        assert result.error_category == "not_found"

    def test_append(self, tmp_dir):
        tool = FileTool(output_dir=tmp_dir)
        tool.create_file("log.txt", "line1\n")
        tool.append_file("log.txt", "line2\n")
        result = tool.read_file("log.txt")
        assert result.message == "line1 line2"

    def test_delete(self, tmp_dir):
        tool = FileTool(output_dir=tmp_dir)
        tool.create_file("temp.txt", "x")
        # Recycle is exact-approval gated, even for a file
        # this tool just created.
        assert tool.delete_file(
            "temp.txt").is_success is False
        result = tool.delete_file("temp.txt", approved=True)
        assert result.is_success is True

    def test_html_format(self, tmp_dir):
        tool = FileTool(output_dir=tmp_dir)
        result = tool.create_file("page.html", "Hello\nWorld")
        assert result.is_success is True
        read = tool.read_file("page.html")
        assert read.message == (
            "<!doctype html><html><head>"
            "<meta charset='utf-8'></head><body>"
            "<p>Hello</p><p>World</p></body></html>")


class TestGoalExecutor:
    def _make_plan(self, capabilities):
        """Build a plan from a list of (capability, target, desc)."""
        plan = OperatorPlan(goal_text="test goal")
        for i, (cap, target, desc) in enumerate(capabilities):
            plan.steps.append(OperatorStep(
                capability=cap, tool_name="x", target=target,
                description=desc, order=i,
            ))
        return plan

    def test_file_creation_flow(self, tmp_dir):
        """Generate content then create file — data flows."""
        # Mock model router that returns content
        router = MagicMock()
        async def fake_complete(prompt, **kwargs):
            from friday.models.router import ModelResponse
            return ModelResponse(text="Generated report content", model_used="m", provider="p")
        router.complete = fake_complete

        executor = GoalExecutor(
            model_router=router,
            browser_controller=None,
            file_tool=FileTool(output_dir=tmp_dir),
        )

        plan = self._make_plan([
            (ToolCapability.GENERATE_TEXT, "write report", "Generate report"),
            (ToolCapability.CREATE_FILE, "report.txt", "Create file"),
        ])

        result = executor.execute_plan(plan, "Create a report")

        assert result.success is True
        assert len(result.created_files) == 1, (
            result.step_log, result.withheld)
        assert result.steps_executed == 2

    def test_skipped_steps_counted(self, tmp_dir):
        executor = GoalExecutor(file_tool=FileTool(output_dir=tmp_dir))
        plan = self._make_plan([
            (ToolCapability.OPEN_APPLICATION, "chrome", "Open Chrome"),
        ])
        plan.steps[0].can_skip = True
        plan.steps[0].skip_reason = "already running"

        result = executor.execute_plan(plan, "Open Chrome")
        assert result.steps_skipped == 1
        assert result.steps_executed == 0

    def test_generated_content_feeds_file(self, tmp_dir):
        """Content generated in one step is written by the file step."""
        router = MagicMock()
        async def fake_complete(prompt, **kwargs):
            from friday.models.router import ModelResponse
            return ModelResponse(text="UNIQUE_CONTENT_12345", model_used="m", provider="p")
        router.complete = fake_complete

        ft = FileTool(output_dir=tmp_dir)
        executor = GoalExecutor(model_router=router, file_tool=ft)

        plan = self._make_plan([
            (ToolCapability.GENERATE_TEXT, "content", "Generate"),
            (ToolCapability.CREATE_FILE, "out.txt", "Save"),
        ])
        result = executor.execute_plan(plan, "Generate and save content")

        # Read the created file — should contain the generated content
        assert len(result.created_files) == 1, (
            result.step_log, result.withheld)
        read = ft.read_file(result.created_files[0])
        assert "UNIQUE_CONTENT_12345" in read.message

    def test_verify_goal_for_file_task(self, tmp_dir):
        executor = GoalExecutor(file_tool=FileTool(output_dir=tmp_dir))
        ctx = ExecutionContext(goal="create a report file")
        # No files created
        assert executor._verify_goal("create a report file", ctx) is False
        # File created
        ctx.created_files.append("report.txt")
        assert executor._verify_goal("create a report file", ctx) is True

    def test_filename_inference(self, tmp_dir):
        executor = GoalExecutor(file_tool=FileTool(output_dir=tmp_dir))
        ctx = ExecutionContext(goal="create a word report about laptops")
        fname = executor._infer_filename("report", ctx)
        assert fname == "create_a_word_report.docx"

    def test_target_to_url(self, tmp_dir):
        executor = GoalExecutor(file_tool=FileTool(output_dir=tmp_dir))
        # Axiom 15: real URLs/hosts resolve; bare app/site names do NOT (no map).
        assert executor._target_to_url("example.com") == "https://example.com"
        assert executor._target_to_url("https://docs.example.org/x") == "https://docs.example.org/x"
        assert executor._target_to_url("www.example.net") == "https://www.example.net"
        assert executor._target_to_url("instagram") is None  # bare app name → discovered generically
        assert executor._target_to_url("notepad") is None


class TestBuildWorldState:
    """Regression tests for `_build_world_state`.

    Previously this always passed `elements=[]`, so BrowserAdapter had nothing
    to resolve against and every primitive click/type silently failed. The fix
    populates live interactive elements via `observe_interactive()`.
    """

    def _fake_browser(self, snap):
        b = MagicMock()
        b.available = True
        b.current_url.return_value = snap.get("url", "")
        b.observe_interactive.return_value = snap
        return b

    def test_world_state_populates_elements_from_observe(self):
        snap = {
            "ok": True,
            "url": "https://example.com",
            "title": "Example",
            "elements": [
                {"index": 0, "role": "button", "tag": "button", "text": "Submit",
                 "editable": False, "selector": "#submit", "in_view": True,
                 "x": 120, "y": 210},
                {"index": 1, "role": "textbox", "tag": "input", "text": "Email",
                 "editable": True, "selector": "#email", "in_view": True,
                 "x": 100, "y": 50},
            ],
        }
        ex = GoalExecutor(browser_controller=self._fake_browser(snap))
        ws = ex._build_world_state()
        assert ws.browser_connected is True
        assert ws.browser_url == "https://example.com"
        # The bug: this list used to always be empty.
        assert len(ws.browser_elements) == 2
        assert [e.text for e in ws.browser_elements] == [
            "Submit", "Email"]
        # editable -> not clickable; non-editable -> clickable
        by_text = {e.text: e for e in ws.browser_elements}
        assert by_text["Submit"].clickable is True
        assert by_text["Email"].clickable is False
        assert by_text["Submit"].selector == "#submit"
        assert by_text["Submit"].bbox is not None

    def test_world_state_handles_observe_failure_gracefully(self):
        b = MagicMock()
        b.available = True
        b.current_url.return_value = "https://x.com"
        b.observe_interactive.side_effect = RuntimeError("context destroyed")
        ex = GoalExecutor(browser_controller=b)
        ws = ex._build_world_state()
        # No crash, and unknown is not "connected with zero elements":
        # a failed observe must not let adapters resolve targets
        # against a blind browser state (audit callers11).
        assert ws.browser_connected is False
        assert ws.browser_elements == []

    def test_world_state_no_browser_is_empty(self):
        ex = GoalExecutor(browser_controller=None)
        ws = ex._build_world_state()
        assert ws.browser_elements == []
        assert ws.browser_connected is False
