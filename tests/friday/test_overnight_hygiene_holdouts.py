"""Overnight hygiene holdouts (2026-12-24, VM-only).

General guards, not test-specific behaviour: a duplicated
module-level test name silently shadows the earlier test so it
never runs; a benchmark script must import cleanly without
running; build artefacts and the local agent mailbox must stay
out of git; NOTICE must name every locked package.
"""
import ast
import collections
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_no_duplicate_module_level_test_names_anywhere():
    dupes = []
    for path in sorted((ROOT / "tests").rglob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = [n.name for n in tree.body
                 if isinstance(n, (ast.FunctionDef,
                                   ast.AsyncFunctionDef))
                 and n.name.startswith("test_")]
        for name, count in collections.Counter(names).items():
            if count > 1:
                dupes.append(f"{path.relative_to(ROOT)}:{name}x{count}")
    assert dupes == [], f"shadowed tests never run: {dupes}"


def test_resource_benchmark_imports_without_running():
    spec = importlib.util.spec_from_file_location(
        "resource_benchmark_hygiene",
        ROOT / "scripts" / "resource_benchmark.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # The name main() uses must resolve at import time.
    assert module.ProgressTracker is not None
    assert callable(module.main)


def test_gitignore_covers_build_artefacts_and_mailbox():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    for entry in ("shell/src-tauri/target/", "Jarvis-Setup.exe",
                  ".muse-codex/", ".ruff_cache/", "latest.json"):
        assert entry in ignore, f".gitignore missing {entry}"


def test_notice_names_locked_dev_chain_packages():
    notice = (ROOT / "NOTICE.md").read_text(
        encoding="utf-8").lower()
    for name in ("blinker", "pluggy"):
        assert name in notice, f"NOTICE.md missing {name}"


def test_identical_screenshots_are_labelled_not_evidence():
    import hashlib
    shots = ROOT / "docs" / "validation" / "smoke_screenshots"
    hashes = [hashlib.md5(p.read_bytes()).hexdigest()
              for p in sorted(shots.glob("[1-5]_*.png"))]
    if len(set(hashes)) < len(hashes):
        doc = (ROOT / "docs" / "validation"
               / "CRAZY_SMOKE_TEST.md").read_text(encoding="utf-8")
        assert "byte-identical" in doc
        assert "not visual" in doc
