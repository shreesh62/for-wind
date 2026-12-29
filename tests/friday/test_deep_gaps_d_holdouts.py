"""Deep-gaps lane D speed holdouts (2026-12-28).

Before/after on this VM, same bench (300 elements, limit 5):
candidates fresh secret-suspect labels 30.1ms -> 4.9ms,
candidates warm 3.2ms -> 1.4ms, snapshot construction
3.6ms -> 0.5ms, find exact-last 0.33ms -> 0.06ms,
broadcast hung-client await 2002ms -> scheduled (response
unblocked; client still dropped at the 1s timeout),
store x20 loop 13.5ms -> store_many 2.1ms, consequential
scan x2 on one 5k paste 33.5ms -> 17.9ms (exact-repeat
memo; a windowed scan was rejected as unsafe).

These tests pin semantics, not wall time: candidate order/
scores, snapshot sanitisation of mutated/corrupt elements,
homoglyph refusal, broadcast drop, batch durability, and
consequential equivalence on long pastes (head/middle/tail
instructions, short commands unchanged).
"""
from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace as NS

os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")


def _obs(n=300, suspect=False):
    from friday.human.perception import Element, Observation
    els = [Element(
        ref=f"e{i}", role="button",
        name=(f"Send account item {i:03d} settings" if suspect
              else f"Send item {i:03d} details"),
        bounds=(i % 20 * 10, i // 20 * 10, 80, 20),
        attrs={"selector": f"#b{i}"}) for i in range(n)]
    return Observation(surface="browser", elements=tuple(els))


# ----------------------------------------------------- candidates
def test_candidates_top_limit_order_and_scores():
    obs = _obs(suspect=True)
    got = obs.candidates("send", limit=5)
    assert [c["label"] for c in got] == [
        f"Send account item {i:03d} settings"
        for i in range(5)]
    # Scope-widened ("account") caps prefix 0.9 at 0.6.
    assert [c["score"] for c in got] == [0.6] * 5
    assert got[0]["bounds"] == [0.0, 0.0, 80.0, 20.0]


def test_candidates_duplicate_labels_bounds_order():
    from friday.human.perception import Element, Observation
    els = [Element(ref=f"e{i}", role="button", name="Delete",
                   bounds=(x, y, 80, 20))
           for i, (x, y) in enumerate(
               [(50, 100), (10, 100), (0, 10), (90, 10)])]
    obs = Observation(surface="browser", elements=tuple(els))
    got = obs.candidates("delete", limit=3)
    assert [c["bounds"][:2] for c in got] == [
        [0.0, 10.0], [90.0, 10.0], [10.0, 100.0]]


def test_candidates_secret_label_still_redacted():
    from friday.human.perception import Element, Observation
    els = [Element(ref="e1", role="button",
                   name="Send token sk-abcdefgh12345678 now")]
    obs = Observation(surface="browser", elements=tuple(els))
    got = obs.candidates("send", limit=5)
    assert got and "sk-abcdefgh" not in got[0]["label"]


# ------------------------------------------------------- snapshot
def test_snapshot_trusted_copy_scopes_refs():
    obs = _obs(10)
    assert all(e.ref.startswith(f"@{obs.snap_id}:")
               for e in obs.elements)
    assert obs.resolve_ref(obs.elements[3].ref).name == \
        "Send item 003 details"
    # Clone attrs are a copy, not an alias of the original.
    obs.elements[0].attrs["x"] = "1"
    assert "x" not in obs.elements[1].attrs


def test_snapshot_mutated_element_resanitised():
    from friday.human.perception import Element, Observation
    e = Element(ref="x", name="Save",
                attrs={"selector": "#s"})
    e.attrs["hidden"] = True  # in-place mutation post-create
    obs = Observation(surface="browser", elements=(e,))
    assert obs.elements[0].enabled is False


def test_snapshot_corrupt_element_resanitised():
    from friday.human.perception import Element, Observation
    e = Element(ref="y", name="Save",
                attrs={"selector": "#s"})
    object.__setattr__(e, "enabled", "false")
    object.__setattr__(e, "attrs", "corrupt")
    object.__setattr__(e, "bounds", ("x", None, [], {}))
    obs = Observation(surface="browser", elements=(e,))
    assert obs.elements[0].enabled is False
    assert obs.elements[0].attrs == {}
    assert obs.elements[0].bounds is None


def test_snapshot_secret_attr_mutation_dropped():
    from friday.human.perception import Element, Observation
    e = Element(ref="z", name="Save", attrs={})
    e.attrs["password"] = "hunter2"
    obs = Observation(surface="browser", elements=(e,))
    assert "password" not in obs.elements[0].attrs


# ----------------------------------------------------------- find
def test_find_exact_and_homoglyph_refusal():
    obs = _obs(50)
    assert obs.find("Send item 049 details") is not None
    from friday.human.perception import Element, Observation
    twin = Observation(surface="browser", elements=(
        Element(ref="a", name="Send"),
        Element(ref="b", name="S\u0435nd")))  # Cyrillic e
    try:
        twin.find("Send")
    except LookupError:
        pass
    else:
        raise AssertionError("homoglyph twin must refuse")


def test_find_scope_widened_still_refused():
    from friday.human.perception import Element, Observation
    obs = Observation(surface="browser", elements=(
        Element(ref="a", name="Delete account"),))
    try:
        obs.find("Delete")
    except LookupError:
        pass
    else:
        raise AssertionError("scope-widened must refuse")


# ------------------------------------------------------- warmup
def test_warmup_covers_operator_planner():
    from friday import warmup
    assert warmup._OPERATOR_SHAPES
    outcome = warmup.warm_deterministic_lanes(
        sleep=lambda s: None)
    assert outcome["state"] == "done", outcome


# ----------------------------------------------------- broadcast
def test_schedule_broadcast_unblocks_and_drops_hung():
    from friday.api.routes.commands import _schedule_broadcast

    class Hung:
        async def send_json(self, message):
            await asyncio.sleep(30)

    class Fast:
        def __init__(self):
            self.got = []

        async def send_json(self, message):
            self.got.append(message)

    async def main():
        fast, hung = Fast(), Hung()
        ctx = NS(ws_clients=[hung, fast])
        task = _schedule_broadcast(
            ctx, {"type": "x"}, timeout=0.2)
        assert task is not None and not task.done()
        await asyncio.wait_for(task, timeout=5)
        return ctx, fast

    ctx, fast = asyncio.run(main())
    assert fast.got == [{"type": "x"}]
    assert len(ctx.ws_clients) == 1  # hung dropped


def test_broadcast_corrupt_registry_untouched():
    from friday.api.routes.commands import _broadcast
    ctx = NS(ws_clients=12345)
    assert asyncio.run(_broadcast(ctx, {"type": "x"})) is None
    assert ctx.ws_clients == 12345


# -------------------------------------------------------- parser
def test_consequential_long_paste_equivalence():
    from friday.conversation.parser import (
        _consequential_search, _consequential_search_uncached,
        parse)
    filler = "lorem ipsum dolor sit amet " * 200  # >4000
    cases = [
        filler,  # no instruction
        "delete the file report.txt " + filler,  # head
        filler[:2700] + " delete the file report.txt "
        + filler[2700:],  # middle: window scan would miss
        filler + " delete the file report.txt",  # tail
        "please karo " * 600,
        "the quick brown fox jumps over the lazy dog " * 120,
    ]
    for text in cases:
        low = text.lower()
        assert bool(_consequential_search(low)) == \
            bool(_consequential_search_uncached(low))
        # Repeat probe (memo path) agrees too.
        assert bool(_consequential_search(low)) == \
            bool(_consequential_search_uncached(low))
    assert parse(cases[2]).consequential is True
    assert parse(cases[0]).consequential is False


def test_consequential_short_semantics_unchanged():
    from friday.conversation.parser import parse
    assert parse("send email to bob").consequential is True
    assert parse("open chrome").consequential is False
    assert parse("delete the file report.txt").consequential \
        is True


# --------------------------------------------------------- store
def test_store_many_one_save_durable(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    path = str(tmp_path / "m.json")
    store = JSONFileStore(path)
    entries = [MemoryEntry(tier=MemoryTier.WORKING,
                           content=f"entry {i} browser")
               for i in range(20)]
    ids = store.store_many(entries)
    assert len(ids) == 20 and all(ids)
    # Durable immediately: a fresh instance sees every row.
    assert JSONFileStore(path).count() == 20
    assert [e.entry_id for e in entries] == ids


def test_store_many_last_wins_and_rollback(tmp_path):
    from friday.memory.interfaces import MemoryEntry, MemoryTier
    from friday.memory.stores import JSONFileStore
    path = str(tmp_path / "m.json")
    store = JSONFileStore(path)
    store.store_many([
        MemoryEntry(tier=MemoryTier.WORKING, content="old",
                    entry_id="k1"),
        MemoryEntry(tier=MemoryTier.WORKING, content="new",
                    entry_id="k1")])
    assert store.count() == 1
    assert store.get_by_id("k1").content == "new"
    # A bad row refuses the whole batch before mutation.
    try:
        store.store_many([
            MemoryEntry(tier=MemoryTier.WORKING,
                        content="fine"),
            MemoryEntry(tier=MemoryTier.WORKING,
                        content="x" * 20001)])
    except ValueError:
        pass
    else:
        raise AssertionError("oversized row must refuse")
    assert store.count() == 1
    assert JSONFileStore(path).count() == 1
