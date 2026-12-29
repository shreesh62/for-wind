"""Live verification of semantic memory with NVIDIA embeddings.

Run: python scripts/verify_semantic_memory.py
"""

import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


import tempfile


def main() -> int:
    if ((os.environ.get("FRIDAY_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on") or (os.environ.get("JARVIS_DRY_RUN") or "").strip(" \t\r\n\f\v\ufeff\u200b\u200c\u200d").lower() in ("1", "true", "yes", "on")):
        print("[abort] FRIDAY_DRY_RUN=1: live script will not "
              "override the safety setting")
        return 2
    from friday.models.providers.nvidia_provider import NvidiaProvider
    from friday.memory.semantic import SemanticMemory, Fact
    try:
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parent.parent / '.env')
    except Exception:
        pass
    print("=" * 55)
    print("Semantic Memory — Live Embedding Verification")
    print("=" * 55)

    nvidia = NvidiaProvider()
    print(f"\nNVIDIA available: {nvidia.available}")
    if nvidia.available is not True:
        print("[FAIL] NVIDIA provider unavailable; embeddings "
              "cannot be verified")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        sem = SemanticMemory(f"{tmp}/sem.json", embedding_provider=nvidia)
        print(f"Embeddings enabled: {sem.has_embeddings}")
        if sem.has_embeddings is not True:
            print("[FAIL] embeddings not enabled")
            return 1

        # Add facts
        print("\nAdding facts...")
        facts = [
            Fact(content="The user prefers DOM access over screenshots", category="preference"),
            Fact(content="FRIDAY uses NVIDIA NIM as primary model provider", category="general"),
            Fact(content="The capital of France is Paris", category="general"),
            Fact(content="Python is the primary language for the backend", category="general"),
        ]
        sem.add_facts(facts)
        print(f"Stored {sem.total_facts} facts")

        # Semantic search
        print("\n--- Semantic Search Test ---")
        query = "how should the system perceive the screen?"
        print(f"Query: {query}")
        results = sem.search(query, top_k=2)
        for i, r in enumerate(results, 1):
            print(f"{i}. [{r.category}] {r.content}")

        print("\n--- Another Query ---")
        query2 = "what model does FRIDAY use?"
        print(f"Query: {query2}")
        results2 = sem.search(query2, top_k=2)
        for i, r in enumerate(results2, 1):
            print(f"{i}. [{r.category}] {r.content}")

    print("\n" + "=" * 55)
    print("Verification complete.")
    print("=" * 55)
    ok = bool(results and results2
              and "DOM" in results[0].content
              and "NVIDIA" in results2[0].content)
    if not ok:
        print("[FAIL] semantic ranking did not surface the "
              "expected facts first")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
