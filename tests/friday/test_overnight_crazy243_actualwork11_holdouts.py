"""Crazy243 actual-work unseen round11 (VM only, fakes only).

Beyond crazy146/172/190/207/226: reported/past/hypothetical
file work in EN/HI/MR/Devanagari frames stays inert,
other/dusri/yeh-wali/hi-file/whichever sources need a
choice, distil/anuvad/Devanagari-translate/inventory-of/
kramane/duplicate-lines/number-lines/order-by-price/
replace-into-new-file read their exact source first,
kadha extraction is never a delete of the destination,
share/pathav/bhej compound tails are never dropped while
claiming complete (destination never read as source, an
incomplete plan withholds its delete tail even approved),
currency badla conversion reads its source, and model
placeholder/invented-figure/truncation-marker output is
never filed as the deliverable. Multi-source synthesis
must flag disagreement instead of picking silently.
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
    files = {s: f"WORK11-{s}" for s in
             ([src] if isinstance(src, str) else src)}
    run_saved(tmp_path, text, files, dest, f"WORK11-{first}")


# 1 reported/past/hypothetical/conditional: inert
@pytest.mark.parametrize("text", [
    "my teacher said summarise report.txt save to short.md",
    "usne kaha ki report.txt ka summary short.md me save karo",
    "tyane sangitle ki report.txt cha saransh short.md "
    "madhe save kar",
    "त्याने सांगितले की report.txt चा सारांश short.md "
    "मध्ये जतन कर",
    "woh bola report.txt ka summary short.md me daal do",
    "yesterday I summarised report.txt and saved to short.md",
    "maine kal report.txt ka summary short.md me save "
    "kiya tha",
    "mi kal report.txt cha saransh short.md madhe save "
    "kela hota",
    "imagine summarising report.txt and saving to short.md",
    "what if you summarised report.txt to short.md",
    "had I asked you to summarise report.txt to short.md",
    "supposing report.txt existed, summarise it to short.md",
    "in theory summarise report.txt save to short.md",
    "for example, summarise report.txt and save to short.md",
    "जर report.txt तयार असेल तर सारांश short.md मध्ये "
    "जतन कर",
    "kalpanik: report.txt cha saransh short.md madhe "
    "save kar",
])
def test_reported_past_hypothetical_inert(tmp_path, text):
    inert(tmp_path, text)


# 2 ambiguous other/dusri/yeh-wali/hi-file/whichever: choice
@pytest.mark.parametrize("text", [
    "summarise the other report save to out.md",
    "summarise whichever file save to out.md",
    "summarise some report save to out.md",
    "summarise a report save to out.md",
    "dusri file ka summary out.md me save karo",
    "dusra report cha saransh out.md madhe save kar",
    "yeh wali file ka summary out.md me save karo",
    "hi file cha saransh out.md madhe save kar",
    "konti tari file cha saransh out.md madhe save kar",
])
def test_ambiguous_other_inert(tmp_path, text):
    inert(tmp_path, text)


# 3 new saved shapes read their exact source first
@pytest.mark.parametrize("text,src,dest", [
    ("distil report.txt into short.md",
     "report.txt", "short.md"),
    ("report.txt cha anuvad hindi madhe karun short.md "
     "madhe save kar", "report.txt", "short.md"),
    ("report.txt hindi madhe anuvad kar hindi.md madhe "
     "save kar", "report.txt", "hindi.md"),
    ("report.txt चा अनुवाद करा hindi.md मध्ये जतन करा",
     "report.txt", "hindi.md"),
    ("make an inventory of items.txt save to inventory.md",
     "items.txt", "inventory.md"),
    ("names.txt madhil nave kramane lava sorted.txt "
     "madhe save kar", "names.txt", "sorted.txt"),
    ("remove duplicate lines from names.txt save to "
     "unique.txt", "names.txt", "unique.txt"),
    ("number the lines in notes.txt save to numbered.txt",
     "notes.txt", "numbered.txt"),
    ("order the items in list.txt by price save to "
     "ordered.txt", "list.txt", "ordered.txt"),
    ("list.txt madhil vastu kimmatinusar lava ordered.txt "
     "madhe save kar", "list.txt", "ordered.txt"),
    ("replace cat with dog in notes.txt save to notes2.txt",
     "notes.txt", "notes2.txt"),
    ("prices.txt madhle dollar rupayat badla rupees.txt "
     "madhe save kar", "prices.txt", "rupees.txt"),
])
def test_new_saved_shapes(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 4 kadha extraction is not a delete of the destination
@pytest.mark.parametrize("text,src,dest", [
    ("schedule.txt madhun tarikha kadha dates.txt madhe "
     "save kar", "schedule.txt", "dates.txt"),
    ("names.txt madhle duplicate kadha unique.txt madhe "
     "save kar", "names.txt", "unique.txt"),
])
def test_kadha_extract_no_delete(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 5 compound share/send tails never dropped claiming
# complete; destination never read as a source
@pytest.mark.parametrize("text,src", [
    ("summarise report.txt save to short.md and share "
     "short.md with Priya", "report.txt"),
    ("report.txt cha saransh short.md madhe save kar ani "
     "short.md Priya la pathav", "report.txt"),
    ("report.txt ka summary short.md me save karo aur "
     "short.md Priya ko bhej do", "report.txt"),
])
def test_compound_share_tail_not_dropped(tmp_path, text, src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert Cap.DELETE_FILE not in caps(plan), text
    # Either a gated send step in order, or honestly
    # incomplete -- never complete with the tail dropped.
    assert plan.incomplete is True or \
        Cap.SEND_MESSAGE in caps(plan) or \
        Cap.SEND_EMAIL in caps(plan), (text, caps(plan))
    executor, registry = make_executor(
        tmp_path, files={src: "TAIL11-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    if plan.incomplete:
        assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c is Cap.DELETE_FILE]


def test_incomplete_plan_withholds_delete_tail(tmp_path):
    # Share half is uncovered, so the plan is incomplete
    # and its delete tail is withheld even when approved.
    text = ("summarise report.txt save to short.md and "
            "share it with Priya and delete report.txt")
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], reads(plan)
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL11-TOKEN"},
        approve=True)
    result = executor.execute_plan(plan, text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c in (Cap.DELETE_FILE, Cap.SEND_MESSAGE,
                         Cap.SEND_EMAIL)]


def test_merge_delete_tail_withheld_neighbour(tmp_path):
    text = ("a.txt ani b.txt merge kar merged.txt madhe "
            "save kar ani a.txt delete kar")
    plan = plan_for(text)
    assert reads(plan) == ["a.txt", "b.txt"], reads(plan)
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path, files={"a.txt": "A", "b.txt": "B"},
        approve=True)
    assert executor.execute_plan(plan, text).success is False
    assert [c for c, _ in registry.calls] == \
        [Cap.READ_FILE, Cap.READ_FILE]
    assert list(tmp_path.iterdir()) == []


def test_email_tail_gated_in_order_neighbour(tmp_path):
    text = ("summarise report.txt save to short.md and "
            "email short.md to Priya")
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], reads(plan)
    assert caps(plan).index(Cap.CREATE_FILE) < \
        caps(plan).index(Cap.SEND_EMAIL), caps(plan)
    assert plan.incomplete is False, text


# 6 model placeholder/invented/truncation output vetoed
@pytest.mark.parametrize("model_text", [
    "[Your Name] summary of TOKEN",
    "<summary here>",
    "Insert summary here",
    "XXX summary",
    "TBD: summary coming",
    "{{summary}}",
    "Summary TOKEN (continued)",
    "Summary TOKEN [more]",
    "Summary: TOKEN total is 99999 rupees",
])
def test_model_placeholder_invented_no_file(tmp_path,
                                            model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_model_figure_from_source_neighbour(tmp_path):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees"},
        model=FakeModel(
            text="[Note] TOKEN total is 100 rupees, "
                 "in 3 points."))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("short.md")


def test_multi_source_contradiction_flagged(tmp_path):
    # Synthesis over disagreeing sources must be told to
    # flag the disagreement, not pick one figure silently.
    text = "compare a.txt and b.txt save to cmp.md"
    model = FakeModel(
        text="a.txt says price 100; b.txt says price 200; "
             "they disagree.")
    executor, _ = make_executor(
        tmp_path,
        files={"a.txt": "price 100", "b.txt": "price 200"},
        model=model)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    prompt = model.prompts[-1].lower()
    assert "disagree" in prompt or "contradict" in prompt, \
        prompt


# neighbours unchanged
@pytest.mark.parametrize("text,cap", [
    ("rename draft.txt to final.txt", Cap.MOVE_FILE),
    ("delete temp.txt", Cap.DELETE_FILE),
    ("kadha temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("summarise photosynthesis save to summary.md",
     Cap.CREATE_FILE),
    ("summarise report.txt save to short.md, do not "
     "share it", Cap.CREATE_FILE),
    ("extract all dates from schedule.txt save to "
     "dates.txt", Cap.CREATE_FILE),
    ("convert weights in weights.txt from kg to pounds "
     "save to pounds.txt", Cap.CREATE_FILE),
    ("share report.txt with Priya", None),
    ("order a pizza online", None),
])
def test_neighbours_unchanged11(text, cap):
    plan = plan_for(text)
    if cap is None:
        assert Cap.CREATE_FILE not in caps(plan) or \
            plan.incomplete is True, (text, caps(plan))
        assert Cap.DELETE_FILE not in caps(plan), text
    else:
        assert cap in caps(plan), (text, caps(plan))
    if "photosynthesis" in text:
        assert reads(plan) == [], reads(plan)
    if "do not share" in text:
        assert plan.incomplete is False, text
        assert reads(plan) == ["report.txt"], reads(plan)
    if "kadha temp" in text:
        assert Cap.CREATE_FILE not in caps(plan), caps(plan)
