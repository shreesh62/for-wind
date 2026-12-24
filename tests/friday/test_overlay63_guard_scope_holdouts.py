"""Overlay63/65: guard scope + no runtime DB shipped.

Overlay62 PC failure: the encoding guard scanned every pc_*.py in
the install root, including legacy one-off artifacts that are not
product code. It must scan shipped code only. Separately, overlay60
accidentally committed a runtime router.db, which then shipped in
every overlay zip and overwrote the PC's quota DB on apply.

Overlay64 PC failure: these tests treated the ambient git index of
the install root as the shipped manifest. On an installed copy the
index is whatever legacy checkout the overlay was applied over (it
still tracks legacy root scripts and runtime stores such as a
memory chroma.sqlite3), while the shipped code lives in the
working tree. Shipped scope is therefore defined by what we ship
-- the SHIPPED_ROOT registry plus the latest overlay manifest --
never by the install root's git index. Git-index assertions apply
only in a clean source checkout, where the index actually
describes this tree; the staging generator separately refuses to
ship an unregistered root .py or any runtime artifact.
"""
import json
import subprocess
from pathlib import Path

from tests.friday.test_overlay62_encoding_holdouts import (
    ROOT, SHIPPED_ROOT, _py_files)

_RUNTIME_DB_SUFFIXES = (".db", ".db-wal", ".db-shm", ".db-journal",
                        ".sqlite", ".sqlite3")
_GITIGNORE_PATTERNS = ("*.db", "*.db-wal", "*.db-shm", "*.sqlite3")


def _git(root, *args):
    try:
        out = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def _index_describes_tree(root):
    """True only in a clean source checkout.

    An overlay install modifies tracked legacy files in place, so
    the index no longer describes the shipped tree and must not be
    read as a manifest. Untracked install-root artifacts do not
    dirty the index for this purpose.
    """
    status = _git(root, "status", "--porcelain",
                  "--untracked-files=no")
    return status is not None and not status.strip()


def _latest_manifest_files(root):
    """File list of the newest overlay manifest in the root.

    Older manifests accumulate in an install root; only the newest
    describes the current overlay. Returns None when no overlay
    manifest is present (plain source checkout).
    """
    candidates = list(root.glob("text20-integrated*-overlay-"
                                "manifest.json"))
    plain = root / "manifest.json"
    if plain.exists():
        candidates.append(plain)
    best = None
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            files = data["files"]
            if not isinstance(files, dict):
                continue
        except (OSError, ValueError, KeyError, TypeError):
            continue
        stamp = path.stat().st_mtime
        if best is None or stamp >= best[0]:
            best = (stamp, sorted(files))
    return best[1] if best else None


def shipped_root_violations(root=ROOT):
    bad = []
    scanned = {p.name for p in _py_files(root)
               if p.parent == root}
    for name in sorted(SHIPPED_ROOT):
        if not (root / name).exists():
            bad.append(f"registered shipped root missing: {name}")
        elif name not in scanned:
            bad.append(f"registered shipped root not scanned: {name}")
    manifest = _latest_manifest_files(root)
    if manifest is not None:
        for name in manifest:
            if "/" not in name and name.endswith(".py") \
                    and name not in SHIPPED_ROOT:
                bad.append(
                    f"shipped root .py not in registry: {name}")
    if _index_describes_tree(root):
        tracked = _git(root, "ls-files", "*.py")
        if tracked is not None:
            tracked_root = {n for n in tracked.splitlines()
                            if "/" not in n}
            if tracked_root != SHIPPED_ROOT:
                bad.append(
                    "registry stale vs clean checkout: "
                    f"tracked={sorted(tracked_root)} "
                    f"registry={sorted(SHIPPED_ROOT)}")
    return bad


def runtime_db_violations(root=ROOT):
    bad = []
    manifest = _latest_manifest_files(root)
    if manifest is not None:
        bad.extend(f"runtime DB shipped in overlay: {name}"
                   for name in manifest
                   if name.endswith(_RUNTIME_DB_SUFFIXES))
    if _index_describes_tree(root):
        tracked = _git(root, "ls-files")
        if tracked is not None:
            bad.extend(f"runtime DB tracked: {name}"
                       for name in tracked.splitlines()
                       if name.endswith(_RUNTIME_DB_SUFFIXES))
    ignore_path = root / ".gitignore"
    ignore = (ignore_path.read_text(encoding="utf-8")
              if ignore_path.exists() else "")
    for pat in _GITIGNORE_PATTERNS:
        if pat not in ignore:
            bad.append(f".gitignore missing pattern: {pat}")
    return bad


def test_guard_ignores_legacy_root_artifacts(tmp_path):
    for base in ("friday", "jarvis", "tests", "scripts"):
        (tmp_path / base).mkdir()
    (tmp_path / "pc_legacy_oneoff.py").write_text(
        "import subprocess\nsubprocess.run(['x'], text=True)\n",
        encoding="utf-8")
    (tmp_path / "pc_text20_tasks.py").write_text("x = 1\n",
                                                 encoding="utf-8")
    names = {p.name for p in _py_files(tmp_path)}
    assert "pc_legacy_oneoff.py" not in names
    assert "pc_text20_tasks.py" in names


def test_shipped_root_registry_matches_shipped_scope():
    assert shipped_root_violations() == []


# Note: a runtime router.db may legitimately exist in an install
# root; the rule is only that it is never shipped, and never
# tracked in a clean source checkout.
def test_no_runtime_db_shipped():
    assert runtime_db_violations() == []
