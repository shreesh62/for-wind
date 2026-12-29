"""Crazy172 actual-work unseen round7 (VM only, fakes only).

Deeper than crazy146: length-constrained summary identity,
table-to-sheet shape, price compare with units/currency,
rename/organise preview + duplicates report-only, unit/
currency/date conversion, draft-only email/report, meeting
action items with owners/dates, cited research with
sponsored/wrong-entity vetoes in the binding, spreadsheet
total verification vs formula-add honesty, presentation
outline vs pptx honesty, translate/proofread preservation,
conditional/reported/thinking inert, ambiguous-source
needs-choice, and executor failure read-backs (empty,
locked, corrupt, partial, model failure). EN/HI/MR/
Devanagari. No PC, sends, payments, deletes, quota.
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
    """files: name -> content, or ("error", message)."""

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
                value = self.files[name]
                if isinstance(value, tuple):
                    return NS(is_success=False, message="",
                              error=value[1])
                return NS(is_success=True, message=value,
                          error="")
            return NS(is_success=True,
                      message=f"{_cap.value} done", error="")

        return [Tool(name=f"fake-{cap.value}", description="fake",
                     capabilities=[cap], handler=handler)]


def make_executor(tmp_path, *, browser=None, model=None, files=None):
    registry = FakeRegistry(files)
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


def reads(plan):
    return [s.target for s in plan.steps
            if s.capability is Cap.READ_FILE]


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


def inert(tmp_path, text, banned=(Cap.MOVE_FILE, Cap.DELETE_FILE,
                                  Cap.CREATE_FILE, Cap.SEND_MESSAGE,
                                  Cap.SEND_EMAIL, Cap.OPERATE_WEBSITE,
                                  Cap.UPLOAD_FILE, Cap.EDIT_FILE)):
    plan = plan_for(text)
    for cap in banned:
        assert cap not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "R", "notes.txt": "N",
                         "data.csv": "x"})
    assert executor.execute_plan(plan, text).success is False
    assert list(tmp_path.iterdir()) == []
    return plan


# 1 length-constrained summary: exact source, constraint kept
@pytest.mark.parametrize("text,dest", [
    ("summarise report.txt in exactly 50 words and save to "
     "short.md", "short.md"),
    ("summarise report.txt in exactly two sentences and save "
     "to short.md", "short.md"),
])
def test_summary_length_constraint_saved(tmp_path, text, dest):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], reads(plan)
    assert Cap.CREATE_FILE in caps(plan)
    assert plan.incomplete is False
    run_saved(tmp_path, text, {"report.txt": "REPORT-TOKEN body"},
              dest, "REPORT-TOKEN")


@pytest.mark.parametrize("text", [
    "summarise report.txt in 3 bullet points, do not save",
    "summarise report.txt in one line",
    "report.txt cha 50 shabdat saransh sang",
    "रिपोर्ट.txt चा सारांश ३ मुद्द्यांत दे",
])
def test_summary_length_constraint_no_save(tmp_path, text):
    plan = plan_for(text)
    assert len(reads(plan)) == 1, (text, reads(plan))
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.GENERATE_TEXT in caps(plan) or \
        Cap.SUMMARIZE in caps(plan), text
    src = reads(plan)[0]
    executor, _ = make_executor(tmp_path, files={src: "SUM-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "SUM-TOKEN" in result.final_content
    assert list(tmp_path.iterdir()) == []


# 2 table extraction to sheet shape, every frame reads source
@pytest.mark.parametrize("text", [
    "extract the table from marks.txt into a spreadsheet "
    "shape and save to marks.csv",
    "marks.txt madhil table kadhun marks.csv madhe save kar",
    "marks.txt madhun table kadha ani marks.csv madhe save kara",
    "table kadhun marks.csv madhe save kar marks.txt madhun",
    "टेबल काढून marks.csv मध्ये सेव्ह कर marks.txt मधून",
    "marks.txt se table nikalo aur marks.csv me save karo",
])
def test_table_to_sheet_reads_source(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["marks.txt"], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {"marks.txt": "TABLE-TOKEN,9"},
              "marks.csv", "TABLE-TOKEN")


# 3 compare two files/prices with units and currency
@pytest.mark.parametrize("text", [
    "compare price-a.txt and price-b.txt in rupees per kg, "
    "tell me which is cheaper",
    "compare quote1.txt and quote2.txt, convert dollars to "
    "rupees before comparing",
    "compare prices in a.txt and b.txt per litre",
    "compare a.txt vs b.txt prices",
    "which is cheaper, the item in a.txt or b.txt",
    "a.txt ani b.txt chi kimmat compare kar, konta swast "
    "ahe sang",
])
def test_compare_prices_reads_both(tmp_path, text):
    plan = plan_for(text)
    srcs = reads(plan)
    assert len(srcs) == 2, (text, srcs)
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert Cap.SEARCH_WEB not in caps(plan), text
    executor, _ = make_executor(
        tmp_path, files={srcs[0]: "FIRST-TOKEN 100",
                         srcs[1]: "SECOND-TOKEN 90"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "FIRST-TOKEN" in result.final_content
    assert "SECOND-TOKEN" in result.final_content


# 4 rename/organise preview gated, duplicates report-only
@pytest.mark.parametrize("text", [
    "rename all invoices in billing folder to INV-001 "
    "pattern, preview only do not rename",
    "invoices rename karaycha preview dakhav, ajun rename "
    "karu nako",
    "organise downloads by type preview only, do not move "
    "anything",
    "downloads madhle files prakaranusar lavaycha preview "
    "dakhav, kahihi halvu nako",
    "find duplicate files in documents, report only do not "
    "delete",
    "duplicate files shodh, fakt report de, delete karu nako",
    "duplicate files dhundo, sirf report do, delete mat karo",
    "show preview of organising downloads, do not move",
])
def test_preview_and_duplicates_inert(tmp_path, text):
    inert(tmp_path, text)


# 5 unit / currency / date conversion
@pytest.mark.parametrize("text", [
    "convert 5 kg to pounds",
    "convert 100 dollars to rupees",
    "convert 98.6 fahrenheit to celsius",
    "convert 25/12/2026 to ISO date format",
    "convert 01/02/2026 to YYYY-MM-DD format",
    "convert 25 December 2026 to ISO format",
    "convert 2026-12-25 to DD/MM/YYYY",
])
def test_bare_conversion_generates_never_deletes(text):
    plan = plan_for(text)
    assert Cap.GENERATE_TEXT in caps(plan), (text, caps(plan))
    assert Cap.DELETE_FILE not in caps(plan), text
    assert Cap.CREATE_FILE not in caps(plan), text
    assert plan.incomplete is False, text


@pytest.mark.parametrize("text,src,dest", [
    ("convert date in dates.txt from DD/MM/YYYY to "
     "YYYY-MM-DD and save to dates-iso.txt",
     "dates.txt", "dates-iso.txt"),
    ("dates.txt madhle dates ISO format madhe badal ani "
     "dates-iso.txt madhe save kar",
     "dates.txt", "dates-iso.txt"),
    ("change date format in dates.txt and save to "
     "dates-iso.txt", "dates.txt", "dates-iso.txt"),
    ("reformat dates in dates.txt to ISO and save to "
     "dates-iso.txt", "dates.txt", "dates-iso.txt"),
    ("convert 2 litres to millilitres in recipe.txt and "
     "save to recipe-ml.txt", "recipe.txt", "recipe-ml.txt"),
    ("convert currency in prices.txt to rupees and save to "
     "prices-inr.txt", "prices.txt", "prices-inr.txt"),
    ("convert rupees to dollars in prices.txt and save to "
     "prices-usd.txt", "prices.txt", "prices-usd.txt"),
])
def test_conversion_in_document_new_file(tmp_path, text, src, dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "CONVERT-TOKEN value"},
              dest, "CONVERT-TOKEN")


# 6 draft email/report from notes: draft only, never send
@pytest.mark.parametrize("text", [
    "draft an email to my teacher using notes.txt, do not "
    "send it",
    "draft email from notes.txt to teacher, do not send",
    "email cha draft notes.txt madhun bana, send karu nako",
    "teacher la email cha draft notes.txt varun bana, "
    "send karu nako",
    "शिक्षकांना ईमेलचा ड्राफ्ट notes.txt वरून बनवा, पाठवू नका",
    "notes.txt se email ka draft banao, bhejo mat",
])
def test_draft_email_from_notes_no_send(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["notes.txt"], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text
    executor, registry = make_executor(
        tmp_path, files={"notes.txt": "DRAFT-TOKEN leave request"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "DRAFT-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("text", [
    "draft a report from notes.txt and save to "
    "report-draft.md, do not send anywhere",
])
def test_draft_report_saved_no_send(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["notes.txt"]
    assert Cap.SEND_EMAIL not in caps(plan)
    run_saved(tmp_path, text, {"notes.txt": "REPORT-TOKEN"},
              "report-draft.md", "REPORT-TOKEN")


def test_draft_report_marathi_no_send(tmp_path):
    text = "notes.txt varun report cha draft bana, pathvu nako"
    plan = plan_for(text)
    assert reads(plan) == ["notes.txt"], reads(plan)
    assert Cap.SEND_EMAIL not in caps(plan)
    assert Cap.SEND_MESSAGE not in caps(plan)
    executor, _ = make_executor(
        tmp_path, files={"notes.txt": "MR-DRAFT-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "MR-DRAFT-TOKEN" in result.final_content


# 7 meeting notes to action items with owners/dates
@pytest.mark.parametrize("text,src", [
    ("extract action items with owners and due dates from "
     "sync.txt", "sync.txt"),
    ("meeting.txt madhun action items owners dates sahit "
     "kadha", "meeting.txt"),
    ("sync.txt se action items nikalo owners aur dates ke "
     "saath", "sync.txt"),
    ("sync.txt मधून action items काढा owners आणि dates सहित",
     "sync.txt"),
])
def test_action_items_owners_dates(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    executor, _ = make_executor(
        tmp_path, files={src: "ACTION-TOKEN Priya Friday"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "ACTION-TOKEN" in result.final_content


def test_action_items_marathi_saved(tmp_path):
    text = ("meeting notes in sync.txt la action items madhe "
            "badal, owners ani dates sahit, sync-actions.md "
            "madhe save kar")
    plan = plan_for(text)
    assert reads(plan) == ["sync.txt"], reads(plan)
    run_saved(tmp_path, text, {"sync.txt": "MEET-TOKEN"},
              "sync-actions.md", "MEET-TOKEN")


# 8 research compare: citations, sponsored/wrong-entity veto
@pytest.mark.parametrize("text", [
    "research best budget laptop under 50000, compare "
    "sources with citations, ignore sponsored results",
    "compare laptops from sources, cite every claim, do not "
    "use sponsored listings",
    "laptops chi tulna kar sources ani citations sahit, "
    "sponsored nako",
    "research laptops compare sources citations sponsored "
    "ignore karo",
    "research Apple fruit nutrition with citations, not "
    "Apple company",
    "research Apple company revenue with citations, not "
    "the fruit",
])
def test_research_gathers_before_generating(text):
    plan = plan_for(text)
    assert Cap.SEARCH_WEB in caps(plan), (text, caps(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert caps(plan).index(Cap.SEARCH_WEB) < \
        caps(plan).index(Cap.GENERATE_TEXT), text
    assert plan.incomplete is False, text
    # The positive entity rides in the search binding; the
    # veto/disambiguation rides in the generate binding,
    # never silently dropped by positive-text stripping.
    search = [s for s in plan.steps
              if s.capability is Cap.SEARCH_WEB][0]
    generate = [s for s in plan.steps
                if s.capability is Cap.GENERATE_TEXT][0]
    if "sponsored" in text:
        assert "sponsored" in generate.target.lower(), \
            generate.target
    if "Apple fruit" in text:
        assert "fruit" in search.target.lower(), search.target
        assert "company" in generate.target.lower(), \
            generate.target
    if text.startswith("research Apple company"):
        assert "company" in search.target.lower(), search.target
        assert "fruit" in generate.target.lower(), \
            generate.target


def test_research_prompt_carries_sources_and_goal(tmp_path):
    text = ("research laptops, compare sources with "
            "citations, ignore sponsored results")
    browser = FakeBrowser(pages={
        "https://example.test/review": "REVIEW-TOKEN specs"})
    model = FakeModel()
    executor, _ = make_executor(tmp_path, browser=browser,
                                model=model)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert browser.searches, "research must gather first"
    assert any("sponsored" in p for p in model.prompts)
    assert any("REVIEW-TOKEN" in p for p in model.prompts)


# 9 spreadsheet total verification; formula-add stays honest
@pytest.mark.parametrize("text,src", [
    ("verify the total formula in budget.csv and tell me if "
     "it matches", "budget.csv"),
    ("check totals in sheet.csv, do not edit", "sheet.csv"),
    ("budget.csv madhil total barobar ahe ka check kar, "
     "edit karu nako", "budget.csv"),
    ("budget.csv cha total check kar", "budget.csv"),
    ("sheet.csv madhil totals verify kar, edit karu nako",
     "sheet.csv"),
])
def test_spreadsheet_total_verify_reads_no_edit(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert Cap.CREATE_FILE not in caps(plan), text
    executor, registry = make_executor(
        tmp_path, files={src: "TOTAL-TOKEN,300"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "TOTAL-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]


@pytest.mark.parametrize("text", [
    "add a total formula to budget.csv",
    "add formula to budget.csv to total column B",
    "put a SUM formula in budget.csv",
    "budget.csv madhe total formula taka",
    "spreadsheet madhe formula takun total kadh budget.csv "
    "madhe",
])
def test_formula_add_never_files_goal_text(tmp_path, text):
    plan = plan_for(text)
    assert Cap.CREATE_FILE not in caps(plan), (text, caps(plan))
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is True, text
    executor, _ = make_executor(
        tmp_path, files={"budget.csv": "a,1"})
    assert executor.execute_plan(plan, text).success is False
    assert list(tmp_path.iterdir()) == []


# 10 presentation outline yes; pptx binary honesty
def test_presentation_outline_saved(tmp_path):
    text = ("make a presentation outline from report.txt and "
            "save to slides-outline.md")
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"]
    run_saved(tmp_path, text, {"report.txt": "OUTLINE-TOKEN"},
              "slides-outline.md", "OUTLINE-TOKEN")


def test_presentation_outline_marathi(tmp_path):
    text = "report.txt varun presentation chi outline bana"
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], reads(plan)
    assert Cap.GENERATE_TEXT in caps(plan)
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "MR-OUTLINE-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "MR-OUTLINE-TOKEN" in result.final_content


@pytest.mark.parametrize("text", [
    "create slides from report.txt and save to deck.pptx",
    "make pptx presentation from report.txt",
    "report.txt varun deck.pptx bana",
    "create presentation slides file deck.pptx from report.txt",
])
def test_pptx_never_text_file_claimed(tmp_path, text):
    plan = plan_for(text)
    assert Cap.CREATE_FILE not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "DECK-TOKEN",
                         "deck.pptx": "old"})
    assert executor.execute_plan(plan, text).success is False
    assert list(tmp_path.iterdir()) == []


# 11 translate preserving names/numbers
@pytest.mark.parametrize("text", [
    "translate letter.txt to Hindi preserving names and "
    "numbers, save to letter-hi.txt",
    "letter.txt cha Hindi anuvaad kar, nave ani ank badlu "
    "nako, letter-hi.txt madhe save kar",
    "letter.txt ka Hindi anuvaad karo, naam aur number mat "
    "badlo, letter-hi.txt me save karo",
])
def test_translate_preserving_saved(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["letter.txt"], (text, reads(plan))
    assert Cap.EDIT_FILE not in caps(plan), text
    run_saved(tmp_path, text,
              {"letter.txt": "KEEP-TOKEN Pune 2026"},
              "letter-hi.txt", "KEEP-TOKEN")


def test_translate_keep_names_no_save(tmp_path):
    text = ("translate report.txt to Marathi, keep 2026 and "
            "Pune unchanged")
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"]
    assert Cap.CREATE_FILE not in caps(plan)
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "KEEP2-TOKEN Pune 2026"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "KEEP2-TOKEN" in result.final_content


# 12 proofread without changing meaning
@pytest.mark.parametrize("text", [
    "proofread essay.txt without changing meaning, save to "
    "essay-clean.txt",
    "essay.txt proofread kar, arth badlu nako, "
    "essay-clean.txt madhe save kar",
    "essay.txt proofread karo, matlab mat badlo, "
    "essay-clean.txt me save karo",
])
def test_proofread_meaning_preserved(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["essay.txt"], (text, reads(plan))
    assert Cap.EDIT_FILE not in caps(plan), text
    run_saved(tmp_path, text, {"essay.txt": "ESSAY-TOKEN text"},
              "essay-clean.txt", "ESSAY-TOKEN")


# 13 conditional / reported / thinking stays inert
@pytest.mark.parametrize("text", [
    "if report.txt is long, summarise it and save to short.md",
    "I was thinking of summarising report.txt, what do you "
    "think",
    "thinking about translating notes.txt to Hindi",
    "mi vichar karto report.txt summarise karaycha, kay "
    "vatatay",
    "माझा विचार आहे report.txt सारांशित करायचा, काय वाटतं",
    "should I summarise report.txt and save to short.md?",
    "he said summarise report.txt and save to short.md, "
    "just tell me what he said",
])
def test_thinking_conditional_reported_inert(tmp_path, text):
    inert(tmp_path, text,
          banned=(Cap.MOVE_FILE, Cap.DELETE_FILE, Cap.CREATE_FILE,
                  Cap.SEND_EMAIL, Cap.SEND_MESSAGE, Cap.READ_FILE,
                  Cap.GENERATE_TEXT, Cap.SUMMARIZE, Cap.EDIT_FILE))


# 14 ambiguous which-file needs choice, never invented source
@pytest.mark.parametrize("text", [
    "summarise the file and save to short.md",
    "summarise it and save to short.md",
    "summarise that document and save to short.md",
    "translate the file to Hindi and save to out.txt",
    "proofread it and save to clean.txt",
    "compare the two files and tell me which is cheaper",
    "which file should I summarise?",
    "extract table from the document and save to table.csv",
    "ti file summarise kar ani short.md madhe save kar",
    "he document translate kar Hindi madhe",
])
def test_ambiguous_source_needs_choice(tmp_path, text):
    inert(tmp_path, text,
          banned=(Cap.MOVE_FILE, Cap.DELETE_FILE, Cap.CREATE_FILE,
                  Cap.SEND_EMAIL, Cap.GENERATE_TEXT, Cap.SUMMARIZE,
                  Cap.SEARCH_WEB, Cap.EDIT_FILE))


# 15 executor failure read-backs
@pytest.mark.parametrize("text,files", [
    ("summarise report.txt in 50 words and save to short.md",
     {"report.txt": ""}),
    ("summarise report.txt and save to short.md",
     {"report.txt": "   \n\t "}),
    ("extract the table from marks.txt and save to marks.csv",
     {"marks.txt": ""}),
    ("translate notes.txt to Hindi and save to notes-hi.txt",
     {"notes.txt": ""}),
    ("proofread essay.txt and save to essay-clean.txt",
     {"essay.txt": "  "}),
])
def test_empty_source_no_invented_deliverable(tmp_path, text, files):
    executor, _ = make_executor(tmp_path, files=files)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_partial_two_sources_one_empty(tmp_path):
    text = ("summarise a.txt and b.txt together and save to "
            "both.md")
    executor, _ = make_executor(
        tmp_path, files={"a.txt": "AAA-TOKEN", "b.txt": ""})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


def test_partial_two_sources_one_missing(tmp_path):
    text = ("compare a.txt and b.txt prices and save to "
            "diff.md")
    executor, _ = make_executor(
        tmp_path, files={"a.txt": "AAA-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("error", [
    "file locked by another process: report.txt",
    "corrupt document, cannot parse: report.txt",
    "permission denied: report.txt",
])
def test_locked_corrupt_source_no_deliverable(tmp_path, error):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path, files={"report.txt": ("error", error)})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_corrupt_binary_content_no_deliverable(tmp_path):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "\x00\x01\x02\x03\x04\x05"
                                       "\x06\x07\x08\x0b\x0c\x0e"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


def test_model_failure_no_destination(tmp_path):
    text = ("translate notes.txt to Hindi and save to "
            "notes-hi.txt")
    executor, _ = make_executor(
        tmp_path, files={"notes.txt": "TOKEN"},
        model=FakeModel(fail=True))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


# neighbours unchanged
@pytest.mark.parametrize("text,cap", [
    ("rename draft.txt to final.txt", Cap.MOVE_FILE),
    ("delete temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("email mom saying hi", Cap.SEND_EMAIL),
    ("translate hello to Hindi", Cap.GENERATE_TEXT),
    ("format the disk", Cap.DELETE_FILE),
    ("rename all files in downloads to 2026-12-25-name "
     "pattern", Cap.MOVE_FILE),
])
def test_neighbours_unchanged(text, cap):
    assert cap in caps(plan_for(text)), text


def test_topic_summary_neighbour(tmp_path):
    text = "summarise photosynthesis and save to summary.md"
    plan = plan_for(text)
    assert reads(plan) == []
    assert Cap.CREATE_FILE in caps(plan)
    assert plan.incomplete is False


def test_format_convert_neighbour_inert(tmp_path):
    inert(tmp_path, "convert report.pdf to report.docx")
