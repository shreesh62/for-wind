"""Run26 holdouts: equal-timestamp recall ordering,
placeholder collapse in failure records, placeholder
stripping in search queries."""
from friday.memory.failure_memory import (
    FailureMemory, FailureRecord)
from friday.memory_brain import MemoryBrain
from friday.planner.query_extractor import extract_search_query


def test_equal_timestamp_recall_keeps_insertion_order(tmp_path):
    # Coarse clock granularity (Windows) can give every
    # item the same ts; equal-relevance order must be
    # insertion order, never bm25 fetch order.
    b = MemoryBrain(
        tmp_path, clock=lambda: 1_700_000_000.0,
        consent={"whatsapp": True, "instagram": True,
                 "gmail": True})
    relevant = [
        "Friend One birthday is 12 January, loves chocolate cake",
        "Friend One birthday party at home with chocolate cake",
        "Buy chocolate cake for Friend One birthday",
    ]
    irrelevant = [
        "Quarterly tax filing deadline for the business",
        "Recipe for tomato pasta with basil",
    ]
    for text in relevant + irrelevant:
        b.remember(text, domain="friends", importance=0.8)
    pack = b.pack_context(
        "Friend One birthday chocolate cake",
        token_budget=500)
    assert [p["text"] for p in pack["packed"]] == relevant
    items = b.recall(
        "Friend One birthday chocolate cake")["items"]
    assert [i["text"] for i in items[:3]] == relevant


def test_failure_record_placeholder_variants_collapse(tmp_path):
    for req, msg in [
            ("api_key: abc123secret", "token=[redacted]"),
            ("login failed, password is hunter2secret",
             "otp <redacted>"),
            ("token=<redacted>", "password=[redacted-key]")]:
        record = FailureRecord(requirement=req, message=msg)
        assert record.requirement == "[redacted]", req
        assert record.message == "[redacted]", msg
    # Benign fields keep their text.
    record = FailureRecord(
        requirement="login page did not load",
        message="password field was empty")
    assert record.requirement == "login page did not load"
    assert record.message == "password field was empty"
    # Secret-bearing requirement still matches its record.
    memory = FailureMemory(
        store_path=str(tmp_path / "failures.json"))
    memory.record_failure(
        requirement="api_key: abc123secret")
    assert memory.has_failed_before(
        "api_key: abc123secret") is True
    assert memory.recall()[0].requirement == "[redacted]"


def test_query_extractor_placeholder_variants():
    assert extract_search_query(
        "find my token is abc123secret") == "my token is"
    assert extract_search_query(
        "please search best laptops") == "best laptops"
    out = extract_search_query(
        "find laptops password is hunter2x")
    assert "hunter2x" not in out
    assert "redacted" not in out.lower()
    # Benign bracketed query, no secret: brackets stay.
    assert extract_search_query(
        "find [redacted] meaning") == "[redacted] meaning"
