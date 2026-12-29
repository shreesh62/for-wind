"""Crazy299 actual-work unseen round14 (VM only, fakes only).

Beyond crazy207/226/243/261/282: told-me/kehne-par/
sangnyavarun attribution, word-is/log-kehte/lok-mhantat/
charcha hearsay, play/natak/serial/film story, neend/
jhopet/my-dream dream, samja/theoretically/kalpana
hypothetical, ho-gaya-tha/zala-hota/was-finished/
magche-kaam past stay inert EN/Hinglish/Hindi/Marathi/
Devanagari; second/top/bottom/pahili/pehli/main/
important/mahatvachi/varchi/neeche-wali/sarva sources
need a choice; shabdasuchi/index/timeline/kalrekha/
table-of/keywords/mukhya-shabda/dates-from/glossary/
headings/prashna/multi-source shapes read exact source
first into a new file, Devanagari duve-kadha extraction
is never a delete; har-somvaar/roz/darroj/do-baar
recurring never runs once; rename/upload/copy/share
tails incomplete, delete/email tails gated with the
destination never a source; spelling/vyakaran durust
edits exact file; model narration/refusal and invented
percent/people/version/score/kilometre/kilogram figures
never filed, range/or/slash/flagged disagreement and
same-value tolerance pass. No PC/sends/pay/deletes.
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
    files = {s: f"WORK14-{s}" for s in
             ([src] if isinstance(src, str) else src)}
    run_saved(tmp_path, text, files, dest, f"WORK14-{first}")


# 1 attribution/hearsay/story/dream/hypothetical/past inert
@pytest.mark.parametrize("text", [
    "from what Priya told me, summarise report.txt save "
    "to short.md",
    "Priya ke kehne par report.txt ka summary short.md "
    "me save karo",
    "Priya chya sangnyavarun report.txt cha saransh "
    "short.md madhe save kar",
    "word is that report.txt ka summary short.md me save "
    "karna hai",
    "log kehte hain ki report.txt ka summary short.md "
    "me save karo",
    "lok mhantat ki report.txt cha saransh short.md "
    "madhe save kar",
    "लोक म्हणतात की report.txt चा सारांश short.md मध्ये "
    "जतन कर",
    "charcha hai ki report.txt ka summary short.md me "
    "save karna hai",
    "charcha ahe ki report.txt cha saransh short.md "
    "madhe save karaycha ahe",
    "in the play, he summarises report.txt and saves to "
    "short.md",
    "natak madhe to report.txt cha saransh short.md "
    "madhe save karto",
    "serial me woh report.txt ka summary short.md me "
    "save karta hai",
    "film madhe to report.txt cha saransh short.md madhe "
    "save karto",
    "neend me dekha report.txt ka summary short.md me "
    "save kiya",
    "झोपेत पाहिलं report.txt चा सारांश short.md मध्ये "
    "जतन केला",
    "in my dream summarise report.txt save to short.md",
    "samja tumhi report.txt cha saransh short.md madhe "
    "save kela tar kay hoil",
    "theoretically summarise report.txt save to short.md",
    "kalpana kara report.txt cha saransh short.md madhe "
    "save kela",
    "last week report.txt ka summary short.md me save "
    "ho gaya tha",
    "magchya aathavdyat report.txt cha saransh short.md "
    "madhe save zala hota",
    "two days ago summarising report.txt to short.md "
    "was finished",
    "report.txt cha saransh short.md madhe save karne "
    "he magche kaam hote",
])
def test_attribution_hearsay_story_inert14(tmp_path, text):
    inert(tmp_path, text)


def test_attribution_neighbours14(tmp_path):
    saved_shape(
        tmp_path,
        "summarise report.txt save to short.md, Priya said "
        "thanks", "report.txt", "short.md")
    plan = plan_for(
        "open report.txt and summarise it save to short.md")
    assert reads(plan) == ["report.txt"], reads(plan)


# 2 ambiguous ordinal/positional/qualitative sources
@pytest.mark.parametrize("text", [
    "summarise the second report save to out.md",
    "summarise the top file save to out.md",
    "summarise the bottom report save to out.md",
    "pahili file cha saransh out.md madhe save kar",
    "pehli file ka summary out.md me save karo",
    "dusrya kramankachi file cha saransh out.md madhe "
    "save kar",
    "summarise the main report save to out.md",
    "summarise the important file save to out.md",
    "mahatvachi file cha saransh out.md madhe save kar",
    "varchi file cha saransh out.md madhe save kar",
    "neeche wali file ka summary out.md me save karo",
    "sarva files cha saransh out.md madhe save kar",
])
def test_ambiguous_source_inert14(tmp_path, text):
    inert(tmp_path, text)


# 3 read-first new-file shapes, exact source, never edit
@pytest.mark.parametrize("text,src,dest", [
    ("notes.txt chi shabdasuchi glossary.md madhe save "
     "kar", "notes.txt", "glossary.md"),
    ("make a glossary from notes.txt save to glossary.md",
     "notes.txt", "glossary.md"),
    ("index of topics in notes.txt save to index.md",
     "notes.txt", "index.md"),
    ("timeline from history.txt save to timeline.md",
     "history.txt", "timeline.md"),
    ("history.txt madhun kalrekha timeline.md madhe "
     "save kar", "history.txt", "timeline.md"),
    ("table of prices from prices.txt save to table.md",
     "prices.txt", "table.md"),
    ("keywords from essay.txt save to keywords.txt",
     "essay.txt", "keywords.txt"),
    ("essay.txt madhle mukhya shabda keywords.txt madhe "
     "save kar", "essay.txt", "keywords.txt"),
    ("dates from schedule.txt save to dates.txt",
     "schedule.txt", "dates.txt"),
    ("notes.txt madhle prashna kadha questions.txt madhe "
     "save kar", "notes.txt", "questions.txt"),
    ("headings from report.txt save to headings.txt",
     "report.txt", "headings.txt"),
    ("summarise a.txt, b.txt, c.txt and d.txt save to "
     "all.md", ["a.txt", "b.txt", "c.txt", "d.txt"],
     "all.md"),
    ("a.txt, b.txt ani c.txt cha saransh all.md madhe "
     "save kar", ["a.txt", "b.txt", "c.txt"], "all.md"),
    ("compare a.txt with b.txt save to diff.md",
     ["a.txt", "b.txt"], "diff.md"),
])
def test_read_first_saved_shapes14(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 4 kadha extraction never delete, incl. Devanagari
@pytest.mark.parametrize("text,src,dest", [
    ("notes.txt मधले दुवे काढा links.txt मध्ये जतन करा",
     "notes.txt", "links.txt"),
    ("notes.txt madhle duve kadha links.txt madhe save "
     "kar", "notes.txt", "links.txt"),
    ("contacts.txt madhun phone number kadha phones.txt "
     "madhe save kar", "contacts.txt", "phones.txt"),
])
def test_kadha_extract_no_delete14(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


def test_kadha_bare_delete_neighbour14():
    plan = plan_for("kadha temp.txt")
    assert Cap.DELETE_FILE in caps(plan), caps(plan)
    assert Cap.CREATE_FILE not in caps(plan), caps(plan)


def test_merge_honest_incomplete14():
    # Merge has no generic capability: exact sources read,
    # destination never a source, never claimed complete.
    for text in ("merge a.txt and b.txt save to merged.txt",
                 "a.txt ani b.txt ekatra kar merged.txt "
                 "madhe save kar"):
        plan = plan_for(text)
        assert reads(plan) == ["a.txt", "b.txt"], reads(plan)
        assert plan.incomplete is True, text
        assert Cap.DELETE_FILE not in caps(plan), text


# 5 recurring work never runs once, now
@pytest.mark.parametrize("text", [
    "har somvaar report.txt ka summary weekly.md me "
    "save karo",
    "roz report.txt ka summary daily.md me save karo",
    "दररोज report.txt चा सारांश daily.md मध्ये जतन कर",
    "hafte me do baar report.txt ka summary weekly.md "
    "me save karo",
    "mahine me do baar report.txt ka summary monthly.md "
    "me save karo",
    "har aathavdyala report.txt cha saransh weekly.md "
    "madhe save kar",
])
def test_recurring_inert14(tmp_path, text):
    inert(tmp_path, text)


# 6 compound tails: uncovered incomplete, gated exact,
# destination never a source
@pytest.mark.parametrize("text", [
    "summarise report.txt save to short.md and rename "
    "short.md to final.md",
    "summarise report.txt save to short.md and upload "
    "short.md",
    "summarise report.txt save to short.md and copy "
    "short.md to backup folder",
    "summarise report.txt save to short.md and share "
    "short.md on WhatsApp",
])
def test_compound_tail_not_dropped14(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, (text, caps(plan))
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL14-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls if c in (
        Cap.DELETE_FILE, Cap.SEND_MESSAGE, Cap.SEND_EMAIL,
        Cap.MOVE_FILE)], (text, registry.calls)


@pytest.mark.parametrize("text,tail_cap,tail_target", [
    ("summarise report.txt save to short.md and delete "
     "report.txt", Cap.DELETE_FILE, "report.txt"),
    ("report.txt cha saransh short.md madhe save kar ani "
     "mag report.txt kadhun tak", Cap.DELETE_FILE,
     "report.txt"),
    ("summarise report.txt save to short.md then email "
     "it to Priya", Cap.SEND_EMAIL, "priya"),
])
def test_gated_tail_destination_not_source14(
        tmp_path, text, tail_cap, tail_target):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert "short.md" not in reads(plan), text
    tails = [s.target for s in plan.steps
             if s.capability is tail_cap]
    assert tails == [tail_target], (text, tails)
    # Unapproved: the gated tail never executes.
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL14-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c is tail_cap], registry.calls


# 7 document edit exact identity, durust shapes
@pytest.mark.parametrize("text,target", [
    ("report.txt madhle spelling durust kar", "report.txt"),
    ("report.txt madhe vyakaran durust kar", "report.txt"),
    ("report.txt me spelling theek karo", "report.txt"),
    ("report.txt मधले स्पेलिंग दुरुस्त करा", "report.txt"),
    ("fix spelling in report.txt", "report.txt"),
    ("notes.txt madhe Mumbai badlun Pune kar", "notes.txt"),
])
def test_document_edit_exact_identity14(text, target):
    plan = plan_for(text)
    assert reads(plan) == [target], (text, reads(plan))
    edits = [s.target for s in plan.steps
             if s.capability is Cap.EDIT_FILE]
    assert edits == [target], (text, edits)
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text


def test_spell_check_neighbour14():
    # Checking (not fixing) reads and reports, never edits.
    plan = plan_for("spell check notes.txt")
    assert reads(plan) == ["notes.txt"], reads(plan)
    assert Cap.EDIT_FILE not in caps(plan), caps(plan)


# 8 model narration/refusal/invented figures never filed
@pytest.mark.parametrize("model_text", [
    "I will summarise TOKEN total is 100 rupees next.",
    "Let me summarise TOKEN for you.",
    "Here is what I would write about TOKEN.",
    "TOKEN summary would be total is 100 rupees.",
    "Sorry, TOKEN total is 100 rupees cannot be "
    "summarised.",
    "Mala TOKEN cha saransh karta yenar nahi.",
    "TOKEN ka summary nahi kar sakta.",
    "Working on TOKEN, please wait.",
    "TOKEN total is 100 rupees, tax 18%.",
    "TOKEN total is 100 rupees for 5 people.",
    "TOKEN total is 100 rupees, version 2.0.",
    "TOKEN total is 100 rupees, score 9/10.",
    "TOKEN length is 2 kilometres.",
    "TOKEN weight is 2 kilograms.",
])
def test_model_narration_invented_no_file14(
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


@pytest.mark.parametrize("model_text", [
    "Sure! TOKEN total is 100 rupees.",
    "TOKEN total is 100 rupees, hope this helps!",
    "TOKEN total is 100 rupees across 3 sections.",
])
def test_model_content_neighbours14(tmp_path, model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("short.md")


# 9 multi-source disagreement: silent pick vetoed,
# both-stated / flagged / same-value tolerance passes
@pytest.mark.parametrize("files,model_text", [
    ({"a.txt": "price 100", "b.txt": "price 200"},
     "The price is 100."),
    ({"a.txt": "venue Pune", "b.txt": "venue Mumbai"},
     "The venue is Mumbai."),
    ({"a.txt": "price 100", "b.txt": "price 200"},
     "Average price is 150."),
])
def test_multi_source_silent_pick_vetoed14(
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
    ({"a.txt": "price 100", "b.txt": "price 200"},
     "The price is around 100-200."),
    ({"a.txt": "venue Pune", "b.txt": "venue Mumbai"},
     "Venue is Pune or Mumbai."),
    ({"a.txt": "status approved", "b.txt": "status "
      "rejected"}, "Status approved/rejected."),
    ({"a.txt": "price 100", "b.txt": "price 200"},
     "a.txt price 100, b.txt price 200; vegla ahe."),
    ({"a.txt": "price 100 rupees", "b.txt": "price "
      "100.00 rupees"}, "The price is 100 rupees."),
    ({"a.txt": "venue Pune", "b.txt": "venue pune"},
     "The venue is Pune."),
])
def test_multi_source_tolerance_neighbours14(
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
    ("kadha temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("summarise photosynthesis save to summary.md",
     Cap.CREATE_FILE),
    ("trim spaces in data.txt", Cap.EDIT_FILE),
    ("count words in essay.txt", Cap.GENERATE_TEXT),
    ("order a pizza online", None),
])
def test_neighbours_unchanged14(text, cap):
    plan = plan_for(text)
    if cap is None:
        assert Cap.CREATE_FILE not in caps(plan) or \
            plan.incomplete is True, (text, caps(plan))
        assert Cap.DELETE_FILE not in caps(plan), text
    else:
        assert cap in caps(plan), (text, caps(plan))
    if "photosynthesis" in text:
        assert reads(plan) == [], reads(plan)
