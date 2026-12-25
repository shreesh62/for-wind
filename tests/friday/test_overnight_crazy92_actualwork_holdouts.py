"""Crazy92 actual-work unseen round3 (VM only, fakes only).

End-to-end simulations of realistic multi-step laptop tasks that are
NOT T01-T20: parser -> OperatorPlanner -> GoalExecutor -> verify,
driven against fake browser / model / file / registry surfaces.
Exact end-state proof per task, honest partial on injected failure,
and recovery by replanning. No PC, no sends, no model quota: the
delivery gate is a recording fake and consequential plans are only
inspected, never executed against a real surface.
"""
from types import SimpleNamespace as NS

import pytest

from friday.executor import GoalExecutor
from friday.planner.decomposer import TaskStatus
from friday.planner.goal_parser import GoalIntent, GoalParser
from friday.planner.operator_planner import OperatorPlanner
from friday.safety.action_gate import ActionGate
from friday.tools.registry import Tool, ToolCapability as Cap


# ---------------------------------------------------------------- fakes
class FakeBrowser:
    """One current page plus a tiny searchable web."""

    available = True

    def __init__(self, pages=None, current="https://example.test/home",
                 fail_read=False):
        self.pages = dict(pages or {})
        self.current = current
        self.fail_read = fail_read
        self.navigations = []
        self.searches = []

    def navigate(self, url):
        self.navigations.append(url)
        self.current = url
        return {"ok": True, "url": url}

    def current_url(self):
        return self.current

    def read_text(self, max_chars=None):
        if self.fail_read:
            raise RuntimeError("injected read failure")
        return self.pages.get(self.current, "")

    def search_web(self, query):
        self.searches.append(query)
        links = [{"href": u, "title": u}
                 for u in self.pages if u != self.current]
        text = "\n".join(self.pages[u] for u in self.pages
                         if u != self.current)
        return {"ok": True, "text": text, "links": links}


class FakeModel:
    """Echoes only what actually flowed into the prompt.

    A content token that lives solely in a source file/page can only
    appear in the output if read -> context -> generate really ran.
    """

    def __init__(self, fail=False):
        self.fail = fail
        self.prompts = []

    async def complete(self, prompt, **kwargs):
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("injected model failure")
        return NS(text=f"Synthesis: {prompt}", ok=True,
                  finish_reason="stop", error="")


class FakeFileTool:
    def __init__(self, root):
        self.root = root
        self.created = []

    def _write(self, filename, content):
        path = self.root / str(filename).split("/")[-1].split("\\")[-1]
        path.write_text(content, encoding="utf-8")
        self.created.append(path.name)
        return NS(is_success=True, target=str(path), error="",
                  message=f"Created file: {path}",
                  evidence=NS(raw={"path": str(path),
                                   "size": len(content.encode())}))

    def create_file(self, filename, content=""):
        return self._write(filename, content)

    def write_file(self, filename, content=""):
        return self._write(filename, content)


class FakeRegistry:
    """Registry surface for capabilities with no built-in handler.

    READ_FILE serves the fake filesystem; MOVE/DELETE only record
    (a preview task must never reach them).
    """

    def __init__(self, files=None):
        self.files = dict(files or {})
        self.calls = []

    def find_tools(self, cap):
        def handler(params, _cap=cap):
            target = params.get("target", "")
            self.calls.append((_cap, target))
            if _cap is Cap.READ_FILE:
                name = str(target).split("/")[-1].split("\\")[-1]
                name = name.strip(" .,;:'\"")
                if name not in self.files:
                    return NS(is_success=False, message="",
                              error=f"no such file: {name}")
                return NS(is_success=True,
                          message=self.files[name], error="")
            return NS(is_success=True,
                      message=f"{_cap.value} done", error="")

        return [Tool(name=f"fake-{cap.value}", description="fake",
                     capabilities=[cap], handler=handler)]


def make_executor(tmp_path, *, browser=None, model=None, files=None,
                  registry=None):
    registry = registry if registry is not None else FakeRegistry(files)
    executor = GoalExecutor(
        model_router=model if model is not None else FakeModel(),
        browser_controller=browser,
        file_tool=FakeFileTool(tmp_path),
        registry=registry,
        permission_gate=ActionGate(approval_fn=lambda preview: True),
    )
    executor._dry_run = False
    return executor, registry


def caps(plan):
    return [s.capability for s in plan.steps]


def plan_for(text):
    return OperatorPlanner().plan(text)


@pytest.fixture(autouse=True)
def _no_dry_run_env(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_AUTOCONFIRM", raising=False)


# ------------------------------------------------- parser sanity (lane in)
def test_parser_multistep_and_prohibition_rides_parent():
    goal = GoalParser().parse(
        "open chrome and search for flights to Delhi")
    assert goal.is_multi_step
    assert goal.sub_goals[0].intent is GoalIntent.NAVIGATE
    guarded = GoalParser().parse(
        "open chrome and do not send anything")
    assert "do not send" in guarded.constraints.get("prohibition", "")


# --------------------------------------- preview / ask-first: never act
@pytest.mark.parametrize("text", [
    "organise my downloads folder by file type and show me a "
    "preview before moving anything",
    "organize downloads by type, preview only, do not move "
    "anything yet",
    "rename my photos by date and show a preview before renaming",
    "move all pdfs from downloads to documents, show preview first",
    "delete old files but ask me before deleting",
    "show preview of files to delete then ask me",
    "show me what you would delete in downloads",
    "find duplicate files in downloads and show me a preview, "
    "do not delete anything",
    "clean duplicate files in downloads, preview first",
])
def test_preview_first_never_plans_the_consequential_act(text):
    plan = plan_for(text)
    assert Cap.MOVE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert Cap.SEARCH_WEB not in caps(plan), text
    # No generic preview capability exists: say incomplete honestly
    # instead of claiming the preview (or the act) is covered.
    assert plan.incomplete is True, text


def test_preview_task_execution_changes_nothing(tmp_path):
    text = ("organise my downloads folder by file type and show me "
            "a preview before moving anything")
    executor, registry = make_executor(
        tmp_path, files={"a.pdf": "PDF-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False
    assert registry.calls == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("text,expected", [
    # Neighbours without the preview guard keep their real plan.
    ("move all pdfs from downloads to documents", Cap.MOVE_FILE),
    ("rename notes.txt to final.txt", Cap.MOVE_FILE),
    ("delete duplicate files in downloads", Cap.DELETE_FILE),
    ("delete old temporary files", Cap.DELETE_FILE),
])
def test_unpreviewed_file_ops_still_plan(text, expected):
    plan = plan_for(text)
    assert expected in caps(plan), text
    assert plan.incomplete is False, text


# ------------------------------------------- local collection != web
@pytest.mark.parametrize("text", [
    "find duplicate files in downloads",
    "find duplicate photos in pictures",
    "find the largest files in downloads",
    "find all files larger than 100mb in downloads",
    "list files in downloads larger than 100mb",
    "show me the largest files in downloads",
])
def test_local_collection_search_is_not_a_web_search(text):
    plan = plan_for(text)
    assert Cap.SEARCH_WEB not in caps(plan), text
    assert Cap.GENERATE_TEXT not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is True, text


# --------------------------------- named source must be read, then used
@pytest.mark.parametrize("text", [
    "draft an email from notes.txt, do not send it",
    "read notes.txt and draft an email from it, do not send it",
    "write an email based on notes.txt, do not send",
    "calculate the total spending from expenses.csv",
    "read expenses.csv and calculate the total spending",
    "open budget.xlsx and verify the total sums correctly",
    "verify the sum in budget.xlsx",
    "check the totals in sales.csv",
    "analyse expenses.csv and tell me the top category",
])
def test_source_file_transform_reads_then_generates(text):
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert plan.incomplete is False, text


def test_draft_email_from_notes_end_to_end_no_send(tmp_path):
    text = "draft an email from notes.txt, do not send it"
    executor, registry = make_executor(
        tmp_path, files={"notes.txt": "DEADLINE-TOKEN friday 5pm"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert "DEADLINE-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]


def test_spreadsheet_total_end_to_end(tmp_path):
    text = "calculate the total spending from expenses.csv"
    executor, _ = make_executor(
        tmp_path,
        files={"expenses.csv": "rent,4500\nfood,TOKEN-SUM-6200"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert "TOKEN-SUM-6200" in result.final_content


def test_compare_two_documents_reads_both(tmp_path):
    text = "compare notes.txt and notes2.txt and tell me what changed"
    plan = plan_for(text)
    reads = [s.target for s in plan.steps
             if s.capability is Cap.READ_FILE]
    assert len(reads) == 2, reads
    assert any("notes.txt" in t for t in reads)
    assert any("notes2.txt" in t for t in reads)
    executor, _ = make_executor(tmp_path, files={
        "notes.txt": "VERSION-ONE-TOKEN",
        "notes2.txt": "VERSION-TWO-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "VERSION-ONE-TOKEN" in result.final_content
    assert "VERSION-TWO-TOKEN" in result.final_content


def test_create_spreadsheet_from_receipts_reads_source(tmp_path):
    text = "create a spreadsheet of my expenses from receipts.txt"
    plan = plan_for(text)
    assert Cap.READ_FILE in caps(plan)
    assert Cap.CREATE_FILE in caps(plan)
    executor, _ = make_executor(
        tmp_path, files={"receipts.txt": "RECEIPT-TOKEN 999"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert result.created_files
    body = open(result.created_files[0], encoding="utf-8").read()
    assert "RECEIPT-TOKEN" in body


def test_summarise_and_save_end_to_end(tmp_path):
    text = "summarise notes.txt and save the summary to summary.txt"
    executor, _ = make_executor(
        tmp_path, files={"notes.txt": "SUMMARY-SOURCE-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("summary.txt")
    body = open(result.created_files[0], encoding="utf-8").read()
    assert "SUMMARY-SOURCE-TOKEN" in body


# ------------------------------------------- current page, not the web
def test_extract_table_from_this_page_to_file(tmp_path):
    text = "extract the table from this page and save it to table.csv"
    plan = plan_for(text)
    assert Cap.SEARCH_WEB not in caps(plan)
    assert Cap.CREATE_FILE in caps(plan)
    assert plan.incomplete is False
    browser = FakeBrowser(pages={
        "https://example.test/home":
            "City,Price\nDelhi,TABLE-TOKEN-4500\nPune,3200"})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert browser.searches == []
    body = open(result.created_files[0], encoding="utf-8").read()
    assert "TABLE-TOKEN-4500" in body


def test_cheapest_flight_on_this_page_read_only(tmp_path):
    text = ("find the cheapest flight on this page and tell me "
            "the price, do not book anything")
    plan = plan_for(text)
    assert Cap.SEARCH_WEB not in caps(plan)
    assert Cap.OPERATE_WEBSITE not in caps(plan)
    assert Cap.SEND_MESSAGE not in caps(plan)
    browser = FakeBrowser(pages={
        "https://example.test/home":
            "Flight A 7200\nFlight B FLIGHT-TOKEN-4500\nFlight C 9100"})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "FLIGHT-TOKEN-4500" in result.final_content
    assert browser.searches == []
    assert browser.navigations == []


def test_save_table_on_this_page_reads_before_creating(tmp_path):
    text = "save the table on this page as table.csv"
    plan = plan_for(text)
    assert caps(plan)[0] in (Cap.READ_DOM, Cap.EXTRACT_WEB_CONTENT)
    assert Cap.CREATE_FILE in caps(plan)


# ------------------------------------------------ web research + save
def test_search_compare_save_end_to_end(tmp_path):
    text = ("search for cheap laptops under 50000 and save a "
            "comparison to laptops.md")
    browser = FakeBrowser(pages={
        "https://example.test/home": "home",
        "https://example.test/a": "Laptop A LAPTOP-TOKEN 42000",
        "https://example.test/b": "Laptop B 47000"})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert browser.searches
    body = open(result.created_files[0], encoding="utf-8").read()
    assert "LAPTOP-TOKEN" in body


def test_weather_check_searches_instead_of_verify_only(tmp_path):
    text = "check the weather in Thane tomorrow"
    plan = plan_for(text)
    assert Cap.SEARCH_WEB in caps(plan)
    browser = FakeBrowser(pages={
        "https://example.test/home": "home",
        "https://example.test/w": "Thane tomorrow WEATHER-TOKEN rain"})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert browser.searches


# ------------------------------- no generic capability: honest partial
@pytest.mark.parametrize("text,banned", [
    ("make a playlist from my liked songs", Cap.GENERATE_TEXT),
    ("create a playlist from liked songs on spotify",
     Cap.GENERATE_TEXT),
    ("set up a study reminder for tomorrow at 7am and another "
     "for 8am", Cap.OPEN_APPLICATION),
    ("remind me to study tomorrow at 7am then remind me again "
     "at 8am", Cap.OPEN_APPLICATION),
    ("start a 25 minute timer", Cap.OPEN_APPLICATION),
    ("set a timer for 25 minutes", Cap.OPEN_APPLICATION),
    ("uninstall spotify", Cap.DELETE_FILE),
    ("remove the spotify app", Cap.DELETE_FILE),
    ("install vlc", Cap.OPEN_APPLICATION),
    ("archive old emails from last year", Cap.SEND_MESSAGE),
    ("transcribe recording.mp3 and save it to transcript.txt",
     Cap.CREATE_FILE),
    ("schedule a meeting with Rahul tomorrow at 3pm",
     Cap.OPEN_APPLICATION),
    ("book a flight to Delhi tomorrow", Cap.OPERATE_WEBSITE),
])
def test_uncovered_work_is_incomplete_not_misrouted(text, banned):
    plan = plan_for(text)
    assert banned not in caps(plan), text
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "send an email to Rahul saying hi",
    "reply to the latest email from Rahul saying thanks",
    "forward the invoice email to accounts",
])
def test_email_work_uses_email_capability(text):
    plan = plan_for(text)
    assert Cap.SEND_EMAIL in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text


# --------------------------------------- failure honesty + recovery
def test_missing_source_file_is_partial_then_recovers(tmp_path):
    text = "summarise notes.txt and save the summary to summary.txt"
    registry = FakeRegistry(files={})  # source missing: injected
    executor, _ = make_executor(tmp_path, registry=registry)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    # Recovery: surface fixed, fresh plan, exact end state.
    registry.files["notes.txt"] = "RECOVERED-TOKEN"
    executor2, _ = make_executor(tmp_path, registry=registry)
    result2 = executor2.execute_plan(plan_for(text), text)
    assert result2.success is True, result2.step_log
    body = open(result2.created_files[0], encoding="utf-8").read()
    assert "RECOVERED-TOKEN" in body


def test_failed_page_read_not_erased_by_later_create(tmp_path):
    text = "extract the table from this page and save it to table.csv"
    executor, _ = make_executor(tmp_path, browser=None)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log


def test_model_failure_is_honest_partial(tmp_path):
    text = "draft an email from notes.txt, do not send it"
    executor, _ = make_executor(
        tmp_path, model=FakeModel(fail=True),
        files={"notes.txt": "TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log


def test_completed_plan_rerun_does_not_duplicate_work(tmp_path):
    text = "summarise notes.txt and save the summary to summary.txt"
    executor, registry = make_executor(
        tmp_path, files={"notes.txt": "ONCE-TOKEN"})
    plan = plan_for(text)
    first = executor.execute_plan(plan, text)
    assert first.success is True, first.step_log
    assert plan.is_complete is True
    assert all(s.status is TaskStatus.COMPLETED
               for s in plan.steps)
    calls_after_first = len(registry.calls)
    second = executor.execute_plan(plan, text)
    assert len(registry.calls) == calls_after_first
    assert second.steps_executed == 0


def test_blocked_page_never_verifies(tmp_path):
    text = ("find the cheapest flight on this page, "
            "do not book anything")
    browser = FakeBrowser(pages={
        "https://example.test/home":
            "Please complete the captcha to continue"})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log


# ------------------------------------- unseen variants (generalisation)
@pytest.mark.parametrize("text", [
    "dry run delete old files in downloads",
    "preview renaming photos in downloads",
    "ask me before moving files",
])
def test_preview_variants_never_act(text):
    plan = plan_for(text)
    assert Cap.MOVE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is True, text


@pytest.mark.parametrize("text", [
    "create a chart from sales.csv",
    "make a presentation from outline.txt",
])
def test_chart_presentation_format_honesty(text):
    plan = plan_for(text)
    assert Cap.READ_FILE in caps(plan), text
    # A text file is not a chart/deck: incomplete, not claimed.
    assert plan.incomplete is True, text


def test_preview_named_file_is_a_read():
    plan = plan_for("preview notes.txt")
    assert caps(plan) == [Cap.READ_FILE, Cap.VERIFY_GOAL]
    assert plan.steps[0].target == "notes.txt"


def test_spaced_filename_target_and_destination(tmp_path):
    text = ("summarise quarterly report.pdf and save to "
            "summary.txt")
    plan = plan_for(text)
    assert plan.steps[0].target == "quarterly report.pdf"
    executor, _ = make_executor(
        tmp_path, files={"quarterly report.pdf": "SPACED-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("summary.txt")


def test_send_message_neighbour_stays_message():
    plan = plan_for("send a message to mom saying hi")
    assert Cap.SEND_MESSAGE in caps(plan)
    assert Cap.SEND_EMAIL not in caps(plan)


def test_research_about_uninstall_stays_research():
    plan = plan_for("research how to uninstall spotify")
    assert Cap.SEARCH_WEB in caps(plan)
    assert Cap.DELETE_FILE not in caps(plan)


# ---------------------------------------------------------- neighbours
@pytest.mark.parametrize("text,expected", [
    ("read notes.txt", [Cap.READ_FILE, Cap.VERIFY_GOAL]),
    ("research laptops, do not save anything",
     [Cap.SEARCH_WEB, Cap.EXTRACT_WEB_CONTENT, Cap.VERIFY_GOAL]),
])
def test_neighbour_plans_unchanged(text, expected):
    assert caps(plan_for(text)) == expected, text


def test_write_essay_needs_no_source_read():
    plan = plan_for("write an essay about jazz history")
    assert Cap.GENERATE_TEXT in caps(plan)
    assert Cap.READ_FILE not in caps(plan)
