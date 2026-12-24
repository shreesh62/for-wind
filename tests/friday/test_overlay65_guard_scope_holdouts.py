"""Overlay65: guard scope under a legacy desktop git index.

Overlay64 PC failure: the install root's git index is the legacy
checkout the overlay was applied over -- it tracks legacy root
scripts and a runtime jarvis_memory/chroma.sqlite3 -- while the
shipped code is the overlaid working tree. The guard tests must
judge shipped scope (registry + latest overlay manifest), not
that legacy index, without weakening the clean-checkout checks.
"""
import json
import shutil
import subprocess

import pytest

from tests.friday.test_overlay62_encoding_holdouts import (
    SHIPPED_ROOT, _py_files)
from tests.friday.test_overlay63_guard_scope_holdouts import (
    runtime_db_violations, shipped_root_violations)

pytestmark = pytest.mark.skipif(shutil.which("git") is None,
                                reason="git not available")

_GITIGNORE = "*.db\n*.db-wal\n*.db-shm\n*.sqlite\n*.sqlite3\n"


def _git(root, *args):
    subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@example.com",
         "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60)


def _write(root, rel, text="x = 1\n"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _skeleton(root):
    for base in ("friday", "jarvis", "tests", "scripts"):
        (root / base).mkdir(exist_ok=True)
    for name in SHIPPED_ROOT:
        _write(root, name)
    _write(root, ".gitignore", _GITIGNORE)


def _manifest(root, files, name="manifest.json"):
    _write(root, name, json.dumps(
        {"files": {rel: {"sha256": "0" * 64, "bytes": 1}
                   for rel in files}}))


def test_legacy_desktop_git_index_is_not_shipped_scope(tmp_path):
    # Legacy checkout: root scripts + tracked runtime memory DB.
    _skeleton(tmp_path)
    _write(tmp_path, "legacy_tool.py")
    _write(tmp_path, "pc_old_oneoff.py",
           "import subprocess\nsubprocess.run(['x'], text=True)\n")
    _write(tmp_path, "jarvis_memory/chroma.sqlite3", "sqlite")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A", "-f")
    _git(tmp_path, "commit", "-qm", "legacy")
    # Overlay applied over it: tracked files modified in place,
    # shipped manifest present, runtime DB still on disk.
    _write(tmp_path, "legacy_tool.py", "x = 2  # overlaid\n")
    _write(tmp_path, "router.db", "sqlite")
    _manifest(tmp_path, [".gitignore", "pc_text20_tasks.py",
                         "friday/example.py"])
    assert shipped_root_violations(tmp_path) == []
    assert runtime_db_violations(tmp_path) == []
    scanned = {p.name for p in _py_files(tmp_path)
               if p.parent == tmp_path}
    assert scanned == SHIPPED_ROOT


def test_clean_checkout_index_still_enforced(tmp_path):
    _skeleton(tmp_path)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "clean")
    assert shipped_root_violations(tmp_path) == []
    assert runtime_db_violations(tmp_path) == []
    # A new tracked root script in a clean checkout is shipped
    # code escaping the registry: still caught.
    _write(tmp_path, "new_entrypoint.py")
    _git(tmp_path, "add", "new_entrypoint.py")
    _git(tmp_path, "commit", "-qm", "add root")
    assert any("new_entrypoint.py" in v
               for v in shipped_root_violations(tmp_path))
    # Same for a tracked runtime DB.
    _write(tmp_path, "quota.db", "sqlite")
    _git(tmp_path, "add", "-f", "quota.db")
    _git(tmp_path, "commit", "-qm", "add db")
    assert any("quota.db" in v
               for v in runtime_db_violations(tmp_path))


def test_manifest_violations_caught_in_legacy_tree(tmp_path):
    _skeleton(tmp_path)
    _manifest(tmp_path, ["unregistered_root.py", "router.db",
                         "friday_data/state.sqlite3",
                         "pc_text20_tasks.py"])
    assert any("unregistered_root.py" in v
               for v in shipped_root_violations(tmp_path))
    db_bad = runtime_db_violations(tmp_path)
    assert any("router.db" in v for v in db_bad)
    assert any("state.sqlite3" in v for v in db_bad)


def test_newest_manifest_wins_over_stale_ones(tmp_path):
    _skeleton(tmp_path)
    stale = _write(tmp_path,
                   "text20-integrated1-overlay-manifest.json",
                   json.dumps({"files": {"router.db": {}}}))
    _manifest(tmp_path, ["pc_text20_tasks.py"],
              name="text20-integrated2-overlay-manifest.json")
    import os
    os.utime(stale, (1_000_000, 1_000_000))
    assert runtime_db_violations(tmp_path) == []
    assert shipped_root_violations(tmp_path) == []


def test_no_git_install_and_missing_registry_file(tmp_path):
    _skeleton(tmp_path)
    _manifest(tmp_path, ["main.py", "friday/example.py"])
    assert shipped_root_violations(tmp_path) == []
    assert runtime_db_violations(tmp_path) == []
    (tmp_path / "main.py").unlink()
    assert any("main.py" in v
               for v in shipped_root_violations(tmp_path))
    (tmp_path / ".gitignore").write_text("", encoding="utf-8")
    assert runtime_db_violations(tmp_path)
