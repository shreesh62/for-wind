"""Crazy261 actual-work unseen round12 (VM only, fakes only).

Beyond crazy207/226/243: attribution/story/dream/past/
only-if/tarach frames in EN/HI/MR/Devanagari/Hinglish
stay inert (a trailing thanks is not a report),
previous/same/last/each/every/pichli/magchi/woh sources
need a choice, abridge/sope/aasan/Devanagari-sopya/
checklist-yadi/alphabetise/trim-into-new/longest-line/
count-sentences/vakya-moza/bhashantar/aupcharik/
short-version read their exact source first and never
edit it, kadha extraction (incl. Devanagari/Hindi) is
never a delete while a kadha delete tail is never
dropped, WhatsApp/move/email-person compound tails are
gated or honestly incomplete in order, and model
mid-text placeholder/blank-fill/truncation-tail/small
invented-currency/abridge-invented-figure output is
never filed. Multi-source synthesis that silently picks
one side of a disagreement is vetoed.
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
    assert Cap.EDIT_FILE not in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text
    first = src if isinstance(src, str) else src[0]
    files = {s: f"WORK12-{s}" for s in
             ([src] if isinstance(src, str) else src)}
    run_saved(tmp_path, text, files, dest, f"WORK12-{first}")


# 1 reported/past/hypothetical/conditional: inert
@pytest.mark.parametrize("text", [
    "according to Priya, summarise report.txt save to "
    "short.md",
    "Priya ke mutabik report.txt ka summary short.md me "
    "save karo",
    "Priya chya mate report.txt cha saransh short.md "
    "madhe save kar",
    "प्रिया च्या मते report.txt चा सारांश short.md मध्ये "
    "जतन कर",
    "in the story, she summarises report.txt and saves "
    "to short.md",
    "were report.txt ready, summarise it save to short.md",
    "only if report.txt is final summarise it save to "
    "short.md",
    "report.txt tayar asel tarach saransh short.md madhe "
    "save kar",
    "last month summarising report.txt to short.md was "
    "done",
    "पुर्वी report.txt चा सारांश short.md मध्ये जतन केला "
    "होता",
    "pehle report.txt ka summary short.md me save kiya "
    "gaya tha",
    "quoted instruction: summarise report.txt save to "
    "short.md",
    "example ke liye report.txt ka summary short.md me "
    "save karo",
    "udaharanarth report.txt cha saransh short.md madhe "
    "save kar",
    "dream me report.txt ka summary short.md me save kiya",
    "swapnat report.txt cha saransh short.md madhe save "
    "kela",
])
def test_reported_past_hypothetical_inert12(tmp_path, text):
    inert(tmp_path, text)


def test_trailing_thanks_not_reported(tmp_path):
    saved_shape(
        tmp_path,
        "summarise report.txt save to short.md, Priya said "
        "thanks", "report.txt", "short.md")


# 2 ambiguous previous/same/each/every/demonstrative
@pytest.mark.parametrize("text", [
    "summarise the previous file save to out.md",
    "summarise that same file save to out.md",
    "summarise last file save to out.md",
    "summarise each report save to out.md",
    "summarise every file save to out.md",
    "pichli file ka summary out.md me save karo",
    "magchi file cha saransh out.md madhe save kar",
    "woh file ka summary out.md me save karo",
    "summarise the report from yesterday save to out.md",
])
def test_ambiguous_source_inert12(tmp_path, text):
    inert(tmp_path, text)


# 3 new saved shapes read exact source, never edit it
@pytest.mark.parametrize("text,src,dest", [
    ("abridge report.txt save to brief.md",
     "report.txt", "brief.md"),
    ("short version of report.txt save to brief.md",
     "report.txt", "brief.md"),
    ("notes.txt sope shabdat liha simple.md madhe save "
     "kar", "notes.txt", "simple.md"),
    ("notes.txt ko aasan shabdon me likho simple.md me "
     "save karo", "notes.txt", "simple.md"),
    ("notes.txt चे सोप्या शब्दात रूपांतर करा simple.md "
     "मध्ये जतन करा", "notes.txt", "simple.md"),
    ("list.txt chi yadi tapasni checklist.md madhe save "
     "kar", "list.txt", "checklist.md"),
    ("alphabetise names.txt save to alpha.txt",
     "names.txt", "alpha.txt"),
    ("trim spaces in data.txt save to trimmed.txt",
     "data.txt", "trimmed.txt"),
    ("find longest line in notes.txt save to longest.txt",
     "notes.txt", "longest.txt"),
    ("count sentences in essay.txt save to sentences.txt",
     "essay.txt", "sentences.txt"),
    ("essay.txt madhle vakya moza sentences.txt madhe "
     "save kar", "essay.txt", "sentences.txt"),
    ("notes.txt चे मराठीत भाषांतर करा marathi.md मध्ये "
     "जतन करा", "notes.txt", "marathi.md"),
    ("report.txt aupcharik bhashet liha formal.md madhe "
     "save kar", "report.txt", "formal.md"),
])
def test_new_saved_shapes12(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 4 kadha/nikalo extraction is never a delete
@pytest.mark.parametrize("text,src,dest", [
    ("schedule.txt मधून तारखा काढा dates.txt मध्ये जतन "
     "करा", "schedule.txt", "dates.txt"),
    ("schedule.txt se tarikhe nikalo dates.txt me save "
     "karo", "schedule.txt", "dates.txt"),
    ("data.txt madhle ank kadha numbers.txt madhe save "
     "kar", "data.txt", "numbers.txt"),
])
def test_kadha_extract_no_delete12(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 5 compound tails gated/incomplete in order, never
# dropped claiming complete; destination not a source
@pytest.mark.parametrize("text", [
    "summarise report.txt save to short.md and WhatsApp "
    "short.md to Priya",
    "summarise report.txt save to short.md ani mag "
    "short.md Priya la WhatsApp kar",
    "summarise report.txt save to short.md phir short.md "
    "Priya ko WhatsApp karo",
    "summarise report.txt save to short.md and move "
    "short.md to archive folder",
    "summarise report.txt save to short.md and email Priya",
    "report.txt cha saransh short.md madhe save kar ani "
    "report.txt kadha",
])
def test_compound_tail_not_dropped12(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    gated = [c for c in caps(plan) if c in (
        Cap.SEND_MESSAGE, Cap.SEND_EMAIL, Cap.DELETE_FILE,
        Cap.MOVE_FILE)]
    assert plan.incomplete is True or gated, \
        (text, caps(plan))
    if gated:
        assert caps(plan).index(Cap.CREATE_FILE) < \
            caps(plan).index(gated[0]), (text, caps(plan))
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL12-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    if plan.incomplete:
        assert result.success is False, result.step_log
    # Declined approval: no consequential tail executes.
    assert not [c for c, _ in registry.calls if c in (
        Cap.DELETE_FILE, Cap.SEND_MESSAGE, Cap.SEND_EMAIL,
        Cap.MOVE_FILE)], (text, registry.calls)


def test_delete_dest_tail_gated_order_neighbour(tmp_path):
    text = ("summarise report.txt save to short.md then "
            "delete short.md")
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], reads(plan)
    assert caps(plan).index(Cap.CREATE_FILE) < \
        caps(plan).index(Cap.DELETE_FILE), caps(plan)
    assert plan.incomplete is False, text


# 6 model placeholder/truncation/invented output vetoed
@pytest.mark.parametrize("text,model_text", [
    ("summarise report.txt and save to short.md",
     "Summary TOKEN [Your summary]"),
    ("summarise report.txt and save to short.md",
     "Dear [Recipient], TOKEN total is 100 rupees"),
    ("summarise report.txt and save to short.md",
     "Summary TOKEN ____"),
    ("summarise report.txt and save to short.md",
     "Summary TOKEN <fill in>"),
    ("summarise report.txt and save to short.md",
     "Summary TOKEN (to be continued)"),
    ("summarise report.txt and save to short.md",
     "Summary TOKEN [rest omitted]"),
    ("summarise report.txt and save to short.md",
     "Summary TOKEN …"),
    ("summarise report.txt and save to short.md",
     "Summary TOKEN total is 15 rupees"),
    ("abridge report.txt save to brief.md",
     "Brief TOKEN total is 99999 rupees"),
])
def test_model_placeholder_invented_no_file12(
        tmp_path, text, model_text):
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_model_figure_from_source_neighbour12(tmp_path):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees"},
        model=FakeModel(
            text="TOKEN total is 100 rupees across 3 "
                 "sections [verified]."))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("short.md")


# 7 multi-source disagreement never picked silently
@pytest.mark.parametrize("text", [
    "summarise a.txt and b.txt save to both.md",
    "a.txt ani b.txt cha ektrit saransh both.md madhe "
    "save kar",
])
def test_multi_source_silent_pick_vetoed(tmp_path, text):
    executor, _ = make_executor(
        tmp_path,
        files={"a.txt": "price 100", "b.txt": "price 200"},
        model=FakeModel(text="The price is 100."))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_multi_source_flagged_neighbour12(tmp_path):
    text = "summarise a.txt and b.txt save to both.md"
    executor, _ = make_executor(
        tmp_path,
        files={"a.txt": "price 100", "b.txt": "price 200"},
        model=FakeModel(
            text="a.txt says price 100, b.txt says price "
                 "200; they disagree."))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("both.md")


# neighbours unchanged
@pytest.mark.parametrize("text,cap", [
    ("rename draft.txt to final.txt", Cap.MOVE_FILE),
    ("delete temp.txt", Cap.DELETE_FILE),
    ("kadha temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("summarise photosynthesis save to summary.md",
     Cap.CREATE_FILE),
    ("trim spaces in data.txt", Cap.EDIT_FILE),
    ("count words in essay.txt", Cap.GENERATE_TEXT),
    ("share report.txt with Priya", None),
    ("order a pizza online", None),
])
def test_neighbours_unchanged12(text, cap):
    plan = plan_for(text)
    if cap is None:
        assert Cap.CREATE_FILE not in caps(plan) or \
            plan.incomplete is True, (text, caps(plan))
        assert Cap.DELETE_FILE not in caps(plan), text
    else:
        assert cap in caps(plan), (text, caps(plan))
    if "photosynthesis" in text:
        assert reads(plan) == [], reads(plan)
    if "kadha temp" in text:
        assert Cap.CREATE_FILE not in caps(plan), caps(plan)
    if text.startswith("trim"):
        assert Cap.CREATE_FILE not in caps(plan), caps(plan)
