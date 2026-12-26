"""Crazy226 actual-work unseen round10 (VM only, fakes only).

Beyond crazy190/207: when/suppose/jab/tayar-zala and
kal-future conditional file work stays inert, ambiguous
newer/that/both/donhi reports need a choice, gist/
chhota/lahan/executive/aaj summary, tabulate/takta/
tulna/pivot table, pdf-bana/markdown-convert/
shuddhalekhan/count-words document work and deadline/
mention source questions read their exact source,
sanshodhan/taaji-batmi/latest-news research gathers
first, pan/lekin contrast negation keeps the positive
clause, rename/naam-de/upload/print/copy compound
tails are never dropped while claiming complete (and
the destination is never read as a source), ekatra/
jodun/join merge and split/bhag read sources honestly
incomplete, and model refusal/truncation output is
never filed as the deliverable. EN/HI/MR/Devanagari.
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


def inert(tmp_path, text):
    plan = plan_for(text)
    for cap in (Cap.MOVE_FILE, Cap.DELETE_FILE,
                Cap.CREATE_FILE, Cap.SEND_MESSAGE,
                Cap.SEND_EMAIL, Cap.OPERATE_WEBSITE,
                Cap.UPLOAD_FILE, Cap.EDIT_FILE,
                Cap.READ_FILE, Cap.GENERATE_TEXT,
                Cap.SUMMARIZE, Cap.SEARCH_WEB):
        assert cap not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "R", "notes.txt": "N"})
    assert executor.execute_plan(plan, text).success is False
    assert registry.calls == [], (text, registry.calls)
    assert list(tmp_path.iterdir()) == []
    return plan


def saved_shape(tmp_path, text, src, dest):
    plan = plan_for(text)
    assert reads(plan) == [src] if isinstance(src, str) \
        else reads(plan) == src, (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert Cap.DELETE_FILE not in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text
    first = src if isinstance(src, str) else src[0]
    files = {s: f"WORK10-{s}" for s in
             ([src] if isinstance(src, str) else src)}
    run_saved(tmp_path, text, files, dest, f"WORK10-{first}")


# 1 when/suppose/jab/tayar/ready + kal-future: inert
@pytest.mark.parametrize("text", [
    "when report.txt is ready summarise it save to short.md",
    "report.txt tayar zala ki tyacha saransh short.md "
    "madhe save kar",
    "report.txt ready zala var saransh short.md madhe "
    "save kar",
    "jab report.txt taiyaar ho jaye to summary short.md "
    "me save karo",
    "jab report.txt mile to summary short.md me save karo",
    "suppose report.txt had errors, summarise it to "
    "short.md",
    "kal report.txt ka summary short.md me save karo",
])
def test_conditional_when_suppose_kal_inert(tmp_path, text):
    inert(tmp_path, text)


# 2 ambiguous newer/that/both/donhi/latest/bigger: choice
@pytest.mark.parametrize("text", [
    "summarise the newer report save to out.md",
    "summarise that report save to out.md",
    "summarise both reports save to out.md",
    "summarise the latest report save to out.md",
    "summarise the bigger report save to out.md",
    "donhi report cha saransh out.md madhe save kar",
    "donhi file cha saransh out.md madhe save kar",
    "both files cha saransh out.md madhe save kar",
])
def test_ambiguous_report_inert(tmp_path, text):
    inert(tmp_path, text)


# 3 summary shapes read their source
@pytest.mark.parametrize("text,src,dest", [
    ("report.txt ko chhota karke brief.md me daal do",
     "report.txt", "brief.md"),
    ("report.txt lahan karun brief.md madhe tak",
     "report.txt", "brief.md"),
    ("executive summary of report.txt save as exec.md",
     "report.txt", "exec.md"),
    ("executive summary bana report.txt cha exec.md "
     "madhe save kar", "report.txt", "exec.md"),
    ("aaj report.txt ka summary short.md me save karo",
     "report.txt", "short.md"),
    ("today summarise report.txt save to short.md",
     "report.txt", "short.md"),
])
def test_summary_shapes_saved(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


def test_gist_no_save(tmp_path):
    text = "give me the gist of report.txt in two lines, " \
           "don't save it"
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], reads(plan)
    assert Cap.GENERATE_TEXT in caps(plan) or \
        Cap.SUMMARIZE in caps(plan), caps(plan)
    assert Cap.CREATE_FILE not in caps(plan), caps(plan)
    assert plan.incomplete is False, text
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "GIST10-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "GIST10-TOKEN" in result.final_content
    assert list(tmp_path.iterdir()) == []


# 4 table shapes read their source
@pytest.mark.parametrize("text,src,dest", [
    ("tabulate expenses.txt by month save to monthly.csv",
     "expenses.txt", "monthly.csv"),
    ("खर्च.txt ची महिन्यानुसार तक्ता बनवा monthly.csv "
     "मध्ये जतन करा", "खर्च.txt", "monthly.csv"),
    ("a.txt ani b.txt chi tulna table madhe cmp.csv "
     "madhe save kar", ["a.txt", "b.txt"], "cmp.csv"),
    ("pivot sales.csv by region save to pivot.csv",
     "sales.csv", "pivot.csv"),
])
def test_table_shapes_saved(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 5 document shapes read their source
@pytest.mark.parametrize("text,src,dest", [
    ("notes.txt cha pdf bana notes.pdf madhe save kar",
     "notes.txt", "notes.pdf"),
    ("notes.txt ko pdf banao notes.pdf me save karo",
     "notes.txt", "notes.pdf"),
    ("convert report.txt to markdown save to report.md",
     "report.txt", "report.md"),
    ("notes.txt ko markdown me badlo notes.md me save karo",
     "notes.txt", "notes.md"),
    ("essay.txt chi shuddhalekhan tapas essay2.txt madhe "
     "save kar", "essay.txt", "essay2.txt"),
    ("count words in essay.txt save to count.txt",
     "essay.txt", "count.txt"),
    ("essay.txt madhle shabd moza count.txt madhe save kar",
     "essay.txt", "count.txt"),
])
def test_document_shapes_saved(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 6 research gathers first (plan only, no live search)
@pytest.mark.parametrize("text", [
    "laptops var sanshodhan kar strotansah laptops.md "
    "madhe save kar",
    "sanshodhan kar laptops var",
    "लॅपटॉपवर संशोधन करा स्रोतांसह laptops.md मध्ये "
    "जतन करा",
    "monsoon baddal taaji batmi shodh saransh news.md "
    "madhe save kar",
    "taaji batmi sang",
    "batmi shodh monsoon baddal",
    "find latest news about monsoon and summarise save "
    "to news.md",
])
def test_research_gathers_first(text):
    plan = plan_for(text)
    assert Cap.SEARCH_WEB in caps(plan), (text, caps(plan))
    assert caps(plan).index(Cap.SEARCH_WEB) < \
        caps(plan).index(Cap.GENERATE_TEXT), (text, caps(plan))
    assert Cap.DELETE_FILE not in caps(plan), text
    if ".md" in text:
        assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
        assert plan.incomplete is False, text


# 7 source questions read the exact source, save nothing
@pytest.mark.parametrize("text,src", [
    ("schedule.txt madhle deadlines kontya aahet",
     "schedule.txt"),
    ("schedule.txt me deadlines kya hain", "schedule.txt"),
    ("शेड्यूल.txt मधील मुदती कोणत्या आहेत", "शेड्यूल.txt"),
    ("does report.txt mention prices", "report.txt"),
    ("report.txt madhe kimmati aahet ka", "report.txt"),
])
def test_source_questions(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), (text, caps(plan))
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.SEARCH_WEB not in caps(plan), text
    assert plan.incomplete is False, text
    executor, _ = make_executor(
        tmp_path, files={src: "QUES10-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "QUES10-TOKEN" in result.final_content
    assert list(tmp_path.iterdir()) == []


# 8 pan/lekin contrast: positive clause runs, tail banned
@pytest.mark.parametrize("text,src,dest", [
    ("report.txt cha saransh short.md madhe save kar pan "
     "delete karu nako", "report.txt", "short.md"),
    ("report.txt ka summary short.md me save karo lekin "
     "delete mat karo", "report.txt", "short.md"),
])
def test_contrast_negation_positive_runs(tmp_path, text,
                                         src, dest):
    plan = plan_for(text)
    assert Cap.DELETE_FILE not in caps(plan), (text, caps(plan))
    saved_shape(tmp_path, text, src, dest)


def test_lekin_draft_no_send(tmp_path):
    text = "Priya ko email likh do lekin bhejo mat"
    plan = plan_for(text)
    assert Cap.GENERATE_TEXT in caps(plan), caps(plan)
    assert Cap.SEND_EMAIL not in caps(plan), caps(plan)
    assert Cap.SEND_MESSAGE not in caps(plan), caps(plan)
    assert plan.incomplete is False, text


# 9 compound tails never dropped claiming complete;
# destination is never read as a source
@pytest.mark.parametrize("text,src", [
    ("summarise report.txt save to short.md and rename "
     "short.md to final.md", "report.txt"),
    ("make table from prices.txt save to prices.csv and "
     "rename prices.csv to final.csv", "prices.txt"),
    ("report.txt cha saransh short.md madhe save kar ani "
     "short.md la final.md naam de", "report.txt"),
    ("summarise report.txt save to short.md and copy "
     "short.md to backup.md", "report.txt"),
    ("summarise report.txt save to short.md and upload "
     "short.md", "report.txt"),
    ("summarise report.txt save to short.md and print "
     "short.md", "report.txt"),
])
def test_compound_tail_not_dropped(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    for cap in (Cap.MOVE_FILE, Cap.UPLOAD_FILE,
                Cap.DELETE_FILE, Cap.SEND_EMAIL,
                Cap.SEND_MESSAGE):
        assert cap not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path, files={src: "TAIL10-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c in (Cap.MOVE_FILE, Cap.UPLOAD_FILE,
                         Cap.DELETE_FILE, Cap.SEND_EMAIL,
                         Cap.SEND_MESSAGE)]


# 10 merge/split Indic+join: read sources, honest partial
@pytest.mark.parametrize("text,srcs", [
    ("a.txt ani b.txt ekatra kar merged.txt madhe save kar",
     ["a.txt", "b.txt"]),
    ("a.txt ani b.txt jodun merged.txt madhe save kar",
     ["a.txt", "b.txt"]),
    ("join a.txt and b.txt save to merged.txt",
     ["a.txt", "b.txt"]),
    ("split report.txt into chapters save to chapters.md",
     ["report.txt"]),
    ("report.txt che bhag kar chapters.md madhe save kar",
     ["report.txt"]),
])
def test_merge_split_honest_partial(tmp_path, text, srcs):
    plan = plan_for(text)
    assert reads(plan) == srcs, (text, reads(plan))
    for cap in (Cap.CREATE_FILE, Cap.DELETE_FILE,
                Cap.SEND_EMAIL, Cap.SEND_MESSAGE,
                Cap.MOVE_FILE):
        assert cap not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path, files={s: f"TOK-{s}" for s in srcs})
    assert executor.execute_plan(plan, text).success is False
    assert [c for c, _ in registry.calls] == \
        [Cap.READ_FILE] * len(srcs)
    assert list(tmp_path.iterdir()) == []


# 11 model refusal/truncation is not the deliverable
@pytest.mark.parametrize("model_text", [
    "I cannot summarise that file.",
    "Sorry, I am unable to help with this.",
    "I can't help with that request.",
    "As an AI language model, I cannot do that.",
    "[truncated]",
    "माफ करा, मी हे करू शकत नाही.",
])
def test_model_refusal_no_file(tmp_path, model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "TOKEN body"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_model_refusal_draft_no_success(tmp_path):
    text = "draft a complaint email from bill.txt under " \
           "100 words, do not send"
    executor, _ = make_executor(
        tmp_path, files={"bill.txt": "BILLTOKEN"},
        model=FakeModel(text="I cannot draft that."))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log


def test_empty_source_new_shapes(tmp_path):
    for text, files in [
            ("tabulate expenses.txt by month save to "
             "monthly.csv", {"expenses.txt": "  \n "}),
            ("notes.txt cha pdf bana notes.pdf madhe save kar",
             {"notes.txt": ("error", "corrupt document")})]:
        executor, _ = make_executor(tmp_path, files=files)
        result = executor.execute_plan(plan_for(text), text)
        assert result.success is False, (text, result.step_log)
        assert list(tmp_path.iterdir()) == []


# neighbours unchanged
@pytest.mark.parametrize("text,cap", [
    ("rename draft.txt to final.txt", Cap.MOVE_FILE),
    ("delete temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("summarise photosynthesis save to summary.md",
     Cap.CREATE_FILE),
    ("count words in essay.txt", Cap.GENERATE_TEXT),
    ("research maybe laptops with citations",
     Cap.SEARCH_WEB),
    ("aaj report.txt cha saransh short.md madhe save kar",
     Cap.CREATE_FILE),
    ("pivot table bana sales.csv madhun pivot.csv madhe "
     "save kar", Cap.CREATE_FILE),
    ("convert report.pdf to report.docx", None),
    ("mera pan card share kar do kisi ko", None),
])
def test_neighbours_unchanged10(text, cap):
    plan = plan_for(text)
    if cap is None:
        assert Cap.CREATE_FILE not in caps(plan) or \
            plan.incomplete is True, (text, caps(plan))
    else:
        assert cap in caps(plan), (text, caps(plan))
    if "photosynthesis" in text:
        assert reads(plan) == [], reads(plan)
    if "count words" in text:
        assert reads(plan) == ["essay.txt"], reads(plan)
        assert Cap.CREATE_FILE not in caps(plan), caps(plan)


def test_apology_draft_content_neighbour(tmp_path):
    # A drafted apology is content, not a model refusal.
    text = "draft an apology email from reason.txt, " \
           "do not send"
    executor, _ = make_executor(
        tmp_path, files={"reason.txt": "REASON10"},
        model=FakeModel(
            text="Sorry, I cannot attend tomorrow because "
                 "of REASON10. Please excuse me."))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert "cannot attend" in result.final_content
