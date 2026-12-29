"""Embed20 holdouts: embedder response validation, loopback-only
HttpReranker (both llama.cpp shapes), Qwen3Reranker score hygiene.

Unseen variations only: malformed payloads, partial results, caps,
ties. No production behaviour is keyed to these inputs.
"""
import math

import pytest

from friday.memory_brain.embeddings import EMBED_MAX_DIM, EMBED_MAX_INPUT_CHARS, RERANK_MAX_CANDIDATES, RERANK_MAX_QUERY_CHARS, RERANK_MAX_TEXT_CHARS, HttpEmbedder, HttpReranker

LOOP = "http://127.0.0.1:8080/v1"


def embedder_returning(data, **kw):
    calls = []

    def transport(url, payload):
        calls.append((url, payload))
        return data

    return HttpEmbedder(LOOP, "some-model", transport=transport,
                        **kw), calls


def reranker_returning(data, **kw):
    calls = []

    def transport(url, payload):
        calls.append((url, payload))
        return data

    return HttpReranker(LOOP, "some-reranker", transport=transport,
                        **kw), calls


# ---------------------------------------------------------- embedder
def test_embed_valid_vector_is_unit_normalised():
    emb, calls = embedder_returning(
        {"data": [{"embedding": [3, 4]}]})
    vec = emb.embed("a note")
    assert vec == pytest.approx([0.6, 0.8])
    assert emb.name == "some-model@http"
    assert emb.model == "some-model"
    assert calls[0][0] == LOOP + "/embeddings"
    assert calls[0][1] == {"model": "some-model", "input": "a note"}


def test_embed_huge_finite_components_do_not_overflow():
    emb, _ = embedder_returning(
        {"data": [{"embedding": [1e308, 1e308]}]})
    vec = emb.embed("x")
    assert all(math.isfinite(v) for v in vec)
    assert vec == pytest.approx([math.sqrt(0.5)] * 2)


@pytest.mark.parametrize("data", [
    None,
    [],
    "nope",
    {},
    {"data": None},
    {"data": []},
    {"data": "vec"},
    {"data": [None]},
    {"data": [{}]},
    {"data": [{"embedding": None}]},
    {"data": [{"embedding": []}]},
    {"data": [{"embedding": "abc"}]},
    {"data": [{"embedding": [float("nan"), 1.0]}]},
    {"data": [{"embedding": [float("inf"), 1.0]}]},
    {"data": [{"embedding": [float("-inf")]}]},
    {"data": [{"embedding": [True, 0.0]}]},
    {"data": [{"embedding": ["1.0", 0.0]}]},
    {"data": [{"embedding": [None, 1.0]}]},
    {"data": [{"embedding": [0.0, 0.0, 0]}]},
    {"data": [{"embedding": [1.0] * (EMBED_MAX_DIM + 1)}]},
])
def test_embed_malformed_responses_raise_value_error(data):
    emb, _ = embedder_returning(data)
    with pytest.raises(ValueError, match="embedding|embed"):
        emb.embed("x")


def test_embed_at_max_dim_is_accepted():
    emb, _ = embedder_returning(
        {"data": [{"embedding": [1.0] * EMBED_MAX_DIM}]})
    assert len(emb.embed("x")) == EMBED_MAX_DIM


def test_embed_input_truncated_to_cap():
    emb, calls = embedder_returning(
        {"data": [{"embedding": [1.0]}]})
    emb.embed("y" * (EMBED_MAX_INPUT_CHARS + 500))
    assert calls[0][1]["input"] == "y" * EMBED_MAX_INPUT_CHARS
    assert len(calls) == 1


def test_embed_non_string_input_refused_without_call():
    emb, calls = embedder_returning(
        {"data": [{"embedding": [1.0]}]})
    with pytest.raises(ValueError, match="must be a string"):
        emb.embed(None)
    assert calls == []


@pytest.mark.parametrize("bad", [float("nan"), float("inf"),
                                 float("-inf"), "10", True, None])
def test_embed_timeout_must_be_finite_number(bad):
    with pytest.raises(ValueError, match="timeout_s must be a finite number"):
        HttpEmbedder(LOOP, "m", timeout_s=bad)


def test_embed_timeout_clamped():
    assert HttpEmbedder(LOOP, "m", timeout_s=0).timeout_s == 0.1
    assert HttpEmbedder(LOOP, "m", timeout_s=9999).timeout_s == 60.0
    assert HttpEmbedder(LOOP, "m", timeout_s=5).timeout_s == 5.0


def test_embed_host_rule_unchanged_cloudflare_allowed():
    HttpEmbedder("https://api.cloudflare.com/v1", "m")
    HttpEmbedder("http://localhost:11434/v1", "m")
    with pytest.raises(ValueError, match="embed|endpoint|host|loopback|cloudflare"):
        HttpEmbedder("https://example.com/v1", "m")


# ---------------------------------------------------------- reranker
def test_rerank_results_shape_best_first():
    rr, calls = reranker_returning({"results": [
        {"index": 2, "relevance_score": 0.9},
        {"index": 0, "relevance_score": 0.5},
        {"index": 1, "relevance_score": -1.0},
    ]})
    assert rr.rerank("q", ["a", "b", "c"]) == [2, 0, 1]
    assert rr.name == "some-reranker@http-rerank"
    assert rr.model == "some-reranker"
    url, payload = calls[0]
    assert url == LOOP + "/rerank"
    assert payload == {"model": "some-reranker", "query": "q",
                       "documents": ["a", "b", "c"], "top_n": 3}


def test_rerank_bare_list_shape_sorted_by_score_not_arrival():
    rr, _ = reranker_returning([
        {"index": 0, "score": 0.1},
        {"index": 1, "score": 7},
        {"index": 2, "score": 0.1},
    ])
    # Tie between 0 and 2 keeps original order.
    assert rr.rerank("q", ["a", "b", "c"]) == [1, 0, 2]


def test_rerank_partial_top_n_appends_missing_in_order():
    rr, _ = reranker_returning({"results": [
        {"index": 3, "relevance_score": 2.0},
        {"index": 1, "relevance_score": 1.0},
    ]})
    assert rr.rerank("q", ["a", "b", "c", "d"]) == [3, 1, 0, 2]


def test_rerank_empty_results_is_identity():
    rr, _ = reranker_returning({"results": []})
    assert rr.rerank("q", ["a", "b"]) == [0, 1]


def test_rerank_empty_texts_no_transport_call():
    rr, calls = reranker_returning({"results": []})
    assert rr.rerank("q", []) == []
    assert calls == []


@pytest.mark.parametrize("data", [
    None,
    "nope",
    {},
    {"results": None},
    {"results": "x"},
    {"results": [None]},
    {"results": [{"relevance_score": 1.0}]},          # no index
    {"results": [{"index": 0}]},                       # no score
    {"results": [{"index": True, "score": 1.0}]},      # bool index
    {"results": [{"index": 1.0, "score": 1.0}]},       # float index
    {"results": [{"index": "0", "score": 1.0}]},       # string index
    {"results": [{"index": 0, "score": True}]},        # bool score
    {"results": [{"index": 0, "score": "high"}]},
    {"results": [{"index": 0, "score": float("nan")}]},
    {"results": [{"index": 0, "relevance_score": float("inf")}]},
    {"results": [{"index": 3, "score": 1.0}]},         # out of range
    {"results": [{"index": -1, "score": 1.0}]},        # negative
    {"results": [{"index": 1, "score": 2.0},
                 {"index": 1, "score": 1.0}]},         # duplicate
    [{"index": 0, "score": float("-inf")}],
])
def test_rerank_malformed_responses_raise_value_error(data):
    rr, _ = reranker_returning(data)
    with pytest.raises(ValueError, match="rerank|result|index|score"):
        rr.rerank("q", ["a", "b", "c"])


@pytest.mark.parametrize("bad", [
    "https://api.cloudflare.com/v1",     # Cloudflare NOT allowed
    "https://cloudflare.com/v1",
    "https://example.com/v1",
    "http://192.168.1.10:8080/v1",
    "http://127.0.0.1@evil.example/v1",
    "file:///etc/passwd",
    "",
])
def test_reranker_loopback_only(bad):
    with pytest.raises(ValueError, match="rerank|endpoint|loopback|host|URL"):
        HttpReranker(bad, "m")


@pytest.mark.parametrize("good", [
    "http://127.0.0.1:8080/v1",
    "https://localhost:8080/v1",
    "http://[::1]:8080/v1",
])
def test_reranker_loopback_hosts_accepted(good):
    rr = HttpReranker(good, "m")
    assert rr.model == "m"
    assert rr.base_url == good.rstrip("/")


def test_rerank_cap_bounds_sent_and_keeps_tail_order():
    texts = [f"doc-{i}" for i in range(RERANK_MAX_CANDIDATES + 5)]
    # Reverse the head so reranking is observable.
    results = [{"index": i, "relevance_score": float(i)}
               for i in range(RERANK_MAX_CANDIDATES)]
    rr, calls = reranker_returning({"results": results})
    order = rr.rerank("q", texts)
    assert sorted(order) == list(range(len(texts)))
    assert order[:RERANK_MAX_CANDIDATES] == list(
        reversed(range(RERANK_MAX_CANDIDATES)))
    assert order[RERANK_MAX_CANDIDATES:] == list(
        range(RERANK_MAX_CANDIDATES, len(texts)))
    payload = calls[0][1]
    assert payload["top_n"] == RERANK_MAX_CANDIDATES
    assert len(payload["documents"]) == RERANK_MAX_CANDIDATES


def test_rerank_index_beyond_sent_head_refused():
    texts = [f"doc-{i}" for i in range(RERANK_MAX_CANDIDATES + 2)]
    rr, _ = reranker_returning({"results": [
        {"index": RERANK_MAX_CANDIDATES, "score": 1.0}]})
    with pytest.raises(ValueError):
        rr.rerank("q", texts)


def test_rerank_query_and_text_lengths_capped():
    rr, calls = reranker_returning({"results": [
        {"index": 0, "score": 1.0}]})
    rr.rerank("q" * (RERANK_MAX_QUERY_CHARS + 100),
              ["t" * (RERANK_MAX_TEXT_CHARS + 100)])
    payload = calls[0][1]
    assert payload["query"] == "q" * RERANK_MAX_QUERY_CHARS
    assert payload["documents"] == ["t" * RERANK_MAX_TEXT_CHARS]


def test_rerank_rejects_bare_string_texts_without_call():
    rr, calls = reranker_returning({"results": []})
    with pytest.raises(ValueError, match="rerank texts must be a sequence"):
        rr.rerank("q", "just one string")
    assert calls == []


@pytest.mark.parametrize("bad", [float("nan"), float("inf"),
                                 "20", False])
def test_reranker_timeout_must_be_finite_number(bad):
    with pytest.raises(ValueError, match="timeout_s must be a finite number"):
        HttpReranker(LOOP, "m", timeout_s=bad)


def test_reranker_timeout_clamped_and_name_override():
    rr = HttpReranker(LOOP, "m", timeout_s=9999, name="custom")
    assert rr.timeout_s == 60.0
    assert rr.name == "custom"


# ------------------------------------------------------- Qwen3 local


