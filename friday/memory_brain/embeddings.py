"""Embedding adapter: real local model primary, hashing fallback.

Dec 2026: EmbeddingGemma2 / Qwen3-Embedding / BGE-M3 via
llama.cpp or Ollama OpenAI-compatible /v1/embeddings, attached by
friday.wiring.attach_memory_models when detected locally.
Production wiring only ever builds loopback embedders/rerankers:
personal memory text never goes to a cloud embedding endpoint
(HttpEmbedder additionally accepts a Cloudflare host for explicit
non-memory callers; HttpReranker is loopback-only). A detected
llama.cpp reranker re-orders top recall candidates after RRF.
Hashing embeddings remain only as an explicitly labelled
fallback. A/B harness compares embedders on labelled recall sets.
"""
from __future__ import annotations

import json
import math
import urllib.request
from typing import List, Sequence

from friday.memory_brain.core import embed as hashing_embed

MODELS = ("embeddinggemma-2", "qwen3-embedding", "bge-m3")
RERANKER = "qwen3-reranker"

# Bounds: personal-memory text sent to a model endpoint is capped so a
# single huge note cannot blow up request size or latency. Truncation
# is silent-but-documented here; callers needing full text chunk first.
EMBED_MAX_INPUT_CHARS = 8000
EMBED_MAX_DIM = 8192
RERANK_MAX_CANDIDATES = 64
RERANK_MAX_QUERY_CHARS = 2000
RERANK_MAX_TEXT_CHARS = 4000
TIMEOUT_MIN_S = 0.1
TIMEOUT_MAX_S = 60.0


def _is_finite(value) -> bool:
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _clamp_timeout(timeout_s) -> float:
    if isinstance(timeout_s, bool) or \
            not isinstance(timeout_s, (int, float)) or \
            not _is_finite(timeout_s):
        raise ValueError("timeout_s must be a finite number")
    return min(max(float(timeout_s), TIMEOUT_MIN_S), TIMEOUT_MAX_S)


def _finite_number(value) -> bool:
    return not isinstance(value, bool) and \
        isinstance(value, (int, float)) and _is_finite(value)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A loopback endpoint must not redirect personal memory
    traffic (or the response we trust) to another host: the
    loopback/Cloudflare check on the configured URL is void
    if urllib silently follows a 3xx elsewhere."""
    def redirect_request(self, req, fp, code, msg, headers,
                         newurl):
        raise ValueError(
            f"embedding/rerank endpoint redirected ({code}); "
            "refusing to follow it off the configured host")


def _post_json(url: str, payload: dict, timeout_s: float,
               api_key: str = ""):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(
            "utf-8", "replace"),
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {api_key}"}
                    if api_key else {})})
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(req, timeout=timeout_s) as resp:
        from friday.safety.web_fetch import capped_read
        raw = capped_read(resp, 8_000_000)
        try:
            def _no_dupes(pairs):
                obj = {}
                for k, v in pairs:
                    if k in obj:
                        raise ValueError(
                            "duplicate JSON key in response")
                    obj[k] = v
                return obj
            return json.loads(raw.decode("utf-8"),
                              object_pairs_hook=_no_dupes)
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError(
                "endpoint returned a non-JSON response") from exc


def _require_text(value, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{what} must be a string")
    # Lone surrogates cannot be JSON/UTF-8 encoded for the wire.
    return value.encode("utf-8", "replace").decode("utf-8")


def _validated_base_url(base_url, *, allow_cloudflare: bool,
                        what: str) -> str:
    """Loopback (or Cloudflare for the embedder) base URL with
    no embedded credentials, query, or fragment: credentials
    in a URL leak into logs/errors, and a query/fragment
    silently breaks the appended /embeddings path."""
    from urllib.parse import urlparse
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError(f"{what} endpoint must be a URL string")
    if len(base_url) > 2000:
        raise ValueError(f"{what} endpoint URL too long")
    parsed = urlparse(base_url.strip())
    if parsed.username or parsed.password or parsed.query \
            or parsed.fragment:
        raise ValueError(
            f"{what} endpoint must not carry credentials, a "
            "query, or a fragment")
    try:
        _port = parsed.port
    except ValueError:
        raise ValueError(
            f"{what} endpoint has an invalid port") from None
    host = (parsed.hostname or "").lower()
    loopback = host in ("127.0.0.1", "localhost", "::1")
    cloudflare = allow_cloudflare and (
        host == "cloudflare.com"
        or host.endswith(".cloudflare.com"))
    if not ((loopback and parsed.scheme in ("http", "https"))
            or (cloudflare and parsed.scheme == "https")):
        raise ValueError(
            f"{what} endpoint must be "
            + ("loopback or Cloudflare; personal memory does "
               "not go to random hosts" if allow_cloudflare
               else "loopback only; personal memory text does "
                    "not leave this machine"))
    return base_url.strip().rstrip("/")


def _validated_model(model, what: str = "model") -> str:
    if not isinstance(model, str) or not model.strip():
        raise ValueError(f"{what} must be a non-empty string")
    if len(model) > 500:
        raise ValueError(f"{what} name too long")
    return model.strip()


class HashingEmbedder:
    name = "hashing-v1-fallback"

    def embed(self, text: str) -> List[float]:
        return hashing_embed(_require_text(text, "embedding input"))


class HttpEmbedder:
    """OpenAI-compatible embeddings endpoint (loopback or
    Cloudflare). Transport injectable for tests:
    transport(url, payload) -> parsed JSON.

    Input text is truncated to EMBED_MAX_INPUT_CHARS characters.
    timeout_s must be finite and is clamped to
    [TIMEOUT_MIN_S, TIMEOUT_MAX_S] seconds. Malformed responses
    raise ValueError with a specific message, never a KeyError,
    TypeError, or a NaN/zero vector handed to the caller.
    """

    def __init__(self, base_url: str, model: str, *,
                 api_key: str = "", transport=None,
                 name: str = "", timeout_s: float = 10.0) -> None:
        self.base_url = _validated_base_url(
            base_url, allow_cloudflare=True, what="embedding")
        self.model = _validated_model(model)
        if not isinstance(api_key, str) or len(api_key) > 4096 \
                or any(c in api_key for c in "\r\n\x00"):
            raise ValueError("api_key must be a string")
        if not isinstance(name, str) or len(name) > 500:
            raise ValueError("name must be a string")
        self.name = name or f"{self.model}@http"
        self.timeout_s = _clamp_timeout(timeout_s)
        self._api_key = api_key
        self._transport = transport

    def embed(self, text: str) -> List[float]:
        text = _require_text(text, "embedding input")
        payload = {"model": self.model,
                   "input": text[:EMBED_MAX_INPUT_CHARS]}
        if self._transport is not None:
            data = self._transport(self.base_url + "/embeddings",
                                   payload)
        else:
            data = _post_json(self.base_url + "/embeddings", payload,
                              self.timeout_s, self._api_key)
        return self._validated_vector(data)

    @staticmethod
    def _validated_vector(data) -> List[float]:
        if not isinstance(data, dict):
            raise ValueError(
                "embedding response must be a JSON object")
        from friday.memory.interfaces import \
            explicit_failure_payload
        if explicit_failure_payload(data):
            raise ValueError(
                "embedding endpoint reported an error")
        rows = data.get("data")
        if not isinstance(rows, list) or not rows:
            raise ValueError(
                "embedding response 'data' must be a non-empty list")
        first = rows[0]
        if not isinstance(first, dict):
            raise ValueError(
                "embedding response 'data[0]' must be an object")
        vec = first.get("embedding")
        if not isinstance(vec, list) or not vec:
            raise ValueError(
                "embedding must be a non-empty list of numbers")
        if len(vec) > EMBED_MAX_DIM:
            raise ValueError(
                f"embedding dimension {len(vec)} exceeds "
                f"maximum {EMBED_MAX_DIM}")
        values = []
        for i, value in enumerate(vec):
            if not _finite_number(value):
                raise ValueError(
                    f"embedding[{i}] must be a finite number, "
                    f"got {type(value).__name__}")
            values.append(float(value))
        # Scale before squaring so huge-but-finite components do not
        # overflow to an inf norm.
        scale = max(abs(v) for v in values)
        if scale == 0.0:
            raise ValueError("embedding must have non-zero norm")
        scaled = [v / scale for v in values]
        norm = math.sqrt(sum(v * v for v in scaled))
        return [v / norm for v in scaled]


class HttpReranker:
    """llama.cpp-style /rerank endpoint, loopback ONLY.

    Reranking sends the query plus candidate memory texts, so unlike
    the embedder there is no Cloudflare allowance: personal memory
    text stays on this machine. Transport injectable for tests:
    transport(url, payload) -> parsed JSON.

    At most RERANK_MAX_CANDIDATES texts are sent (query truncated to
    RERANK_MAX_QUERY_CHARS, each text to RERANK_MAX_TEXT_CHARS);
    texts beyond the cap keep their original order after the
    reranked head. timeout_s must be finite and is clamped to
    [TIMEOUT_MIN_S, TIMEOUT_MAX_S] seconds.
    """

    def __init__(self, base_url: str, model: str, *,
                 transport=None, name: str = "",
                 timeout_s: float = 20.0) -> None:
        self.base_url = _validated_base_url(
            base_url, allow_cloudflare=False, what="reranker")
        self.model = _validated_model(model)
        if not isinstance(name, str) or len(name) > 500:
            raise ValueError("name must be a string")
        self.name = name or f"{self.model}@http-rerank"
        self.timeout_s = _clamp_timeout(timeout_s)
        self._transport = transport

    def rerank(self, query: str, texts: Sequence[str]) -> List[int]:
        query = _require_text(query, "rerank query")
        if isinstance(texts, (str, bytes)) or texts is None:
            raise ValueError("rerank texts must be a sequence of "
                             "strings")
        # Bounded consumption: an unbounded generator must not
        # be materialised whole to rerank a capped head.
        from itertools import islice
        texts = list(islice(texts, 10001))
        if len(texts) > 10000:
            # Dropping the tail would return a "permutation"
            # that silently omits candidates.
            raise ValueError("rerank texts exceed 10000 bound")
        for i, text in enumerate(texts):
            _require_text(text, f"rerank texts[{i}]")
        if not texts:
            return []
        head = texts[:RERANK_MAX_CANDIDATES]
        payload = {"model": self.model,
                   "query": query[:RERANK_MAX_QUERY_CHARS],
                   "documents": [t[:RERANK_MAX_TEXT_CHARS]
                                 for t in head],
                   "top_n": len(head)}
        if self._transport is not None:
            data = self._transport(self.base_url + "/rerank", payload)
        else:
            data = _post_json(self.base_url + "/rerank", payload,
                              self.timeout_s)
        ranked = self._validated_order(data, len(head))
        # Beyond-cap texts were never sent; they keep original order
        # after the reranked head, so the result is always a
        # permutation of range(len(texts)).
        return ranked + list(range(len(head), len(texts)))

    @staticmethod
    def _validated_order(data, sent: int) -> List[int]:
        # llama.cpp shapes: {"results": [{"index": i,
        # "relevance_score": s}, ...]} or a bare list of
        # {"index": i, "score": s}.
        if isinstance(data, dict):
            from friday.memory.interfaces import \
                explicit_failure_payload
            if explicit_failure_payload(data):
                raise ValueError(
                    "rerank endpoint reported an error")
            rows = data.get("results")
            if not isinstance(rows, list):
                raise ValueError(
                    "rerank response 'results' must be a list")
        elif isinstance(data, list):
            rows = data
        else:
            raise ValueError(
                "rerank response must be an object with 'results' "
                "or a list")
        scored = []
        seen = set()
        for pos, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(
                    f"rerank result {pos} must be an object")
            index = row.get("index")
            if isinstance(index, bool) or \
                    not isinstance(index, int):
                raise ValueError(
                    f"rerank result {pos} 'index' must be an "
                    "integer")
            if not 0 <= index < sent:
                raise ValueError(
                    f"rerank result index {index} out of range "
                    f"for {sent} documents sent")
            if index in seen:
                raise ValueError(
                    f"rerank result index {index} duplicated")
            seen.add(index)
            if "relevance_score" in row:
                score = row["relevance_score"]
            elif "score" in row:
                score = row["score"]
            else:
                raise ValueError(
                    f"rerank result {pos} has no "
                    "'relevance_score' or 'score'")
            if not _finite_number(score):
                raise ValueError(
                    f"rerank score for index {index} must be a "
                    "finite number")
            scored.append((index, float(score)))
        # Best first; ties keep original document order.
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        ranked = [index for index, _ in scored]
        # Partial top_n is honest: documents the server did not
        # return keep their original order after the ranked ones.
        ranked.extend(i for i in range(sent) if i not in seen)
        return ranked


