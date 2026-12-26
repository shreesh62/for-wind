"""Overnight crazy119 holdouts: protected-root wiring end to end.

crazy116 added TerminalRunner(protected_roots=...) but nothing in
production supplied the canonical folder. These holdouts pin: the
profile setting + panel read/write, the default install root derived
from runtime location, executor + panel terminal lanes, import
stripping, and consequential file-lane ops in a protected root.
Tmp dirs/fakes only; no PC, no sends, voice off.
"""
from __future__ import annotations

import os
import zipfile
from pathlib import Path, PureWindowsPath

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.protected_roots import (
    SETTING_KEY, canonical_root_shape, collect_protected_roots,
    default_install_root, is_protected, parse_protected_roots,
    path_within_shape, validate_protected_roots_setting)
from friday.terminal import TerminalRunner


# ---- A. pure shape logic -------------------------------------------
def test_setting_key_is_terminal_namespace():
    # terminal.* is stripped on profile import (per-install
    # authority); the key must live in that namespace.
    assert SETTING_KEY == "terminal.protected_roots"


def test_parse_dedupes_and_canonicalises_posix():
    got = parse_protected_roots("/a/b/;/a/b;/a/./b;/a/c/../b")
    assert got == ["/a/b"]


def test_parse_newline_and_semicolon_separators():
    assert parse_protected_roots("/a\n/b; /c ") == ["/a", "/b", "/c"]


def test_parse_empty_is_empty():
    assert parse_protected_roots("") == []
    assert parse_protected_roots(None) == []
    assert validate_protected_roots_setting("  ") == ""


@pytest.mark.parametrize("bad", [
    "relative/path", "./x", "../x", "~/x", "~", "C:foo", "C:",
    "\\rooted", "/a/*/b", "/a/b?c", "/a/b:c", "/a/b.",
    "\\\\server\\share", "//server/share", "/a/\x01b",
    "\\\\?\\C:\\x", "/con", "C:\\con\\x", "C:\\a\\nul.txt",
])
def test_strict_parse_refuses_bad_shapes(bad):
    with pytest.raises(ValueError):
        parse_protected_roots(bad, strict=True)


def test_lenient_parse_skips_bad_keeps_good():
    assert parse_protected_roots("relative;/good;~/x") == ["/good"]


def test_windows_shape_canonical_and_case_dedupe():
    got = parse_protected_roots(
        "c:\\Work\\Repo\\;C:/work/repo;C:\\Work\\.\\Repo")
    assert len(got) == 1
    assert got[0].lower().replace("\\", "/") == "c:/work/repo"


def test_windows_dotdot_lexical():
    assert canonical_root_shape("C:\\a\\b\\..\\c") == "C:\\a\\c"
    assert canonical_root_shape("/a/b/../../c") == "/c"


def test_validate_setting_joins_canonical():
    assert validate_protected_roots_setting(
        "/b/;/a;/b") == "/b; /a"


def test_path_within_subdir_and_self():
    assert path_within_shape("/a/b", "/a/b")
    assert path_within_shape("/a/b/c/d", "/a/b")
    assert path_within_shape("/a/b/../b/c", "/a/b")


def test_path_within_sibling_prefix_trick():
    assert not path_within_shape("/a/root2", "/a/root")
    assert not path_within_shape("/a/root2/x", "/a/root")
    assert not path_within_shape("/a/roo", "/a/root")


def test_path_within_windows_case_insensitive():
    assert path_within_shape(
        "c:\\WORK\\Repo\\sub", "C:\\Work\\repo",
        platform_name="win32")
    assert not path_within_shape(
        "C:\\Work\\repo2", "C:\\Work\\repo",
        platform_name="win32")


def test_path_within_posix_case_sensitive():
    assert not path_within_shape("/A/Repo", "/a/repo")
    assert path_within_shape("/a/repo/x", "/a/repo")


def test_path_within_drive_mismatch():
    assert not path_within_shape(
        "D:\\repo", "C:\\repo", platform_name="win32")


def test_parse_list_input():
    assert parse_protected_roots(["/a", Path("/b"), "/a"]) == \
        ["/a", "/b"]


def test_parse_windows_path_objects_by_their_own_spelling():
    # Simulated win32 on any host: str(PureWindowsPath("/b"))
    # is "\\b" (root-relative, ambiguous drive), but the
    # Path object itself spells "/b" and must parse exactly
    # like the string form, not be silently dropped.
    assert str(PureWindowsPath("/b")) == "\\b"
    assert parse_protected_roots(
        ["/a", PureWindowsPath("/b"), "/a"]) == ["/a", "/b"]
    assert parse_protected_roots(
        [PureWindowsPath("C:\\Work\\Repo")]) == ["C:\\Work\\Repo"]
    assert path_within_shape(
        PureWindowsPath("/a/b/c"), PureWindowsPath("/a/b"))


def test_parse_too_many_roots_strict():
    many = ";".join(f"/r{i}" for i in range(100))
    with pytest.raises(ValueError):
        parse_protected_roots(many, strict=True)


# ---- B. default install root ---------------------------------------
def test_default_install_root_is_runtime_parent():
    root = default_install_root()
    assert root is not None
    assert (root / "friday" / "protected_roots.py").is_file()
    assert root == Path(__file__).resolve().parents[2]


def test_runner_protects_install_root_by_default():
    root = default_install_root()
    runner = TerminalRunner(root, environ={})
    assert root in runner.protected_roots
    assert runner.classify(
        ["git", "checkout", "main"]).level == "refused"
    assert runner.classify(
        ["git", "status", "--porcelain"]).level == "safe_read"


def test_runner_protects_install_subdir_by_default():
    root = default_install_root()
    runner = TerminalRunner(root / "friday", environ={})
    assert runner.classify(
        ["git", "reset", "--hard"]).level == "refused"


def test_install_root_run_approved_never_executes():
    calls = []

    def fake_popen(*a, **k):
        calls.append(a)
        raise AssertionError("must not execute")

    runner = TerminalRunner(
        default_install_root(), environ={},
        popen_factory=fake_popen)
    result = runner.run(["git", "clean", "-fdx"], approved=True)
    assert result.ok is False
    assert result.classification == "refused"
    assert calls == []


def test_collect_unions_install_profile_env_extra(tmp_path):
    prof = tmp_path / "prof"
    envr = tmp_path / "envr"
    extra = tmp_path / "extra"
    for p in (prof, envr, extra):
        p.mkdir()
    roots = collect_protected_roots(
        settings={SETTING_KEY: str(prof)},
        environ={"JARVIS_PROTECTED_ROOTS": str(envr)},
        extra=[extra])
    assert default_install_root() in roots
    assert prof.resolve() in roots
    assert envr.resolve() in roots
    assert extra.resolve() in roots


def test_collect_dedupes_symlink_root(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    roots = collect_protected_roots(
        settings={SETTING_KEY: f"{real};{link}"},
        environ={}, include_install=False)
    assert roots == [real.resolve()]


def test_symlink_into_protected_is_protected(tmp_path):
    real = tmp_path / "real"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert is_protected(link / "sub", [real])
    assert not is_protected(tmp_path / "real2", [real])


# ---- C. terminal lane extras ---------------------------------------
def test_git_dash_c_into_protected_refused(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    runner = TerminalRunner(
        tmp_path, environ={}, protected_roots=[prot])
    assert runner.classify(
        ["git", "-C", "canon", "checkout", "main"]
    ).level == "refused"
    assert runner.classify(
        ["git", "-C", "canon", "status"]).level == "safe_read"


def test_git_work_tree_protected_refused(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    runner = TerminalRunner(
        tmp_path, environ={}, protected_roots=[prot])
    assert runner.classify(
        ["git", f"--work-tree={prot}", "restore", "."]
    ).level == "refused"


def test_git_restore_pathspec_into_protected_refused(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    (prot / "f.txt").write_text("x", encoding="utf-8")
    runner = TerminalRunner(
        tmp_path, environ={}, protected_roots=[prot])
    assert runner.classify(
        ["git", "restore", "--", "canon/f.txt"]
    ).level == "refused"


def test_sibling_prefix_root_not_protected(tmp_path):
    prot = tmp_path / "root"
    sib = tmp_path / "root2"
    prot.mkdir()
    sib.mkdir()
    runner = TerminalRunner(
        sib, environ={}, protected_roots=[prot])
    assert runner.classify(
        ["git", "checkout", "main"]).level == "approval"


def test_terminal_mv_out_of_protected_refused(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    (prot / "f.txt").write_text("x", encoding="utf-8")
    runner = TerminalRunner(
        tmp_path, environ={}, protected_roots=[prot])
    assert runner.classify(
        ["mv", "canon/f.txt", "out.txt"]).level == "refused"
    result = runner.run(
        ["mv", "canon/f.txt", "out.txt"], approved=True)
    assert result.ok is False
    assert (prot / "f.txt").exists()


def test_terminal_cp_into_protected_refused_out_allowed(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    (prot / "f.txt").write_text("x", encoding="utf-8")
    (tmp_path / "g.txt").write_text("y", encoding="utf-8")
    runner = TerminalRunner(
        tmp_path, environ={}, protected_roots=[prot])
    assert runner.classify(
        ["cp", "g.txt", "canon/g.txt"]).level == "refused"
    # Copying OUT is a read of the protected tree: approval lane.
    assert runner.classify(
        ["cp", "canon/f.txt", "copy.txt"]).level == "approval"


def test_terminal_mkdir_touch_in_protected_refused(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    runner = TerminalRunner(
        tmp_path, environ={}, protected_roots=[prot])
    assert runner.classify(
        ["mkdir", "canon/new"]).level == "refused"
    assert runner.classify(
        ["touch", "canon/new.txt"]).level == "refused"
    assert runner.classify(
        ["mkdir", "elsewhere"]).level == "approval"


def test_windows_shape_runner_protected(tmp_path):
    # Pure-logic Windows shapes on a POSIX host: root spelling is
    # a Windows path, protection still judges case-insensitively.
    runner = TerminalRunner(
        tmp_path, environ={}, platform_name="win32",
        protected_roots=["C:\\Work\\Canon"])
    assert runner._in_protected("c:\\work\\canon\\sub")
    assert not runner._in_protected("C:\\Work\\Canon2")


# ---- D. profile setting / panel ------------------------------------
def _panel(tmp_path, settings=None):
    from friday.api.routes.panel import PanelState
    from friday.profile import Profile, ProfileStore
    profile = Profile(user_name="Asha Verma",
                      settings=dict(settings or {}))
    store = ProfileStore(tmp_path / "profiles")
    store.create(profile)
    return PanelState(profile=profile, store=store)


def test_registry_has_protected_roots_setting():
    from friday.profile.registry import core_registry
    reg = core_registry()
    assert reg.has(SETTING_KEY)
    assert reg.defaults()[SETTING_KEY] == ""
    resolved = reg.resolve({SETTING_KEY: "/b/;/a;/b"})
    assert resolved[SETTING_KEY] == "/b; /a"
    with pytest.raises(ValueError):
        reg.resolve({SETTING_KEY: "relative/path"})


def test_panel_update_canonicalises_and_live_applies(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    panel = _panel(tmp_path)
    # Panel terminal starts at profile dir; point its root at
    # tmp so the protected classification is observable, then
    # add the root through the settings lane only.
    panel.terminal.root = tmp_path.resolve()
    assert panel.terminal.classify(
        ["git", "-C", "canon", "checkout", "x"]
    ).level == "approval"
    view = panel.update_settings(
        {SETTING_KEY: f"{prot}/;{prot}"})
    assert view["values"][SETTING_KEY] == str(prot)
    assert prot.resolve() in panel.terminal.protected_roots
    assert panel.terminal.classify(
        ["git", "-C", "canon", "checkout", "x"]
    ).level == "refused"
    # Persisted + read back.
    loaded = panel.store.load(panel.profile.user_name)
    assert loaded.settings[SETTING_KEY] == str(prot)
    # Removal live-applies too (install root stays protected).
    panel.update_settings({SETTING_KEY: ""})
    assert prot.resolve() not in panel.terminal.protected_roots
    assert default_install_root() in \
        panel.terminal.protected_roots
    assert panel.terminal.classify(
        ["git", "-C", "canon", "checkout", "x"]
    ).level == "approval"


def test_panel_update_invalid_root_rejected_atomically(tmp_path):
    panel = _panel(tmp_path)
    panel.update_settings({SETTING_KEY: "/good/root"})
    with pytest.raises(ValueError):
        panel.update_settings(
            {SETTING_KEY: "relative/path",
             "voice.speed": 1.5})
    assert panel.profile.settings[SETTING_KEY] == "/good/root"
    assert panel.profile.settings.get("voice.speed") != 1.5


def test_panel_boot_terminal_has_profile_and_install_roots(
        tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    panel = _panel(tmp_path, settings={SETTING_KEY: str(prot)})
    assert prot.resolve() in panel.terminal.protected_roots
    assert default_install_root() in \
        panel.terminal.protected_roots


def test_panel_settings_view_flags_invalid_saved_root(tmp_path):
    panel = _panel(tmp_path,
                   settings={SETTING_KEY: "relative/path"})
    view = panel.settings_view()
    assert SETTING_KEY in view["invalid"]
    assert view["values"][SETTING_KEY] == ""


def test_panel_settings_view_secret_free(tmp_path):
    panel = _panel(
        tmp_path,
        settings={SETTING_KEY: "/home/x/api_key=sk-"
                  + "f" * 24})
    view = panel.settings_view()
    assert "sk-" not in str(view["values"][SETTING_KEY])


# ---- E. import / export / backup -----------------------------------
def _store_with_root(tmp_path, root_value):
    from friday.profile import Profile, ProfileStore
    store = ProfileStore(tmp_path / "src")
    profile = Profile(user_name="Exporter",
                      settings={SETTING_KEY: root_value})
    store.create(profile)
    return store


def test_export_includes_import_strips(tmp_path):
    store = _store_with_root(tmp_path, "/canon/root")
    dest = store.export_profile(
        "Exporter", tmp_path / "out.toml")
    assert "protected_roots" in dest.read_text(encoding="utf-8")
    from friday.profile import ProfileStore
    store2 = ProfileStore(tmp_path / "dst")
    imported = store2.import_profile(dest)
    assert SETTING_KEY not in (imported.settings or {})
    assert any("terminal" in s
               for s in imported.import_stripped)


@pytest.mark.parametrize("key", [
    "terminalProtectedRoots", "terminal_protected_roots",
    "terminal.protected.roots",
])
def test_import_strips_spelling_variants(tmp_path, key):
    from friday.profile import Profile, ProfileStore
    from friday.profile.store import dumps_toml
    profile = Profile(user_name="Variant",
                      settings={key: "/canon/root"})
    src = tmp_path / "in.toml"
    src.write_text(dumps_toml(profile.to_dict()),
                   encoding="utf-8")
    store = ProfileStore(tmp_path / "dst")
    imported = store.import_profile(src)
    assert key not in (imported.settings or {})


def test_import_strips_nested_terminal_table(tmp_path):
    from friday.profile import ProfileStore
    src = tmp_path / "in.toml"
    src.write_text(
        '[identity]\nuser_name = "Nested"\n'
        '[settings.terminal]\nprotected_roots = "/canon"\n',
        encoding="utf-8")
    store = ProfileStore(tmp_path / "dst")
    imported = store.import_profile(src)
    assert "terminal" not in (imported.settings or {})


def test_backup_includes_restore_strips(tmp_path):
    from friday.hardening.core import (
        backup_profile, restore_profile)
    store = _store_with_root(tmp_path, "/canon/root")
    folder = store.profile_dir("Exporter")
    archive = tmp_path / "backup.zip"
    backup_profile(folder, archive)
    with zipfile.ZipFile(archive) as zf:
        toml = zf.read("profile.toml").decode("utf-8")
    assert "protected_roots" in toml
    result = restore_profile(archive, tmp_path / "restored")
    restored = (tmp_path / "restored" / result["folder"]
                / "profile.toml").read_text(encoding="utf-8")
    assert "protected_roots" not in restored
    assert any("terminal" in s
               for s in result["stripped_authority"])


# ---- F. executor lane ----------------------------------------------
def test_executor_run_command_protected_refused(tmp_path):
    from friday.executor import ExecutionContext, GoalExecutor
    prot = tmp_path / "canon"
    prot.mkdir()
    executor = GoalExecutor(settings={SETTING_KEY: str(prot)})
    executor._dry_run = False
    ctx = ExecutionContext(goal="x")
    ctx.workspace = str(prot)
    out = executor._dispatch_run_command(
        "git checkout main", None, ctx)
    assert "refused" in out.lower()


def test_executor_run_command_read_still_runs(tmp_path):
    from friday.executor import ExecutionContext, GoalExecutor
    prot = tmp_path / "canon"
    prot.mkdir()
    executor = GoalExecutor(settings={SETTING_KEY: str(prot)})
    executor._dry_run = False
    ctx = ExecutionContext(goal="x")
    ctx.workspace = str(prot)
    out = executor._dispatch_run_command("echo hello", None, ctx)
    assert "hello" in out


def test_executor_file_tool_protected_delete_refused(tmp_path):
    from friday.executor import GoalExecutor
    prot = tmp_path / "canon"
    prot.mkdir()
    victim = prot / "f.txt"
    victim.write_text("x", encoding="utf-8")
    executor = GoalExecutor(settings={
        SETTING_KEY: str(prot),
        "files.workspace_roots": str(tmp_path),
        "files.output_dir": str(tmp_path / "out")})
    tool = executor._file_tool_for()
    result = tool.delete_file(str(victim), approved=True)
    assert result.is_success is False
    assert victim.exists()


def test_executor_settings_provider_live_roots(tmp_path):
    from friday.executor import ExecutionContext, GoalExecutor
    prot = tmp_path / "canon"
    prot.mkdir()
    live = {}
    executor = GoalExecutor(
        settings_provider=lambda: dict(live))
    executor._dry_run = False
    ctx = ExecutionContext(goal="x")
    ctx.workspace = str(prot)
    live[SETTING_KEY] = str(prot)
    out = executor._dispatch_run_command(
        "git reset --hard", None, ctx)
    assert "refused" in out.lower()


# ---- G. file lanes --------------------------------------------------
def test_mutate_delete_protected_confirmed_refused(tmp_path):
    from friday.human.file_mutation import (
        FileMutationError, mutate_file)
    prot = tmp_path / "canon"
    prot.mkdir()
    victim = prot / "f.txt"
    victim.write_text("x", encoding="utf-8")
    recycled = []
    with pytest.raises(FileMutationError):
        mutate_file("delete", str(victim), home=tmp_path,
                    confirmed=True,
                    recycle=lambda p: recycled.append(p),
                    protected_roots=[prot])
    assert victim.exists()
    assert recycled == []


def test_mutate_rename_move_out_and_in_refused(tmp_path):
    from friday.human.file_mutation import (
        FileMutationError, mutate_file)
    prot = tmp_path / "canon"
    prot.mkdir()
    inside = prot / "f.txt"
    inside.write_text("x", encoding="utf-8")
    outside = tmp_path / "g.txt"
    outside.write_text("y", encoding="utf-8")
    for op, src, dst in [
            ("rename", str(inside), str(prot / "h.txt")),
            ("move", str(inside), str(tmp_path / "h.txt")),
            ("move", str(outside), str(prot / "g.txt")),
            ("copy", str(outside), str(prot / "g.txt")),
            ("mkdir", "", str(prot / "newdir"))]:
        with pytest.raises(FileMutationError):
            mutate_file(op, src, dst, home=tmp_path,
                        protected_roots=[prot])
    assert inside.exists() and outside.exists()


def test_mutate_copy_out_of_protected_allowed(tmp_path):
    from friday.human.file_mutation import mutate_file
    prot = tmp_path / "canon"
    prot.mkdir()
    inside = prot / "f.txt"
    inside.write_text("x", encoding="utf-8")
    evidence = mutate_file(
        "copy", str(inside), str(tmp_path / "copy.txt"),
        home=tmp_path, protected_roots=[prot])
    assert "verified" in evidence
    assert (tmp_path / "copy.txt").exists()


def test_mutate_install_root_default_protected(tmp_path):
    # No explicit roots: install root + env still protect.
    # Source spelling is inside install but outside home, so
    # confinement alone would refuse; use home=install parent
    # shape via a fake: instead pin env-driven default.
    from friday.human.file_mutation import (
        FileMutationError, mutate_file)
    prot = tmp_path / "canon"
    prot.mkdir()
    victim = prot / "f.txt"
    victim.write_text("x", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("JARVIS_PROTECTED_ROOTS", str(prot))
        with pytest.raises(FileMutationError):
            mutate_file("delete", str(victim), home=tmp_path,
                        confirmed=True,
                        recycle=lambda p: None)
    assert victim.exists()


def test_file_tool_write_lanes_protected(tmp_path):
    from friday.actions.file_tool import FileTool
    prot = tmp_path / "canon"
    prot.mkdir()
    existing = prot / "f.txt"
    existing.write_text("orig", encoding="utf-8")
    tool = FileTool(output_dir=tmp_path / "out",
                    allowed_roots=[tmp_path],
                    protected_roots=[prot])
    assert tool.read_file(str(existing)).is_success is True
    assert tool.delete_file(
        str(existing), approved=True).is_success is False
    assert tool.create_file(
        str(existing), "new", approved=True).is_success is False
    assert tool.create_file(
        str(prot / "new.txt"), "new").is_success is False
    assert tool.append_file(
        str(existing), "more").is_success is False
    assert existing.read_text(encoding="utf-8") == "orig"
    assert not (prot / "new.txt").exists()
    # Neighbour outside protected still works.
    assert tool.create_file(
        str(tmp_path / "ok.txt"), "ok").is_success is True


def test_file_tool_install_root_default(tmp_path):
    from friday.actions.file_tool import FileTool
    root = default_install_root()
    tool = FileTool(output_dir=tmp_path / "out",
                    allowed_roots=[root])
    result = tool.delete_file(
        str(root / "no-such-file-crazy119.txt"), approved=True)
    assert result.is_success is False
    assert "protected" in (result.error or "").lower()


def test_bulk_rename_apply_protected_refused(tmp_path):
    from friday.human import file_ops
    prot = tmp_path / "canon"
    prot.mkdir()
    (prot / "a.txt").write_text("x", encoding="utf-8")
    plan = file_ops.preview_bulk_rename(
        str(prot), home=tmp_path, prefix="z-")
    with pytest.raises(file_ops.FileOpsError):
        file_ops.apply_bulk_rename(
            plan, confirmed=True, protected_roots=[prot])
    assert (prot / "a.txt").exists()


def test_empty_cleanup_protected_refused(tmp_path):
    from friday.human import file_ops
    prot = tmp_path / "canon"
    (prot / "empty").mkdir(parents=True)
    plan = file_ops.preview_empty_folders(
        str(prot), home=tmp_path)
    with pytest.raises(file_ops.FileOpsError):
        file_ops.apply_empty_cleanup(
            plan, confirmed=True,
            recycle=lambda p: None, protected_roots=[prot])
    assert (prot / "empty").exists()


def test_extract_into_protected_refused(tmp_path):
    from friday.human import file_ops
    prot = tmp_path / "canon"
    prot.mkdir()
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("x.txt", "hi")
    with pytest.raises(file_ops.FileOpsError):
        file_ops.extract_archive(
            str(archive), str(prot / "out"), home=tmp_path,
            protected_roots=[prot])
    assert not (prot / "out").exists()


def test_terminal_archive_into_protected_refused(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    runner = TerminalRunner(
        tmp_path, environ={}, protected_roots=[prot])
    assert runner.classify(
        ["unzip", "a.zip", "-d", "canon"]).level == "refused"
    assert runner.classify(
        ["tar", "-xf", "a.tar", "-C", "canon"]
    ).level == "refused"
    assert runner.classify(
        ["robocopy", "src", "canon"]).level == "refused"
    assert runner.classify(
        ["unzip", "a.zip", "-d", "elsewhere"]
    ).level == "approval"


def test_git_at_ancestor_of_protected_refused(tmp_path):
    prot = tmp_path / "canon"
    prot.mkdir()
    runner = TerminalRunner(
        tmp_path, environ={}, protected_roots=[prot])
    # Destructive git in the parent tree can discard the
    # protected folder inside it.
    assert runner.classify(
        ["git", "checkout", "--", "."]).level == "refused"
    # Aiming at an unrelated sibling repo stays approval.
    sib = tmp_path / "sib"
    sib.mkdir()
    assert runner.classify(
        ["git", "-C", "sib", "checkout", "main"]
    ).level == "approval"


def test_surface_settings_roots_reach_file_mutate(tmp_path,
                                                  monkeypatch):
    from friday.human.surfaces import DesktopSurface
    prot = tmp_path / "canon"
    prot.mkdir()
    victim = prot / "f.txt"
    victim.write_text("x", encoding="utf-8")
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._vision_loop = None
    surface._ocr_fallback = object()
    surface.apply_settings(
        {SETTING_KEY: str(prot),
         "perception.ocr_fallback": False})
    assert prot.resolve() in surface._protected_roots
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(Exception):
        surface.file_mutate(
            "delete", str(victim), "", confirmed=True)
    assert victim.exists()
