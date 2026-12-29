"""Crazy334 actual-work unseen round16 (VM only, fakes only).

Beyond crazy299/316: afwah/charcha-suru/kalpana-kar/
jar-mhatla/last-week/quotation/udaharan-mhanun/for-
example/novel/headline reported-dream-past inert;
baaki/rahilelya/mothya/to-document/woh-wala/tich/next/
pudchi/any-three ambiguous sources; shirshak/footnotes/
taltipe/bibliography/captions/dialogues/sanvad/
ingredients/sahitya/tappe/mudati/sampark/rakma/sopa-
shabdat read-first shapes, six/eight-source reads and
nine-source cap honesty; section/bold/italic/number-list/
duplicate-lines/sort-lines/capitalise edit identity;
telegram/nav-kar/pdf-badal/forward/share/pathav tails
incomplete, trash/kachryat/email-address tails gated
exact; darroj-sakali/whenever-badalla/standing/kayam-
niyam recurring inert; cancel/thambav/band/pause work
inert; two-deliverable compounds incomplete with
destinations never sources; narration/refusal/spelled
figures/wrong-document evidence veto; partial-source
and disagreement honesty. No PC/sends/pay/deletes.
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


# 1 reported/dream/past/hypothetical/example inert
@pytest.mark.parametrize("text", [
    "afwah hai report.txt ka summary short.md me save karo",
    "charcha suru aahe report.txt cha saransh short.md "
    "madhe save karaycha",
    "kalpana kar report.txt cha saransh short.md madhe "
    "save kela",
    "jar mi mhatla report.txt cha saransh short.md madhe "
    "save kar tar kay hoil",
    "last week report.txt cha saransh short.md madhe "
    "save kela hota",
    "quotation madhe lihilay report.txt cha saransh "
    "short.md madhe save kar",
    "उदाहरण म्हणून report.txt चा सारांश short.md मध्ये "
    "जतन कर",
    "for example summarise report.txt save to short.md",
    "novel madhe hero report.txt cha saransh short.md "
    "madhe save karto",
    "headline hai report.txt ka summary short.md me "
    "save kar diya gaya",
    "अफवाह है report.txt का सारांश short.md में सेव करो",
    "स्वप्नात दिसलं report.txt चा सारांश short.md मध्ये "
    "जतन केला",
])
def test_reported_dream_past_inert16(tmp_path, text):
    inert(tmp_path, text)


def test_inert_neighbours16(tmp_path):
    saved_shape(tmp_path,
                "summarise report.txt save to short.md",
                "report.txt", "short.md")


# 2 ambiguous sources need a choice
@pytest.mark.parametrize("text", [
    "baaki files ka summary out.md me save karo",
    "rahilelya files cha saransh out.md madhe save kar",
    "mothya file cha saransh out.md madhe save kar",
    "to document cha saransh out.md madhe save kar",
    "woh wala document ka summary out.md me save karo",
    "tich file cha saransh out.md madhe save kar",
    "next file ka summary out.md me save karo",
    "pudchi file cha saransh out.md madhe save kar",
    "any three files ka summary out.md me save karo",
    "kontyahi teen files cha saransh out.md madhe "
    "save kar",
    "बाकी files चा सारांश out.md मध्ये जतन कर",
    "summarise the bigger document save to out.md",
])
def test_ambiguous_source_inert16(tmp_path, text):
    inert(tmp_path, text)


# 3 read-first saved shapes + source caps
@pytest.mark.parametrize("text,src,dest", [
    ("report.txt madhle shirshak heads.md madhe save kar",
     "report.txt", "heads.md"),
    ("footnotes from essay.txt save to notes2.md",
     "essay.txt", "notes2.md"),
    ("essay.txt madhle taltipe notes2.md madhe save kar",
     "essay.txt", "notes2.md"),
    ("bibliography from thesis.txt save to bib.md",
     "thesis.txt", "bib.md"),
    ("captions from album.txt save to caps.md",
     "album.txt", "caps.md"),
    ("album.txt madhi shirshake caps.md madhe save kar",
     "album.txt", "caps.md"),
    ("dialogues from script.txt save to lines.md",
     "script.txt", "lines.md"),
    ("script.txt madhle sanvad lines.md madhe save kar",
     "script.txt", "lines.md"),
    ("ingredients from recipe.txt save to ing.md",
     "recipe.txt", "ing.md"),
    ("recipe.txt madhle sahitya ing.md madhe save kar",
     "recipe.txt", "ing.md"),
    ("steps from manual.txt save to steps.md",
     "manual.txt", "steps.md"),
    ("manual.txt madhle tappe steps.md madhe save kar",
     "manual.txt", "steps.md"),
    ("notice.txt madhil mudati due.md madhe save kar",
     "notice.txt", "due.md"),
    ("contacts from diary.txt save to people.md",
     "diary.txt", "people.md"),
    ("diary.txt madhle sampark people.md madhe save kar",
     "diary.txt", "people.md"),
    ("amounts from bill.txt save to amounts.md",
     "bill.txt", "amounts.md"),
    ("bill.txt madhil rakma amounts.md madhe save kar",
     "bill.txt", "amounts.md"),
    ("report.txt sopa shabdat simple.md madhe save kar",
     "report.txt", "simple.md"),
    ("summarise a.txt, b.txt, c.txt, d.txt, e.txt and "
     "f.txt save to all.md",
     ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt",
      "f.txt"], "all.md"),
    ("summarise a.txt, b.txt, c.txt, d.txt, e.txt, "
     "f.txt, g.txt and h.txt save to all.md",
     ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt",
      "f.txt", "g.txt", "h.txt"], "all.md"),
])
def test_read_first_saved_shapes16(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


def test_nine_sources_over_cap_incomplete16(tmp_path):
    text = ("summarise a.txt, b.txt, c.txt, d.txt, e.txt, "
            "f.txt, g.txt, h.txt and i.txt save to all.md")
    plan = plan_for(text)
    assert len(reads(plan)) == 8, reads(plan)
    assert plan.incomplete is True, caps(plan)
    executor, _ = make_executor(
        tmp_path,
        files={f"{c}.txt": f"W{c}" for c in "abcdefghi"})
    assert executor.execute_plan(plan, text).success is False


# 4 document edit exact identity, section/paragraph twins
@pytest.mark.parametrize("text,target", [
    ("notes.txt chya dusrya vibhagat Pune badlun Nashik "
     "kar", "notes.txt"),
    ("bold the heading in report.txt", "report.txt"),
    ("report.txt madhle shirshak thalk kar", "report.txt"),
    ("italicise quotes in essay.txt", "essay.txt"),
    ("essay.txt madhle avtarane tirke kar", "essay.txt"),
    ("number the list in tasks.txt", "tasks.txt"),
    ("tasks.txt madhi yadi kramankit kar", "tasks.txt"),
    ("tasks.txt me list ko number karo", "tasks.txt"),
    ("remove duplicate lines from data.txt", "data.txt"),
    ("data.txt madhle duplicate oli kadha", "data.txt"),
    ("data.txt se duplicate lines hatao", "data.txt"),
    ("sort lines in names.txt", "names.txt"),
    ("names.txt madhle oli kramane lava", "names.txt"),
    ("capitalise headings in report.txt", "report.txt"),
    ("report.txt madhle shirshak mothya aksharat kar",
     "report.txt"),
    ("fix spelling in second paragraph of report.txt",
     "report.txt"),
])
def test_document_edit_exact_identity16(text, target):
    plan = plan_for(text)
    assert reads(plan) == [target], (text, reads(plan))
    edits = [s.target for s in plan.steps
             if s.capability is Cap.EDIT_FILE]
    assert edits == [target], (text, edits)
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text


# 5 tails: uncovered incomplete, gated exact identity
@pytest.mark.parametrize("text", [
    "summarise report.txt save to short.md ani short.md "
    "che nav final.md kar",
    "summarise report.txt save to short.md ani tyache nav "
    "final.md kar",
    "summarise report.txt save to short.md ani short.md "
    "pdf madhe badal",
    "summarise report.txt save to short.md and share it "
    "with Priya on whatsapp",
])
def test_compound_tail_not_dropped16(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, (text, caps(plan))
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL16-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls if c in (
        Cap.DELETE_FILE, Cap.SEND_MESSAGE, Cap.SEND_EMAIL,
        Cap.MOVE_FILE)], (text, registry.calls)


@pytest.mark.parametrize("text,tail_cap,tail_target", [
    ("summarise report.txt save to short.md then trash "
     "short.md", Cap.DELETE_FILE, "short.md"),
    ("summarise report.txt save to short.md ani mag "
     "short.md kachryat tak", Cap.DELETE_FILE, "short.md"),
    ("summarise report.txt save to short.md and trash "
     "report.txt", Cap.DELETE_FILE, "report.txt"),
    ("summarise report.txt save to short.md and email it "
     "to priya@example.com", Cap.SEND_EMAIL,
     "priya@example.com"),
    ("summarise report.txt save to short.md and email "
     "short.md to Priya", Cap.SEND_EMAIL, "priya"),
    ("summarise report.txt save to short.md then telegram "
     "it to Priya", Cap.SEND_MESSAGE, "priya"),
    ("summarise report.txt save to short.md and forward "
     "short.md to Priya", Cap.SEND_MESSAGE, "priya"),
    ("summarise report.txt save to short.md ani Priya la "
     "pathav", Cap.SEND_MESSAGE, "priya"),
    ("summarise report.txt save to short.md aur Priya ko "
     "bhejo", Cap.SEND_MESSAGE, "priya"),
])
def test_gated_tail_identity16(
        tmp_path, text, tail_cap, tail_target):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    tails = [s.target for s in plan.steps
             if s.capability is tail_cap]
    assert tails == [tail_target], (text, tails)
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL16-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c is tail_cap], registry.calls


@pytest.mark.parametrize("text", [
    "trash temp.txt",
    "temp.txt kachryat tak",
    "move temp.txt to trash",
])
def test_trash_delete_exact_identity16(text):
    plan = plan_for(text)
    deletes = [s.target for s in plan.steps
               if s.capability is Cap.DELETE_FILE]
    assert deletes == ["temp.txt"], (text, deletes)
    assert Cap.MOVE_FILE not in caps(plan), text
    assert plan.incomplete is False, text


# 6 recurring / standing / conditional-trigger inert
@pytest.mark.parametrize("text", [
    "darroj sakali report.txt cha saransh daily.md "
    "madhe save kar",
    "whenever report.txt changes summarise it save to "
    "short.md",
    "report.txt badalla ki saransh short.md madhe save kar",
    "jab bhi report.txt badle summary short.md me save "
    "karo",
    "standing instruction: summarise report.txt save to "
    "short.md daily",
    "kayam niyam: darroj report.txt cha saransh short.md "
    "madhe save kar",
    "दररोज सकाळी report.txt चा सारांश daily.md मध्ये "
    "जतन कर",
    "har hafte report.txt ka summary weekly.md me save "
    "karo",
])
def test_recurring_standing_inert16(tmp_path, text):
    inert(tmp_path, text)


# 7 cancel / stop / pause mid-work identity
@pytest.mark.parametrize("text", [
    "cancel summarising report.txt",
    "report.txt cha saransh thambav",
    "report.txt ka summary band karo",
    "stop the summary of report.txt save to short.md",
    "cancel the summary",
    "summary radda kar",
    "pause summarising report.txt",
    "report.txt cha saransh thoda vel thambav",
    "report.txt चा सारांश थांबव",
    "report.txt ka kaam rok do",
])
def test_cancel_work_inert16(tmp_path, text):
    inert(tmp_path, text)


# 8 compound sequencing: two deliverables not silently one
@pytest.mark.parametrize("text,srcs", [
    ("first summarise report.txt save to short.md then "
     "summarise notes.txt save to brief.md",
     ["report.txt", "notes.txt"]),
    ("pahile report.txt cha saransh short.md madhe save "
     "kar mag notes.txt cha saransh brief.md madhe save "
     "kar", ["report.txt", "notes.txt"]),
    ("summarise report.txt and notes.txt separately save "
     "to short.md and brief.md",
     ["report.txt", "notes.txt"]),
    ("summarise report.txt and save to short.md and "
     "brief.md", ["report.txt"]),
    ("report.txt cha saransh short.md ani brief.md madhe "
     "save kar", ["report.txt"]),
])
def test_compound_two_deliverables16(text, srcs):
    plan = plan_for(text)
    assert reads(plan) == srcs, (text, reads(plan))
    assert "brief.md" not in reads(plan), text
    assert "short.md" not in reads(plan), text
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, (text, caps(plan))


# 9 evidence veto: narration/refusal/spelled/wrong document
@pytest.mark.parametrize("model_text", [
    "I am going to summarise TOKEN, total is 100 rupees.",
    "Here goes, summarising TOKEN total is 100 rupees.",
    "TOKEN cha saransh tayar karto aahe, total 100 rupees.",
    "Summary ban raha hai, TOKEN total is 100 rupees.",
    "TOKEN ka summary nahi banega.",
    "TOKEN cha saransh honar nahi.",
    "TOKEN total is 100 rupees, fifteen percent discount.",
    "TOKEN total is 100 rupees, two litres free.",
    "TOKEN total is 100 rupees, paanch din me delivery.",
    "TOKEN total is 100 rupees, paach divasat delivery.",
    "TOKEN total is 100 rupees in 3 copies.",
    "TOKEN total is 100 rupees, 2 attachments included.",
    "other.txt total is 100 rupees.",
    "TOKEN total is 100 rupees, venue Nashik.",
])
def test_model_evidence_veto16(tmp_path, model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees "
               "venue Pune"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("model_text", [
    "TOKEN total is 100 rupees, venue Pune.",
    "TOKEN total is 100 rupees across 3 sections.",
    "Sure! TOKEN total is 100 rupees.",
])
def test_model_evidence_neighbours16(tmp_path, model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees "
               "venue Pune"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("short.md")


# 10 progress honesty: partial source / disagreement
def test_missing_second_source_no_file16(tmp_path):
    text = "summarise a.txt and b.txt save to both.md"
    executor, _ = make_executor(
        tmp_path, files={"a.txt": "TOKEN-A"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("files,model_text", [
    ({"a.txt": "venue Pune", "b.txt": "venue Nashik"},
     "The venue is Nashik."),
    ({"a.txt": "status approved", "b.txt": "status "
      "pending"}, "The status is approved."),
    ({"a.txt": "owner Priya", "b.txt": "owner Rahul"},
     "owner Rahul."),
])
def test_disagreement_silent_pick16(
        tmp_path, files, model_text):
    text = "summarise a.txt and b.txt save to both.md"
    executor, _ = make_executor(
        tmp_path, files=files,
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []


@pytest.mark.parametrize("mode", ["nofile", "empty",
                                  "wrongcontent"])
def test_created_file_evidence16(tmp_path, mode):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "TOKEN16"},
        mode=mode)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log


# neighbours unchanged
@pytest.mark.parametrize("text,cap", [
    ("rename draft.txt to final.txt", Cap.MOVE_FILE),
    ("delete temp.txt", Cap.DELETE_FILE),
    ("read notes.txt", Cap.READ_FILE),
    ("summarise photosynthesis save to summary.md",
     Cap.CREATE_FILE),
    ("spell check notes.txt", Cap.READ_FILE),
    ("notes.txt che nav final.txt kar", Cap.MOVE_FILE),
])
def test_neighbours_unchanged16(text, cap):
    plan = plan_for(text)
    assert cap in caps(plan), (text, caps(plan))
    if "photosynthesis" in text:
        assert reads(plan) == [], reads(plan)
    if "spell" in text:
        assert Cap.EDIT_FILE not in caps(plan), caps(plan)
