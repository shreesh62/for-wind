"""fileops55: file_ops planner/executor wiring.

crazy54 built confined archive/duplicate/bulk-rename/search/
recent/disk lanes reachable only via DesktopSurface.
file_operation -- no planner grammar, no executor dispatch,
no gate classification. These holdouts pin the general wiring:
EN/HI/MR shapes, preview-before-confirm bulk rename with the
confirm step exact-approval gated, read-only lanes ungated,
strict evidence verification, model-step validation, and the
arithmetic gate vocabulary derived (not count-pinned).
"""
from __future__ import annotations

import json

import pytest

from friday.brain.planner import GoalPlanner


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def one(text):
    p = plan(text)
    assert p is not None, text
    assert len(p.steps) == 1, (text, p.steps)
    assert p.toggle == "files", (text, p.toggle)
    return p.steps[0]


def spec(step):
    return json.loads(step.text) if step.text else {}


# -- planner shapes: extract --------------------------------------

@pytest.mark.parametrize("text,src,dest", [
    ("Extract Downloads/photos.zip",
     "Downloads/photos.zip", "photos"),
    ("Unzip backup.tar.gz to Documents",
     "backup.tar.gz", "Documents/backup"),
    ("Extract report.zip into Documents/Reports",
     "report.zip", "Documents/Reports"),
    ("Downloads/photos.zip extract karo",
     "Downloads/photos.zip", "photos"),
    ("backup.zip unzip kar Documents madhe",
     "backup.zip", "Documents/backup"),
    ("Extract 'my photos.zip' to Desktop",
     "my photos.zip", "Desktop/my photos"),
])
def test_extract_shapes(text, src, dest):
    step = one(text)
    assert step.action == "extract_archive"
    assert step.target == src
    assert spec(step) == {"dest": dest}


@pytest.mark.parametrize("text", [
    "Extract the photos",                # no archive named
    "Extract notes.txt",                 # not an archive
    "How to extract a zip file",         # question, not a task
    "Do not extract backup.zip",
    "Extract backup.zip and delete it",  # compound tail
])
def test_extract_refusals(text):
    p = plan(text)
    assert p is None or all(
        s.action != "extract_archive" for s in p.steps), text


# -- planner shapes: duplicates / search / recent / disk ----------

@pytest.mark.parametrize("text,root", [
    ("Find duplicate files in Downloads", "Downloads"),
    ("Show duplicates in Documents", "Documents"),
    ("Downloads me duplicate files dhundo", "Downloads"),
    ("Documents madhe duplicate files shodha", "Documents"),
])
def test_duplicate_shapes(text, root):
    step = one(text)
    assert (step.action, step.target) == (
        "find_duplicates", root)


@pytest.mark.parametrize("text,root,query,mode", [
    ("Search for invoice in Documents",
     "Documents", "invoice", "name"),
    ("Find files containing invoice in Documents",
     "Documents", "invoice", "content"),
    ("Search contents for 'quarterly report' in Downloads",
     "Downloads", "quarterly report", "content"),
    ("Documents madhe invoice shodha",
     "Documents", "invoice", "name"),
    ("Downloads me invoice wali files dhundo",
     "Downloads", "invoice", "name"),
])
def test_search_shapes(text, root, query, mode):
    step = one(text)
    assert step.action == "search_files"
    assert step.target == root
    assert spec(step) == {"query": query, "mode": mode}


@pytest.mark.parametrize("text,root,limit", [
    ("Show recent files in Downloads", "Downloads", 20),
    ("Show the 10 most recent files in Documents",
     "Documents", 10),
    ("Downloads madhle recent files dakhav", "Downloads", 20),
    ("Documents me recent files dikhao", "Documents", 20),
])
def test_recent_shapes(text, root, limit):
    step = one(text)
    assert step.action == "list_recent_files"
    assert step.target == root
    assert spec(step) == {"limit": limit}


@pytest.mark.parametrize("text", [
    "How much disk space is free",
    "Check disk space",
    "Kitni disk space bachi hai",
    "Disk madhe kiti space mokla ahe",
    "How much free space on disk",
])
def test_disk_shapes(text):
    step = one(text)
    assert step.action == "check_disk_space"
    assert step.target == "home"


def test_disk_named_folder():
    step = one("Check disk space for Downloads")
    assert (step.action, step.target) == (
        "check_disk_space", "Downloads")


# -- planner shapes: bulk rename preview + confirm -----------------

@pytest.mark.parametrize("text,root,pattern", [
    ("Rename all files in Downloads adding prefix trip-",
     "Downloads", {"prefix": "trip-"}),
    ("Add prefix trip- to all files in Downloads",
     "Downloads", {"prefix": "trip-"}),
    ("Rename all files in Documents adding suffix -old",
     "Documents", {"suffix": "-old"}),
    ("Replace IMG with photo in all file names in Pictures",
     "Pictures", {"find": "IMG", "replace": "photo"}),
    ("Rename all files in Pictures to photo-{n}.jpg",
     "Pictures", {"template": "photo-{n}.jpg"}),
    ("Downloads me sab files ke naam ke aage trip- lagao",
     "Downloads", {"prefix": "trip-"}),
    ("Documents madhil saglya filesna suffix -old lava",
     "Documents", {"suffix": "-old"}),
])
def test_bulk_preview_shapes(text, root, pattern):
    step = one(text)
    # Preview only: a bulk-rename request never plans the
    # mutation itself; applying needs the confirm step.
    assert step.action == "preview_bulk_rename"
    assert step.target == root
    assert spec(step) == pattern


@pytest.mark.parametrize("text", [
    "Confirm bulk rename",
    "Bulk rename confirm karo",
    "Sagle rename confirm kara",
    "Apply the bulk rename preview",
])
def test_bulk_confirm_shapes(text):
    step = one(text)
    assert step.action == "confirm_bulk_rename"


@pytest.mark.parametrize("text", [
    "Rename all files in Downloads",          # no pattern
    "Rename a.txt to b.txt",                  # single rename lane
    "Delete duplicate files in Downloads",    # no delete-dupes lane
    "Search the web for invoice templates",   # browser search
])
def test_fileops_neighbours_not_stolen(text):
    p = plan(text)
    actions = [s.action for s in p.steps] if p else []
    assert "preview_bulk_rename" not in actions, text
    assert "find_duplicates" not in actions, text
    if text.startswith("Rename a.txt"):
        assert actions == ["rename_file"]


def test_compound_fileops_clauses():
    p = plan("Extract Downloads/a.zip and show recent files "
             "in Downloads")
    assert [s.action for s in p.steps
            if s.action != "wait"] == [
        "extract_archive", "list_recent_files"]
    p = plan("Rename all files in Downloads adding prefix "
             "trip- and confirm bulk rename")
    assert [s.action for s in p.steps
            if s.action != "wait"] == [
        "preview_bulk_rename", "confirm_bulk_rename"]
    step = one("Preview bulk rename in Downloads with "
               "prefix x-")
    assert step.action == "preview_bulk_rename"
    assert spec(step) == {"prefix": "x-"}
    step = one("How much disk space is free in Documents")
    assert (step.action, step.target) == (
        "check_disk_space", "Documents")


# -- gate classification -------------------------------------------

def classify(action, target="Downloads", text=""):
    from friday.safety.frozen_gates import (
        PlannedAction, classify_v13)
    return classify_v13(PlannedAction(
        verb=action, target=target, detail=text, kind="file"))


def test_gate_readonly_and_preview_allowed_confirm_asks():
    for action in ("find_duplicates", "search_files",
                   "list_recent_files", "check_disk_space",
                   "preview_bulk_rename", "extract_archive"):
        result = classify(action)
        assert result.allowed is True, (action, result)
    # The mutation itself carries the commit token: exact
    # approval, like delete_file.
    result = classify("confirm_bulk_rename")
    assert result.allowed is False


# -- executor dispatch + verification (fake surface) ---------------

class FakeSurface:
    name = "desktop"

    def __init__(self, results):
        self.results = results
        self.calls = []

    def observe(self):
        from friday.human.perception import Observation
        return Observation("desktop")

    def file_operation(self, op, **kwargs):
        self.calls.append((op, kwargs))
        result = self.results[op]
        if isinstance(result, Exception):
            raise result
        return result


def run_op(tmp_path, surface, steps, goal="file task",
           preapproved=False):
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStore
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    op = HumanOperator(surface, ProfileGate(profile),
                       routines=RoutineStore(tmp_path),
                       pace_seconds=0, sleeper=lambda s: None)
    return op.run(goal, "files", steps,
                  preapproved=preapproved)


def step(action, target="", text=""):
    from friday.human.routines import RoutineStep
    return RoutineStep(action, target, text=text)


def test_executor_search_dispatch_and_evidence(tmp_path):
    surface = FakeSurface({"search_files": {
        "root": "~/Documents", "query": "invoice",
        "mode": "name",
        "matches": [{"path": "~/Documents/invoice.pdf",
                     "matched": "name", "lines": []}],
        "scanned": 12, "skipped": {}, "truncated": False,
        "complete": True}})
    result = run_op(tmp_path, surface, [step(
        "search_files", "Documents",
        json.dumps({"query": "invoice", "mode": "name"}))])
    assert result.ok is True, result
    assert surface.calls == [("search_files", {
        "root": "Documents", "query": "invoice",
        "mode": "name"})]
    assert "invoice.pdf" in result.steps[0].evidence


def test_executor_disk_and_recent_and_duplicates(tmp_path):
    surface = FakeSurface({
        "disk_space": {
            "path": "~", "total": 1000, "used": 400,
            "free": 600, "reserved": 0,
            "percent_used": 40.0, "percent_free": 60.0,
            "human": {"total": "1000 B", "used": "400 B",
                      "free": "600 B", "reserved": "0 B"}},
        "recent_files": {
            "root": "~/Downloads", "files": [
                {"path": "~/Downloads/a.txt", "mtime": 1.0,
                 "size": 3, "future": False}],
            "scanned": 5, "skipped": {}, "truncated": False,
            "complete": True},
        "find_duplicates": {
            "root": "~/Downloads", "groups": [
                {"size": 3, "sha256": "x", "paths": [
                    "~/Downloads/a.txt",
                    "~/Downloads/b.txt"]}],
            "scanned": 5, "skipped": {}, "truncated": False,
            "complete": True},
    })
    result = run_op(tmp_path, surface, [
        step("check_disk_space", "home"),
        step("list_recent_files", "Downloads",
             json.dumps({"limit": 20})),
        step("find_duplicates", "Downloads")])
    assert result.ok is True, result
    assert [c[0] for c in surface.calls] == [
        "disk_space", "recent_files", "find_duplicates"]
    assert "600" in result.steps[0].evidence


def test_executor_extract_dispatch(tmp_path):
    surface = FakeSurface({"extract_archive": {
        "dest": "~/Downloads/photos", "files": 2,
        "bytes": 10, "extracted": ["a.txt", "b.txt"],
        "verified": True}})
    result = run_op(tmp_path, surface, [step(
        "extract_archive", "Downloads/photos.zip",
        json.dumps({"dest": "photos"}))])
    assert result.ok is True, result
    assert surface.calls == [("extract_archive", {
        "source": "Downloads/photos.zip", "dest": "photos"})]


def test_executor_preview_then_confirm_gated(tmp_path):
    plan_obj = object()
    surface = FakeSurface({
        "preview_bulk_rename": {
            "preview": ["a.txt -> trip-a.txt"], "token": "t",
            "unchanged": 0, "skipped": {}, "plan": plan_obj},
        "apply_bulk_rename": {
            "renamed": 1, "verified": True,
            "preview": ["a.txt -> trip-a.txt"]},
    })
    preview = step("preview_bulk_rename", "Downloads",
                   json.dumps({"prefix": "trip-"}))
    confirm = step("confirm_bulk_rename", "Downloads")
    # Without exact approval the confirm step stops at the
    # gate and apply is never dispatched.
    result = run_op(tmp_path, surface, [preview, confirm],
                    goal="rename all files in Downloads "
                         "adding prefix trip- then confirm")
    assert result.ok is False
    assert [c[0] for c in surface.calls] == [
        "preview_bulk_rename"]
    assert "nothing renamed" in result.steps[0].evidence
    # With exact approval, apply receives the previewed plan.
    surface.calls.clear()
    result = run_op(tmp_path, surface, [preview, confirm],
                    goal="confirm bulk rename",
                    preapproved=True)
    assert result.ok is True, result
    assert surface.calls[1] == ("apply_bulk_rename", {
        "plan": plan_obj, "confirmed": True})


def test_executor_confirm_without_preview_honest(tmp_path):
    class NoPreview(FakeSurface):
        def file_operation(self, op, **kwargs):
            self.calls.append((op, kwargs))
            raise RuntimeError(
                "no bulk rename preview to confirm; "
                "preview first")

    surface = NoPreview({})
    result = run_op(tmp_path, surface,
                    [step("confirm_bulk_rename", "Downloads")],
                    goal="confirm bulk rename",
                    preapproved=True)
    assert result.ok is False
    assert surface.calls[0][1].get("plan") is None


def test_executor_bad_spec_refused_before_surface(tmp_path):
    surface = FakeSurface({})
    for action, target, text in (
            ("search_files", "Documents", "{not json"),
            ("search_files", "Documents",
             json.dumps({"query": "x", "mode": "sideways"})),
            ("preview_bulk_rename", "Downloads",
             json.dumps({"prefix": "x", "evil": 1})),
            ("extract_archive", "a.zip", json.dumps({})),
            ("list_recent_files", "Downloads",
             json.dumps({"limit": 0}))):
        result = run_op(tmp_path, surface,
                        [step(action, target, text)])
        assert result.ok is False, (action, text)
    assert surface.calls == []


def test_verify_strict_fileops():
    from friday.human.executor import HumanOperator
    from friday.human.perception import Observation
    obs = Observation("fake")
    good = step("check_disk_space", "home")
    ok, _ = HumanOperator._verify(
        good, obs, obs,
        "evidence: file check_disk_space ~ free=600 B "
        "(600 bytes) total=1000 B used=400 B "
        "percent_free=60.0 verified")
    assert ok is True
    for bad in ("disk space checked",
                "evidence: file check_disk_space ~ free=600 B",
                "evidence: file check_disk_space ~ "
                "free=600 B (600 bytes) total=1000 B "
                "used=400 B percent_free=60.0 verified; "
                "failed to read volume"):
        ok, _ = HumanOperator._verify(good, obs, obs, bad)
        assert ok is False, bad
    preview = step("preview_bulk_rename", "Downloads")
    ok, _ = HumanOperator._verify(
        preview, obs, obs,
        "evidence: file preview_bulk_rename ~/Downloads "
        "renames=1 unchanged=0 preview only, nothing "
        "renamed: a.txt -> trip-a.txt")
    assert ok is True
    ok, _ = HumanOperator._verify(
        preview, obs, obs,
        "evidence: file preview_bulk_rename ~/Downloads "
        "renames=1 unchanged=0: a.txt -> trip-a.txt")
    assert ok is False  # must say nothing was renamed


# -- surface stash: preview binds confirm across runs --------------

def test_surface_preview_stash_binds_apply(tmp_path, monkeypatch):
    from friday.human import surfaces
    home = tmp_path
    (home / "Downloads").mkdir()
    (home / "Downloads" / "a.txt").write_text(
        "x", encoding="utf-8")
    monkeypatch.setattr(
        "friday.human.file_ops.Path.home",
        classmethod(lambda cls: home))
    surface = surfaces.DesktopSurface.__new__(
        surfaces.DesktopSurface)
    surface._cancel_check = None
    out = surface.file_operation(
        "preview_bulk_rename", root="Downloads",
        prefix="trip-")
    assert out["preview"] == ["a.txt -> trip-a.txt"]
    assert (home / "Downloads" / "a.txt").exists()
    applied = surface.file_operation(
        "apply_bulk_rename", plan=None, confirmed=True)
    assert applied["renamed"] == 1
    assert (home / "Downloads" / "trip-a.txt").exists()
    # Stash consumed: a second confirm has nothing to apply.
    with pytest.raises(Exception):
        surface.file_operation(
            "apply_bulk_rename", plan=None, confirmed=True)


def test_end_to_end_fake_home(tmp_path, monkeypatch):
    import zipfile

    from friday.human import surfaces
    home = tmp_path / "home"
    for name in ("Desktop", "Documents", "Downloads",
                 "Pictures", "Music", "Videos"):
        (home / name).mkdir(parents=True)
    with zipfile.ZipFile(home / "Downloads" / "photos.zip",
                         "w") as archive:
        archive.writestr("a.txt", "hello")
    (home / "Documents" / "invoice.pdf").write_text(
        "x", encoding="utf-8")
    (home / "Downloads" / "copy1.txt").write_text(
        "same", encoding="utf-8")
    (home / "Downloads" / "copy2.txt").write_text(
        "same", encoding="utf-8")
    monkeypatch.setattr(
        "friday.human.file_ops.Path.home",
        classmethod(lambda cls: home))
    surface = surfaces.DesktopSurface.__new__(
        surfaces.DesktopSurface)
    surface.name = "desktop"
    surface._cancel_check = None

    def observe():
        from friday.human.perception import Observation
        return Observation("desktop")
    surface.observe = observe

    for goal in ("Extract Downloads/photos.zip",
                 "Find duplicate files in Downloads",
                 "Search for invoice in Documents",
                 "Show recent files in Downloads",
                 "Check disk space"):
        p = plan(goal)
        result = run_op(tmp_path, surface, p.steps, goal=goal)
        assert result.ok is True, (goal, result)
    assert (home / "Downloads" / "photos" / "a.txt") \
        .read_text(encoding="utf-8") == "hello"
    # Preview changes nothing; confirm (exact approval) applies.
    p = plan("Rename all files in Documents adding prefix "
             "trip-")
    result = run_op(tmp_path, surface, p.steps,
                    goal="rename all files in Documents")
    assert result.ok is True, result
    assert (home / "Documents" / "invoice.pdf").exists()
    p = plan("Confirm bulk rename")
    result = run_op(tmp_path, surface, p.steps,
                    goal="confirm bulk rename")
    assert result.ok is False  # gate: no exact approval
    assert (home / "Documents" / "invoice.pdf").exists()
    result = run_op(tmp_path, surface, p.steps,
                    goal="confirm bulk rename",
                    preapproved=True)
    assert result.ok is True, result
    assert (home / "Documents" / "trip-invoice.pdf").exists()


# -- model-step validation ------------------------------------------

def test_model_fileops_steps_validated():
    parse_steps = GoalPlanner._parse
    good, _ = parse_steps(json.dumps({"steps": [
        {"action": "search_files", "target": "Documents",
         "text": json.dumps({"query": "invoice",
                             "mode": "content"})},
        {"action": "check_disk_space", "target": "home"},
        {"action": "extract_archive",
         "target": "Downloads/a.zip",
         "text": json.dumps({"dest": "a"})},
    ]}))
    assert [s.action for s in good] == [
        "search_files", "check_disk_space", "extract_archive"]
    bad, _ = parse_steps(json.dumps({"steps": [
        {"action": "search_files", "target": "../etc",
         "text": json.dumps({"query": "x"})},
        {"action": "preview_bulk_rename",
         "target": "Downloads", "text": "{bad"},
        {"action": "confirm_bulk_rename",
         "target": "Downloads",
         "text": json.dumps({"confirmed": True})},
        {"action": "extract_archive", "target": "a.txt",
         "text": json.dumps({"dest": "a"})},
    ]}))
    assert bad == []


# -- arithmetic gate vocabulary: derived, not pinned ---------------

def test_gate_vocabulary_derivation_complete():
    from friday.conversation.parser import (
        _ARITH_GATE_WORDS, _arith_gate_words)
    from friday.human import arithmetic
    vocab = arithmetic.vocabulary()
    # Every word table the grammar consumes is in vocabulary:
    # semantic tables (months/units/amounts) included, split
    # into gate tokens.
    for name in ("_WORD_NUM", "_SCALE", "_DEVANAGARI",
                 "_MONTHS", "_AMT_WORDS", "_SCALE_WORDS",
                 "_UNITS", "_FRACTION_DENOMS"):
        tokens = {tok for word in getattr(arithmetic, name)
                  for tok in str(word).split()}
        assert tokens <= vocab, (name, tokens - vocab)
    for name in ("_ADD_WORDS", "_SUB_WORDS", "_MUL_WORDS",
                 "_DIV_WORDS", "_PERCENT_WORDS",
                 "_POSTFIX_WORDS", "_ROOT_WORDS",
                 "_POSSESSIVE_WORDS", "_STRUCTURAL_WORDS",
                 "_FRACTION_WORDS"):
        assert set(getattr(arithmetic, name)) <= vocab, name
    # Gate is exactly legacy UNION derived vocabulary.
    assert _arith_gate_words() == _ARITH_GATE_WORDS | vocab
