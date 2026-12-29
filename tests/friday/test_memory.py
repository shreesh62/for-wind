"""Tests for friday.memory stores/interfaces (tier stores
retired 2026-12-25; tier views pinned in
test_overnight_memtiers_holdouts.py)."""

import tempfile
import time
import pytest

from friday.memory.interfaces import MemoryEntry, MemoryTier
from friday.memory.stores import JSONFileStore


@pytest.fixture
def tmp_dir():
    """Provide a temporary directory for test files."""
    with tempfile.TemporaryDirectory() as d:
        yield d


class TestJSONFileStore:
    """Test the JSON file-backed store."""

    def test_store_and_retrieve(self, tmp_dir):
        store = JSONFileStore(f"{tmp_dir}/test.json")
        entry = MemoryEntry(
            content="Python is a programming language",
            tier=MemoryTier.SEMANTIC,
            tags=["programming"],
        )
        store.store(entry)

        results = store.retrieve("python programming")
        assert [r.content for r in results] == [
            "Python is a programming language"]

    def test_retrieve_by_relevance(self, tmp_dir):
        store = JSONFileStore(f"{tmp_dir}/test.json")
        store.store(MemoryEntry(content="cats are cute animals", tier=MemoryTier.SEMANTIC))
        store.store(MemoryEntry(content="python is a snake", tier=MemoryTier.SEMANTIC))
        store.store(MemoryEntry(content="python programming language", tier=MemoryTier.SEMANTIC))

        results = store.retrieve("python", top_k=2)
        assert [r.content for r in results] == [
            "python programming language", "python is a snake"]

    def test_delete(self, tmp_dir):
        store = JSONFileStore(f"{tmp_dir}/test.json")
        entry_id = store.store(MemoryEntry(content="deleteme", tier=MemoryTier.WORKING))

        assert store.count() == 1
        assert store.delete(entry_id) is True
        assert store.count() == 0

    def test_list_recent(self, tmp_dir):
        store = JSONFileStore(f"{tmp_dir}/test.json")
        store.store(MemoryEntry(content="first", tier=MemoryTier.EPISODIC, timestamp=1.0))
        store.store(MemoryEntry(content="second", tier=MemoryTier.EPISODIC, timestamp=2.0))
        store.store(MemoryEntry(content="third", tier=MemoryTier.EPISODIC, timestamp=3.0))

        recent = store.list_recent(limit=2)
        assert len(recent) == 2
        assert recent[0].content == "third"

    def test_persistence(self, tmp_dir):
        path = f"{tmp_dir}/persist.json"
        store1 = JSONFileStore(path)
        store1.store(MemoryEntry(content="persist this", tier=MemoryTier.SEMANTIC))

        # New instance should load from file
        store2 = JSONFileStore(path)
        assert store2.count() == 1
        results = store2.retrieve("persist")
        assert len(results) == 1

    def test_bounded_growth(self, tmp_dir):
        store = JSONFileStore(f"{tmp_dir}/bounded.json", max_entries=5)
        for i in range(10):
            store.store(MemoryEntry(content=f"entry {i}", tier=MemoryTier.WORKING))

        assert store.count() == 5  # Oldest pruned

    def test_expired_entries_excluded(self, tmp_dir):
        store = JSONFileStore(f"{tmp_dir}/expire.json")
        store.store(MemoryEntry(
            content="expired", tier=MemoryTier.WORKING,
            expires_at=time.time() - 100,  # Already expired
        ))
        store.store(MemoryEntry(content="valid", tier=MemoryTier.WORKING))

        results = store.retrieve("expired")
        assert len(results) == 0  # Expired entries excluded


