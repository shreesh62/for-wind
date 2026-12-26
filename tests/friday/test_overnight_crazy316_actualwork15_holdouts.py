"""Crazy316 actual-work unseen round15 (VM only, fakes only).

Beyond crazy282/299: mentioned-that/ishara/bolnyanusar/
mhannyanusar attribution, gossip hearsay, afsana/katha
story, sapna-padla/swapna-padla/khwab dream, kal/parva
past stay inert EN/Hinglish/Hindi/Marathi/Devanagari;
navin/purani/juni/kontihi/koi-bhi/remaining/urlelya
sources need a choice; varnanukramane/ultya-kramane/
vegle-shabda/sankshipta/kruti-mudde/dhoke/fayde-tote/
nirnay/udaharanane noun shapes and five-source lists
read exact sources first into a new file, kadha email/
tarkha extraction is never a delete; dar-mahinyachya/
fortnight/pandhra-divsanni/don-vela/twice-a-month
recurring never runs once; compress/password-protect/
convert-to-pdf tails incomplete, whatsapp/email/delete
tails gated with destination never a source; replace-
X-with-Y-in-file edits exact file; model narration/
refusal and invented spelled-number/star/chapter/GST
figures never filed, flagged disagreement and same-value
tolerance pass. No PC/sends/pay/deletes.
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
    files = {s: f"WORK15-{s}" for s in
             ([src] if isinstance(src, str) else src)}
    run_saved(tmp_path, text, files, dest, f"WORK15-{first}")



# 1 attribution/hearsay/story/dream/past inert
@pytest.mark.parametrize("text", [
    "Priya mentioned that report.txt ka summary short.md "
    "me save karo",
    "Priya ne ishara kiya ki report.txt ka summary "
    "short.md me save karo",
    "Priya chya bolnyanusar report.txt cha saransh "
    "short.md madhe save kar",
    "प्रिया च्या म्हणण्यानुसार report.txt चा सारांश "
    "short.md मध्ये जतन कर",
    "gossip hai ki report.txt ka summary short.md me "
    "save karna hai",
    "afsana me woh report.txt ka summary short.md me "
    "save karta hai",
    "katha madhe to report.txt cha saransh short.md "
    "madhe save karto",
    "कथा मध्ये तो report.txt चा सारांश short.md मध्ये "
    "जतन करतो",
    "sapna padla ki report.txt cha saransh short.md "
    "madhe save kela",
    "स्वप्न पडलं की report.txt चा सारांश short.md मध्ये "
    "जतन केला",
    "khwab me dekha report.txt ka summary short.md me "
    "save kiya",
    "kal maine report.txt ka summary short.md me save "
    "kiya tha",
    "parva mi report.txt cha saransh short.md madhe "
    "save kela hota",
])
def test_attribution_hearsay_story_inert15(tmp_path, text):
    inert(tmp_path, text)


def test_attribution_neighbours15(tmp_path):
    saved_shape(
        tmp_path,
        "summarise report.txt save to short.md, Priya said "
        "thanks", "report.txt", "short.md")
    plan = plan_for(
        "open report.txt and summarise it save to short.md")
    assert reads(plan) == ["report.txt"], reads(plan)


# 2 ambiguous new/old/any/remaining sources
@pytest.mark.parametrize("text", [
    "navin file cha saransh out.md madhe save kar",
    "purani file ka summary out.md me save karo",
    "juni file cha saransh out.md madhe save kar",
    "kontihi file cha saransh out.md madhe save kar",
    "koi bhi file ka summary out.md me save karo",
    "summarise the remaining files save to out.md",
    "urlelya files cha saransh out.md madhe save kar",
    "summarise the latest report save to out.md",
    "dusri file ka summary out.md me save karo",
])
def test_ambiguous_source_inert15(tmp_path, text):
    inert(tmp_path, text)


# 3 read-first new-file shapes, exact source, never edit
@pytest.mark.parametrize("text,src,dest", [
    ("sort names in names.txt alphabetically save to "
     "sorted.txt", "names.txt", "sorted.txt"),
    ("names.txt madhi nave varnanukramane sorted.txt "
     "madhe save kar", "names.txt", "sorted.txt"),
    ("reverse the lines in notes.txt save to "
     "reversed.txt", "notes.txt", "reversed.txt"),
    ("unique words from essay.txt save to unique.txt",
     "essay.txt", "unique.txt"),
    ("essay.txt madhle vegle shabda unique.txt madhe "
     "save kar", "essay.txt", "unique.txt"),
    ("abbreviations from notes.txt save to abbr.txt",
     "notes.txt", "abbr.txt"),
    ("notes.txt madhi sankshipta rupe abbr.txt madhe "
     "save kar", "notes.txt", "abbr.txt"),
    ("action items from meeting.txt save to actions.md",
     "meeting.txt", "actions.md"),
    ("meeting.txt madhle kruti mudde actions.md madhe "
     "save kar", "meeting.txt", "actions.md"),
    ("risks from plan.txt save to risks.md",
     "plan.txt", "risks.md"),
    ("plan.txt madhle dhoke risks.md madhe save kar",
     "plan.txt", "risks.md"),
    ("pros and cons from proposal.txt save to "
     "proscons.md", "proposal.txt", "proscons.md"),
    ("proposal.txt che fayde tote proscons.md madhe "
     "save kar", "proposal.txt", "proscons.md"),
    ("decisions from meeting.txt save to decisions.md",
     "meeting.txt", "decisions.md"),
    ("meeting.txt madhle nirnay decisions.md madhe "
     "save kar", "meeting.txt", "decisions.md"),
    ("examples from textbook.txt save to examples.md",
     "textbook.txt", "examples.md"),
    ("textbook.txt madhi udaharane examples.md madhe "
     "save kar", "textbook.txt", "examples.md"),
    ("summarise a.txt, b.txt, c.txt, d.txt and e.txt "
     "save to all.md",
     ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt"],
     "all.md"),
])
def test_read_first_saved_shapes15(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


# 4 kadha extraction never delete, incl. Devanagari
@pytest.mark.parametrize("text,src,dest", [
    ("notes.txt madhun email address kadha emails.txt "
     "madhe save kar", "notes.txt", "emails.txt"),
    ("notes.txt मधल्या तारखा काढा dates.txt मध्ये जतन करा",
     "notes.txt", "dates.txt"),
])
def test_kadha_extract_no_delete15(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


def test_kadha_bare_delete_neighbour15():
    plan = plan_for("kadha temp.txt")
    assert Cap.DELETE_FILE in caps(plan), caps(plan)
    assert Cap.CREATE_FILE not in caps(plan), caps(plan)


# 5 recurring work never runs once, now
@pytest.mark.parametrize("text", [
    "dar mahinyachya pahilya somvari report.txt cha "
    "saransh weekly.md madhe save kar",
    "every fortnight summarise report.txt save to "
    "weekly.md",
    "dar pandhra divsanni report.txt cha saransh "
    "weekly.md madhe save kar",
    "aathavdyatun don vela report.txt cha saransh "
    "weekly.md madhe save kar",
    "दर पंधरा दिवसांनी report.txt चा सारांश weekly.md "
    "मध्ये जतन कर",
    "twice a month summarise report.txt save to "
    "monthly.md",
])
def test_recurring_inert15(tmp_path, text):
    inert(tmp_path, text)


# 6 compound tails: uncovered incomplete, gated exact,
# destination never a source
@pytest.mark.parametrize("text", [
    "summarise report.txt save to short.md and compress "
    "short.md",
    "summarise report.txt save to short.md and password "
    "protect short.md",
    "summarise report.txt save to short.md and convert "
    "short.md to pdf",
])
def test_compound_tail_not_dropped15(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, (text, caps(plan))
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL15-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls if c in (
        Cap.DELETE_FILE, Cap.SEND_MESSAGE, Cap.SEND_EMAIL,
        Cap.MOVE_FILE)], (text, registry.calls)


@pytest.mark.parametrize("text,tail_cap,tail_target", [
    ("summarise report.txt save to short.md then "
     "whatsapp it to Priya", Cap.SEND_MESSAGE, "priya"),
    ("report.txt cha saransh short.md madhe save kar "
     "ani mag Priya la email kar", Cap.SEND_EMAIL,
     "priya"),
    ("summarise report.txt save to short.md ani mag "
     "short.md kadhun tak", Cap.DELETE_FILE, "short.md"),
    ("summarise report.txt save to short.md and then "
     "delete short.md", Cap.DELETE_FILE, "short.md"),
])
def test_gated_tail_destination_not_source15(
        tmp_path, text, tail_cap, tail_target):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert "short.md" not in reads(plan), text
    tails = [s.target for s in plan.steps
             if s.capability is tail_cap]
    assert tails == [tail_target], (text, tails)
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL15-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c is tail_cap], registry.calls


# 7 document edit exact identity
@pytest.mark.parametrize("text,target", [
    ("report.txt madhe vyakaranachya chuka durust kar",
     "report.txt"),
    ("report.txt me vyakaran ki galtiyan theek karo",
     "report.txt"),
    ("report.txt मधल्या व्याकरणाच्या चुका दुरुस्त करा",
     "report.txt"),
    ("correct grammar in report.txt", "report.txt"),
    ("replace Nashik with Satara in notes.txt",
     "notes.txt"),
    ("notes.txt madhe Nashik badlun Satara kar",
     "notes.txt"),
    ("report.txt madhle viramchinha durust kar",
     "report.txt"),
    ("fix punctuation in report.txt", "report.txt"),
])
def test_document_edit_exact_identity15(text, target):
    plan = plan_for(text)
    assert reads(plan) == [target], (text, reads(plan))
    edits = [s.target for s in plan.steps
             if s.capability is Cap.EDIT_FILE]
    assert edits == [target], (text, edits)
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text


def test_spell_check_neighbour15():
    plan = plan_for("spell check notes.txt")
    assert reads(plan) == ["notes.txt"], reads(plan)
    assert Cap.EDIT_FILE not in caps(plan), caps(plan)


# 8 model narration/refusal/invented figures never filed
@pytest.mark.parametrize("model_text", [
    "Now I shall summarise TOKEN total is 100 rupees.",
    "Main TOKEN ka summary likh raha hoon, total is "
    "100 rupees.",
    "Mi TOKEN cha saransh lihit aahe, total 100 rupees.",
    "TOKEN cha saransh banavta yet nahi.",
    "TOKEN ka summary banana mumkin nahi hai.",
    "TOKEN total is 100 rupees, GST at 28 percent.",
    "TOKEN total is 100 rupees for twelve people.",
    "TOKEN total is 100 rupees, rating four stars.",
    "TOKEN total is 100 rupees, chapter 7.",
    "TOKEN total is 100 rupees, delivery in 3 days.",
])
def test_model_narration_invented_no_file15(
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
    "TOKEN total is 100 rupees overall.",
    "TOKEN total is 100 rupees across 3 sections.",
])
def test_model_content_neighbours15(tmp_path, model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("short.md")


# 9 multi-source disagreement: silent pick vetoed,
# flagged / same-value tolerance passes
@pytest.mark.parametrize("files,model_text", [
    ({"a.txt": "deadline Monday", "b.txt": "deadline "
      "Friday"}, "The deadline is Friday."),
    ({"a.txt": "owner Priya", "b.txt": "owner Rahul"},
     "The owner is Priya."),
    ({"a.txt": "price 100", "b.txt": "price 200"},
     "The price is 200."),
])
def test_multi_source_silent_pick_vetoed15(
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
     "a.txt price 100, b.txt price 200, dono me antar "
     "hai."),
    ({"a.txt": "deadline Monday", "b.txt": "deadline "
      "Friday"},
     "Deadline Monday or Friday, sources disagree."),
    ({"a.txt": "price 100 rupees", "b.txt": "price "
      "100.00 rupees"}, "The price is 100 rupees."),
    ({"a.txt": "owner Priya", "b.txt": "owner priya"},
     "The owner is Priya."),
])
def test_multi_source_tolerance_neighbours15(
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
def test_neighbours_unchanged15(text, cap):
    plan = plan_for(text)
    if cap is None:
        assert Cap.CREATE_FILE not in caps(plan) or \
            plan.incomplete is True, (text, caps(plan))
        assert Cap.DELETE_FILE not in caps(plan), text
    else:
        assert cap in caps(plan), (text, caps(plan))
    if "photosynthesis" in text:
        assert reads(plan) == [], reads(plan)
