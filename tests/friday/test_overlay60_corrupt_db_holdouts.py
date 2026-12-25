"""Overlay60 holdouts: corrupt/locked SQLite stores never crash
boot, on any platform. Simulates the Windows failure where an
open handle makes renaming the corrupt file fail."""
import pathlib

import pytest

GARBAGE = b"not a database at all" * 50


def _corrupt(path, data=GARBAGE):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_cloudqueue_corrupt_variants(tmp_path):
    from friday.cloudqueue import LocalQueue
    for name, data in [("garbage", GARBAGE),
                       ("tiny", b"x"),
                       ("header_only", b"SQLite format 3\x00" + b"\x00" * 84),
                       ("truncated", b"SQLite format 3\x00" + GARBAGE)]:
        d = tmp_path / name
        _corrupt(d / "cloud-queue.db", data)
        q = LocalQueue(d)
        # 1-byte file is treated by SQLite as a fresh DB;
        # every other variant must quarantine. None may crash.
        assert q.quarantined or name == "tiny", name
        q.enqueue("fresh", idempotency_key="f1")
        assert q.get("f1").status == "queued_local"
        q.close()


def test_cloudqueue_unmovable_corrupt_db_windows(tmp_path, monkeypatch):
    """Rename of the corrupt file fails (locked/open handle):
    store must fall back, not raise DatabaseError."""
    from friday.cloudqueue import LocalQueue
    _corrupt(tmp_path / "cloud-queue.db")
    real_replace = pathlib.Path.replace

    def locked(self, target):
        if self.name == "cloud-queue.db":
            raise PermissionError("file in use")
        return real_replace(self, target)

    monkeypatch.setattr(pathlib.Path, "replace", locked)
    q = LocalQueue(tmp_path)
    assert q.quarantined == "unmovable"
    q.enqueue("still works", idempotency_key="w1")
    assert q.get("w1").status == "queued_local"
    q.close()


def test_cloudqueue_healthy_preserved_and_sidecars_quarantined(tmp_path):
    from friday.cloudqueue import LocalQueue
    q = LocalQueue(tmp_path)
    q.enqueue("keep me", idempotency_key="k1")
    q.close()
    q2 = LocalQueue(tmp_path)
    assert q2.quarantined is None
    assert q2.get("k1").goal == "keep me"
    q2.close()
    # corrupt main + stale sidecars: all move aside together
    _corrupt(tmp_path / "cloud-queue.db")
    (tmp_path / "cloud-queue.db-wal").write_bytes(GARBAGE)
    (tmp_path / "cloud-queue.db-shm").write_bytes(GARBAGE)
    q3 = LocalQueue(tmp_path)
    assert q3.quarantined and q3.quarantined != "unmovable"
    # SQLite itself discards invalid -wal/-shm on open; the
    # corrupt main file must be preserved aside.
    assert pathlib.Path(q3.quarantined).exists()
    q3.enqueue("after", idempotency_key="a1")
    assert q3.get("a1").status == "queued_local"
    q3.close()


def test_repeated_corruption_same_second_unique_quarantine(tmp_path):
    from friday.cloudqueue import LocalQueue
    seen = set()
    for _ in range(3):
        _corrupt(tmp_path / "cloud-queue.db")
        q = LocalQueue(tmp_path)
        assert q.quarantined not in seen
        seen.add(q.quarantined)
        q.close()


@pytest.mark.parametrize("relpath,make", [
    ("memory/memory.db",
     lambda d: __import__("friday.brain.memory", fromlist=["x"])
     .ProfileMemory(d)),
    ("router.db",
     lambda d: __import__("friday.router.quota", fromlist=["x"])
     .QuotaLedger(d)),
    ("brain.db",
     lambda d: __import__("friday.brain.agents", fromlist=["x"])
     .CheckpointStore(d)),
    ("escalation.db",
     lambda d: __import__("friday.escalation.core", fromlist=["x"])
     .MemoryBridge(d)),
    ("memory_brain.db",
     lambda d: __import__("friday.memory_brain.core", fromlist=["x"])
     .MemoryBrain(d)),
    ("people_knowledge.db",
     lambda d: __import__("friday.memory_import.knowledge",
                          fromlist=["x"]).PeopleKnowledge(d)),
    ("memory_import.db",
     lambda d: __import__("friday.memory_import.store", fromlist=["x"])
     .MemoryImportStore(d)),
])
def test_every_store_survives_corrupt_db(tmp_path, relpath, make):
    _corrupt(tmp_path / relpath)
    store = make(tmp_path)  # must not raise
    # Quarantine is a real preserved file, not just a truthy
    # flag: the corrupt bytes are kept aside for inspection.
    quarantined = getattr(store, "quarantined", None)
    assert quarantined
    assert pathlib.Path(quarantined).is_file()


def test_scheduler_survives_corrupt_db(tmp_path):
    from friday.brain.scheduler import Scheduler
    from friday.profile import Profile, ProfileGate
    _corrupt(tmp_path / "brain.db")
    # Sched24 made a real gate mandatory (gate=None fails closed);
    # corrupt-DB survival is still the behaviour under test.
    gate = ProfileGate(Profile(user_name="T"))
    sched = Scheduler(tmp_path, gate=gate, runner=None)
    assert sched.quarantined
    assert pathlib.Path(sched.quarantined).is_file()
