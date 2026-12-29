"""Core20 holdouts: memory embedder/reranker wiring hardening.

A broken reranker must never duplicate, lose, or silently
reorder recall; a broken embedder must never store a poison
vector under the real model's name. Unseen names/values
throughout; RRF order captured live as the baseline oracle.
"""
from __future__ import annotations

import json
import math
import os

import pytest

os.environ.setdefault("FRIDAY_DRY_RUN", "1")

from friday.memory_brain.core import (  # noqa: E402
    MAX_EMBEDDING_DIM, RERANK_HEAD_CAP, MemoryBrain,
    embed as hashing_embed)


def _seed(brain, count):
    for i in range(count):
        out = brain.remember(f"zorblax note {i} wibble{i}")
        assert out["status"] == "active", out
    baseline = brain.recall("zorblax", limit=200)["items"]
    assert len(baseline) == count
    return baseline


class _Reranker:
    def __init__(self, order, name="zorblax-rerank-9"):
        self.name = name
        self._order = order
        self.calls = []

    def rerank(self, query, texts):
        self.calls.append((query, list(texts)))
        if isinstance(self._order, Exception):
            raise self._order
        return self._order(texts) if callable(self._order) \
            else self._order


# ---------------------------------------------------------- attach/status
def test_attach_detach_and_status_schema(tmp_path):
    brain = MemoryBrain(tmp_path)
    view = brain.status_view()
    # Pinned schema: errors always present ("" when none),
    # embedder key back-compatible, reranker honestly None.
    assert view["embedder"] == "hashing-v1-fallback"
    assert view["reranker"] is None
    assert view["last_error"] == ""
    assert view["last_recall_error"] == ""

    class ZorblaxEmbedder:
        name = "zorblax-embed-9"

        def embed(self, text):
            return [1.0, 0.0]

    assert brain.attach_embedder(ZorblaxEmbedder()) == {
        "embedder": "zorblax-embed-9"}
    assert brain.status_view()["embedder"] == "zorblax-embed-9"
    assert brain.attach_embedder(None) == {
        "embedder": "hashing-v1-fallback"}
    assert brain.status_view()["embedder"] == \
        "hashing-v1-fallback"

    reranker = _Reranker(lambda texts: list(
        reversed(range(len(texts)))))
    assert brain.attach_reranker(reranker) == {
        "reranker": "zorblax-rerank-9"}
    assert brain.status_view()["reranker"] == "zorblax-rerank-9"
    _seed(brain, 3)
    assert brain.attach_reranker(None) == {"reranker": None}
    assert brain.status_view()["reranker"] is None
    calls_before = len(reranker.calls)
    items = brain.recall("zorblax")["items"]
    assert items
    assert len(reranker.calls) == calls_before  # detached: unused
    assert all("reranker" not in i["explain"] for i in items)


def test_constructor_adapters_and_unnamed_honesty(tmp_path):
    class NamelessEmbedder:
        def embed(self, text):
            return [0.0, 2.0]

    class NamelessReranker:
        def rerank(self, query, texts):
            return list(range(len(texts)))

    brain = MemoryBrain(tmp_path, embedder=NamelessEmbedder(),
                        reranker=NamelessReranker())
    view = brain.status_view()
    # No invented model names for unnamed adapters.
    assert view["embedder"] == "NamelessEmbedder"
    assert view["reranker"] == "NamelessReranker"
    _seed(brain, 2)
    items = brain.recall("zorblax")["items"]
    assert items[0]["explain"]["reranker"] == "NamelessReranker"


# ---------------------------------------------------------- rerank order
def test_good_reranker_reorders_and_explains(tmp_path):
    brain = MemoryBrain(tmp_path)
    baseline = _seed(brain, 5)
    brain.attach_reranker(_Reranker(
        lambda texts: list(reversed(range(len(texts))))))
    items = brain.recall("zorblax", limit=200)["items"]
    assert [i["id"] for i in items] == \
        [i["id"] for i in reversed(baseline)]
    assert all(i["explain"]["reranker"] == "zorblax-rerank-9"
               for i in items)
    assert brain.last_recall_error == ""


def test_partial_reranker_missing_appended_rrf(tmp_path):
    brain = MemoryBrain(tmp_path)
    baseline = _seed(brain, 4)
    brain.attach_reranker(_Reranker([2, 0]))
    items = brain.recall("zorblax", limit=200)["items"]
    assert [i["id"] for i in items] == [
        baseline[2]["id"], baseline[0]["id"],
        baseline[1]["id"], baseline[3]["id"]]
    # Only actually-placed items claim reranking.
    assert [("reranker" in i["explain"]) for i in items] == \
        [True, True, False, False]
    assert brain.last_recall_error == ""


def test_empty_reranker_order_is_valid_noop(tmp_path):
    brain = MemoryBrain(tmp_path)
    baseline = _seed(brain, 3)
    brain.attach_reranker(_Reranker([]))
    items = brain.recall("zorblax", limit=200)["items"]
    assert [i["id"] for i in items] == \
        [i["id"] for i in baseline]
    assert all("reranker" not in i["explain"] for i in items)
    assert brain.last_recall_error == ""


@pytest.mark.parametrize("order", [
    [0, 0, 1],          # duplicate
    [0, 99],            # out of range
    [-1, 0],            # negative
    [True, 0],          # bool index
    [1.0, 0],           # float index
    ["0", 1],           # string index
    "01",               # not a list
    {0: 1},             # dict
    None,               # nothing
    3,                  # bare int
])
def test_invalid_reranker_order_rrf_stands(tmp_path, order):
    brain = MemoryBrain(tmp_path)
    baseline = _seed(brain, 4)
    brain.attach_reranker(_Reranker(order))
    items = brain.recall("zorblax", limit=200)["items"]
    # Nothing lost, duplicated, reordered, or falsely explained.
    assert [i["id"] for i in items] == \
        [i["id"] for i in baseline]
    assert len({i["id"] for i in items}) == 4
    assert all("reranker" not in i["explain"] for i in items)
    assert "ValueError" in brain.last_recall_error
    assert "invalid reranker order" in brain.last_recall_error
    assert brain.status_view()["last_recall_error"] == \
        brain.last_recall_error


def test_raising_reranker_rrf_stands_typed(tmp_path):
    brain = MemoryBrain(tmp_path)
    baseline = _seed(brain, 4)
    brain.attach_reranker(_Reranker(
        RuntimeError("zorblax-rerank-down")))
    items = brain.recall("zorblax", limit=200)["items"]
    assert [i["id"] for i in items] == \
        [i["id"] for i in baseline]
    assert all("reranker" not in i["explain"] for i in items)
    assert "RuntimeError" in brain.last_recall_error
    assert "zorblax-rerank-down" in brain.last_recall_error


def test_rerank_head_cap_tail_keeps_rrf(tmp_path):
    brain = MemoryBrain(tmp_path)
    total = RERANK_HEAD_CAP + 10
    baseline = _seed(brain, total)
    reranker = _Reranker(
        lambda texts: list(reversed(range(len(texts)))))
    brain.attach_reranker(reranker)
    items = brain.recall("zorblax", limit=200)["items"]
    assert len(reranker.calls) == 1
    assert len(reranker.calls[0][1]) == RERANK_HEAD_CAP
    head = baseline[:RERANK_HEAD_CAP]
    tail = baseline[RERANK_HEAD_CAP:]
    assert [i["id"] for i in items] == \
        [i["id"] for i in reversed(head)] + \
        [i["id"] for i in tail]
    assert all("reranker" in i["explain"]
               for i in items[:RERANK_HEAD_CAP])
    assert all("reranker" not in i["explain"]
               for i in items[RERANK_HEAD_CAP:])


def test_dedupe_before_rerank_counts_unique(tmp_path):
    brain = MemoryBrain(tmp_path)
    _seed(brain, 3)
    # Working copy + persistent copy share one id.
    out = brain.remember("zorblax working wibblework",
                         tier="working")
    assert out["status"] == "active"
    reranker = _Reranker(
        lambda texts: list(range(len(texts))))
    brain.attach_reranker(reranker)
    items = brain.recall("zorblax", limit=200)["items"]
    assert len(items) == 4
    assert len({i["id"] for i in items}) == 4
    assert len(reranker.calls) == 1
    sent = reranker.calls[0][1]
    assert len(sent) == 4  # duplicate copy never sent
    assert len(set(sent)) == 4


def test_limit_slicing_after_rerank(tmp_path):
    brain = MemoryBrain(tmp_path)
    baseline = _seed(brain, 5)
    brain.attach_reranker(_Reranker([4, 3, 2, 1, 0]))
    items = brain.recall("zorblax", limit=2)["items"]
    assert [i["id"] for i in items] == \
        [baseline[4]["id"], baseline[3]["id"]]


# ---------------------------------------------------------- embedder output
@pytest.mark.parametrize("raw", [
    [math.nan, 1.0],
    [math.inf, 1.0],
    [1.0, -math.inf],
    [],
    ["zorblax", "wibble"],
    ["1.0", "0.0"],
    [True, False],
    [0.0, 0.0],
    [[1.0, 0.0]],
    None,
    "zorblax",
    {"embedding": [1.0]},
    [1.0] * (MAX_EMBEDDING_DIM + 1),
])
def test_bad_embedder_output_labelled_fallback(tmp_path, raw):
    class BadEmbedder:
        name = "zorblax-real-model"

        def embed(self, text):
            return raw

    brain = MemoryBrain(tmp_path, embedder=BadEmbedder())
    vec, name = brain._embed_with_name("zorblax text")
    assert name == "hashing-v1-fallback"
    assert vec == hashing_embed("zorblax text")
    assert all(math.isfinite(v) for v in vec)
    assert "ValueError" in brain.last_error
    assert "invalid embedder output" in brain.last_error
    assert brain.status_view()["last_error"] == brain.last_error
    # Recall still works end to end on the labelled fallback,
    # and the stored row is labelled hashing, never poisoned.
    brain.remember("zorblax stored wibblestore")
    items = brain.recall("zorblax")["items"]
    assert items
    rows = brain._conn.execute(
        "SELECT vector, embedder FROM brain_items").fetchall()
    assert rows
    for vector, label in rows:
        assert label == "hashing-v1-fallback"
        assert "NaN" not in vector and "Infinity" not in vector
        assert all(math.isfinite(v) for v in json.loads(vector))


def test_good_embedder_output_normalised(tmp_path):
    class GoodEmbedder:
        name = "zorblax-good-embed"

        def __init__(self, raw):
            self._raw = raw

        def embed(self, text):
            return self._raw

    brain = MemoryBrain(tmp_path, embedder=GoodEmbedder([3, 4]))
    vec, name = brain._embed_with_name("zorblax")
    assert name == "zorblax-good-embed"
    assert vec == pytest.approx([0.6, 0.8])
    assert brain.last_error == ""

    brain.attach_embedder(GoodEmbedder((0, 2)))  # tuple ok
    vec, _name = brain._embed_with_name("zorblax")
    assert vec == pytest.approx([0.0, 1.0])

    # Huge-but-finite must not overflow the norm to inf/NaN.
    brain.attach_embedder(GoodEmbedder([1e308, 1e308]))
    vec, _name = brain._embed_with_name("zorblax")
    assert vec == pytest.approx(
        [math.sqrt(0.5), math.sqrt(0.5)])
    assert all(math.isfinite(v) for v in vec)


def test_reembed_with_bad_embedder_not_migrated(tmp_path):
    brain = MemoryBrain(tmp_path)
    brain.remember("zorblax migrate wibblemig")

    class NanEmbedder:
        name = "zorblax-nan-model"

        def embed(self, text):
            return [math.nan, math.nan]

    brain.attach_embedder(NanEmbedder())
    out = brain.reembed_batch(limit=10)
    assert out["reembedded"] == 0
    assert out["failed"] == 1
    assert "ValueError" in out["error"]
    labels = [r[0] for r in brain._conn.execute(
        "SELECT embedder FROM brain_items")]
    assert labels == ["hashing-v1-fallback"]
