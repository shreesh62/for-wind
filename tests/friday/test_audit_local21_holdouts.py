"""Audit local21 holdouts: local model router/catalogue.

Unseen cases for detect_local_models/_register_local_models/
_model_ids/_detected_models hardening. Fake opener/registry
only, no network, no PC, voice off. Invariants pinned:
loopback-only, personal memory text never to cloud, bge-m3
embeddings-only, reranker never chat, preferred local model
pinning after detection, typed errors, offline/absent is
honest not a crash, detected ids stay available for the
memory embedder/reranker attach even when chat is not.
"""
from __future__ import annotations

import json
import math
import threading
import types

from friday.router.providers import Role
from friday.wiring import _detected_models, _model_ids, _register_local_models, detect_local_models, make_memory_embedder, make_memory_reranker

LLAMA = "local-llamacpp"
OLLAMA = "local-ollama"
URLS = {LLAMA: "http://127.0.0.1:8080/v1",
        OLLAMA: "http://127.0.0.1:11434/v1"}


class FakeRegistry:
    def __init__(self, urls=None, replace_boom=None,
                 base_boom=()):
        self.urls = dict(URLS if urls is None else urls)
        self.models = {LLAMA: ["seed-local", "seed-embed"],
                       OLLAMA: ["seed-local", "seed-embed"]}
        self.replace_calls = []
        self.replace_boom = replace_boom
        self.base_boom = set(base_boom)

    def base_url(self, provider_id):
        if provider_id in self.base_boom:
            raise RuntimeError(f"no base for {provider_id}")
        return self.urls[provider_id]

    def replace_models(self, provider_id, specs):
        self.replace_calls.append((provider_id, list(specs)))
        if self.replace_boom is not None and \
                self.replace_boom(provider_id, specs):
            raise RuntimeError("replace exploded")
        self.models[provider_id] = list(specs)


class FakeVault:
    def __init__(self, boom=False):
        self.present = {}
        self.boom = boom

    def set_local_present(self, provider_id, present):
        if self.boom:
            raise RuntimeError("vault exploded")
        self.present[provider_id] = present


def make_service(**kwargs):
    pref = kwargs.pop("pref", None)
    vault_boom = kwargs.pop("vault_boom", False)
    service = types.SimpleNamespace(
        registry=FakeRegistry(**kwargs),
        vault=FakeVault(boom=vault_boom),
        apply_local_model_preference=pref)
    return service


def catalogue(*rows):
    return json.dumps({"data": [
        row if isinstance(row, dict) else {"id": row}
        for row in rows]})


def opener_for(mapping, seen=None):
    """mapping provider -> (status, body) | Exception |
    callable(url, timeout). Unmapped providers 404."""
    def opener(url, timeout):
        if seen is not None:
            seen.append((url, timeout))
        provider = LLAMA if ":8080" in url else OLLAMA
        result = mapping.get(provider, (404, "{}"))
        if isinstance(result, Exception):
            raise result
        if callable(result):
            return result(url, timeout)
        return result
    return opener


def specs(service, provider=LLAMA):
    return service.registry.models[provider]


# ------------------------------------------------------- catalogue
def test_malformed_rows_never_phantom_models():
    service = make_service()
    body = json.dumps({"data": [
        {"id": "  real-model  "},
        {"id": "real-model"},               # duplicate
        {"id": 123}, {"id": True}, {"id": ["x"]},
        {"id": {"x": 1}}, {"id": ""}, {"id": "   "},
        {"id": "bad\nmodel"}, {"id": "bad\x7fmodel"},
        {"id": "x" * 300}, {"id": "../escape"},
        {"id": "a?b"}, {"id": "a#b"}, {"id": "a\\b"},
        {"name": "named-model"}, {"model": "model-field"},
        {"id": None, "name": "fallback-name"},
        "bare-string-model", 42, None, ["nested"], {},
    ]})
    result = detect_local_models(
        service, opener=opener_for({LLAMA: (200, body)}))
    assert result["detected"][LLAMA] == [
        "real-model", "named-model", "model-field",
        "fallback-name", "bare-string-model"]
    assert [s.id for s in specs(service)] == \
        result["detected"][LLAMA]
    assert "malformed" in result["notes"][LLAMA]
    assert result["available"] is True


def test_catalogue_shapes_and_bad_top_levels():
    # Ollama-native models/name shape and bare list shape.
    for body in (
            json.dumps({"models": [{"name": "native-a",
                                    "model": "native-a"}]}),
            json.dumps([{"id": "bare-a"}, "bare-b"]),
            json.dumps({"data": "junk",
                        "models": [{"id": "second-field"}]}),
            json.dumps({"data": [],
                        "models": [{"id": "nonempty-field"}]}),
            {"data": [{"id": "dict-body"}]},
            b'{"data": [{"id": "bytes-body"}]}',
    ):
        service = make_service()
        result = detect_local_models(
            service, opener=opener_for({LLAMA: (200, body)}))
        assert result["available"] is True, body
        assert len(result["detected"][LLAMA]) >= 1
    # Malformed top levels: typed error, seeds cleared,
    # never available, never a crash.
    for body in (
            json.dumps({"data": {"id": "not-a-list"}}),
            json.dumps({"data": None}),
            json.dumps({"nope": []}),
            json.dumps("just a string"),
            json.dumps(42),
            "{not json",
            "",
            42, None, ["ok-row-but-top-list-is-fine"][:0],
    ):
        service = make_service()
        result = detect_local_models(
            service, opener=opener_for({LLAMA: (200, body)}))
        assert result["available"] is False, body
        assert LLAMA not in result["detected"], body
        assert result["errors"][LLAMA], body
        assert specs(service) == [], body
        assert service.vault.present[LLAMA] is False


def test_unbounded_catalogue_capped():
    service = make_service()
    body = catalogue(*[f"model-{i}" for i in range(400)])
    result = detect_local_models(
        service, opener=opener_for({LLAMA: (200, body)}))
    assert len(result["detected"][LLAMA]) == 256
    assert len(specs(service)) == 256
    assert "truncated" in result["notes"][LLAMA]
    # Oversized body is refused before JSON parsing.
    service = make_service()
    result = detect_local_models(
        service,
        opener=opener_for({LLAMA: (200, "x" * 2_000_001)}))
    assert result["available"] is False
    assert "too large" in result["errors"][LLAMA]
    assert specs(service) == []


def test_opener_return_validation():
    good = catalogue("model-a")
    for raw, ok in (
            ((200, good), True),
            (("200", good), True),
            ((200.0, good), True),
            ([200, good], True),
            (None, False), ("200", False),
            ({"status": 200, "body": good}, False),
            ((200,), False), ((200, good, "extra"), False),
            ((True, good), False), ((999, good), False),
            ((99, good), False), (("ok", good), False),
            ((200, 42), False), ((200, None), False),
    ):
        service = make_service()
        result = detect_local_models(
            service,
            opener=opener_for({LLAMA: lambda _u, _t, r=raw: r}))
        assert result["available"] is ok, raw
        if not ok:
            assert result["errors"][LLAMA], raw
            assert specs(service) == [], raw
    # Non-callable opener and raising opener are typed.
    for opener in ("not-callable",
                   opener_for({LLAMA: ConnectionRefusedError(
                       "refused")})):
        service = make_service()
        result = detect_local_models(service, opener=opener)
        assert result["available"] is False
        assert result["errors"][LLAMA]
        assert specs(service) == []


def test_timeout_sanitised():
    cases = [(math.nan, 1.5), (math.inf, 1.5),
             (-math.inf, 1.5), (-1, 1.5), (0, 1.5),
             ("soon", 1.5), (None, 1.5), (True, 1.5),
             (999, 10.0), (2.5, 2.5), (0.001, 0.05)]
    for given, expected in cases:
        seen = []
        service = make_service()
        detect_local_models(
            service,
            opener=opener_for(
                {LLAMA: (200, catalogue("model-a"))}, seen),
            timeout_s=given)
        assert seen and all(t == expected
                            for _url, t in seen), given


def test_non_loopback_base_refused_and_clears():
    for bad in ("https://example.com/v1",
                "http://192.168.1.10:8080/v1",
                "http://user@127.0.0.1:8080/v1",
                "http://127.0.0.1:8080/v1?token=x",
                "http://127.0.0.1:8080/v1#frag",
                "http://127.0.0.1:notaport/v1",
                "ftp://127.0.0.1/v1", "", None, 42,
                "http://0.0.0.0:8080/v1"):
        service = make_service(urls={LLAMA: bad,
                                     OLLAMA: URLS[OLLAMA]})
        seen = []
        result = detect_local_models(
            service,
            opener=opener_for(
                {LLAMA: (200, catalogue("model-a"))}, seen))
        assert result["available"] is False, bad
        assert "loopback" in result["errors"][LLAMA], bad
        assert specs(service) == [], bad
        assert service.vault.present[LLAMA] is False
        assert not any(":8080" in url for url, _t in seen), bad
    # Loopback spellings pass; trailing slash never doubles.
    for base in ("http://localhost:8080/v1/",
                 "http://127.5.0.9:8080/v1",
                 "http://[::1]:8080/v1"):
        service = make_service(urls={LLAMA: base,
                                     OLLAMA: URLS[OLLAMA]})
        seen = []
        result = detect_local_models(
            service,
            opener=opener_for(
                {LLAMA: (200, catalogue("model-a"))}, seen))
        assert result["available"] is True, base
        assert seen[0][0].endswith("/v1/models"), seen
        assert "//models" not in seen[0][0]


# ------------------------------------------- availability semantics
def test_rerank_only_clears_seeds_not_available():
    service = make_service()
    result = detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue("qwen3-reranker"))}))
    # Detected id survives for memory reranker attach...
    assert result["detected"][LLAMA] == ["qwen3-reranker"]
    assert result["reranker_available"] is True
    # ...but no chat claim, no seed placeholders, not present.
    assert result["available"] is False
    assert result["chat_available"] is False
    assert result["embedding_available"] is False
    assert specs(service) == []
    assert service.vault.present[LLAMA] is False
    assert "reranker" in result["notes"][LLAMA]


def test_embed_only_not_chat_available_but_detected():
    service = make_service()
    result = detect_local_models(service, opener=opener_for({
        OLLAMA: (200, catalogue("bge-m3"))}))
    assert result["detected"][OLLAMA] == ["bge-m3"]
    assert result["available"] is False
    assert result["embedding_available"] is True
    registered = specs(service, OLLAMA)
    assert [s.id for s in registered] == ["bge-m3"]
    assert registered[0].roles == (Role.EMBEDDINGS,)
    assert registered[0].modalities == ("text",)
    assert registered[0].tools is False
    # Router-usable (embeddings), so present; seeds replaced.
    assert service.vault.present[OLLAMA] is True


def test_mixed_providers_availability_and_presence():
    service = make_service()
    result = detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue("some-reranker")),
        OLLAMA: (200, catalogue("chat-model"))}))
    assert result["available"] is True
    assert result["reranker_available"] is True
    assert set(result["detected"]) == {LLAMA, OLLAMA}
    assert specs(service, LLAMA) == []
    assert service.vault.present[LLAMA] is False
    assert service.vault.present[OLLAMA] is True


def test_stale_registration_cleared_on_failed_reprobe():
    second_probes = [
        (404, "{}"), (503, "{}"),
        (200, catalogue()),                     # empty
        (200, "{malformed"),                    # malformed
        (200, json.dumps({"data": [{"id": 7}]})),  # unusable
        ConnectionRefusedError("gone"),         # raising
    ]
    for second in second_probes:
        service = make_service()
        first = detect_local_models(
            service, opener=opener_for(
                {LLAMA: (200, catalogue("chat-model"))}))
        assert first["available"] is True
        assert [s.id for s in specs(service)] == ["chat-model"]
        result = detect_local_models(
            service, opener=opener_for({LLAMA: second}))
        assert result["available"] is False, second
        assert LLAMA not in result["detected"], second
        assert specs(service) == [], second
        assert service.vault.present[LLAMA] is False
        assert result["errors"][LLAMA], second
    # base_url failure also withdraws presence + registration
    # (previously it continued with stale present=True).
    service = make_service()
    detect_local_models(service, opener=opener_for(
        {LLAMA: (200, catalogue("chat-model"))}))
    service.registry.base_boom = {LLAMA}
    result = detect_local_models(
        service, opener=opener_for(
            {LLAMA: (200, catalogue("chat-model"))}))
    assert result["available"] is False
    assert specs(service) == []
    assert service.vault.present[LLAMA] is False
    assert "base_url" in result["errors"][LLAMA]


def test_registration_failure_not_available():
    # replace always explodes: typed, not available, clear
    # attempt also named.
    service = make_service(
        replace_boom=lambda _pid, _specs: True)
    result = detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue("chat-model"))}))
    assert result["available"] is False
    assert result["detected"] == {}
    assert "RuntimeError" in result["errors"][LLAMA]
    assert "RuntimeError" in \
        result["errors"][f"{LLAMA}:clear_models"]
    assert service.vault.present[LLAMA] is False
    # replace explodes only for real specs: the clearing
    # replace still removes the seeds.
    service = make_service(
        replace_boom=lambda _pid, specs_: bool(specs_))
    result = detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue("chat-model"))}))
    assert result["available"] is False
    assert specs(service) == []


def test_set_present_failure_named_chat_still_registered():
    service = make_service(vault_boom=True)
    result = detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue("chat-model"))}))
    assert result["available"] is True
    assert [s.id for s in specs(service)] == ["chat-model"]
    assert "set_local_present" in ";".join(result["errors"])


# ------------------------------------------------- spec honesty
def test_chat_defaults_conservative():
    service = make_service()
    detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue("plain-text-model"))}))
    spec = specs(service)[0]
    assert Role.VISION not in spec.roles
    assert Role.PLANNER in spec.roles
    assert Role.EXECUTOR in spec.roles
    assert spec.modalities == ("text",)
    assert spec.context == 8192
    assert spec.tools is False
    assert spec.structured is False
    assert spec.quality <= 0.65
    assert spec.seed is False


def test_metadata_context_tools_vision_used():
    rows = [
        {"id": "meta-model", "context_length": 65536,
         "capabilities": ["completion", "tools", "vision"]},
        {"id": "params-model", "max_model_len": "32768",
         "supported_parameters": ["tools", "response_format"]},
        {"id": "nested-model", "meta": {"n_ctx": 16384},
         "architecture": {"modality": "text+image->text"}},
        {"id": "bool-context", "context_length": True},
        {"id": "huge-context", "context_length": 999999999},
    ]
    service = make_service()
    detect_local_models(service, opener=opener_for({
        LLAMA: (200, json.dumps({"data": rows}))}))
    by_id = {s.id: s for s in specs(service)}
    meta = by_id["meta-model"]
    assert meta.context == 65536 and meta.tools is True
    assert Role.VISION in meta.roles
    assert meta.modalities == ("text", "image")
    params = by_id["params-model"]
    assert params.context == 32768 and params.tools is True
    assert params.structured is True
    assert Role.VISION not in params.roles
    nested = by_id["nested-model"]
    assert nested.context == 16384
    assert Role.VISION in nested.roles
    # Bogus context claims fall back, never inflate.
    assert by_id["bool-context"].context == 8192
    assert by_id["huge-context"].context == 8192


def test_explicit_metadata_overrides_id_evidence():
    rows = [
        # -vl id but catalogue says text-only, no tools.
        {"id": "fake-vl-7b", "modalities": ["text"],
         "capabilities": ["completion"]},
        {"id": "also-vl-7b", "vision": False, "tools": False},
        # Plain id, explicit vision/tools booleans.
        {"id": "plain-7b", "vision": True, "tools": True},
    ]
    service = make_service()
    detect_local_models(service, opener=opener_for({
        LLAMA: (200, json.dumps({"data": rows}))}))
    by_id = {s.id: s for s in specs(service)}
    assert Role.VISION not in by_id["fake-vl-7b"].roles
    assert by_id["fake-vl-7b"].modalities == ("text",)
    assert by_id["fake-vl-7b"].tools is False
    assert Role.VISION not in by_id["also-vl-7b"].roles
    assert Role.VISION in by_id["plain-7b"].roles
    assert by_id["plain-7b"].modalities == ("text", "image")
    assert by_id["plain-7b"].tools is True


def test_vision_id_evidence_only():
    service = make_service()
    detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue(
            "qwen2.5-vl-7b", "llava-13b", "moondream2",
            "evolve-7b", "devlin-7b", "plain-7b"))}))
    vision = {s.id for s in specs(service)
              if Role.VISION in s.roles}
    assert vision == {"qwen2.5-vl-7b", "llava-13b",
                      "moondream2"}


def test_explicit_classification_beats_id_substrings():
    rows = [
        {"id": "embed-chat-7b",
         "capabilities": ["completion", "tools"]},
        {"id": "chatty-7b", "capabilities": ["embedding"]},
        {"id": "dual-7b",
         "capabilities": ["completion", "embedding"]},
        # Invariants beat metadata:
        {"id": "bge-m3", "capabilities": ["completion"]},
        {"id": "sneaky-reranker",
         "capabilities": ["completion", "tools"]},
    ]
    service = make_service()
    result = detect_local_models(service, opener=opener_for({
        LLAMA: (200, json.dumps({"data": rows}))}))
    by_id = {s.id: s for s in specs(service)}
    assert Role.EXECUTOR in by_id["embed-chat-7b"].roles
    assert Role.EMBEDDINGS not in \
        by_id["embed-chat-7b"].roles
    assert by_id["chatty-7b"].roles == (Role.EMBEDDINGS,)
    assert Role.EXECUTOR in by_id["dual-7b"].roles
    assert Role.EMBEDDINGS in by_id["dual-7b"].roles
    assert by_id["bge-m3"].roles == (Role.EMBEDDINGS,)
    assert "sneaky-reranker" not in by_id
    assert result["available"] is True
    assert result["embedding_available"] is True
    assert result["reranker_available"] is True
    # Detected keeps every id for memory attach.
    assert set(result["detected"][LLAMA]) == {
        row["id"] for row in rows}


# ------------------------------------------------------- helpers
def test_model_ids_sanitizes_detected_state():
    detected = {LLAMA: [
        "  spaced  ", "spaced", {"id": "row-model"},
        {"name": "named"}, 42, True, None, ["x"],
        {"id": ["y"]}, "bad\nid", "", "   "]}
    assert _model_ids(detected, LLAMA) == [
        "spaced", "row-model", "named"]
    assert _model_ids({LLAMA: "single"}, LLAMA) == ["single"]
    assert _model_ids({LLAMA: {"id": "one"}}, LLAMA) == ["one"]
    assert _model_ids({LLAMA: 42}, LLAMA) == []
    assert _model_ids(None, LLAMA) == []
    assert _model_ids(detected, None) == []
    many = {LLAMA: [f"m-{i}" for i in range(400)]}
    assert len(_model_ids(many, LLAMA)) == 256


def test_detected_models_shapes():
    ready_map = {LLAMA: ["a"]}
    assert _detected_models(
        {"status": "ready", "detected": ready_map}) == \
        (ready_map, True)
    assert _detected_models(
        {"status": " Ready ", **ready_map}) == \
        (ready_map, True)
    assert _detected_models(ready_map) == (ready_map, True)
    assert _detected_models({"detected": {}}) == ({}, True)
    for status in ("probing", "error", "not_probed",
                   " Probing "):
        detected, ready = _detected_models(
            {"status": status, "detected": ready_map})
        assert ready is False and detected == ready_map
    assert _detected_models(None) == ({}, False)
    assert _detected_models({}) == ({}, False)
    assert _detected_models({"status": "ready"}) == ({}, True)
    assert _detected_models(
        {"detected": "junk"}) == ({}, False)


def test_memory_model_non_loopback_base_refused():
    service = make_service(urls={
        LLAMA: "https://example.com/v1",
        OLLAMA: URLS[OLLAMA]})
    errors = {}
    result = make_memory_embedder(
        service, {"detected": {LLAMA: ["bge-m3"]}},
        errors=errors)
    assert result is None
    assert "loopback" in errors[LLAMA]
    errors = {}
    result = make_memory_reranker(
        service, {"detected": {LLAMA: ["qwen3-reranker"]}},
        errors=errors)
    assert result is None
    assert "loopback" in errors[LLAMA]


def test_preference_called_after_detection_and_failure():
    calls = []

    def pref():
        calls.append(1)
        return {"preferred": "chat-model", "pinned": []}

    service = make_service(pref=pref)
    result = detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue("chat-model"))}))
    assert result["local_preference"]["preferred"] == \
        "chat-model"
    # Also after a clearing failure, so stale pins drop.
    detect_local_models(service, opener=opener_for({}))
    assert len(calls) == 2

    def boom_pref():
        raise RuntimeError("pref exploded")

    service = make_service(pref=boom_pref)
    result = detect_local_models(service, opener=opener_for({
        LLAMA: (200, catalogue("chat-model"))}))
    assert result["available"] is True
    assert "RuntimeError" in \
        result["local_preference"]["error"]


def test_register_direct_guards():
    service = make_service()
    try:
        _register_local_models(service, "openrouter",
                               ["model-a"])
        raise AssertionError("cloud provider accepted")
    except ValueError:
        pass
    # Empty registration clears seeds; single string works;
    # duplicates and junk rows never register twice/phantom.
    assert _register_local_models(service, LLAMA, []) == []
    assert specs(service) == []
    registered = _register_local_models(
        service, LLAMA,
        ["one-model", "one-model", {"id": "two-model"}, 42])
    assert [s.id for s in registered] == ["one-model",
                                          "two-model"]
    registered = _register_local_models(
        service, OLLAMA, "single-model")
    assert [s.id for s in registered] == ["single-model"]


def test_no_redirect_handler_refuses(monkeypatch):
    # observer41: the urllib opener is gone; the catalogue
    # probe is pinned_fetch with max_redirects=0, so a 302
    # returns as its status and is never followed off-box.
    import friday.safety.web_fetch as wf
    import friday.wiring as wiring

    seen = {}

    def fake_fetch(method, url, **kw):
        seen.update(method=method, url=url, kw=kw)
        return types.SimpleNamespace(status=302, body=b"")

    monkeypatch.setattr(wf, "pinned_fetch", fake_fetch)
    status, body = wiring._fetch_local_catalogue(
        "http://127.0.0.1:8080/v1", 1.5)
    assert (status, body) == (302, "")
    assert seen["method"] == "GET"
    assert seen["url"] == "http://127.0.0.1:8080/v1/models"
    assert seen["kw"]["allow_loopback"] is True
    assert seen["kw"]["max_redirects"] == 0
    assert seen["kw"]["timeout"] == 1.5


def test_real_catalogue_opener_has_no_proxy(monkeypatch):
    # No proxy environment is consulted by construction:
    # pinned_fetch is the only transport and it takes no
    # proxy argument from this lane.
    import friday.safety.web_fetch as wf
    import friday.wiring as wiring

    seen = {}

    def fake_fetch(method, url, **kw):
        seen.update(kw)
        return types.SimpleNamespace(
            status=200, body=b'{"data": []}')

    monkeypatch.setattr(wf, "pinned_fetch", fake_fetch)
    status, body = wiring._fetch_local_catalogue(
        "http://127.0.0.1:11434/v1", 2.0)
    assert status == 200 and "data" in body
    assert "proxy" not in seen
    assert seen["allow_loopback"] is True
    assert seen["max_redirects"] == 0


def test_concurrent_detect_serialized():
    entered = []
    release_first = threading.Event()
    first_entered = threading.Event()

    def opener(url, _timeout):
        if ":8080" not in url:
            return 404, "{}"
        entered.append(url)
        if len(entered) == 1:
            first_entered.set()
            assert release_first.wait(10)
            return 200, catalogue("first-model")
        return 200, catalogue("second-model")

    service = make_service()
    results = {}

    def run(name):
        results[name] = detect_local_models(
            service, opener=opener)

    first = threading.Thread(target=run, args=("first",))
    second = threading.Thread(target=run, args=("second",))
    first.start()
    assert first_entered.wait(10)
    second.start()
    # Audit-probe23: an identical concurrent detect coalesces
    # onto the in-flight probe -- it must not enter its
    # opener (and so cannot interleave register/present)
    # while the first probe is still in flight, and it does
    # not queue a second full probe behind it.
    second.join(0.3)
    assert len(entered) == 1
    release_first.set()
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert len(entered) == 1
    # Both callers see the one probe's result; registry and
    # presence match it. A later sequential detect (below in
    # probe23 holdouts) still probes fresh.
    assert [s.id for s in specs(service)] == ["first-model"]
    assert service.vault.present[LLAMA] is True
    assert results["second"]["detected"][LLAMA] == \
        ["first-model"]
    assert results["second"].get("coalesced") is True
