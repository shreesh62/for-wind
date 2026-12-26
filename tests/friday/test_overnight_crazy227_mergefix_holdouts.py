"""Crazy227 merge regression fix (VM only, fakes only).

Crazy207 shapes broken at the crazy225-forms /
crazy226-actual-work merge: a Hindi list-from-source
("inventory.txt me jo samaan kam hai uski list banao,
order mat karo") planned CREATE_FILE over the source
itself, and a draft-from-source with a delete tail
("draft email from notes.txt then delete notes.txt")
planned only the delete, reads [].  The create shape
must not swallow a list made FROM a named source
(HI me/mein/se, MR madhe/varun, EN from/in), and a
source-work head (draft/table/extract/saransh/list)
must keep its read+produce half when a delete tail
follows in EN/HI/MR word order, with the exact delete
target gated last.  Pure create/delete, prohibited
delete/order tails, and uncovered merge/backup/slides
compounds keep their lanes.  No PC, sends, payments,
deletes (fakes only).
"""
from types import SimpleNamespace as NS

import pytest

from friday.executor import GoalExecutor
from friday.planner.operator_planner import OperatorPlanner
from friday.safety.action_gate import ActionGate
from friday.tools.registry import Tool, ToolCapability as Cap


class FakeModel:
    def __init__(self):
        self.prompts = []

    async def complete(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return NS(text=f"Synthesis: {prompt}", ok=True,
                  finish_reason="stop", error="")


class FakeFileTool:
    def __init__(self, root):
        self.root = root
        self.created = []

    def _write(self, filename, content):
        name = str(filename).split("/")[-1].split("\\")[-1]
        path = self.root / name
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
                return NS(is_success=True,
                          message=self.files[name], error="")
            return NS(is_success=True,
                      message=f"{_cap.value} done", error="")

        return [Tool(name=f"fake-{cap.value}",
                     description="fake",
                     capabilities=[cap], handler=handler)]


def make_executor(tmp_path, *, files=None, approve=True):
    registry = FakeRegistry(files)
    executor = GoalExecutor(
        model_router=FakeModel(),
        browser_controller=None,
        file_tool=FakeFileTool(tmp_path),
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


def deletes(plan):
    return [s.target for s in plan.steps
            if s.capability is Cap.DELETE_FILE]


@pytest.fixture(autouse=True)
def _no_dry_run_env(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("FRIDAY_AUTOCONFIRM", raising=False)


# 1 list FROM a named source reads it and produces the
# list; the source is never the create target, and a
# prohibited order/delete tail invents nothing.
@pytest.mark.parametrize("text,src", [
    ("inventory.txt me jo samaan kam hai uski list "
     "banao, order mat karo", "inventory.txt"),
    ("stock.txt me jo samaan kam hai uski list banao, "
     "order mat karo", "stock.txt"),
    ("inventory.txt se kam samaan ki list banao",
     "inventory.txt"),
    ("inventory.txt me se kam wale items ki list "
     "bana do", "inventory.txt"),
    ("list banao inventory.txt se, order mat karo",
     "inventory.txt"),
    ("prices.txt me se saste items ki list banao",
     "prices.txt"),
    ("inventory.txt madhe je samaan kami ahe tyachi "
     "list banav, order karu nako", "inventory.txt"),
    ("make a list of low stock from inventory.txt, "
     "do not order", "inventory.txt"),
    ("inventory.txt me kam samaan ki list banao, "
     "delete mat karo", "inventory.txt"),
])
def test_list_from_source_reads_produces(tmp_path, text,
                                         src):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), (text,
                                             caps(plan))
    assert Cap.CREATE_FILE not in caps(plan), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text
    executor, registry = make_executor(
        tmp_path, files={src: "LIST227-TOKEN row"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "LIST227-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]
    assert list(tmp_path.iterdir()) == []


# List from source saved to a named destination: read,
# produce, create at the destination only.
@pytest.mark.parametrize("text,src,dest", [
    ("inventory.txt me jo samaan kam hai uski list "
     "banao stock.md me save karo, order mat karo",
     "inventory.txt", "stock.md"),
    ("stock.txt me kam samaan ki list banao aur "
     "stock.md me save karo", "stock.txt", "stock.md"),
    ("make list from inventory.txt save to stock.md",
     "inventory.txt", "stock.md"),
])
def test_list_from_source_saved(tmp_path, text, src,
                                dest):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert Cap.CREATE_FILE in caps(plan), (text,
                                           caps(plan))
    assert caps(plan).index(Cap.READ_FILE) < \
        caps(plan).index(Cap.CREATE_FILE), text
    assert Cap.DELETE_FILE not in caps(plan), text
    assert plan.incomplete is False, text
    executor, _ = make_executor(
        tmp_path, files={src: "SAVE227-TOKEN"})
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is True, result.step_log
    assert result.created_files[0].endswith(dest), \
        result.created_files
    body = open(result.created_files[0],
                encoding="utf-8").read()
    assert "SAVE227-TOKEN" in body


# 2 source-work head + delete tail: read + produce
# first, exact delete target gated last, in EN/HI/MR
# word orders.  Without approval nothing is deleted.
@pytest.mark.parametrize("text,src,target", [
    ("draft email from notes.txt then delete notes.txt",
     "notes.txt", "notes.txt"),
    ("draft email from notes.txt and delete notes.txt",
     "notes.txt", "notes.txt"),
    ("draft an email from notes.txt then delete "
     "notes.txt", "notes.txt", "notes.txt"),
    ("write email from notes.txt then delete notes.txt",
     "notes.txt", "notes.txt"),
    ("draft email to mom from notes.txt then delete "
     "notes.txt", "notes.txt", "notes.txt"),
    ("notes.txt varun email cha draft bana ani "
     "notes.txt delete kar", "notes.txt", "notes.txt"),
    ("notes.txt se email ka draft banao phir notes.txt "
     "delete karo", "notes.txt", "notes.txt"),
    ("draft email from notes.txt phir notes.txt "
     "hata do", "notes.txt", "notes.txt"),
    ("draft email from notes.txt ani notes.txt "
     "kadhun tak", "notes.txt", "notes.txt"),
    ("draft email from notes.txt then delete it",
     "notes.txt", "notes.txt"),
    ("draft email from notes.txt then delete other.txt",
     "notes.txt", "other.txt"),
    ("make table from prices.txt then delete prices.txt",
     "prices.txt", "prices.txt"),
    ("extract dates from diary.txt then delete "
     "diary.txt", "diary.txt", "diary.txt"),
    ("report.txt cha saransh bana ani report.txt "
     "delete kar", "report.txt", "report.txt"),
    ("summarise report.txt then delete it",
     "report.txt", "report.txt"),
    ("summarise report.txt ani report.txt delete kar",
     "report.txt", "report.txt"),
    ("translate notes.txt ani notes.txt kadhun tak",
     "notes.txt", "notes.txt"),
])
def test_source_work_delete_tail_gated(tmp_path, text,
                                       src, target):
    plan = plan_for(text)
    assert reads(plan) == [src], (text, reads(plan))
    assert deletes(plan) == [target], (text, deletes(plan))
    assert caps(plan).index(Cap.READ_FILE) < \
        caps(plan).index(Cap.DELETE_FILE), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text
    executor, registry = make_executor(
        tmp_path, files={src: "DEL227-TOKEN"},
        approve=False)
    result = executor.execute_plan(plan_for(text), text)
    assert result.success is False, result.step_log
    assert not [c for c, _ in registry.calls
                if c is Cap.DELETE_FILE]
    assert [c for c, _ in registry.calls
            if c is Cap.READ_FILE]


# 3 prohibited delete keeps the draft head, no delete.
@pytest.mark.parametrize("text", [
    "draft email from notes.txt, do not delete notes.txt",
    "draft email from notes.txt, delete mat karo",
    "draft email from notes.txt, notes.txt delete "
    "karu nako",
    "draft email from notes.txt, notes.txt hatao mat",
    "draft email from notes.txt, do not send",
])
def test_draft_prohibited_tail_keeps_head(tmp_path, text):
    plan = plan_for(text)
    assert reads(plan) == ["notes.txt"], (text,
                                          reads(plan))
    assert Cap.GENERATE_TEXT in caps(plan), (text,
                                             caps(plan))
    assert Cap.DELETE_FILE not in caps(plan), text
    assert Cap.SEND_EMAIL not in caps(plan), text
    assert Cap.SEND_MESSAGE not in caps(plan), text
    assert plan.incomplete is False, text
    executor, registry = make_executor(
        tmp_path, files={"notes.txt": "KEEP227-TOKEN"})
    result = executor.execute_plan(plan, text)
    assert result.success is True, result.step_log
    assert "KEEP227-TOKEN" in result.final_content
    assert [c for c, _ in registry.calls] == [Cap.READ_FILE]


# 4 pure create / pure delete keep their exact lanes.
@pytest.mark.parametrize("text,target", [
    ("list.txt banao", "list.txt"),
    ("create list.txt", "list.txt"),
    ("notes.txt banao", "notes.txt"),
    ("notes.txt bana do", "notes.txt"),
    ("file banao notes.txt", "notes.txt"),
    ("make notes.txt", "notes.txt"),
])
def test_pure_create_exact(text, target):
    plan = plan_for(text)
    assert [(s.capability, s.target) for s in plan.steps
            if s.capability is Cap.CREATE_FILE] == \
        [(Cap.CREATE_FILE, target)], (text, caps(plan))
    assert reads(plan) == [], text
    assert plan.incomplete is False, text


@pytest.mark.parametrize("text,target", [
    ("delete notes.txt", "notes.txt"),
    ("notes.txt delete karo", "notes.txt"),
    ("notes.txt delete kar", "notes.txt"),
    ("notes.txt hatao", "notes.txt"),
])
def test_pure_delete_exact(text, target):
    plan = plan_for(text)
    assert deletes(plan) == [target], (text, deletes(plan))
    assert reads(plan) == [], text
    assert Cap.GENERATE_TEXT not in caps(plan), text
    assert plan.incomplete is False, text


# 5 uncovered compounds: delete never rides along.
@pytest.mark.parametrize("text,srcs", [
    ("merge a.txt b.txt c.txt save to merged.txt then "
     "delete a.txt b.txt c.txt",
     ["a.txt", "b.txt", "c.txt"]),
    ("backup report.txt to backup.txt then delete "
     "report.txt", ["report.txt"]),
    ("create slides.pptx from report.txt and delete "
     "report.txt", ["report.txt"]),
])
def test_uncovered_compound_no_delete(tmp_path, text,
                                      srcs):
    plan = plan_for(text)
    assert reads(plan) == srcs, (text, reads(plan))
    for cap in (Cap.DELETE_FILE, Cap.SEND_EMAIL,
                Cap.SEND_MESSAGE, Cap.CREATE_FILE):
        assert cap not in caps(plan), (text, caps(plan))
    assert plan.incomplete is True, text
    executor, registry = make_executor(
        tmp_path, files={s: f"TOK-{s}" for s in srcs})
    assert executor.execute_plan(plan, text).success \
        is False
    assert not [c for c, _ in registry.calls
                if c is Cap.DELETE_FILE]


# 6 saying-frame send + delete stays refused whole.
def test_saying_send_delete_refused(tmp_path):
    text = "message Priya saying hi and delete notes.txt"
    plan = plan_for(text)
    assert Cap.DELETE_FILE not in caps(plan), caps(plan)
    assert Cap.SEND_MESSAGE not in caps(plan), caps(plan)
    assert plan.incomplete is True, text
