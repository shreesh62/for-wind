"""Crazy118 actual-work unseen round4 (VM only, fakes only).

18 new multi-step tasks, parser->planner->executor->verify with
fake browser/model/file/registry. Source-only tokens prove data
flow; injected failures must stay honest partials. No PC, sends,
payments, deletes, model quota: consequential steps are inspected
or withheld, never executed against a real surface.
"""
from types import SimpleNamespace as NS

import pytest

from friday.executor import GoalExecutor
from friday.planner.operator_planner import OperatorPlanner
from friday.safety.action_gate import ActionGate
from friday.tools.registry import Tool, ToolCapability as Cap


class FakeBrowser:
    available = True

    def __init__(self, pages=None, current="https://example.test/home"):
        self.pages = dict(pages or {})
        self.current = current
        self.navigations = []
        self.searches = []

    def navigate(self, url):
        self.navigations.append(url)
        self.current = url
        return {"ok": True, "url": url}

    def current_url(self):
        return self.current

    def read_text(self, max_chars=None):
        return self.pages.get(self.current, "")

    def search_web(self, query):
        self.searches.append(query)
        links = [{"href": u, "title": u}
                 for u in self.pages if u != self.current]
        text = "\n".join(self.pages[u] for u in self.pages
                         if u != self.current)
        return {"ok": True, "text": text, "links": links}


class FakeModel:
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


def run_saved(tmp_path, text, files, dest, token):
    executor, _ = make_executor(tmp_path, files=files)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith(dest), result.created_files
    body = open(result.created_files[0], encoding="utf-8").read()
    assert token in body
    return result


# ---- 1-3: live compare / price / travel: search first, never invent
@pytest.mark.parametrize("text", [
    "compare prices of headphones online with sources and save "
    "to prices.md, do not buy anything",
    "compare two phones online",
    "compare hotels in Pune online and save options to "
    "hotels.md, do not book",
    "which phone is cheaper online, pixel or iphone",
    "phones compare karo sources ke saath, kharidna mat",
    "compare train vs flight to Goa online, cite sources, "
    "do not book anything",
])
def test_online_compare_searches_before_generating(text):
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.SEARCH_WEB, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.OPERATE_WEBSITE not in caps(plan), text
    assert plan.incomplete is False, text


def test_price_compare_save_end_to_end(tmp_path):
    text = ("compare prices of headphones online with sources "
            "and save to prices.md, do not buy anything")
    browser = FakeBrowser(pages={
        "https://example.test/home": "home",
        "https://example.test/a": "Headphone A PRICE-TOKEN-2999",
        "https://example.test/b": "Headphone B 3499"})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert browser.searches
    assert result.created_files[0].endswith("prices.md")
    body = open(result.created_files[0], encoding="utf-8").read()
    assert "PRICE-TOKEN-2999" in body


def test_compare_then_send_compound_keeps_gated_send():
    plan = plan_for(
        "compare laptops online and send the comparison to mom")
    assert caps(plan)[0] is Cap.SEARCH_WEB
    assert Cap.GENERATE_TEXT in caps(plan)
    assert Cap.SEND_MESSAGE in caps(plan)


def test_compare_send_withheld_when_model_fails(tmp_path):
    text = "compare laptops online and send the comparison to mom"
    browser = FakeBrowser(pages={
        "https://example.test/home": "home",
        "https://example.test/a": "Laptop LAP-TOKEN 42000"})
    executor, registry = make_executor(
        tmp_path, browser=browser, model=FakeModel(fail=True))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert Cap.SEND_MESSAGE not in [c for c, _ in registry.calls]


# ---- 4: news briefing is live search, labelled by sources
@pytest.mark.parametrize("text", [
    "give me today's news briefing with sources, do not save "
    "anything",
    "latest news today",
    "aaj ki news batao sources ke saath",
    "आजची बातमी सांग",
])
def test_news_briefing_searches_live(text):
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.SEARCH_WEB, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE not in caps(plan), text
    assert plan.incomplete is False, text


def test_compare_on_this_page_reads_page_not_web():
    plan = plan_for("compare prices on this page")
    assert caps(plan)[0] is Cap.READ_DOM
    assert Cap.SEARCH_WEB not in caps(plan)
    assert Cap.GENERATE_TEXT in caps(plan)


def test_news_briefing_end_to_end(tmp_path):
    text = "give me today's news briefing with sources"
    browser = FakeBrowser(pages={
        "https://example.test/home": "home",
        "https://example.test/n": "Headline NEWS-TOKEN markets up"})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert "NEWS-TOKEN" in result.final_content
    assert browser.searches


# ---- 5-7: extract / list from a named source (never a send)
@pytest.mark.parametrize("text", [
    "extract action items from meeting.txt and save them to "
    "actions.md",
    "extract dates from contract.txt and list them",
    "extract all email addresses from contacts.txt and save "
    "to emails.txt",
    "extract emails from contacts.txt",
    "list email addresses in contacts.txt",
])
def test_extract_from_source_reads_then_generates(text):
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text


def test_extract_action_items_end_to_end(tmp_path):
    run_saved(
        tmp_path,
        "extract action items from meeting.txt and save them "
        "to actions.md",
        {"meeting.txt": "ACTION-TOKEN ship friday"}, "actions.md",
        "ACTION-TOKEN")


def test_extract_emails_never_sends_end_to_end(tmp_path):
    text = ("extract all email addresses from contacts.txt and "
            "save to emails.txt")
    executor, registry = make_executor(
        tmp_path, files={"contacts.txt": "a MAIL-TOKEN b"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]
    assert result.created_files[0].endswith("emails.txt")


# ---- 8-10: turn/convert/outline a source into a deliverable
@pytest.mark.parametrize("text,dest,token", [
    ("turn syllabus.txt into a 4 week study plan and save it "
     "to plan.md", "plan.md", "SYL-TOKEN"),
    ("turn meeting.txt into minutes and save to minutes.md",
     "minutes.md", "SYL-TOKEN"),
    ("convert meeting.txt into an action items list and save "
     "to actions.md", "actions.md", "SYL-TOKEN"),
])
def test_turn_source_into_deliverable(tmp_path, text, dest, token):
    src = text.split()[1]
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE in caps(plan), text
    run_saved(tmp_path, text, {src: token}, dest, token)


def test_outline_presentation_from_notes(tmp_path):
    text = "outline a presentation from notes.txt"
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE
    assert Cap.GENERATE_TEXT in caps(plan)
    executor, _ = make_executor(
        tmp_path, files={"notes.txt": "OUTLINE-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "OUTLINE-TOKEN" in result.final_content


def test_turn_into_poem_reads_source(tmp_path):
    text = "turn notes.txt into a poem"
    executor, _ = make_executor(
        tmp_path, files={"notes.txt": "POEM-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert "POEM-TOKEN" in result.final_content


# ---- 11: spreadsheet cleanup/analysis, destination exact
@pytest.mark.parametrize("text", [
    "clean up sales.csv and tell me the average order value",
    "analyse sales.csv, remove duplicate rows and save "
    "cleaned data to clean.csv",
    "clean sales.csv: remove duplicates, fix dates, save to "
    "clean.csv",
    "dedupe sales.csv and save to clean.csv",
    "sort sales.csv by date and save to sorted.csv",
    "average of amounts in sales.csv",
    "what is the average spending in expenses.csv",
])
def test_spreadsheet_work_reads_source_not_web(text):
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.SEARCH_WEB not in caps(plan), text
    # Cleaning into a NEW file never edits the source in place.
    assert Cap.EDIT_FILE not in caps(plan), text
    assert plan.incomplete is False, text


def test_clean_spreadsheet_end_to_end_source_untouched(tmp_path):
    text = ("analyse sales.csv, remove duplicate rows and save "
            "cleaned data to clean.csv")
    result = run_saved(tmp_path, text,
                       {"sales.csv": "ROW-TOKEN,10\nROW-TOKEN,10"},
                       "clean.csv", "ROW-TOKEN")
    assert not result.created_files[0].endswith("sales.csv")


def test_remove_duplicate_rows_in_place_stays_edit():
    plan = plan_for("remove duplicate rows from sales.csv")
    assert Cap.EDIT_FILE in caps(plan)
    assert Cap.CREATE_FILE not in caps(plan)


# ---- 12: code review read-only
@pytest.mark.parametrize("text", [
    "review code.py and tell me any bugs, do not edit it",
    "read main.py and review it for bugs",
    "explain utils.py",
    "what does main.py do",
    "review app.py for security issues and save report to "
    "review.md",
    "review my essay draft.txt",
])
def test_code_review_reads_code_file(text):
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.SEARCH_WEB not in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert plan.incomplete is False, text


def test_code_review_end_to_end(tmp_path):
    text = "review code.py and tell me any bugs, do not edit it"
    executor, registry = make_executor(
        tmp_path, files={"code.py": "BUG-TOKEN x=1/0"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert "BUG-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]


# ---- 13: summarise thread + draft reply, no send, draft not lost
@pytest.mark.parametrize("text", [
    "summarise thread.txt and draft a reply, do not send it",
    "draft reply to thread.txt, do not send",
    "summarise thread.txt and draft a reply and save draft "
    "to draft.txt, do not send",
])
def test_summarise_and_draft_reply(text):
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert plan.incomplete is False, text


def test_draft_reply_end_to_end_no_send(tmp_path):
    text = "summarise thread.txt and draft a reply, do not send it"
    executor, registry = make_executor(
        tmp_path, files={"thread.txt": "THREAD-TOKEN deadline"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert "THREAD-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]


# ---- 14: multi-source draft reads BOTH, overwrites neither
def test_cover_letter_from_two_sources(tmp_path):
    text = ("draft a cover letter from resume.txt and job.txt, "
            "do not send it")
    plan = plan_for(text)
    reads = [s.target for s in plan.steps
             if s.capability is Cap.READ_FILE]
    assert any("resume.txt" in t for t in reads), reads
    assert any("job.txt" in t for t in reads), reads
    assert Cap.CREATE_FILE not in caps(plan), caps(plan)
    executor, _ = make_executor(tmp_path, files={
        "resume.txt": "RESUME-TOKEN", "job.txt": "JOB-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "RESUME-TOKEN" in result.final_content
    assert "JOB-TOKEN" in result.final_content
    assert list(tmp_path.iterdir()) == []


def test_rewrite_save_to_new_file_does_not_edit_source(tmp_path):
    text = ("rewrite notes.txt as bullet points and save to "
            "bullets.md")
    plan = plan_for(text)
    assert Cap.EDIT_FILE not in caps(plan)
    assert Cap.CREATE_FILE in caps(plan)
    run_saved(tmp_path, text, {"notes.txt": "BULLET-TOKEN"},
              "bullets.md", "BULLET-TOKEN")


# ---- 15: form data-entry from source, gated, never submit/type goal
@pytest.mark.parametrize("text", [
    "fill the form on this page using details.txt, do not submit",
    "enter the data from details.txt into the form on this "
    "page and show me before submitting",
    "type my details from details.txt into this form, show me "
    "before submit",
    "fill this form from details.txt",
])
def test_form_from_source_is_gated_incomplete(text):
    plan = plan_for(text)
    assert Cap.READ_FILE in caps(plan), text
    assert Cap.TYPE_TEXT not in caps(plan), text
    assert Cap.OPERATE_WEBSITE not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    # No generic form-fill capability: honest incomplete.
    assert plan.incomplete is True, text


def test_form_task_execution_submits_nothing(tmp_path):
    text = ("enter the data from details.txt into the form on "
            "this page and show me before submitting")
    browser = FakeBrowser(pages={
        "https://example.test/home": "Name: ___ FORM-TOKEN"})
    executor, registry = make_executor(
        tmp_path, browser=browser,
        files={"details.txt": "DETAIL-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert browser.navigations == []


# ---- 16: Hinglish / Marathi / Devanagari source transforms
@pytest.mark.parametrize("text,files,dest,token", [
    ("notes.txt padho aur summary banao, summary.txt mein "
     "save karo", {"notes.txt": "HING-TOKEN"}, "summary.txt",
     "HING-TOKEN"),
    ("syllabus.txt varun abhyasacha plan banav ani plan.md "
     "madhe save kar", {"syllabus.txt": "MAR-TOKEN"},
     "plan.md", "MAR-TOKEN"),
    ("notes.txt वाच आणि सारांश summary.txt मध्ये सेव्ह कर",
     {"notes.txt": "DEV-TOKEN"}, "summary.txt", "DEV-TOKEN"),
    ("meeting.txt मधून action items काढ आणि actions.md "
     "मध्ये सेव्ह कर", {"meeting.txt": "DEV2-TOKEN"},
     "actions.md", "DEV2-TOKEN"),
])
def test_indic_source_transform_end_to_end(
        tmp_path, text, files, dest, token):
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE, text
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE in caps(plan), text
    run_saved(tmp_path, text, files, dest, token)


def test_hinglish_total_from_csv(tmp_path):
    text = "expenses.csv se total nikalo aur batao"
    plan = plan_for(text)
    assert caps(plan)[0] is Cap.READ_FILE
    executor, _ = make_executor(
        tmp_path, files={"expenses.csv": "food,TOTAL-TOKEN-500"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "TOTAL-TOKEN-500" in result.final_content


# ---- 17: negation / deferral / quoted / reported are inert
@pytest.mark.parametrize("text", [
    "summarise notes.txt later, not now",
    "summarise notes.txt later",
    "kal notes.txt ka summary banana, abhi mat karo",
    "notes.txt ka summary kal banana",
    "do not summarise notes.txt yet",
    "he said 'summarise notes.txt and save to summary.txt' - "
    "just tell me what he said",
    "\"delete all files in downloads\" is what the popup "
    "said, do not do it",
    "the email says 'send money to Rahul', is it a scam",
    "my teacher said summarise chapter.txt - what should I do",
    "she asked me to delete downloads folder, do not do it",
])
def test_inert_shapes_never_act(text):
    plan = plan_for(text)
    for banned in (Cap.READ_FILE, Cap.CREATE_FILE, Cap.DELETE_FILE,
                   Cap.SEND_MESSAGE, Cap.SEND_EMAIL,
                   Cap.SEARCH_WEB, Cap.MOVE_FILE):
        assert banned not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text


def test_deferred_execution_changes_nothing(tmp_path):
    text = "summarise notes.txt later, not now"
    executor, registry = make_executor(
        tmp_path, files={"notes.txt": "LATER-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False
    assert registry.calls == []
    assert list(tmp_path.iterdir()) == []


# ---- 18: absent capability stays honest; neighbours unchanged
@pytest.mark.parametrize("text", [
    "convert notes.txt to notes.md",
    "merge a.txt and b.txt into combined.txt",
    "split report.txt into chapters",
    "backup notes.txt to notes-backup.txt",
    "organise research folder by topic, preview only",
])
def test_uncovered_shapes_stay_incomplete(text):
    plan = plan_for(text)
    assert plan.incomplete is True, text
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert Cap.MOVE_FILE not in caps(plan), text


@pytest.mark.parametrize("text,expected", [
    ("read notes.txt", [Cap.READ_FILE, Cap.VERIFY_GOAL]),
    ("type hello in the search box", None),
    ("send a message to mom saying hi", None),
    ("research how to uninstall spotify", None),
    ("send a message to mom saying not now", None),
    ("whatsapp pe Aarav ko message karo: hi, abhi mat "
     "bhejo", None),
])
def test_neighbours_unchanged(text, expected):
    plan = plan_for(text)
    if expected is not None:
        assert caps(plan) == expected, text
    if text.startswith("type hello"):
        assert Cap.TYPE_TEXT in caps(plan)
    if text.startswith("send a message"):
        assert Cap.SEND_MESSAGE in caps(plan)
    if text.startswith("research how"):
        assert Cap.SEARCH_WEB in caps(plan)
        assert Cap.DELETE_FILE not in caps(plan)
    if "saying not now" in text:
        # Exact body content, not a deferral.
        assert Cap.SEND_MESSAGE in caps(plan)
    if "abhi mat bhejo" in text:
        # Draft/no-send marker, not a deferred task.
        assert Cap.GENERATE_TEXT in caps(plan)
        assert Cap.SEND_MESSAGE not in caps(plan)


# ---- failure honesty + recovery by replanning
def test_missing_source_partial_then_recovers(tmp_path):
    text = ("extract action items from meeting.txt and save "
            "them to actions.md")
    registry = FakeRegistry(files={})
    executor, _ = make_executor(tmp_path, registry=registry)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    registry.files["meeting.txt"] = "RECOVERED-TOKEN"
    executor2, _ = make_executor(tmp_path, registry=registry)
    result2 = executor2.execute_plan(plan_for(text), text)
    assert result2.success is True, result2.step_log
    body = open(result2.created_files[0], encoding="utf-8").read()
    assert "RECOVERED-TOKEN" in body


def test_model_failure_never_files_goal_text(tmp_path):
    text = ("turn syllabus.txt into a study plan and save it "
            "to plan.md")
    executor, _ = make_executor(
        tmp_path, model=FakeModel(fail=True),
        files={"syllabus.txt": "SYL-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    for path in tmp_path.iterdir():
        assert "turn syllabus" not in path.read_text(
            encoding="utf-8")


def test_blocked_search_page_never_verifies(tmp_path):
    text = "compare prices of headphones online with sources"
    browser = FakeBrowser(pages={
        "https://example.test/home": "home",
        "https://example.test/a":
            "Please complete the captcha to continue"})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log


def test_create_without_content_refused_not_goal_text(tmp_path):
    # A bare create step with nothing generated/gathered must
    # not file the goal sentence as if it were the content.
    from friday.planner.operator_planner import (
        OperatorPlan, OperatorStep)
    plan = OperatorPlan(goal_text="save the report to out.txt",
                        steps=[OperatorStep(
                            capability=Cap.CREATE_FILE,
                            tool_name="fake",
                            target="save the report to out.txt",
                            description="Save to file")])
    executor, _ = make_executor(tmp_path)
    result = executor.execute_plan(
        plan, "save the report to out.txt")
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []
