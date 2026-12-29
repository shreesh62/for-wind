"""Reconcile suite31 vs run38: memory import timeout.

Suite31 bounded the memory-brain import POST (120s) so a hung
import cannot wedge its busy guard forever.  Run38's rule was
that writes stay unbounded, because a client-side abort leaves
the server outcome unknown and invites a duplicate retry.

Both hold for this one write only because import is
server-side idempotent: items dedupe by digest, core blocks
never overwrite (identical = duplicate, different = refused),
graph edges/entities/episodes dedupe, brain edges replace the
same (a, b, relation) weight.  So the import keeps its bound,
the timeout UI says outcome unknown (never "not imported"),
and retrying the same file is safe.  Ordinary writes and long
actions remain unbounded.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
ROOT = Path(__file__).resolve().parents[2]
HTML = (ROOT / "friday/ui/panel.html").read_text(encoding="utf-8")
SCRIPT = HTML.split("<script>", 1)[1].split("</script>", 1)[0]
NOW = 1_800_000_000.0


def _call(path: str) -> str:
    i = SCRIPT.index(f'api("{path}"')
    return SCRIPT[i:i + 220]


def test_memory_export_and_import_fetches_are_bounded():
    export = _call("/api/panel/memory-brain/export")
    m = re.search(r"timeoutMs:\s*(\d+)", export)
    assert m and 1000 <= int(m.group(1)) <= 300000
    imp = _call("/api/panel/memory-brain/import")
    assert 'method: "POST"' in imp
    m = re.search(r"timeoutMs:\s*(\d+)", imp)
    assert m and int(m.group(1)) == 120000


def test_every_timeoutms_is_a_sane_bound():
    values = [int(v) for v in re.findall(r"timeoutMs:\s*(\d+)",
                                         SCRIPT)]
    assert values and all(1000 <= v <= 300000 for v in values)
    # 29 = run38's 28 audited read/poll sites + suite31 import.
    assert len(values) == 29


def test_import_timeout_ui_is_outcome_unknown_safe_retry():
    handler = SCRIPT.split('$("memoryImport").onclick', 1)[1]
    handler = handler.split("let sending", 1)[0]
    assert 'e.code === "timeout"' in handler
    assert "outcome unknown" in handler
    assert "may still finish on the server" in handler
    assert "Retrying the" in handler
    assert "counted as a duplicate, not imported twice" in handler
    # The timeout branch must not claim nothing was imported;
    # that wording stays only for definite failures.
    timeout_branch = handler.split('e.code === "timeout"', 1)[1]
    timeout_branch = timeout_branch.split("} else {", 1)[0]
    assert "Memory not imported" not in timeout_branch
    assert "import failed" not in timeout_branch


def test_concurrent_reimport_same_snapshot_is_idempotent(tmp_path):
    """Retry racing a still-running import (the timeout case)
    converges to exactly one copy of everything."""
    from friday.memory_brain.core import MemoryBrain

    src = MemoryBrain(tmp_path / "src", clock=lambda: NOW)
    for i in range(40):
        src.remember(
            f"Person{i} keeps notebook item {i}",
            tier="people", domain="friends",
            subject=f"Person{i}", predicate="keeps",
            person_id=f"p{i}", explicit=True)
    src.apply_core_block("human", "Prefers concise answers",
                         approved=True)
    snap = src.export_items()

    dst = MemoryBrain(tmp_path / "dst", clock=lambda: NOW)
    outs, errs = [], []

    def run():
        try:
            outs.append(dst.import_items(snap))
        except Exception as exc:  # noqa: BLE001 - asserted below
            errs.append(repr(exc))

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errs
    # Every item accounted for exactly once across the racers:
    # imported by one, duplicate for the rest, never doubled.
    assert sum(o["imported"] for o in outs) == 40
    assert sum(o["duplicate"] for o in outs) == 40 * 3
    assert sum(o["core_blocks"]["imported"] for o in outs) == 1
    with dst._lock:
        items = dst._conn.execute(
            "SELECT count(*) FROM brain_items "
            "WHERE status='active'").fetchone()[0]
        edges = dst._conn.execute(
            "SELECT count(*) FROM graph_edges").fetchone()[0]
        core = dst._conn.execute(
            "SELECT count(*) FROM core_blocks").fetchone()[0]
    assert (items, edges, core) == (40, 40, 1)
    # And a later sequential retry is pure duplicates.
    again = dst.import_items(snap)
    assert again["imported"] == 0 and again["duplicate"] == 40
    assert again["core_blocks"]["duplicate"] == 1
    assert again["graph"]["edges_duplicate"] == 40
