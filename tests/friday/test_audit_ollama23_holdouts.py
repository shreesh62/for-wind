"""Audit ollama23 holdouts: Ollama /api/show enrichment.

Fake catalogue/show transports only, no network, no PC,
voice off. Invariants pinned: tools/vision/context only on
show evidence, malformed/slow/error show degrades to
catalogue defaults without failing detection, loopback
exact origin only, embed/rerank classification never
promoted to chat, count/deadline bounds, model id travels
as JSON never in the URL, duplicates share one show call.
"""
from __future__ import annotations

import json
import types

from friday.router.providers import Role
from friday.wiring import (
    _enrich_ollama_entries, _ollama_show_url,
    _parse_ollama_show, detect_local_models)

LLAMA = "local-llamacpp"
OLLAMA = "local-ollama"
URLS = {LLAMA: "http://127.0.0.1:8080/v1",
        OLLAMA: "http://127.0.0.1:11434/v1"}


class FakeRegistry:
    def __init__(self, urls=None):
        self.urls = dict(URLS if urls is None else urls)
        self.models = {LLAMA: ["seed"], OLLAMA: ["seed"]}

    def base_url(self, provider_id):
        return self.urls[provider_id]

    def replace_models(self, provider_id, specs):
        self.models[provider_id] = list(specs)


class FakeVault:
    def __init__(self):
        self.present = {}

    def set_local_present(self, provider_id, present):
        self.present[provider_id] = present


def make_service(urls=None):
    return types.SimpleNamespace(
        registry=FakeRegistry(urls), vault=FakeVault(),
        apply_local_model_preference=None)


def catalogue(*rows):
    return json.dumps({"data": [
        row if isinstance(row, dict) else {"id": row}
        for row in rows]})


def catalogue_opener(mapping):
    def opener(url, _timeout):
        provider = LLAMA if ":8080" in url else OLLAMA
        return mapping.get(provider, (404, "{}"))
    return opener


def show_opener_for(mapping, seen=None):
    """mapping model_id -> (status, body) | Exception |
    callable(url, payload, timeout). Unmapped: 404."""
    def show(url, payload, timeout):
        if seen is not None:
            seen.append((url, dict(payload), timeout))
        result = mapping.get(payload["model"], (404, "{}"))
        if isinstance(result, Exception):
            raise result
        if callable(result):
            return result(url, payload, timeout)
        return result
    return show


def run_ollama(rows, show_mapping, seen=None, urls=None,
               timeout_s=1.5):
    service = make_service(urls)
    result = detect_local_models(
        service,
        opener=catalogue_opener({OLLAMA: (200, catalogue(*rows))}),
        show_opener=show_opener_for(show_mapping, seen),
        timeout_s=timeout_s)
    return service, result


def spec(service, model_id, provider=OLLAMA):
    return {s.id: s for s in service.registry.models[provider]}[
        model_id]


def show_body(**kwargs):
    return json.dumps(kwargs)


# ------------------------------------------------ evidence upgrades
def test_tools_vision_context_from_show_evidence():
    seen = []
    service, result = run_ollama(
        ["plain-7b", "arch-only-7b", "text-only-7b"],
        {
            "plain-7b": (200, show_body(
                capabilities=["completion", "tools", "vision",
                              "thinking"],
                model_info={"qwen2.context_length": 32768,
                            "qwen2.embedding_length": 3584},
                parameters="num_ctx                        16384\n"
                           "temperature                    0.7",
                details={"family": "qwen2"})),
            "arch-only-7b": (200, show_body(
                capabilities=["completion"],
                model_info={"llama.context_length": 131072})),
            "text-only-7b": (200, show_body(
                capabilities=["completion", "thinking"])),
        }, seen)
    assert result["available"] is True
    assert OLLAMA not in result["errors"]
    plain = spec(service, "plain-7b")
    assert plain.tools is True
    assert Role.VISION in plain.roles
    assert plain.modalities == ("text", "image")
    # Served num_ctx wins over architecture maximum.
    assert plain.context == 16384
    arch = spec(service, "arch-only-7b")
    assert arch.context == 131072
    assert arch.tools is False
    assert Role.VISION not in arch.roles
    text = spec(service, "text-only-7b")
    assert text.context == 8192  # no context evidence: default
    assert text.tools is False
    # Exact origin, native path beside /v1, id in JSON body.
    assert {url for url, _p, _t in seen} == {
        "http://127.0.0.1:11434/api/show"}
    assert [p for _u, p, _t in seen] == [
        {"model": "plain-7b"}, {"model": "arch-only-7b"},
        {"model": "text-only-7b"}]


def test_num_ctx_dict_and_capped_at_architecture():
    service, _result = run_ollama(
        ["dict-ctx", "over-ctx", "digit-ctx"],
        {
            "dict-ctx": (200, show_body(
                capabilities=["completion"],
                parameters={"num_ctx": 4096},
                model_info={"gemma3.context_length": 131072})),
            "over-ctx": (200, show_body(
                capabilities=["completion"],
                parameters={"num_ctx": 262144},
                model_info={"gemma3.context_length": 32768})),
            "digit-ctx": (200, show_body(
                capabilities=["completion"],
                parameters={"num_ctx": "8192"})),
        })
    assert spec(service, "dict-ctx").context == 4096
    assert spec(service, "over-ctx").context == 32768
    assert spec(service, "digit-ctx").context == 8192


def test_show_caps_authoritative_over_id_and_catalogue():
    # Exhaustive show caps omitting vision/tools beat a -vl
    # id and a catalogue claim, matching catalogue semantics.
    service, _result = run_ollama(
        [{"id": "fake-vl-7b", "tools": True, "vision": True,
          "context_length": 65536}],
        {"fake-vl-7b": (200, show_body(
            capabilities=["completion"],
            parameters={"num_ctx": 4096}))})
    got = spec(service, "fake-vl-7b")
    assert Role.VISION not in got.roles
    assert got.modalities == ("text",)
    assert got.tools is False
    assert got.context == 4096  # served window replaces claim


def test_absent_or_junk_caps_keep_catalogue_evidence():
    service, _result = run_ollama(
        [{"id": "cat-vl-7b", "capabilities": ["completion",
                                              "vision", "tools"]},
         "junk-caps-7b", "empty-caps-7b", "string-caps-7b"],
        {
            "cat-vl-7b": (200, show_body(details={"family": "x"})),
            "junk-caps-7b": (200, show_body(
                capabilities=["banana", 42, None, ""])),
            "empty-caps-7b": (200, show_body(capabilities=[])),
            # A bare string is not the real list shape; it
            # must not substring-claim tools/vision.
            "string-caps-7b": (200, show_body(
                capabilities="tools vision")),
        })
    cat = spec(service, "cat-vl-7b")
    assert cat.tools is True and Role.VISION in cat.roles
    for mid in ("junk-caps-7b", "empty-caps-7b",
                "string-caps-7b"):
        got = spec(service, mid)
        assert got.tools is False, mid
        assert Role.VISION not in got.roles, mid
        assert got.context == 8192, mid


# ------------------------------------------------ malformed degrade
def test_malformed_context_values_never_fabricate():
    bodies = {
        "huge-ctx": '{"capabilities": ["completion"],'
                    ' "model_info": {"a.context_length":'
                    ' 999999999}}',
        "nan-ctx": '{"capabilities": ["completion"],'
                   ' "model_info": {"a.context_length": NaN}}',
        "inf-ctx": '{"capabilities": ["completion"],'
                   ' "parameters": {"num_ctx": Infinity}}',
        "bool-ctx": show_body(capabilities=["completion"],
                              parameters={"num_ctx": True}),
        "neg-ctx": show_body(capabilities=["completion"],
                             parameters={"num_ctx": -4096}),
        "frac-ctx": show_body(capabilities=["completion"],
                              parameters={"num_ctx": 4096.5}),
        "tiny-ctx": show_body(capabilities=["completion"],
                              parameters={"num_ctx": 64}),
        "word-ctx": show_body(
            capabilities=["completion"],
            parameters="num_ctx                        lots"),
        "nested-ctx": show_body(
            capabilities=["completion"],
            model_info={"a.context_length": {"x": 1}}),
    }
    service, result = run_ollama(
        list(bodies), {k: (200, v) for k, v in bodies.items()})
    assert result["available"] is True
    for mid in bodies:
        assert spec(service, mid).context == 8192, mid


def test_malformed_bodies_degrade_one_model_not_detection():
    service, result = run_ollama(
        ["good-7b", "bad-json", "list-top", "huge-body",
         "dict-body"],
        {
            "good-7b": (200, show_body(
                capabilities=["completion", "tools"])),
            "bad-json": (200, "{not json"),
            "list-top": (200, json.dumps(
                [{"capabilities": ["tools"]}])),
            "huge-body": (200, "x" * 1_000_001),
            "dict-body": (200, {"capabilities": ["completion",
                                                  "vision"]}),
        })
    assert result["available"] is True
    assert OLLAMA not in result["errors"]
    assert spec(service, "good-7b").tools is True
    assert Role.VISION in spec(service, "dict-body").roles
    for mid in ("bad-json", "list-top", "huge-body"):
        got = spec(service, mid)
        assert got.tools is False and got.context == 8192, mid
    assert "unavailable for 3" in result["notes"][OLLAMA]
    # Parse-level: malformed is None, evidence-free is not.
    assert _parse_ollama_show("{nope") is None
    assert _parse_ollama_show(42) is None
    assert _parse_ollama_show("{}")["tools"] is None


def test_http_error_timeout_and_bad_return_degrade():
    service, result = run_ollama(
        ["err-404", "err-500", "redir-302", "slow-7b",
         "bad-return", "fine-7b"],
        {
            "err-404": (404, "{}"),
            "err-500": (500, "boom"),
            # Redirects are never followed off loopback;
            # a 3xx degrades like any other non-200.
            "redir-302": (302, show_body(
                capabilities=["completion", "tools"])),
            "slow-7b": TimeoutError("timed out"),
            "bad-return": lambda _u, _p, _t: "200",
            "fine-7b": (200, show_body(
                capabilities=["completion", "tools"])),
        })
    assert result["available"] is True
    assert OLLAMA not in result["errors"]
    assert spec(service, "fine-7b").tools is True
    for mid in ("err-404", "err-500", "redir-302", "slow-7b",
                "bad-return"):
        got = spec(service, mid)
        assert got.tools is False and got.context == 8192, mid
        assert Role.EXECUTOR in got.roles, mid
    assert "unavailable for 5" in result["notes"][OLLAMA]


def test_non_callable_show_opener_degrades():
    service = make_service()
    result = detect_local_models(
        service,
        opener=catalogue_opener(
            {OLLAMA: (200, catalogue("chat-7b"))}),
        show_opener="not-callable")
    assert result["available"] is True
    assert spec(service, "chat-7b").tools is False
    assert "not callable" in result["notes"][OLLAMA]


def test_injected_catalogue_opener_without_show_skips():
    # Existing fake-transport contract: a GET opener alone
    # never receives a guessed POST; defaults stay honest.
    service = make_service()
    result = detect_local_models(
        service, opener=catalogue_opener(
            {OLLAMA: (200, catalogue("chat-7b"))}))
    assert result["available"] is True
    assert spec(service, "chat-7b").context == 8192
    assert OLLAMA not in result["notes"]


# ------------------------------------------------ loopback / origin
def test_show_url_loopback_exact_origin_only():
    assert _ollama_show_url("http://127.0.0.1:11434/v1") == \
        "http://127.0.0.1:11434/api/show"
    assert _ollama_show_url("http://localhost:11434/v1/") == \
        "http://localhost:11434/api/show"
    assert _ollama_show_url("http://[::1]:11434/v1") == \
        "http://[::1]:11434/api/show"
    assert _ollama_show_url("http://127.0.0.1:11434") == \
        "http://127.0.0.1:11434/api/show"
    for bad in ("https://example.com/v1",
                "http://192.168.1.10:11434/v1",
                "http://user@127.0.0.1:11434/v1",
                "http://127.0.0.1:11434/v1?x=1",
                "", None, 42):
        assert _ollama_show_url(bad) is None, bad


def test_non_loopback_base_never_show_queried():
    seen = []
    service, result = run_ollama(
        ["chat-7b"],
        {"chat-7b": (200, show_body(
            capabilities=["completion", "tools"]))},
        seen,
        urls={LLAMA: URLS[LLAMA],
              OLLAMA: "https://example.com/v1"})
    assert seen == []
    assert result["available"] is False
    assert "loopback" in result["errors"][OLLAMA]
    assert service.registry.models[OLLAMA] == []


def test_llamacpp_never_show_queried():
    seen = []
    service = make_service()
    result = detect_local_models(
        service,
        opener=catalogue_opener(
            {LLAMA: (200, catalogue("chat-7b"))}),
        show_opener=show_opener_for(
            {"chat-7b": (200, show_body(
                capabilities=["completion", "tools"]))}, seen))
    assert seen == []
    assert result["available"] is True
    assert spec(service, "chat-7b", LLAMA).tools is False


def test_weird_id_sent_as_json_not_url():
    weird = "my model:v1+exp@home"
    seen = []
    service, result = run_ollama(
        [weird],
        {weird: (200, show_body(
            capabilities=["completion", "tools"]))}, seen)
    assert result["detected"][OLLAMA] == [weird]
    assert spec(service, weird).tools is True
    assert len(seen) == 1
    url, payload, _timeout = seen[0]
    assert url == "http://127.0.0.1:11434/api/show"
    assert weird not in url
    assert payload == {"model": weird}


def test_real_show_fetch_posts_json_no_redirect_proxy(
        monkeypatch):
    import friday.wiring as wiring

    captured = {}

    class FakeResponse:
        status = 200

        def __init__(self):
            self._body = json.dumps(
                {"capabilities": ["completion"]}).encode()
            self._offset = 0

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n=-1):
            if n is None or n < 0:
                n = len(self._body) - self._offset
            chunk = self._body[self._offset:self._offset + n]
            self._offset += len(chunk)
            return chunk

    class FakeOpener:
        def open(self, req, timeout=None):
            captured["url"] = req.full_url
            captured["method"] = req.get_method()
            captured["data"] = req.data
            captured["timeout"] = timeout
            captured["content_type"] = req.get_header(
                "Content-type")
            return FakeResponse()

    monkeypatch.setattr(wiring, "_local_catalogue_opener",
                        lambda: FakeOpener())
    status, body = wiring._fetch_ollama_show(
        "http://127.0.0.1:11434/api/show",
        {"model": "my model:v1"}, 1.25)
    assert status == 200
    assert json.loads(body)["capabilities"] == ["completion"]
    assert captured["method"] == "POST"
    assert captured["url"].endswith("/api/show")
    assert json.loads(captured["data"]) == {
        "model": "my model:v1"}
    assert captured["content_type"] == "application/json"
    assert captured["timeout"] == 1.25


# ------------------------------------------------ kind invariants
def test_embed_and_rerank_never_queried_or_promoted():
    seen = []
    completion = (200, show_body(
        capabilities=["completion", "tools", "vision"]))
    service, result = run_ollama(
        ["bge-m3", "embeddinggemma:latest", "some-reranker",
         "chat-7b"],
        {"bge-m3": completion,
         "embeddinggemma:latest": completion,
         "some-reranker": completion,
         "chat-7b": (200, show_body(
             capabilities=["completion"]))}, seen)
    # Only the chat candidate is queried; a completion
    # claim for embed/rerank ids is never even solicited.
    assert [p["model"] for _u, p, _t in seen] == ["chat-7b"]
    by_id = {s.id: s for s in service.registry.models[OLLAMA]}
    assert by_id["bge-m3"].roles == (Role.EMBEDDINGS,)
    assert by_id["embeddinggemma:latest"].roles == \
        (Role.EMBEDDINGS,)
    assert "some-reranker" not in by_id
    assert result["chat_available"] is True
    assert result["embedding_available"] is True
    assert result["reranker_available"] is True


def test_embed_only_endpoint_stays_non_chat():
    seen = []
    service, result = run_ollama(
        ["bge-m3"],
        {"bge-m3": (200, show_body(
            capabilities=["completion", "tools"]))}, seen)
    assert seen == []
    assert result["detected"][OLLAMA] == ["bge-m3"]
    assert result["available"] is False
    assert result["chat_available"] is False
    assert result["embedding_available"] is True
    assert spec(service, "bge-m3").roles == (Role.EMBEDDINGS,)


def test_embedding_only_show_demotes_chat_candidate():
    # Opaque id, authoritative embedding-only caps: not
    # chat availability, registered as embeddings instead.
    service, result = run_ollama(
        ["mystery-7b"],
        {"mystery-7b": (200, show_body(
            capabilities=["embedding"],
            model_info={"bert.context_length": 512}))})
    assert result["available"] is False
    assert result["chat_available"] is False
    assert result["embedding_available"] is True
    got = spec(service, "mystery-7b")
    assert got.roles == (Role.EMBEDDINGS,)
    assert got.context == 512
    assert got.tools is False
    assert service.vault.present[OLLAMA] is True
    # Embedding alongside completion does not demote, and
    # does not add an embeddings role either (no promotion
    # beyond the named tools/vision/context upgrades).
    service, result = run_ollama(
        ["dual-7b"],
        {"dual-7b": (200, show_body(
            capabilities=["completion", "embedding"]))})
    assert result["available"] is True
    got = spec(service, "dual-7b")
    assert Role.EXECUTOR in got.roles
    assert Role.EMBEDDINGS not in got.roles


# ------------------------------------------------ bounds
def test_show_count_capped_rest_keep_defaults():
    rows = [f"chat-{i}" for i in range(40)]
    seen = []
    mapping = {mid: (200, show_body(
        capabilities=["completion", "tools"])) for mid in rows}
    service, result = run_ollama(rows, mapping, seen)
    assert len(seen) == 32
    assert [p["model"] for _u, p, _t in seen] == rows[:32]
    assert spec(service, "chat-31").tools is True
    assert spec(service, "chat-32").tools is False
    assert spec(service, "chat-39").context == 8192
    assert "capped at 32" in result["notes"][OLLAMA]
    assert result["available"] is True


def test_duplicate_ids_one_show_call():
    seen = []
    service, result = run_ollama(
        ["dup-7b", "dup-7b", " dup-7b "],
        {"dup-7b": (200, show_body(
            capabilities=["completion", "tools"]))}, seen)
    assert result["detected"][OLLAMA] == ["dup-7b"]
    assert len(seen) == 1
    assert spec(service, "dup-7b").tools is True


def test_show_deadline_bounds_total_and_shrinks_timeouts():
    clock = [1000.0]
    calls = []

    def slow_show(url, payload, timeout):
        calls.append((payload["model"], timeout))
        clock[0] += timeout  # server eats the whole budget
        return 200, show_body(capabilities=["completion",
                                            "tools"])

    entries = [(f"chat-{i}", None) for i in range(10)]
    evidence, notes = _enrich_ollama_entries(
        URLS[OLLAMA], entries, 1.5, slow_show,
        clock=lambda: clock[0])
    # Budget is min(6, 2*1.5)=3s: two full-timeout calls,
    # then the rest are skipped, never queued unboundedly.
    assert calls == [("chat-0", 1.5), ("chat-1", 1.5)]
    assert set(evidence) == {"chat-0", "chat-1"}
    assert any("deadline" in note for note in notes)

    # Partial consumption shrinks the next per-request
    # timeout to the remaining budget.
    clock[0] = 0.0
    calls.clear()

    def half_show(url, payload, timeout):
        calls.append((payload["model"], timeout))
        clock[0] += 1.0
        return 200, show_body(capabilities=["completion"])

    evidence, notes = _enrich_ollama_entries(
        URLS[OLLAMA], entries[:5], 1.5, half_show,
        clock=lambda: clock[0])
    assert calls == [("chat-0", 1.5), ("chat-1", 1.5),
                     ("chat-2", 1.0)]
    assert len(evidence) == 3
    assert any("deadline" in note for note in notes)


def test_show_budget_capped_even_with_huge_timeout():
    clock = [0.0]
    calls = []

    def slow_show(url, payload, timeout):
        calls.append(timeout)
        clock[0] += timeout
        return 200, show_body(capabilities=["completion"])

    entries = [(f"chat-{i}", None) for i in range(5)]
    _evidence, _notes = _enrich_ollama_entries(
        URLS[OLLAMA], entries, 10.0, slow_show,
        clock=lambda: clock[0])
    # Total show phase capped at 6s however large the
    # catalogue timeout: detect lock hold stays bounded.
    assert calls == [6.0]
    assert clock[0] == 6.0
