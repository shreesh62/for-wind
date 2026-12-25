"""Memory layer.

Production deep memory is singular, not a set of JSON tier
stores: ProfileMemory kinds (event = episodic, fact =
semantic, preference = procedural) plus MemoryBrain's own
working/episodic/semantic/people/procedural tiers with
per-domain consent and scoped forget. The tier views on
``friday.api.singular.SingularMemory`` expose that one store
through the legacy tier surface; the former
episodic/semantic/procedural/working JSON modules duplicated
it (cwd-relative, outside forget-everything and the secret
screen) and were retired 2026-12-25.

What remains here: the uniform entry/store interfaces, the
retrieval router + its factory, and the bounded kernel
memories (failure/capability/preference) registered with it.
"""

from friday.memory.interfaces import MemoryEntry, MemoryStore, MemoryTier

__all__ = [
    "MemoryEntry",
    "MemoryStore",
    "MemoryTier",
]
