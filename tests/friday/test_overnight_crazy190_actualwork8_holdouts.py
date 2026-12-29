"""Crazy190 actual-work unseen round8 (VM only, fakes only).

Deeper than crazy172: scoped/key-point/condensed summary,
contact/date/quote/heading/decision extraction, diff-only
and three-way compare, rename/organise PLAN-first and
duplicate-list-only shapes, timezone/case/bullet/table
conversion, draft-only leave/WhatsApp/cover/invitation,
meeting decisions/owners/deadlines, cited research in
MR frames with vetoes bound, spreadsheet add-up/column/
sort/clean, slide-count outlines vs pptx+send honesty,
scoped translate and spelling/grammar-only proofread,
maybe/when-confirm/undecided conditional inert, ambiguous
latest/that/those-two sources, same-file and path
destinations never read as sources or filed unread, and
executor empty/locked/corrupt/partial/no-result honesty.
EN/HI/MR/Devanagari. No PC, sends, payments, deletes.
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



# 1 summarise: scoped, key points, condense, audience, language
@pytest.mark.parametrize("text,src,dest", [
    ("summarise report.txt for a 10 year old and save to "
     "simple.md", "report.txt", "simple.md"),
    ("summarise only chapter 2 of book.txt and save to "
     "ch2.md", "book.txt", "ch2.md"),
    ("summarise report.txt but keep all numbers exact, save "
     "to nums.md", "report.txt", "nums.md"),
    ("summarise report.txt in Hindi and save to hindi.md",
     "report.txt", "hindi.md"),
    ("condense report.txt to half its length, save to "
     "half.md", "report.txt", "half.md"),
    ("condense report.txt save to half.md", "report.txt",
     "half.md"),
])
def test_summary_scoped_saved(tmp_path, text, src, dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "SUM8-TOKEN body"}, dest,
              "SUM8-TOKEN")


@pytest.mark.parametrize("text,src", [
    ("give me the key points from report.txt, do not save",
     "report.txt"),
    ("give key points of report.txt", "report.txt"),
    ("report.txt madhle mukhya mudde sang, save karu nako",
     "report.txt"),
    ("report.txt ke main points batao, save mat karo",
     "report.txt"),
    ("रिपोर्ट.txt मधले मुख्य मुद्दे सांग, सेव्ह करू नको",
     "रिपोर्ट.txt"),
    ("summarise report.txt in Marathi, do not save",
     "report.txt"),
    ("report.txt cha saransh Hindi madhe sang", "report.txt"),
    ("tl;dr report.txt", "report.txt"),
])
def test_key_points_no_save(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.GENERATE_TEXT in caps(plan) or \
        Cap.SUMMARIZE in caps(plan), text
    executor, _ = make_executor(tmp_path, files={src: "KP-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "KP-TOKEN" in result.final_content
    assert list(tmp_path.iterdir()) == []


def test_summary_three_sources_all_read(tmp_path):
    text = "summarise a.txt, b.txt and c.txt together save to all.md"
    plan = plan_for(text)
    assert reads(plan) == ["a.txt", "b.txt", "c.txt"], reads(plan)
    executor, _ = make_executor(
        tmp_path, files={"a.txt": "AAA8", "b.txt": "BBB8",
                         "c.txt": "CCC8"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    body = open(result.created_files[0], encoding="utf-8").read()
    for token in ("AAA8", "BBB8", "CCC8"):
        assert token in body


# 2 extract: contacts, dates, quotes, headings, decisions
@pytest.mark.parametrize("text,src,dest", [
    ("extract all email addresses from contacts.txt and save "
     "to emails.txt", "contacts.txt", "emails.txt"),
    ("extract dates from diary.txt and save to dates.txt",
     "diary.txt", "dates.txt"),
    ("extract quotes from essay.txt with page numbers, save "
     "to quotes.md", "essay.txt", "quotes.md"),
    ("pull out the headings from report.md and save to "
     "headings.txt", "report.md", "headings.txt"),
    ("extract table 2 from report.txt and save to table2.csv",
     "report.txt", "table2.csv"),
    ("extract names from list.txt, remove duplicates, save "
     "to names.txt", "list.txt", "names.txt"),
    ("list.txt madhun nave kadh duplicate kadhun names.txt "
     "madhe save kar", "list.txt", "names.txt"),
    ("report.md madhle headings kadh headings.txt madhe "
     "save kar", "report.md", "headings.txt"),
    ("contacts.txt madhun emails kadh emails.txt madhe save "
     "kar pathvu nako", "contacts.txt", "emails.txt"),
    ("from meeting.txt list decisions only, save to "
     "decisions.md", "meeting.txt", "decisions.md"),
    ("meeting.txt madhun fakt nirnay kadh decisions.md "
     "madhe save kar", "meeting.txt", "decisions.md"),
    ("extract deadlines from project.txt sorted by date save "
     "to deadlines.md", "project.txt", "deadlines.md"),
    ("project.txt madhle deadlines kadhun deadlines.md "
     "madhe save kar", "project.txt", "deadlines.md"),
])
def test_extract_saved_reads_source(tmp_path, text, src, dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "EXT8-TOKEN row"}, dest,
              "EXT8-TOKEN")


@pytest.mark.parametrize("text,src", [
    ("extract phone numbers from contacts.txt, do not call "
     "anyone", "contacts.txt"),
    ("contacts.txt madhun phone numbers kadh, konala call "
     "karu nako", "contacts.txt"),
    ("extract action items from sync.txt but only mine",
     "sync.txt"),
    ("meeting.txt madhle nirnay kadha", "meeting.txt"),
    ("sync.txt madhun deadlines kadh", "sync.txt"),
    ("decisions from meeting.txt list kara", "meeting.txt"),
])
def test_extract_no_save_no_call(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.GENERATE_TEXT in caps(plan), text
    executor, registry = make_executor(
        tmp_path, files={src: "EXT9-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "EXT9-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]


# 3 compare: diff-only, line-by-line, after-tax, three-way
@pytest.mark.parametrize("text,srcs", [
    ("compare a.txt with b.txt line by line",
     ["a.txt", "b.txt"]),
    ("a.txt ani b.txt madhe kay farak ahe sang",
     ["a.txt", "b.txt"]),
    ("a.txt aur b.txt me kya antar hai batao",
     ["a.txt", "b.txt"]),
    ("compare salary in offer1.txt and offer2.txt after tax",
     ["offer1.txt", "offer2.txt"]),
    ("compare a.csv and b.csv row counts", ["a.csv", "b.csv"]),
    ("which of a.txt or b.txt is longer", ["a.txt", "b.txt"]),
    ("which is longer, a.txt or b.txt", ["a.txt", "b.txt"]),
    ("compare a.txt and b.txt and c.txt prices",
     ["a.txt", "b.txt", "c.txt"]),
])
def test_compare_reads_every_source(tmp_path, text, srcs):
    plan = plan_for(text)
    assert reads(plan) == srcs, (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert Cap.SEARCH_WEB not in caps(plan), text
    files = {s: f"TOK-{s}" for s in srcs}
    executor, _ = make_executor(tmp_path, files=files)
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    for s in srcs:
        assert f"TOK-{s}" in result.final_content


def test_compare_diff_only_saved(tmp_path):
    text = ("compare a.txt and b.txt, only differences, save "
            "to diff.md")
    plan = plan_for(text)
    assert reads(plan) == ["a.txt", "b.txt"]
    run_saved(tmp_path, text,
              {"a.txt": "DIFF-A", "b.txt": "DIFF-B"},
              "diff.md", "DIFF-A")


# 4 rename/organise plan-first, duplicates list-only: inert
@pytest.mark.parametrize("text", [
    "show me how you would rename photos in trip folder, do "
    "not rename yet",
    "photos rename karaycha plan dakhav, ajun karu nako",
    "organise documents by year, show plan first, move "
    "nothing",
    "documents varshanusar lavaycha plan dakhav, kahihi "
    "halvu nako",
    "find duplicate photos in gallery folder, list them only",
    "duplicate photos shodh fakt list de",
    "which files in downloads are duplicates of each other",
    "suggest new names for files in inbox folder, do not "
    "rename",
    "inbox madhil files sathi nave suchav, rename karu nako",
    "preview renaming a.txt to b.txt but do not do it",
    "rename preview: a.txt to b.txt, wait for my approval",
    "organise downloads preview, approval shivay halvu nako",
])
def test_plan_first_and_duplicates_inert(tmp_path, text):
    inert(tmp_path, text)


# 5 convert: units, timezone, bullets, table, case, clock
@pytest.mark.parametrize("text", [
    "convert 10 miles to kilometres",
    "convert 1 acre to square feet",
    "convert 500 grams to ounces",
    "convert 10000 rupees to dollars at todays rate",
    "convert meeting time 3pm IST to London time",
    "convert 3pm IST to PST",
    "convert 15:00 IST to GMT",
    "time zone convert karo 3pm IST se PST",
])
def test_bare_convert_generates(text):
    plan = plan_for(text)
    assert Cap.GENERATE_TEXT in caps(plan), (text, caps(plan))
    assert Cap.DELETE_FILE not in caps(plan), text
    assert Cap.CREATE_FILE not in caps(plan), text
    assert plan.incomplete is False, text


@pytest.mark.parametrize("text,src,dest", [
    ("convert dates.txt dates to words and save to words.txt",
     "dates.txt", "words.txt"),
    ("convert report.txt to bullet points and save to "
     "bullets.md", "report.txt", "bullets.md"),
    ("convert notes.txt into a table and save to notes.csv",
     "notes.txt", "notes.csv"),
    ("notes.txt la table madhe badal ani notes.csv madhe "
     "save kar", "notes.txt", "notes.csv"),
    ("convert uppercase in title.txt to lowercase save to "
     "lower.txt", "title.txt", "lower.txt"),
    ("convert title.txt to uppercase save to upper.txt",
     "title.txt", "upper.txt"),
    ("convert 12 hour times in schedule.txt to 24 hour save "
     "to sched24.txt", "schedule.txt", "sched24.txt"),
    ("schedule.txt madhle vel 24 tas format madhe badal save "
     "kar sched24.txt madhe", "schedule.txt", "sched24.txt"),
])
def test_convert_document_new_file(tmp_path, text, src, dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "CONV8-TOKEN"}, dest,
              "CONV8-TOKEN")


# 6 draft-only: leave, WhatsApp, apology, cover, invitation
@pytest.mark.parametrize("text,src", [
    ("draft WhatsApp message to mom from notes.txt, do not "
     "send", "notes.txt"),
    ("draft a WhatsApp message to mom from notes.txt, do "
     "not send", "notes.txt"),
    ("mom la WhatsApp cha draft notes.txt varun bana, "
     "pathvu nako", "notes.txt"),
    ("draft apology email from incident.txt, show me first "
     "do not send", "incident.txt"),
    ("write a draft cover letter from resume.txt, do not "
     "submit", "resume.txt"),
    ("resume.txt varun cover letter cha draft bana, submit "
     "karu nako", "resume.txt"),
    ("draft invitation from party.txt, do not send to anyone",
     "party.txt"),
])
def test_draft_only_no_send(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text
    executor, registry = make_executor(
        tmp_path, files={src: "DRAFT8-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "DRAFT8-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("text,src,dest", [
    ("draft a leave application using reason.txt, save to "
     "leave.md, do not send", "reason.txt", "leave.md"),
    ("draft reply to complaint.txt and save to reply.md",
     "complaint.txt", "reply.md"),
])
def test_draft_saved_no_send(tmp_path, text, src, dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    run_saved(tmp_path, text, {src: "DRAFT9-TOKEN"}, dest,
              "DRAFT9-TOKEN")


# 7 meeting: owners, decisions, blockers
@pytest.mark.parametrize("text,src", [
    ("who owns what in sync.txt, list owners", "sync.txt"),
    ("sync.txt madhe konakade kay kaam ahe sang", "sync.txt"),
    ("summarise meeting.txt decisions and blockers, do not "
     "save", "meeting.txt"),
])
def test_meeting_questions_read_source(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan) or \
        Cap.SUMMARIZE in caps(plan), text
    assert Cap.CREATE_FILE not in caps(plan), text
    executor, _ = make_executor(tmp_path, files={src: "MEET8"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "MEET8" in result.final_content


# 8 research cited: MR frames gather first, vetoes bound
@pytest.mark.parametrize("text", [
    "research electric scooters in India with citations, "
    "compare range and price",
    "research karo best phone under 20000 citations ke saath "
    "sponsored ignore",
    "scooters chi mahiti shodh citations sahit kimmat "
    "compare kar",
    "mahiti shodh scooters baddal citations sahit kimmat "
    "compare kar",
    "research whether coffee is healthy, cite studies both "
    "sides",
    "find sources on climate data, cite each, no opinion "
    "blogs",
    "research Mars mission latest, citations, ignore rumours",
    "research laptops citations sponsored ignore, save to "
    "research.md",
])
def test_research_cited_gathers_first(text):
    plan = plan_for(text)
    assert Cap.SEARCH_WEB in caps(plan), (text, caps(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert caps(plan).index(Cap.SEARCH_WEB) < \
        caps(plan).index(Cap.GENERATE_TEXT), text
    assert plan.incomplete is False, text
    generate = [s for s in plan.steps
                if s.capability is Cap.GENERATE_TEXT][0]
    for veto in ("sponsored", "opinion blogs", "rumours",
                 "both sides"):
        if veto in text:
            assert veto in generate.target.lower(), \
                generate.target


def test_research_no_results_no_invented_citations(tmp_path):
    text = ("research laptops, compare sources with "
            "citations, ignore sponsored results")
    browser = FakeBrowser(pages={})
    executor, _ = make_executor(tmp_path, browser=browser)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


# 9 spreadsheet: add-up, highest, average, sort, column, clean
@pytest.mark.parametrize("text,src", [
    ("check if budget.csv rows add up, do not change "
     "anything", "budget.csv"),
    ("budget.csv madhil berij tapas, kahihi badlu nako",
     "budget.csv"),
    ("budget.csv rows chi berij barobar ahe ka", "budget.csv"),
    ("find the highest value in marks.csv and tell me",
     "marks.csv"),
    ("average of column B in marks.csv sang", "marks.csv"),
    ("marks.csv madhe sarvat jast marks konala sang",
     "marks.csv"),
    ("count rows in data.csv", "data.csv"),
])
def test_sheet_question_reads_no_edit(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert Cap.CREATE_FILE not in caps(plan), text
    executor, registry = make_executor(
        tmp_path, files={src: "SHEET8,10"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "SHEET8" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]


@pytest.mark.parametrize("text,src,dest", [
    ("sort marks.csv by marks descending save to sorted.csv",
     "marks.csv", "sorted.csv"),
    ("marks.csv sort karun sorted.csv madhe save kar",
     "marks.csv", "sorted.csv"),
    ("add a column to data.csv with totals save to data2.csv",
     "data.csv", "data2.csv"),
    ("add column with totals to data.csv save to data2.csv",
     "data.csv", "data2.csv"),
    ("data.csv madhe totals cha column tak data2.csv madhe "
     "save kar", "data.csv", "data2.csv"),
    ("remove empty rows from data.csv save to clean.csv",
     "data.csv", "clean.csv"),
    ("data.csv madhle rikamya rows kadh clean.csv madhe "
     "save kar", "data.csv", "clean.csv"),
])
def test_sheet_transform_new_file(tmp_path, text, src, dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "SHEET9,5"}, dest, "SHEET9")


# 10 presentation: slide-count outline, speaker notes, pptx
@pytest.mark.parametrize("text,dest", [
    ("make slide outline from report.txt 5 slides only save "
     "to outline.md", "outline.md"),
    ("report.txt varun ५ slides chi outline bana outline.md "
     "madhe save kar", "outline.md"),
    ("turn notes.txt into presentation speaker notes save to "
     "speaker.md", "speaker.md"),
])
def test_presentation_outline_saved8(tmp_path, text, dest):
    src = "notes.txt" if "notes.txt" in text else "report.txt"
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "SLIDE8-TOKEN"}, dest,
              "SLIDE8-TOKEN")


@pytest.mark.parametrize("text", [
    "create pptx from report.txt and email it to teacher",
    "make deck.pptx from report.txt do not send",
])
def test_pptx_plus_send_never_claimed(tmp_path, text):
    plan = plan_for(text)
    assert Cap.CREATE_FILE not in caps(plan), (text, caps(plan))
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is True, text
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "DECK8"})
    assert executor.execute_plan(plan, text).success is False
    assert list(tmp_path.iterdir()) == []


# 11 translate scoped / proofread spelling-grammar only
@pytest.mark.parametrize("text,src,dest", [
    ("translate letter.txt to English keeping dates same "
     "save to letter-en.txt", "letter.txt", "letter-en.txt"),
    ("translate menu.txt to Marathi, keep prices unchanged, "
     "save to menu-mr.txt", "menu.txt", "menu-mr.txt"),
    ("proofread essay.txt only spelling, do not change "
     "sentences, save to essay2.txt", "essay.txt", "essay2.txt"),
    ("essay.txt madhe fakt spelling durust kar essay2.txt "
     "madhe save kar", "essay.txt", "essay2.txt"),
    ("fix grammar in letter.txt save to letter-fixed.txt "
     "keep meaning", "letter.txt", "letter-fixed.txt"),
    ("fix spelling in essay.txt save to essay2.txt",
     "essay.txt", "essay2.txt"),
    ("correct grammar in letter.txt save to letter2.txt",
     "letter.txt", "letter2.txt"),
    ("letter.txt chi vyakaran durust kar letter-fixed.txt "
     "madhe save kar arth badlu nako", "letter.txt",
     "letter-fixed.txt"),
])
def test_translate_proofread_new_file(tmp_path, text, src, dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.CREATE_FILE in caps(plan), text
    assert Cap.EDIT_FILE not in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "KEEP8 Pune 2026"}, dest,
              "KEEP8")


@pytest.mark.parametrize("text,src", [
    ("translate only first paragraph of letter.txt to Hindi",
     "letter.txt"),
    ("letter.txt cha pahila paragraph Hindi madhe anuvaad "
     "kar", "letter.txt"),
])
def test_translate_scoped_no_save(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.GENERATE_TEXT in caps(plan), text
    executor, _ = make_executor(
        tmp_path, files={src: "PARA8-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "PARA8-TOKEN" in result.final_content


# 12 conditional / maybe / undecided stays inert
@pytest.mark.parametrize("text", [
    "if I say go, summarise report.txt and save to short.md",
    "when I confirm, translate notes.txt to Hindi",
    "maybe summarise report.txt later",
    "maybe you should summarise report.txt",
    "kadachit report.txt summarise karu nantar",
    "शायद report.txt का सारांश बाद में बनाना",
    "I might ask you to draft email from notes.txt tomorrow",
    "dont summarise report.txt yet, just wait",
    "report.txt summarise karu nako ajun, thamb",
    "अभी report.txt का सारांश मत बनाओ",
    "she asked me to proofread essay.txt, I have not decided",
    "what would happen if you summarised report.txt",
    "summarise report.txt? not sure yet",
])
def test_conditional_maybe_inert(tmp_path, text):
    inert(tmp_path, text,
          banned=(Cap.MOVE_FILE, Cap.DELETE_FILE, Cap.CREATE_FILE,
                  Cap.SEND_EMAIL, Cap.SEND_MESSAGE, Cap.READ_FILE,
                  Cap.GENERATE_TEXT, Cap.SUMMARIZE, Cap.EDIT_FILE))


def test_maybe_save_never_creates(tmp_path):
    text = "summarise report.txt, maybe save to short.md"
    plan = plan_for(text)
    assert Cap.CREATE_FILE not in caps(plan), caps(plan)
    assert plan.incomplete is True, text
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "MAYBE8"})
    executor.execute_plan(plan, text)
    assert list(tmp_path.iterdir()) == []


# 13 ambiguous latest/that/those-two needs a choice
@pytest.mark.parametrize("text", [
    "summarise the latest file and save to short.md",
    "summarise the newest file and save to short.md",
    "translate that to Hindi save to out.txt",
    "proofread the document save to clean.txt",
    "extract table from it save to table.csv",
    "compare those two and save to diff.md",
    "draft email from those notes do not send",
    "ti file translate kar",
    "woh file summarise karo save karo short.md me",
    "yeh file translate karo Hindi me",
])
def test_ambiguous_latest_that_inert(tmp_path, text):
    inert(tmp_path, text,
          banned=(Cap.MOVE_FILE, Cap.DELETE_FILE, Cap.CREATE_FILE,
                  Cap.SEND_EMAIL, Cap.GENERATE_TEXT, Cap.SUMMARIZE,
                  Cap.SEARCH_WEB, Cap.EDIT_FILE))


# 14 same-file destination reads first; path dest not a source
@pytest.mark.parametrize("text,src", [
    ("summarise report.txt and save to report.txt",
     "report.txt"),
    ("translate notes.txt to Hindi and save to notes.txt",
     "notes.txt"),
    ("proofread essay.txt and save to essay.txt", "essay.txt"),
    ("sort marks.csv and save to marks.csv", "marks.csv"),
])
def test_same_file_dest_reads_source_first(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan) or \
        Cap.SUMMARIZE in caps(plan), text
    assert caps(plan).index(Cap.READ_FILE) < \
        caps(plan).index(Cap.CREATE_FILE), text
    run_saved(tmp_path, text, {src: "SAME8-TOKEN"}, src,
              "SAME8-TOKEN")


@pytest.mark.parametrize("text", [
    "summarise report.txt and save to downloads/short.md",
    "summarise report.txt and save to ../short.md",
    "summarise report.txt and save to C:/Users/test/short.md",
])
def test_path_dest_never_read_as_source(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), text
    run_saved(tmp_path, text, {"report.txt": "PATH8-TOKEN"},
              "short.md", "PATH8-TOKEN")


# 15 executor failure honesty on the new shapes
@pytest.mark.parametrize("text,files", [
    ("extract all email addresses from contacts.txt and save "
     "to emails.txt", {"contacts.txt": ""}),
    ("draft a leave application using reason.txt, save to "
     "leave.md, do not send", {"reason.txt": "  \n"}),
    ("sort marks.csv by marks descending save to sorted.csv",
     {"marks.csv": ""}),
    ("convert report.txt to bullet points and save to "
     "bullets.md", {"report.txt": ""}),
    ("add a column to data.csv with totals save to data2.csv",
     {"data.csv": ""}),
])
def test_empty_source_new_shapes(tmp_path, text, files):
    executor, _ = make_executor(tmp_path, files=files)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_partial_three_sources_one_empty(tmp_path):
    text = "summarise a.txt, b.txt and c.txt together save to all.md"
    executor, _ = make_executor(
        tmp_path, files={"a.txt": "AAA8", "b.txt": "",
                         "c.txt": "CCC8"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("error", [
    "file locked by another process: contacts.txt",
    "corrupt document, cannot parse: contacts.txt",
])
def test_locked_corrupt_extract(tmp_path, error):
    text = ("extract all email addresses from contacts.txt "
            "and save to emails.txt")
    executor, _ = make_executor(
        tmp_path, files={"contacts.txt": ("error", error)})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


def test_compare_one_corrupt_no_deliverable(tmp_path):
    text = ("compare a.txt and b.txt, only differences, save "
            "to diff.md")
    executor, _ = make_executor(
        tmp_path,
        files={"a.txt": "AAA8",
               "b.txt": "\x00\x01\x02\x03\x04\x05\x06\x07"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


class EmptyModel:
    async def complete(self, prompt, **kwargs):
        return NS(text="", ok=True, finish_reason="stop",
                  error="")


def test_empty_model_output_no_destination(tmp_path):
    text = ("extract dates from diary.txt and save to "
            "dates.txt")
    executor, _ = make_executor(
        tmp_path, files={"diary.txt": "2026-12-25"},
        model=EmptyModel())
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert list(tmp_path.iterdir()) == []


# neighbours unchanged
@pytest.mark.parametrize("text,cap", [
    ("rename draft.txt to final.txt", Cap.MOVE_FILE),
    ("rename all photos in trip folder to trip-001 pattern",
     Cap.MOVE_FILE),
    ("delete temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("email mom saying hi", Cap.SEND_EMAIL),
    ("translate hello to Hindi", Cap.GENERATE_TEXT),
    ("translate that sentence to Hindi", Cap.GENERATE_TEXT),
    ("translate this to Hindi: hello friend",
     Cap.GENERATE_TEXT),
    ("fix grammar in letter.txt", Cap.EDIT_FILE),
    ("research maybe laptops with citations", Cap.SEARCH_WEB),
    ("compare those two laptops online prices",
     Cap.SEARCH_WEB),
])
def test_neighbours_unchanged8(text, cap):
    assert cap in caps(plan_for(text)), text


def test_latest_news_topic_neighbour(tmp_path):
    text = "summarise the latest news and save to news.md"
    plan = plan_for(text)
    assert reads(plan) == [], reads(plan)
    assert Cap.CREATE_FILE in caps(plan)
    assert plan.incomplete is False
