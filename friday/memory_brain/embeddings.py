"""Embedding adapter: real local model primary, hashing fallback.

Dec 2026: EmbeddingGemma2 / Qwen3-Embedding via llama.cpp or
Ollama OpenAI-compatible /v1/embeddings (loopback only), Cloudflare
EmbeddingGemma2 overflow for personal data, Qwen3-Reranker after
RRF. Hashing embeddings remain only as an explicitly labelled
fallback. A/B harness compares embedders on labelled recall sets.
"""
from __future__ import annotations

import json
import math
import urllib.request
from typing import Callable, List, Optional, Sequence

from friday.memory_brain.core import cosine, embed as hashing_embed

MODELS = ("embeddinggemma-2", "qwen3-embedding", "bge-m3")
RERANKER = "qwen3-reranker"


class HashingEmbedder:
    name = "hashing-v1-fallback"

    def embed(self, text: str) -> List[float]:
        return hashing_embed(text)


class HttpEmbedder:
    """OpenAI-compatible embeddings endpoint (loopback or
    Cloudflare). Transport injectable for tests."""

    def __init__(self, base_url: str, model: str, *,
                 api_key: str = "", transport=None,
                 name: str = "") -> None:
        host = base_url.split("/")[2] if "://" in base_url else ""
        if host.split(":")[0] not in ("127.0.0.1", "localhost") \
                and "cloudflare.com" not in host:
            raise ValueError(
                "embedding endpoint must be loopback or Cloudflare; "
                "personal memory does not go to random hosts")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.name = name or f"{model}@http"
        self._api_key = api_key
        self._transport = transport

    def embed(self, text: str) -> List[float]:
        payload = {"model": self.model, "input": text}
        if self._transport is not None:
            data = self._transport(self.base_url + "/embeddings",
                                   payload)
        else:
            req = urllib.request.Request(
                self.base_url + "/embeddings",
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json",
                         **({"Authorization":
                             f"Bearer {self._api_key}"}
                            if self._api_key else {})})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode())
        vec = data["data"][0]["embedding"]
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class Qwen3Reranker:
    """Optional rerank after RRF; scorer injectable for tests."""

    name = RERANKER

    def __init__(self, scorer: Optional[Callable] = None) -> None:
        self._scorer = scorer

    def rerank(self, query: str, texts: Sequence[str]) -> List[int]:
        if self._scorer is None:
            raise RuntimeError(
                "qwen3-reranker model not wired; RRF order stands")
        scores = [self._scorer(query, t) for t in texts]
        return sorted(range(len(texts)), key=lambda i: -scores[i])


def embedding_ab(embedders: dict, cases: Sequence[dict]) -> dict:
    """A/B harness: cases = [{query, relevant: [texts], pool}].
    Reports recall@k and MRR per embedder; hashing included as
    the labelled baseline, never silently primary."""
    report = {}
    for name, embedder in embedders.items():
        hits = mrr = 0.0
        for case in cases:
            qv = embedder.embed(case["query"])
            ranked = sorted(
                case["pool"],
                key=lambda t: -cosine(qv, embedder.embed(t)))
            relevant = set(case["relevant"])
            top = ranked[:5]
            hits += len([t for t in top if t in relevant]) / max(
                1, len(relevant))
            for rank, text in enumerate(ranked, start=1):
                if text in relevant:
                    mrr += 1.0 / rank
                    break
        n = max(1, len(cases))
        report[name] = {"recall_at_5": round(hits / n, 4),
                        "mrr": round(mrr / n, 4), "cases": len(cases)}
    return report
