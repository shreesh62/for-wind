"""Crazy282 actual-work unseen round13 (VM only, fakes only).

Beyond crazy172/190/207/226/243/261: opinion/as-per/
notes-say attribution, rumour/hearsay, novel/kahaani/
kadambari story, sapne dream, kaash/ideal-world/wish/
maan-lo/grihit hypothetical, was-yesterday's-task and
kal-ka-kaam past, bataya-tha reported frames stay inert
in EN/Hinglish/Hindi/Marathi/Devanagari (attribution to
a named file and a trailing thanks keep their lanes);
choti/mothi/lahan/badi, some-of/a-few/kuch, oldest/
biggest sources need a choice; parichhed/akshare/
shabda-moza, mothya/lahan-aksharat, word-frequency,
first/last-lines, bullet-mudde, nikal-kar extraction,
satha-yadi/stock-suchi inventory, takta-kar table and
unit/order/links/multi-source shapes read their exact
source first into a new file, kadha/nikal extraction is
never a delete; dar-somvari/mahinyala-ekda/once-a-week/
hafte-me-ek-baar recurring work never runs once now;
zip/open/ughad/screenshot compound tails are never
dropped claiming complete (destination never a source,
open-head neighbour intact); Indic badlun/badlo and
in-file change edit the exact named file only; model
question/please-provide/step-plan/need-more-info output
and small invented unit/time/date figures are never
filed, non-numeric labelled multi-source disagreement
is never picked silently, while 100 vs 100.0 and
1,000 vs 1000 are the same value, not a conflict.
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
    files = {s: f"WORK13-{s}" for s in
             ([src] if isinstance(src, str) else src)}
    run_saved(tmp_path, text, files, dest, f"WORK13-{first}")


# 1 attribution/rumour/story/dream/hypothetical/past inert
@pytest.mark.parametrize("text", [
    "in Priya's opinion, summarise report.txt save to "
    "short.md",
    "as per the manual, summarise report.txt save to "
    "short.md",
    "according to Priya summarise report.txt save to "
    "short.md",
    "my notes say summarise report.txt save to short.md",
    "rumour hai ki report.txt ka summary short.md me "
    "save karo",
    "suna hai ki report.txt ka summary short.md me save "
    "karna hai",
    "aikla ahe ki report.txt cha saransh short.md madhe "
    "save karaycha ahe",
    "अफवा आहे की report.txt चा सारांश short.md मध्ये "
    "जतन कर",
    "in the novel, he summarises report.txt and saves "
    "to short.md",
    "kahaani me woh report.txt ka summary short.md me "
    "save karta hai",
    "kadambari madhe to report.txt cha saransh short.md "
    "madhe save karto",
    "sapne me dekha ki report.txt ka summary short.md "
    "me save kiya",
    "kaash tum report.txt ka summary short.md me save "
    "karte",
    "in an ideal world, summarise report.txt save to "
    "short.md",
    "wish you would summarise report.txt save to short.md",
    "maan lo ki report.txt ka summary short.md me save "
    "karna hai",
    "grihit dhara ki report.txt cha saransh short.md "
    "madhe save karaycha ahe",
    "summarising report.txt to short.md was yesterday's "
    "task",
    "report.txt ka summary short.md me save karna kal ka "
    "kaam tha",
    "teacher ne bataya tha ki report.txt ka summary "
    "short.md me save karo",
])
def test_attribution_story_dream_inert13(tmp_path, text):
    inert(tmp_path, text)


def test_attribution_neighbours13(tmp_path):
    # Attribution to a named FILE is source work, and a
    # trailing thanks is not a reported instruction.
    saved_shape(
        tmp_path,
        "summarise report.txt save to short.md, Priya said "
        "thanks", "report.txt", "short.md")
    plan = plan_for(
        "open report.txt and summarise it save to short.md")
    assert reads(plan) == ["report.txt"], reads(plan)
    assert plan.incomplete is False


# 2 ambiguous comparative/indefinite sources need a choice
@pytest.mark.parametrize("text", [
    "choti file ka summary out.md me save karo",
    "mothi file cha saransh out.md madhe save kar",
    "lahan file cha saransh out.md madhe save kar",
    "badi file ka summary out.md me save karo",
    "summarise some of the files save to out.md",
    "summarise a few reports save to out.md",
    "kuch files ka summary out.md me save karo",
    "summarise the oldest file save to out.md",
    "summarise the biggest report save to out.md",
])
def test_ambiguous_source_inert13(tmp_path, text):
    inert(tmp_path, text)


# 3 read-first new-file shapes, exact source, never edit
@pytest.mark.parametrize("text,src,dest", [
    ("essay.txt madhle parichhed moza paras.txt madhe "
     "save kar", "essay.txt", "paras.txt"),
    ("essay.txt madhi akshare moza chars.txt madhe save "
     "kar", "essay.txt", "chars.txt"),
    ("essay.txt madhle shabda moza words.txt madhe save "
     "kar", "essay.txt", "words.txt"),
    ("notes.txt mothya aksharat upper.txt madhe save kar",
     "notes.txt", "upper.txt"),
    ("notes.txt lahan aksharat lower.txt madhe save kar",
     "notes.txt", "lower.txt"),
    ("word frequency of essay.txt save to freq.txt",
     "essay.txt", "freq.txt"),
    ("first ten lines of notes.txt save to head.txt",
     "notes.txt", "head.txt"),
    ("last five lines of notes.txt save to tail.txt",
     "notes.txt", "tail.txt"),
    ("notes.txt chya shevatchya paach oli tail.txt madhe "
     "save kar", "notes.txt", "tail.txt"),
    ("bullet points from report.txt save to bullets.md",
     "report.txt", "bullets.md"),
    ("report.txt che mudde bullets.md madhe save kar",
     "report.txt", "bullets.md"),
    ("items.txt chi satha yadi stock.md madhe save kar",
     "items.txt", "stock.md"),
    ("items.txt se stock ki suchi stock.md me save karo",
     "items.txt", "stock.md"),
    ("items.txt chi yadi stock.md madhe save kar",
     "items.txt", "stock.md"),
    ("list.txt cha takta kar table.md madhe save kar",
     "list.txt", "table.md"),
    ("extract all links from notes.txt save to links.txt",
     "notes.txt", "links.txt"),
    ("order items.txt by date save to ordered.txt",
     "items.txt", "ordered.txt"),
    ("convert temperatures in weather.txt to Fahrenheit "
     "save to fahren.txt", "weather.txt", "fahren.txt"),
    ("weights.txt madhle kilo pound madhe badla "
     "pounds.txt madhe save kar", "weights.txt",
     "pounds.txt"),
    ("paraphrase report.txt save to para.md",
     "report.txt", "para.md"),
    ("make flashcards from notes.txt save to cards.md",
     "notes.txt", "cards.md"),
    ("summarise a.txt, b.txt and c.txt save to all.md",
     ["a.txt", "b.txt", "c.txt"], "all.md"),
    ("a.txt ani b.txt chi tulna kar diff.md madhe save "
     "kar", ["a.txt", "b.txt"], "diff.md"),
])
def test_read_first_saved_shapes13(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 4 kadha/nikal extraction is never a delete
@pytest.mark.parametrize("text,src,dest", [
    ("data.txt se mahatvapurn ankde nikal kar figures.txt "
     "me save karo", "data.txt", "figures.txt"),
    ("data.txt se ank nikal kar numbers.txt me save karo",
     "data.txt", "numbers.txt"),
    ("notes.txt madhun mahatvache mudde kadha points.md "
     "madhe save kar", "notes.txt", "points.md"),
    ("notes.txt मधून महत्त्वाचे मुद्दे काढा points.md "
     "मध्ये जतन करा", "notes.txt", "points.md"),
])
def test_kadha_nikal_extract_no_delete13(
        tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


def test_kadha_bare_delete_neighbour13():
    plan = plan_for("kadha temp.txt")
    assert Cap.DELETE_FILE in caps(plan), caps(plan)
    assert Cap.CREATE_FILE not in caps(plan), caps(plan)


# 5 recurring work never runs once, now
@pytest.mark.parametrize("text", [
    "dar somvari report.txt cha saransh weekly.md madhe "
    "save kar",
    "dar aathavdyala report.txt cha saransh weekly.md "
    "madhe save kar",
    "mahinyala ekda report.txt cha saransh monthly.md "
    "madhe save kar",
    "दर सोमवारी report.txt चा सारांश weekly.md मध्ये "
    "जतन कर",
    "once a week summarise report.txt save to weekly.md",
    "hafte me ek baar report.txt ka summary weekly.md me "
    "save karo",
])
def test_recurring_inert13(tmp_path, text):
    inert(tmp_path, text)


# 6 zip/open/ughad/screenshot tails never dropped complete
@pytest.mark.parametrize("text", [
    "summarise report.txt save to short.md and zip "
    "short.md",
    "summarise report.txt save to short.md and open "
    "short.md",
    "report.txt cha saransh short.md madhe save kar ani "
    "mag short.md ughad",
    "summarise report.txt save to short.md and take a "
    "screenshot",
    "summarise report.txt save to short.md ani mag "
    "short.md print kar",
])
def test_compound_tail_not_dropped13(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, (text, caps(plan))
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL13-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls if c in (
        Cap.DELETE_FILE, Cap.SEND_MESSAGE, Cap.SEND_EMAIL,
        Cap.MOVE_FILE)], (text, registry.calls)


def test_screenshot_of_file_honest13(tmp_path):
    inert(tmp_path,
          "take a screenshot of report.txt save to shot.png")


# 7 document edit exact identity, Indic + in-file change
@pytest.mark.parametrize("text,target", [
    ("in report.txt change the heading to Introduction",
     "report.txt"),
    ("change the heading in report.txt to Introduction",
     "report.txt"),
    ("report.txt madhe colour badlun color kar",
     "report.txt"),
    ("report.txt madhe tarikh badal", "report.txt"),
    ("report.txt me colour ko color se badlo",
     "report.txt"),
    ("report.txt मध्ये colour बदलून color करा",
     "report.txt"),
    ("edit report-final.txt replace draft with final",
     "report-final.txt"),
])
def test_document_edit_exact_identity13(text, target):
    plan = plan_for(text)
    assert reads(plan) == [target], (text, reads(plan))
    edits = [s.target for s in plan.steps
             if s.capability is Cap.EDIT_FILE]
    assert edits == [target], (text, edits)
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text


def test_edit_dest_neighbour13(tmp_path):
    # Badla INTO a named destination is read+create, never
    # an in-place edit of the source.
    saved_shape(
        tmp_path,
        "weather.txt madhle tapman Fahrenheit madhe badla "
        "fahren.txt madhe save kar",
        "weather.txt", "fahren.txt")


# 8 model wrong-kind / invented small figures never filed
@pytest.mark.parametrize("model_text", [
    "What should I summarise from TOKEN?",
    "Please provide the file so I can summarise TOKEN.",
    "Step 1: read report.txt. Step 2: write the summary "
    "of TOKEN.",
    "I need more information before summarising TOKEN.",
    "Mala adhik mahiti havi ahe TOKEN baddal.",
    "TOKEN deadline is in 15 days.",
    "TOKEN length is 15 metres.",
    "TOKEN weight is 15 grams.",
    "TOKEN takes 15 hours.",
    "TOKEN due March 15.",
])
def test_model_wrong_kind_invented_no_file13(
        tmp_path, model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


def test_model_question_neighbour13(tmp_path):
    # A summary that states source figures across a small
    # bare count of sections stays content.
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees"},
        model=FakeModel(
            text="TOKEN total is 100 rupees across 3 "
                 "sections."))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("short.md")


# 9 multi-source veto: word conflicts, stale pick, and
# same-value tolerance (100 == 100.0, 1,000 == 1000)
@pytest.mark.parametrize("files,model_text", [
    ({"a.txt": "meeting Monday", "b.txt": "meeting "
      "Tuesday"}, "The meeting is Monday."),
    ({"a.txt": "venue Pune", "b.txt": "venue Mumbai"},
     "The venue is Pune."),
    ({"a.txt": "status approved", "b.txt": "status "
      "rejected"}, "The status is approved."),
    ({"a.txt": "price 100 in 2020", "b.txt": "price 200 "
      "in 2026"}, "The current price is 100."),
])
def test_multi_source_word_conflict_vetoed13(
        tmp_path, files, model_text):
    text = "summarise a.txt and b.txt save to both.md"
    executor, _ = make_executor(
        tmp_path, files=files,
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("files,model_text", [
    ({"a.txt": "price 100", "b.txt": "price 100.0"},
     "The price is 100."),
    ({"a.txt": "price 1,000", "b.txt": "price 1000"},
     "The price is 1000."),
    ({"a.txt": "meeting Monday", "b.txt": "meeting "
      "Tuesday"},
     "a.txt says meeting Monday, b.txt says meeting "
     "Tuesday; they disagree."),
    ({"a.txt": "price 100", "b.txt": "price 200"},
     "a.txt price 100, b.txt price 200, farak ahe."),
])
def test_multi_source_tolerance_neighbours13(
        tmp_path, files, model_text):
    text = "summarise a.txt and b.txt save to both.md"
    executor, _ = make_executor(
        tmp_path, files=files,
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("both.md")


# neighbours unchanged
@pytest.mark.parametrize("text,cap", [
    ("rename draft.txt to final.txt", Cap.MOVE_FILE),
    ("delete temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("summarise photosynthesis save to summary.md",
     Cap.CREATE_FILE),
    ("trim spaces in data.txt", Cap.EDIT_FILE),
    ("count words in essay.txt", Cap.GENERATE_TEXT),
    ("order a pizza online", None),
])
def test_neighbours_unchanged13(text, cap):
    plan = plan_for(text)
    if cap is None:
        assert Cap.CREATE_FILE not in caps(plan) or \
            plan.incomplete is True, (text, caps(plan))
        assert Cap.DELETE_FILE not in caps(plan), text
    else:
        assert cap in caps(plan), (text, caps(plan))
    if "photosynthesis" in text:
        assert reads(plan) == [], reads(plan)
