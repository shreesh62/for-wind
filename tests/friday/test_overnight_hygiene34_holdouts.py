"""Overnight hygiene34 holdouts (2026-12-25, VM-only).

General guards: one SurfaceUnavailable definition shared by
the human and windows lanes (isinstance across lanes), shell
copy/move failures carry a typed non-empty diagnostic, and no
duplicate literal items creep back into friday/ set literals.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_surface_unavailable_one_class_across_lanes():
    from friday.errors import SurfaceUnavailable as canonical
    from friday.human import SurfaceUnavailable as human_pkg
    from friday.human.surfaces import (
        SurfaceUnavailable as human, TaskCancelled)
    from friday.windows import SurfaceUnavailable as win_pkg
    from friday.windows.app_launch import AppNotFound
    from friday.windows.uia import SurfaceUnavailable as win

    assert canonical is human is win is human_pkg is win_pkg
    # Cross-lane isinstance: a windows-lane failure is caught
    # by human-lane handlers and vice versa.
    assert isinstance(win("audio gone"), human)
    assert isinstance(human("no surface"), win)
    assert issubclass(AppNotFound, human)
    assert issubclass(TaskCancelled, win)
    assert TaskCancelled.retryable is False


def test_surface_unavailable_defined_once():
    defs = []
    for path in sorted((ROOT / "friday").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8",
                                        errors="ignore"))
        for node in tree.body:
            if isinstance(node, ast.ClassDef) and \
                    node.name == "SurfaceUnavailable":
                defs.append(path.relative_to(ROOT).as_posix())
    assert defs == ["friday/errors.py"], defs


def test_shell_copy_move_error_is_typed_and_nonempty(
        tmp_path, monkeypatch):
    # A bare FileMutationError (empty str) re-wrapped by
    # FileOperator must not become an empty SurfaceUnavailable
    # (strexc13 sole-diagnostic rule).
    import friday.human.file_mutation as fm
    from friday.windows.shell import FileOperator
    from friday.windows.uia import SurfaceUnavailable

    def boom(*_args, **_kwargs):
        raise fm.FileMutationError()

    monkeypatch.setattr(fm, "_copy_file_exclusive", boom)

    def cross_device(*_args, **_kwargs):
        import errno
        raise OSError(errno.EXDEV, "cross-device")

    # Move only reaches the exclusive-copy fallback cross-device.
    monkeypatch.setattr(fm, "_rename_noreplace", cross_device)
    src = tmp_path / "a.txt"
    src.write_text("x", encoding="utf-8")
    op = FileOperator(recycle_dir=tmp_path / "bin")
    for action in (op.copy, op.move):
        try:
            action(src, tmp_path / "b.txt")
        except SurfaceUnavailable as exc:
            assert str(exc) == \
                "FileMutationError (empty message)"
        else:
            raise AssertionError("copy/move must refuse")


def test_no_duplicate_literals_in_friday_sets():
    offenders = []
    for path in sorted((ROOT / "friday").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8",
                                        errors="ignore"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Set):
                seen = set()
                for elt in node.elts:
                    if isinstance(elt, ast.Constant):
                        if elt.value in seen:
                            offenders.append(
                                f"{path.relative_to(ROOT)}:"
                                f"{elt.lineno} {elt.value!r}")
                        seen.add(elt.value)
    assert offenders == [], offenders


def test_schedule_edit_dropped_weekday_is_reported(
        tmp_path, monkeypatch):
    # A ValueError creating one weekday of a set must not
    # silently shrink the set: the reply names the drop.
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile, ProfileStore)
    profile = Profile(user_name="Test User",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    panel.conversation.handle("remind me daily 7am to gym")
    real_create = panel.scheduler.create

    def flaky(job):
        if getattr(job, "weekday", None) == 3:
            raise ValueError("weekday refused")
        return real_create(job)

    monkeypatch.setattr(panel.scheduler, "create", flaky)
    out = panel.conversation.handle("change it to weekdays 8am")
    assert "nahi bane" in str(out), out
    assert sorted(j.weekday for j in panel.scheduler.list()) == \
        [0, 1, 2, 4]


def test_create_file_cleanup_failure_names_leftover(
        tmp_path, monkeypatch):
    # Write fails after the exclusive claim and cleanup unlink
    # also fails: the error must name the leftover created file.
    from pathlib import Path as _Path

    from friday.actions.file_tool import FileTool
    real_write = _Path.write_text
    real_unlink = _Path.unlink

    def bad_write(self, *args, **kwargs):
        if self.name == "note.txt":
            raise OSError("disk full")
        return real_write(self, *args, **kwargs)

    def bad_unlink(self, *args, **kwargs):
        if self.name == "note.txt":
            raise PermissionError("locked")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(_Path, "write_text", bad_write)
    monkeypatch.setattr(_Path, "unlink", bad_unlink)
    result = FileTool(output_dir=tmp_path).create_file(
        "note.txt", "hello")
    assert result.status.value == "failed", result
    assert "cleanup failed, created file left at" in \
        result.message, result.message
    assert (tmp_path / "note.txt").exists()
