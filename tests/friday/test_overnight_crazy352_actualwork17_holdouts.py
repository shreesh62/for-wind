"""Crazy352 actual-work unseen round17 (VM only, fakes only).

Beyond crazy316/334: aikiv/bolbaala/log-kehte/manat-
vichar/dharun-chal/samajh-lo/what-if/kalpana-lokat/
natkat/misaal/gelya-mahinyat/pichhle-saal/dream-sequence
reported-dream-past-hypothetical-example inert;
sarvat-lamb/sabse-lambi/aakhri/shevtchi/tisri/kontya-
tari/kisi/mahatvachya/favourite/pathavlelya/jodlelya/
desktop-varchya ambiguous sources; appendix/parishisht/
index/anukramanika/checklist/quotes/suvichar/names/nave/
tarkha/phone-kramank/patte/prashna/uttare/sutre/vyakhya/
nishkarsh/prastavana/table/chart/aakadevari/shabdakosh/
sandarbha/abstract read-first shapes, seven-source read
and ten-source cap honesty; underline/centre/right-align/
font-size/page-numbers/header/blank-lines/rikamya-oli/
trailing-spaces/tabs/lowercase/title-case/bullet/indent
edit identity; nav-de/naam/docx-badal/drive-var/halav/
mail-address tails incomplete, delete/trash/send tails
gated exact; pratyek-somvari/roj-ratri/jevha-badlel/jab-
badle/nehemi/hamesha recurring inert; abort/thambava/
resume/punha-suru work inert; two-deliverable compounds
incomplete with destinations never sources; narration/
refusal/spelled-figure/currency-swap/wrong-label
evidence veto; disagreement honesty. No PC/sends/pay/
deletes.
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
    files = {s: f"WORK17-{s}" for s in
             ([src] if isinstance(src, str) else src)}
    run_saved(tmp_path, text, files, dest, f"WORK17-{first}")


# 1 reported/dream/past/hypothetical/example inert
@pytest.mark.parametrize("text", [
    "aikiv aahe report.txt cha saransh short.md madhe "
    "save karaycha aahe",
    "bolbaala aahe report.txt cha saransh short.md madhe "
    "save kela",
    "log kehte hain report.txt ka summary short.md me "
    "save kar diya",
    "manat vichar aala report.txt cha saransh short.md "
    "madhe save kela tar",
    "dharun chal report.txt cha saransh short.md madhe "
    "save kela",
    "samajh lo report.txt ka summary short.md me save "
    "kar diya",
    "what if report.txt cha saransh short.md madhe save "
    "kela tar",
    "kalpana lokat report.txt cha saransh short.md madhe "
    "save hoto",
    "natkat hero report.txt cha saransh short.md madhe "
    "save karto",
    "udaharan dakhvaycha asel tar report.txt cha saransh "
    "short.md madhe save kar",
    "misaal ke taur par report.txt ka summary short.md "
    "me save karo",
    "gelya mahinyat report.txt cha saransh short.md "
    "madhe save kela hota",
    "pichhle saal report.txt ka summary short.md me "
    "save kiya tha",
    "ऐकिव आहे report.txt चा सारांश short.md मध्ये "
    "जतन करायचा आहे",
    "समझ लो report.txt का सारांश short.md में सेव "
    "कर दिया",
    "नाटकात hero report.txt चा सारांश short.md मध्ये "
    "जतन करतो",
    "मिसाल के तौर पर report.txt का सारांश short.md "
    "में सेव करो",
    "dream sequence madhe report.txt cha saransh "
    "short.md madhe save kela",
    "swapnatil drushyat report.txt cha saransh short.md "
    "madhe save kela",
])
def test_reported_dream_past_inert17(tmp_path, text):
    inert(tmp_path, text)


def test_inert_neighbours17(tmp_path):
    inert(tmp_path,
          "suppose report.txt ka summary short.md me save "
          "kar diya to kya hoga")
    saved_shape(tmp_path,
                "summarise report.txt save to short.md",
                "report.txt", "short.md")


# 2 ambiguous sources need a choice
@pytest.mark.parametrize("text", [
    "sarvat lamb file cha saransh out.md madhe save kar",
    "sabse lambi file ka summary out.md me save karo",
    "aakhri file ka summary out.md me save karo",
    "shevtchi file cha saransh out.md madhe save kar",
    "tisri file ka summary out.md me save karo",
    "kontya tari file cha saransh out.md madhe save kar",
    "kisi file ka summary out.md me save karo",
    "mahatvachya files cha saransh out.md madhe save kar",
    "summarise my favourite file save to out.md",
    "Priya ne pathavlelya file cha saransh out.md madhe "
    "save kar",
    "sobat jodlelya file cha saransh out.md madhe save "
    "kar",
    "desktop varchya file cha saransh out.md madhe save "
    "kar",
])
def test_ambiguous_source_inert17(tmp_path, text):
    inert(tmp_path, text)


# 3 read-first saved shapes + source caps
@pytest.mark.parametrize("text,src,dest", [
    ("appendix from thesis.txt save to app.md",
     "thesis.txt", "app.md"),
    ("thesis.txt madhle parishisht app.md madhe save kar",
     "thesis.txt", "app.md"),
    ("index from book.txt save to index.md",
     "book.txt", "index.md"),
    ("book.txt madhi anukramanika index.md madhe save kar",
     "book.txt", "index.md"),
    ("checklist from guide.txt save to check.md",
     "guide.txt", "check.md"),
    ("quotes from speech.txt save to quotes.md",
     "speech.txt", "quotes.md"),
    ("speech.txt madhle suvichar quotes.md madhe save kar",
     "speech.txt", "quotes.md"),
    ("names from list.txt save to names2.md",
     "list.txt", "names2.md"),
    ("list.txt madhi nave names2.md madhe save kar",
     "list.txt", "names2.md"),
    ("diary.txt madhil tarkha dates.md madhe save kar",
     "diary.txt", "dates.md"),
    ("phone numbers from diary.txt save to phones.md",
     "diary.txt", "phones.md"),
    ("diary.txt madhle phone kramank phones.md madhe "
     "save kar", "diary.txt", "phones.md"),
    ("addresses from diary.txt save to addr.md",
     "diary.txt", "addr.md"),
    ("diary.txt madhle patte addr.md madhe save kar",
     "diary.txt", "addr.md"),
    ("questions from paper.txt save to qs.md",
     "paper.txt", "qs.md"),
    ("paper.txt madhle prashna qs.md madhe save kar",
     "paper.txt", "qs.md"),
    ("answers from paper.txt save to ans.md",
     "paper.txt", "ans.md"),
    ("paper.txt madhi uttare ans.md madhe save kar",
     "paper.txt", "ans.md"),
    ("formulas from physics.txt save to form.md",
     "physics.txt", "form.md"),
    ("physics.txt madhi sutre form.md madhe save kar",
     "physics.txt", "form.md"),
    ("definitions from notes.txt save to defs.md",
     "notes.txt", "defs.md"),
    ("notes.txt madhil vyakhya defs.md madhe save kar",
     "notes.txt", "defs.md"),
    ("conclusion from essay.txt save to concl.md",
     "essay.txt", "concl.md"),
    ("essay.txt madha nishkarsh concl.md madhe save kar",
     "essay.txt", "concl.md"),
    ("introduction from essay.txt save to intro.md",
     "essay.txt", "intro.md"),
    ("essay.txt madhi prastavana intro.md madhe save kar",
     "essay.txt", "intro.md"),
    ("table from data.txt save to table.md",
     "data.txt", "table.md"),
    ("chart data from sales.txt save to chart.md",
     "sales.txt", "chart.md"),
    ("sales.txt madhi aakadevari chart.md madhe save kar",
     "sales.txt", "chart.md"),
    ("notes.txt madha shabdakosh gloss.md madhe save kar",
     "notes.txt", "gloss.md"),
    ("references from thesis.txt save to refs.md",
     "thesis.txt", "refs.md"),
    ("thesis.txt madhle sandarbha refs.md madhe save kar",
     "thesis.txt", "refs.md"),
    ("abstract from paper.txt save to abs.md",
     "paper.txt", "abs.md"),
    ("summarise a.txt, b.txt, c.txt, d.txt, e.txt, "
     "f.txt and g.txt save to all.md",
     ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt",
      "f.txt", "g.txt"], "all.md"),
])
def test_read_first_saved_shapes17(tmp_path, text, src, dest):
    saved_shape(tmp_path, text, src, dest)


def test_ten_sources_over_cap_incomplete17(tmp_path):
    text = ("summarise a.txt, b.txt, c.txt, d.txt, e.txt, "
            "f.txt, g.txt, h.txt, i.txt and j.txt save to "
            "all.md")
    plan = plan_for(text)
    assert len(reads(plan)) == 8, reads(plan)
    assert plan.incomplete is True, caps(plan)
    executor, _ = make_executor(
        tmp_path,
        files={f"{c}.txt": f"W{c}" for c in "abcdefghij"})
    assert executor.execute_plan(plan, text).success is False


# 4 document edit exact identity
@pytest.mark.parametrize("text,target", [
    ("underline the title in report.txt", "report.txt"),
    ("report.txt madhle shirshak adhorekhith kar",
     "report.txt"),
    ("centre the heading in report.txt", "report.txt"),
    ("report.txt madhle shirshak madhyabhagi kar",
     "report.txt"),
    ("right align the text in notes.txt", "notes.txt"),
    ("notes.txt madha majkur ujvya bajula kar",
     "notes.txt"),
    ("increase font size in report.txt", "report.txt"),
    ("report.txt madha akshar aakar vadhava",
     "report.txt"),
    ("add page numbers to report.txt", "report.txt"),
    ("report.txt madhe pan kramank ghala", "report.txt"),
    ("add header to report.txt", "report.txt"),
    ("report.txt madhe shirshak patti ghala",
     "report.txt"),
    ("remove extra blank lines from notes.txt",
     "notes.txt"),
    ("notes.txt madhil rikamya oli kadha", "notes.txt"),
    ("notes.txt madhil rikamya oli kadhun tak",
     "notes.txt"),
    ("delete blank lines in notes.txt", "notes.txt"),
    ("trim trailing spaces in data.txt", "data.txt"),
    ("data.txt madhle shevtche rikame jaga kadha",
     "data.txt"),
    ("convert tabs to spaces in code.txt", "code.txt"),
    ("code.txt madhle tabs spaces madhe badla",
     "code.txt"),
    ("lowercase the headings in report.txt",
     "report.txt"),
    ("report.txt madhle shirshak lahan aksharat kar",
     "report.txt"),
    ("title case the headings in report.txt",
     "report.txt"),
    ("add bullet points to list in tasks.txt",
     "tasks.txt"),
    ("tasks.txt madhi yadi bullet kar", "tasks.txt"),
    ("indent paragraphs in essay.txt", "essay.txt"),
    ("essay.txt madhle parichhed aat ghya", "essay.txt"),
])
def test_document_edit_exact_identity17(text, target):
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
    "la final.md nav de",
    "summarise report.txt save to short.md aur short.md "
    "ka naam final.md karo",
    "summarise report.txt save to short.md ani short.md "
    "docx madhe badal",
    "summarise report.txt save to short.md ani short.md "
    "drive var tak",
    "summarise report.txt save to short.md ani short.md "
    "documents madhe halav",
])
def test_compound_tail_not_dropped17(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, (text, caps(plan))
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL17-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls if c in (
        Cap.DELETE_FILE, Cap.SEND_MESSAGE, Cap.SEND_EMAIL,
        Cap.MOVE_FILE)], (text, registry.calls)


@pytest.mark.parametrize("text,tail_cap,tail_target", [
    ("summarise report.txt save to short.md then delete "
     "report.txt", Cap.DELETE_FILE, "report.txt"),
    ("summarise report.txt save to short.md ani mag "
     "report.txt kachryat tak", Cap.DELETE_FILE,
     "report.txt"),
    ("summarise report.txt save to short.md and send "
     "short.md to Rahul", Cap.SEND_MESSAGE, "rahul"),
    ("summarise report.txt save to short.md ani Rahul la "
     "pathav", Cap.SEND_MESSAGE, "rahul"),
    ("summarise report.txt save to short.md and email "
     "short.md to rahul@example.com", Cap.SEND_EMAIL,
     "rahul@example.com"),
    ("summarise report.txt save to short.md and mail "
     "short.md to rahul@example.com", Cap.SEND_EMAIL,
     "rahul@example.com"),
    ("summarise report.txt save to short.md aur "
     "rahul@example.com ko mail karo", Cap.SEND_EMAIL,
     "rahul@example.com"),
])
def test_gated_tail_identity17(
        tmp_path, text, tail_cap, tail_target):
    plan = plan_for(text)
    assert reads(plan) == ["report.txt"], (text, reads(plan))
    tails = [s.target for s in plan.steps
             if s.capability is tail_cap]
    assert tails == [tail_target], (text, tails)
    executor, registry = make_executor(
        tmp_path, files={"report.txt": "TAIL17-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c is tail_cap], registry.calls


# 6 recurring / standing / trigger inert
@pytest.mark.parametrize("text", [
    "pratyek somvari report.txt cha saransh weekly.md "
    "madhe save kar",
    "roj ratri report.txt cha saransh daily.md madhe "
    "save kar",
    "jevha report.txt badlel tevha saransh short.md "
    "madhe save kar",
    "jab report.txt badle tab summary short.md me save "
    "karo",
    "nehemi report.txt cha saransh short.md madhe save "
    "kar",
    "hamesha report.txt ka summary short.md me save karo",
    "प्रत्येक सोमवारी report.txt चा सारांश weekly.md "
    "मध्ये जतन कर",
])
def test_recurring_standing_inert17(tmp_path, text):
    inert(tmp_path, text)


# 7 cancel / abort / resume mid-work identity
@pytest.mark.parametrize("text", [
    "abort summarising report.txt",
    "summarising report.txt thambava",
    "report.txt cha saransh karne thambava",
    "resume summarising report.txt",
    "report.txt cha saransh punha suru kar",
])
def test_cancel_work_inert17(tmp_path, text):
    inert(tmp_path, text)


# 8 compound sequencing: two deliverables not silently one
@pytest.mark.parametrize("text,srcs", [
    ("summarise report.txt save to short.md and also "
     "notes.txt to brief.md", ["report.txt", "notes.txt"]),
    ("report.txt cha saransh short.md madhe ani "
     "notes.txt cha saransh brief.md madhe save kar",
     ["report.txt", "notes.txt"]),
    ("summarise report.txt to short.md and notes.txt to "
     "brief.md", ["report.txt", "notes.txt"]),
    ("summarise report.txt save to short.md ani "
     "notes.txt cha saransh brief.md madhe",
     ["report.txt", "notes.txt"]),
    ("donhi files veglya save kar report.txt short.md "
     "madhe ani notes.txt brief.md madhe",
     ["report.txt", "notes.txt"]),
])
def test_compound_two_deliverables17(text, srcs):
    plan = plan_for(text)
    assert reads(plan) == srcs, (text, reads(plan))
    assert "brief.md" not in reads(plan), text
    assert "short.md" not in reads(plan), text
    assert Cap.CREATE_FILE in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, (text, caps(plan))


# 9 evidence veto: narration/refusal/spelled/currency/label
@pytest.mark.parametrize("model_text", [
    "Writing the summary now: TOKEN total is 100 rupees.",
    "TOKEN cha saransh lihito, total 100 rupees.",
    "TOKEN ka summary likhta hoon, total 100 rupees.",
    "Mi ata TOKEN cha saransh banavto, total 100 rupees.",
    "Sorry, TOKEN total is 100 rupees but I cannot "
    "summarise this.",
    "TOKEN total is 100 rupees, maaf kara saransh karu "
    "shakat nahi.",
    "TOKEN total is 100 rupees, kshama kara, he karata "
    "yenar nahi.",
    "TOKEN total is 100 rupees, sahaa mahine warranty.",
    "TOKEN total is 100 rupees, chhah mahine warranty.",
    "TOKEN total is 100 rupees, teen varsha warranty.",
    "TOKEN total is 100 dollars.",
    "TOKEN total is 100 rupees, city Mumbai.",
    "TOKEN total is 100 rupees, colour blue.",
])
def test_model_evidence_veto17(tmp_path, model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees "
               "venue Pune city Pune colour red"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("model_text", [
    "TOKEN total is 100 rupees, venue Pune.",
    "TOKEN total is 100 rupees, city Pune, colour red.",
    "Sure! TOKEN total is 100 rupees.",
])
def test_model_evidence_neighbours17(tmp_path, model_text):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path,
        files={"report.txt": "TOKEN total is 100 rupees "
               "venue Pune city Pune colour red"},
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("short.md")


# 10 progress honesty: partial source / disagreement
def test_missing_second_source_no_file17(tmp_path):
    text = "summarise a.txt and b.txt save to both.md"
    executor, _ = make_executor(
        tmp_path, files={"a.txt": "TOKEN-A"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("files,model_text", [
    ({"a.txt": "colour red", "b.txt": "colour blue"},
     "The colour is blue."),
    ({"a.txt": "time 5 pm", "b.txt": "time 6 pm"},
     "time 6 pm."),
    ({"a.txt": "marks 80", "b.txt": "marks 90"},
     "marks 90."),
])
def test_disagreement_silent_pick17(
        tmp_path, files, model_text):
    text = "summarise a.txt and b.txt save to both.md"
    executor, _ = make_executor(
        tmp_path, files=files,
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert result.created_files == []


@pytest.mark.parametrize("files,model_text", [
    ({"a.txt": "colour red", "b.txt": "colour blue"},
     "a.txt colour red, b.txt colour blue, sources "
     "disagree."),
    ({"a.txt": "colour red", "b.txt": "colour red"},
     "colour red."),
])
def test_disagreement_tolerance17(
        tmp_path, files, model_text):
    text = "summarise a.txt and b.txt save to both.md"
    executor, _ = make_executor(
        tmp_path, files=files,
        model=FakeModel(text=model_text))
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith("both.md")


@pytest.mark.parametrize("mode", ["nofile", "empty",
                                  "wrongcontent"])
def test_created_file_evidence17(tmp_path, mode):
    text = "summarise report.txt and save to short.md"
    executor, _ = make_executor(
        tmp_path, files={"report.txt": "TOKEN17"},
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
    ("trim spaces in data.txt", Cap.EDIT_FILE),
])
def test_neighbours_unchanged17(text, cap):
    plan = plan_for(text)
    assert cap in caps(plan), (text, caps(plan))
    if "photosynthesis" in text:
        assert reads(plan) == [], reads(plan)
    if "spell" in text:
        assert Cap.EDIT_FILE not in caps(plan), caps(plan)
