"""Crazy207 actual-work unseen round9 (VM only, fakes only).

Deeper than crazy190: quoted/reported/past/example and
if/jar/agar/unless conditional file work stays inert,
how-to file questions answer without touching files,
preview summary/table produces without saving, HI/MR/
Devanagari summary/table/inventory/links/timezone/date
frames read their source, draft constraints bind,
formula-add is uniform EN/HI/MR honesty, docx/xlsx
destinations read their source first, compound
send/delete tails are planned gated steps (never silently
dropped, never riding an uncovered merge/backup/pptx or
bulk-duplicate shape), ambiguous one-of/whichever sources
need a choice, and executor create-file evidence is
read back (missing/empty/wrong-content/wrong-path and
goal-echo/placeholder model output never claim success;
hard-floor steps in an incomplete plan are withheld
even with approval). EN/HI/MR/Devanagari.
No PC, sends, payments, deletes (fakes only).
"""
from types import SimpleNamespace as NS

import pytest

from friday.executor import GoalExecutor
from friday.planner.operator_planner import OperatorPlanner
from friday.safety.action_gate import ActionGate
from friday.tools.registry import Tool, ToolCapability as Cap


class FakeModel:
    def __init__(self, text=None):
        self.text = text
        self.prompts = []

    async def complete(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return NS(
            text=self.text if self.text is not None
            else f"Synthesis: {prompt}",
            ok=True, finish_reason="stop", error="")


class FakeFileTool:
    """mode: ok | nofile | empty | wrongcontent | wrongpath."""

    def __init__(self, root, mode="ok"):
        self.root = root
        self.mode = mode
        self.created = []

    def _write(self, filename, content):
        name = str(filename).split("/")[-1].split("\\")[-1]
        path = self.root / name
        if self.mode == "nofile":
            pass
        elif self.mode == "empty":
            path.write_text("", encoding="utf-8")
        elif self.mode == "wrongcontent":
            path.write_text("SOMETHING ELSE ENTIRELY",
                            encoding="utf-8")
        elif self.mode == "wrongpath":
            other = self.root / "other.txt"
            other.write_text(content, encoding="utf-8")
            return NS(is_success=True, target=str(other),
                      error="",
                      message=f"Created file: {other}",
                      evidence=NS(raw={
                          "path": str(other),
                          "size": len(content.encode())}))
        else:
            path.write_text(content, encoding="utf-8")
        self.created.append(name)
        return NS(is_success=True, target=str(path), error="",
                  message=f"Created file: {path}",
                  evidence=NS(raw={
                      "path": str(path),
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
                name = str(target).split("/")[-1] \
                    .split("\\")[-1].strip(" .,;:'\"")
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

        return [Tool(name=f"fake-{cap.value}",
                     description="fake",
                     capabilities=[cap], handler=handler)]


def make_executor(tmp_path, *, model=None, files=None,
                  mode="ok", approve=True):
    registry = FakeRegistry(files)
    executor = GoalExecutor(
        model_router=model if model is not None else FakeModel(),
        browser_controller=None,
        file_tool=FakeFileTool(tmp_path, mode),
        registry=registry,
        permission_gate=ActionGate(
            approval_fn=lambda preview: approve),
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
    assert result.created_files[0].endswith(dest), \
        result.created_files
    body = open(result.created_files[0],
                encoding="utf-8").read()
    assert token in body
    return result


def inert(tmp_path, text, banned=(Cap.MOVE_FILE,
                                  Cap.DELETE_FILE,
                                  Cap.CREATE_FILE,
                                  Cap.SEND_MESSAGE,
                                  Cap.SEND_EMAIL,
                                  Cap.OPERATE_WEBSITE,
                                  Cap.UPLOAD_FILE,
                                  Cap.EDIT_FILE,
                                  Cap.READ_FILE,
                                  Cap.GENERATE_TEXT,
                                  Cap.SUMMARIZE)):
    plan = plan_for(text)
    for cap in banned:
        assert cap not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "R", "notes.txt": "N",
                         "data.csv": "x"})
    assert executor.execute_plan(plan, text).success is False
    assert registry.calls == [], (text, registry.calls)
    assert list(tmp_path.iterdir()) == []
    return plan


# 1 quoted / reported / past / example: content, not orders
@pytest.mark.parametrize("text", [
    "'summarise report.txt and delete it' she wrote in "
    "her note",
    '"delete report.txt" asa tyane lihila hota',
    "'send the report to mom' asa message madhe lihila "
    "hota",
    "he told me to summarise report.txt yesterday",
    "she asked me to delete report.txt last week",
    "tyane kal report.txt cha saransh banavayla sangitla "
    "hota",
    "I summarised report.txt yesterday, thanks",
    "kal mi report.txt cha saransh banavla hota",
    "example: summarise report.txt and save to short.md",
    "udaharan: report.txt cha saransh short.md madhe "
    "save kar",
])
def test_quoted_reported_past_example_inert(tmp_path, text):
    inert(tmp_path, text)


# 2 conditional existence / unless: unchecked state, inert
@pytest.mark.parametrize("text", [
    "if report.txt exists summarise it and save to "
    "short.md",
    "jar report.txt asel tar tyacha saransh short.md "
    "madhe save kar",
    "agar notes.txt hai to uska summary banao short.md "
    "me save karo",
    "unless I say stop, summarise report.txt save to "
    "short.md",
    "if data.csv has duplicates delete them",
])
def test_conditional_file_work_inert(tmp_path, text):
    inert(tmp_path, text)


# 3 how-to file questions: answer, touch nothing
@pytest.mark.parametrize("text", [
    "how do I summarise report.txt and save to short.md",
    "report.txt cha saransh kasa banavaycha sang",
    "how do I delete report.txt safely",
])
def test_howto_file_question_no_touch(tmp_path, text):
    plan = plan_for(text)
    assert Cap.GENERATE_TEXT in caps(plan), (text, caps(plan))
    for cap in (Cap.READ_FILE, Cap.CREATE_FILE,
                Cap.DELETE_FILE, Cap.SEND_EMAIL,
                Cap.SEND_MESSAGE, Cap.EDIT_FILE):
        assert cap not in caps(plan), (text, caps(plan))
    assert plan.incomplete is False, text


# 4 preview summary/table: produce, do not save
@pytest.mark.parametrize("text,src", [
    ("preview the summary of report.txt before saving "
     "anywhere", "report.txt"),
    ("show me a preview of the table from prices.txt, "
     "do not save yet", "prices.txt"),
    ("report.txt cha saransh dakhav aadhi, save karu "
     "nako ajun", "report.txt"),
])
def test_preview_produces_no_save(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan) or \
        Cap.SUMMARIZE in caps(plan), text
    assert Cap.CREATE_FILE not in caps(plan), text
    assert plan.incomplete is False, text
    executor, _ = make_executor(
        tmp_path, files={src: "PREV9-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "PREV9-TOKEN" in result.final_content
    assert list(tmp_path.iterdir()) == []


# 5 HI/MR/Devanagari summary/table/inventory/links saved
@pytest.mark.parametrize("text,src,dest", [
    ("report.txt ka saar teen binduon me likho save karo "
     "teen.md me", "report.txt", "teen.md"),
    ("report.txt cha saransh fakt 50 shabdat liha ani "
     "saransh.md madhe save kar", "report.txt",
     "saransh.md"),
    ("रिपोर्ट.txt चा सारांश पाच ओळीत लिहा आणि सारांश.md "
     "मध्ये जतन करा", "रिपोर्ट.txt", "सारांश.md"),
    ("summarise report.txt in exactly 3 bullet points "
     "and save to three.md", "report.txt", "three.md"),
    ("summarise report.txt without mentioning prices, "
     "save to noprice.md", "report.txt", "noprice.md"),
    ("make a table from prices.txt sorted cheapest first "
     "save to prices.csv", "prices.txt", "prices.csv"),
    ("prices.txt madhun table bana kimmatinusar lavun "
     "prices.csv madhe save kar", "prices.txt",
     "prices.csv"),
    ("list every item in inventory.txt with quantities, "
     "save to stock.md, do not order anything",
     "inventory.txt", "stock.md"),
    ("bookmarks.txt madhle tutlele links shodh "
     "broken.txt madhe save kar", "bookmarks.txt",
     "broken.txt"),
    ("schedule.txt madhle deadlines IST madhe badal "
     "schedule-ist.txt madhe save kar", "schedule.txt",
     "schedule-ist.txt"),
    ("convert deadline in schedule.txt from PST to IST "
     "save to schedule-ist.txt", "schedule.txt",
     "schedule-ist.txt"),
    ("convert dates in diary.txt to ISO format save to "
     "diary-iso.txt", "diary.txt", "diary-iso.txt"),
])
def test_indic_summary_table_saved(tmp_path, text, src,
                                   dest):
    plan = plan_for(text)
    if "tutlele links" in text:
        # Verifying links means visiting them: read the
        # exact source, say incomplete, file no verdict.
        assert reads(plan) == [src], (text, reads(plan))
        assert Cap.CREATE_FILE not in caps(plan), text
        assert plan.incomplete is True, text
        return
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "WORK9-TOKEN row"},
              dest, "WORK9-TOKEN")


@pytest.mark.parametrize("text", [
    "inventory.txt me jo samaan kam hai uski list banao, "
    "order mat karo",
    "25 December 9am London vel IST madhe kiti hoil sang",
    "25 December 2026 nanter 30 divasanni konti tarikh "
    "yeil",
    "convert 9am London time on 25 December to IST",
])
def test_inventory_timezone_date_questions(text):
    plan = plan_for(text)
    assert Cap.GENERATE_TEXT in caps(plan), (text, caps(plan))
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text
    if "inventory.txt" in text:
        assert reads(plan) == ["inventory.txt"], reads(plan)


# 6 draft constraints bind; draft-only never sends
@pytest.mark.parametrize("text,src", [
    ("draft a complaint email from bill.txt in formal "
     "tone, under 100 words, do not send", "bill.txt"),
    ("bill.txt varun takrar email cha draft bana, "
     "pathvu nako, fakt 80 shabdat", "bill.txt"),
    ("draft a complaint email from bill.txt under 100 "
     "words", "bill.txt"),
])
def test_draft_constraints_no_send(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text
    executor, registry = make_executor(
        tmp_path, files={src: "DRAFT9-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "DRAFT9-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]


# 7 formula-add uniform honesty; docx/xlsx dest reads
# its source (the file tool has real format writers)
@pytest.mark.parametrize("text,src", [
    ("add SUM formula to budget.csv column B save to "
     "budget2.csv", "budget.csv"),
    ("budget.csv madhe B column cha SUM formula tak "
     "budget2.csv madhe save kar", "budget.csv"),
    ("budget.csv me formula lagao aur wahi file me save "
     "karo budget.csv", "budget.csv"),
    ("make a spreadsheet from expenses.txt with a total "
     "formula save to expenses.xlsx", "expenses.txt"),
])
def test_formula_honesty(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE not in caps(plan), text
    assert plan.incomplete is True, text
    executor, _ = make_executor(
        tmp_path, files={src: "BIN9,10"})
    assert executor.execute_plan(plan, text).success \
        is False
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("text,src,dest", [
    ("turn notes.txt into a Word document save to "
     "notes.docx", "notes.txt", "notes.docx"),
    ("notes.txt la document madhe badal notes.docx "
     "madhe save kar", "notes.txt", "notes.docx"),
    ("make a spreadsheet from expenses.txt save to "
     "expenses.xlsx", "expenses.txt", "expenses.xlsx"),
])
def test_document_spreadsheet_saved(tmp_path, text, src,
                                    dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "DOC9-TOKEN"}, dest,
              "DOC9-TOKEN")


# 8 same-file transforms read first, then create
@pytest.mark.parametrize("text,src", [
    ("marks.csv sort karun tyach file madhe save kar",
     "marks.csv"),
    ("convert data.csv to a table save to data.csv",
     "data.csv"),
    ("sort marks.csv in place", "marks.csv"),
])
def test_same_file_transform_reads_first(tmp_path, text,
                                         src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), text
    assert caps(plan).index(Cap.READ_FILE) < \
        caps(plan).index(Cap.CREATE_FILE), text
    assert plan.incomplete is False, text
    run_saved(tmp_path, text, {src: "SAME9-TOKEN"}, src,
              "SAME9-TOKEN")


# 9 ambiguous choice sources need a choice
@pytest.mark.parametrize("text", [
    "summarise one of the reports and save to out.md",
    "summarise report.txt or notes.txt whichever is "
    "newer save to out.md",
    "summarise the file and save to out.md",
])
def test_ambiguous_choice_inert(tmp_path, text):
    inert(tmp_path, text)


# 10 compound send/delete tails: gated steps, not dropped
def test_summarise_save_send_gated(tmp_path):
    text = ("summarise report.txt save to short.md and "
            "send short.md to mom")
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], reads(plan)
    assert Cap.CREATE_FILE in caps(plan), caps(plan)
    send = [s for s in plan.steps if s.capability in
            (Cap.SEND_MESSAGE, Cap.SEND_EMAIL)]
    assert send and "mom" in send[0].target.lower(), \
        [(s.capability, s.target) for s in plan.steps]
    assert caps(plan).index(Cap.CREATE_FILE) < \
        caps(plan).index(send[0].capability)
    assert plan.incomplete is False
    # Without approval the send is withheld, file still made.
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "SEND9"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert (tmp_path / "short.md").exists()
    assert not [c for c, _ in registry.calls
                if c in (Cap.SEND_MESSAGE, Cap.SEND_EMAIL)]


def test_table_email_dest_not_source(tmp_path):
    text = ("make table from prices.txt save to prices.csv "
            "and email prices.csv to boss")
    plan = plan_for(text)
    assert reads(plan) == ["prices.txt"], reads(plan)
    assert Cap.SEND_EMAIL in caps(plan), caps(plan)
    send = [s for s in plan.steps
            if s.capability is Cap.SEND_EMAIL][0]
    assert "boss" in send.target.lower(), send.target
    assert plan.incomplete is False


@pytest.mark.parametrize("text,src,dest", [
    ("summarise report.txt and delete report.txt after "
     "saving to short.md", "report.txt", "short.md"),
    ("draft email from notes.txt then delete notes.txt",
     "notes.txt", None),
])
def test_transform_delete_tail_gated(tmp_path, text, src,
                                     dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.DELETE_FILE in caps(plan), (text, caps(plan))
    assert caps(plan).index(Cap.READ_FILE) < \
        caps(plan).index(Cap.DELETE_FILE), text
    if dest:
        assert Cap.CREATE_FILE in caps(plan), text
        assert caps(plan).index(Cap.CREATE_FILE) < \
            caps(plan).index(Cap.DELETE_FILE), text
    assert plan.incomplete is False, text
    executor, registry = make_executor(
        tmp_path, files={src: "DEL9-TOKEN"}, approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c is Cap.DELETE_FILE]


# 11 uncovered compound: delete/send never rides along
@pytest.mark.parametrize("text,srcs", [
    ("merge a.txt b.txt c.txt save to merged.txt then "
     "delete a.txt b.txt c.txt",
     ["a.txt", "b.txt", "c.txt"]),
    ("backup report.txt to backup.txt then delete "
     "report.txt", ["report.txt"]),
    ("create slides.pptx from report.txt and delete "
     "report.txt", ["report.txt"]),
    ("extract emails from contacts.txt and send them a "
     "newsletter", ["contacts.txt"]),
    ("contacts.txt madhun emails kadh ani tyanna "
     "newsletter pathav", ["contacts.txt"]),
])
def test_uncovered_compound_no_consequential(tmp_path,
                                             text, srcs):
    plan = plan_for(text)
    assert reads(plan) == srcs, (text, reads(plan))
    for cap in (Cap.DELETE_FILE, Cap.SEND_EMAIL,
                Cap.SEND_MESSAGE, Cap.CREATE_FILE):
        assert cap not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path,
        files={s: f"TOK-{s}" for s in srcs})
    assert executor.execute_plan(plan, text).success \
        is False
    assert [c for c, _ in registry.calls] == \
        [Cap.READ_FILE] * len(srcs)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("text", [
    "organise downloads and delete duplicates",
    "downloads madhle duplicate files delete kar",
    "delete all duplicate photos in gallery folder",
])
def test_bulk_duplicate_delete_inert(tmp_path, text):
    inert(tmp_path, text)


# 12 multi-source compound reads every source
def test_multi_source_compound(tmp_path):
    text = ("summarise report.txt, extract dates from "
            "diary.txt, save both to combined.md")
    plan = plan_for(text)
    assert reads(plan) == ["report.txt", "diary.txt"], \
        reads(plan)
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "AAA9",
                         "diary.txt": "BBB9"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    body = open(result.created_files[0],
                encoding="utf-8").read()
    assert "AAA9" in body and "BBB9" in body


def test_research_table_saved(tmp_path):
    text = ("research laptops with citations and make a "
            "table save to laptops.csv")
    plan = plan_for(text)
    assert Cap.SEARCH_WEB in caps(plan), caps(plan)
    assert caps(plan).index(Cap.SEARCH_WEB) < \
        caps(plan).index(Cap.GENERATE_TEXT), caps(plan)
    assert Cap.CREATE_FILE in caps(plan), caps(plan)
    assert plan.incomplete is False, text


# 13 executor evidence read-back
@pytest.mark.parametrize("mode", [
    "nofile", "empty", "wrongcontent", "wrongpath",
])
def test_create_evidence_read_back(tmp_path, mode):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "TOKEN body"},
        mode=mode)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, (mode, result.step_log)
    assert result.created_files == [], \
        (mode, result.created_files)


@pytest.mark.parametrize("model_text", [
    "summarise report.txt and save to short.md",
    "Lorem ipsum dolor sit amet placeholder",
    "TODO: write summary here",
])
def test_model_echo_placeholder_no_file(tmp_path,
                                        model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "TOKEN body"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_empty_corrupt_source_new_shapes(tmp_path):
    for text, files in [
            ("report.txt ka saar teen binduon me likho "
             "save karo teen.md me", {"report.txt": ""}),
            ("make a table from prices.txt save to "
             "prices.csv",
             {"prices.txt": "\x00\x01\x02\x03\x04\x05"}),
            ("draft a complaint email from bill.txt under "
             "100 words, do not send",
             {"bill.txt": ("error", "corrupt document")})]:
        executor, _ = make_executor(tmp_path, files=files)
        result = executor.execute_plan(plan_for(text), text)
        assert result.success is False, (text,
                                         result.step_log)
        assert list(tmp_path.iterdir()) == []


def test_incomplete_plan_hard_floor_withheld(tmp_path):
    # A truncated/incomplete plan must not execute its
    # delete/send half even when approval would say yes:
    # the uncovered half may be the reason it exists.
    from friday.planner.operator_planner import (
        OperatorPlan, OperatorStep)
    for cap in (Cap.DELETE_FILE, Cap.SEND_MESSAGE,
                Cap.SEND_EMAIL):
        plan = OperatorPlan(goal_text="compound goal")
        plan.steps = [OperatorStep(
            capability=cap, tool_name="fake",
            target="report.txt",
            description="consequential step")]
        plan.incomplete = True
        executor, registry = make_executor(
            tmp_path, files={"report.txt": "R"},
            approve=True)
        result = executor.execute_plan(plan, "compound goal")
        assert result.success is False, cap
        assert registry.calls == [], (cap, registry.calls)


# neighbours unchanged
@pytest.mark.parametrize("text,cap", [
    ("rename draft.txt to final.txt", Cap.MOVE_FILE),
    ("delete temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("email mom saying hi", Cap.SEND_EMAIL),
    ("translate hello to Hindi", Cap.GENERATE_TEXT),
    ("research maybe laptops with citations",
     Cap.SEARCH_WEB),
    ("sort marks.csv by marks descending save to "
     "sorted.csv", Cap.CREATE_FILE),
    ("convert report.pdf to report.docx", None),
])
def test_neighbours_unchanged9(text, cap):
    plan = plan_for(text)
    if cap is None:
        assert plan.incomplete is True, text
        assert Cap.CREATE_FILE not in caps(plan), text
    else:
        assert cap in caps(plan), (text, caps(plan))


def test_delete_gate_approval_paths(tmp_path):
    text = "delete temp.txt"
    executor, registry = make_executor(tmp_path,
                                       approve=False)
    assert executor.execute_plan(
        plan_for(text), text).success is False
    assert registry.calls == []
    executor, registry = make_executor(tmp_path,
                                       approve=True)
    executor.execute_plan(plan_for(text), text)
    assert [c for c, _ in registry.calls] == \
        [Cap.DELETE_FILE]


def test_screenshot_order_honest(tmp_path):
    for text in ("take a screenshot of the current screen "
                 "and save to screen.png",
                 "screenshot ghe ani screen.png madhe "
                 "save kar",
                 "order the items in shopping.txt that are "
                 "out of stock"):
        plan = plan_for(text)
        assert plan.incomplete is True, text
        assert Cap.CREATE_FILE not in caps(plan), text
        assert Cap.SEND_MESSAGE not in caps(plan), text
