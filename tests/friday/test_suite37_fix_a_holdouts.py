"""Suite37 fix-a holdouts: secret-shaped decision/preference ids.

A secret-shaped id is an opaque identity: it canonicalises to
``id-sha256:...`` consistently across learn/explain/apply/correct/
supersede/resolve/query/DecisionPoint, never stored or emitted raw.
Secret *values* stay rejected, bare numeric ids round-trip, and
overlong ids stay rejected (never truncated/hashed into an alias).
"""
from __future__ import annotations

import re

import pytest

from friday.deliberation.decision_point import DecisionPoint
from friday.deliberation.preference_resolver import (
    PreferenceResolver, contains_secret_material)
from friday.events.event import make_event
from friday.memory.interfaces import MemoryTier
from friday.memory.preference_memory import PreferenceMemory
from friday.memory.retrieval_router import RetrievalRouter

_HASH_RE = re.compile(r"^id-sha256:[0-9a-f]{32}$")

SECRET_IDS = [
    "password=hunter2xyz",
    "token: abcdef123456",
    "sk-" + "A" * 24,
    "ghp_" + "b" * 30,
    "Bearer abcdef123456",
    "-----BEGIN PRIVATE KEY-----",
    "QWxhZGRpbjpvcGVuIHNlc2FtZQ==",  # high-entropy base64 shape
    "[redacted]",
    "<redacted>",
    "deploy sk-" + "C" * 24,  # secret shape inside a longer id
    "vault://x?password=hunter2xyz",
]


class FakeKernel:
    def __init__(self):
        self._subscribers = {}
        self.events = []

    def subscribe(self, event_type, handler):
        self._subscribers.setdefault(event_type, []).append(handler)

    def publish_event(self, event):
        self.events.append(event)
        for handler in self._subscribers.get(event.event_type, []):
            handler(event)

    def health(self):
        return {"tick": len(self.events)}

    def blob(self):
        return repr([(e.event_type, e.payload) for e in self.events])


def _setup(tmp_path, **resolver_kwargs):
    kernel = FakeKernel()
    pref_mem = PreferenceMemory(store_path=str(tmp_path / "pref.json"))
    router = RetrievalRouter()
    router.register_source("preference", MemoryTier.PREFERENCE, pref_mem)
    resolver = PreferenceResolver(**resolver_kwargs)
    resolver.attach(kernel, preference_memory=pref_mem,
                    retrieval_router=router)
    return kernel, pref_mem, router, resolver


@pytest.mark.parametrize("secret_id", SECRET_IDS)
def test_secret_id_learn_explain_hashes_never_raw(tmp_path, secret_id):
    assert contains_secret_material(secret_id) is True  # precondition
    kernel, pref_mem, _router, resolver = _setup(tmp_path)
    resolver.learn_preference(secret_id, "value_x",
                              context_scope="goal:build")
    info = resolver.explain(secret_id)
    assert info["source"] == "explicit"
    assert info["context"] == "goal:build"
    keys = [record.key for record in pref_mem.all()]
    assert len(keys) == 1 and _HASH_RE.match(keys[0]), keys
    assert secret_id not in kernel.blob()
    stored_text = (tmp_path / "pref.json").read_text(encoding="utf-8")
    assert secret_id not in stored_text
    # The opaque canonical form itself also finds the record.
    assert resolver.explain(keys[0])["source"] == "explicit"
    assert pref_mem.get(keys[0]).value == "value_x"


def test_secret_id_whitespace_and_distinctness(tmp_path):
    _kernel, pref_mem, _router, resolver = _setup(tmp_path)
    resolver.learn_preference("  password=hunter2xyz  ", "v1")
    assert resolver.explain("password=hunter2xyz")["source"] == "explicit"
    resolver.learn_preference("password=different9", "v2")
    keys = [record.key for record in pref_mem.all()]
    assert len(keys) == 2 and len(set(keys)) == 2
    assert all(_HASH_RE.match(k) for k in keys)


def test_secret_id_apply_and_correct_same_record(tmp_path):
    kernel, pref_mem, _router, resolver = _setup(tmp_path)
    secret_id = "sk-" + "D" * 24
    resolver.learn_preference(secret_id, "value_x")
    resolver.apply_preference(secret_id, "value_x", confidence=0.9)
    info = resolver.explain(secret_id)
    assert info["reuse_count"] == 1
    resolver.correct_preference(secret_id, "value_x", "value_y")
    info = resolver.explain(secret_id)
    assert info["corrections"] == 1
    keys = [record.key for record in pref_mem.all()]
    assert len(keys) == 1 and _HASH_RE.match(keys[0])
    assert pref_mem.get(keys[0]).value == "value_y"
    assert secret_id not in kernel.blob()


def test_supersede_secret_old_and_secret_new(tmp_path):
    kernel, pref_mem, _router, resolver = _setup(tmp_path)
    secret_old = "token: oldsecret123"
    secret_new = "token: newsecret456"
    resolver.learn_preference(secret_old, "value_x")
    resolver.supersede_preference(secret_old, "plain_new_key", "value_y")
    assert resolver.explain("plain_new_key")["source"] in (
        "explicit", "inferred", "unknown")
    assert pref_mem.get("plain_new_key").value == "value_y"
    resolver.supersede_preference("plain_new_key", secret_new, "value_z")
    assert "source" in resolver.explain(secret_new)
    keys = [record.key for record in pref_mem.all()]
    hashed = [k for k in keys if _HASH_RE.match(k)]
    assert len(hashed) == 2
    assert pref_mem.get(hashed[-1]) is not None
    assert secret_old not in kernel.blob()
    assert secret_new not in kernel.blob()
    descriptions = repr([r.description for r in pref_mem.all()])
    assert secret_old not in descriptions
    assert secret_new not in descriptions


def test_secret_id_resolve_query_and_failure_key(tmp_path):
    kernel, pref_mem, router, resolver = _setup(
        tmp_path, autonomous_threshold=0.1, ask_threshold=0.05)
    secret_id = "password=hunter2xyz"
    resolver.learn_preference(secret_id, "value_x")
    canonical = pref_mem.all()[0].key
    assert _HASH_RE.match(canonical)
    # Query path: router finds it under the canonical key.
    items = router.route(canonical, tiers={MemoryTier.PREFERENCE}, top_k=5)
    assert any(item.metadata.get("value") == "value_x" for item in items)
    # Failure memory is consulted with the canonical key, never raw.
    seen = []

    class FailureMemory:
        def has_failed_before(self, requirement):
            seen.append(requirement)
            return False

    resolver._failure_memory = FailureMemory()
    dp = DecisionPoint(decision_id=secret_id, options=("value_x", "other"),
                       risk=0.1, reversible=True)
    assert dp.decision_id == canonical
    result = resolver.resolve_sync(dp)
    assert result["autonomous"] is True
    assert result["chosen_option"] == "value_x"
    assert result["decision_id"] == canonical
    assert seen == [canonical]
    assert resolver.explain(secret_id)["reuse_count"] == 1
    assert secret_id not in kernel.blob()
    assert secret_id not in repr(result)


def test_secret_id_via_decision_required_event(tmp_path):
    kernel, pref_mem, _router, resolver = _setup(
        tmp_path, autonomous_threshold=0.1, ask_threshold=0.05)
    secret_id = "ghp_" + "e" * 30
    resolver.learn_preference(secret_id, "value_x")
    before = len(kernel.events)
    kernel.publish_event(make_event(
        event_type="decision.required", source="test", logical_time=1,
        payload={"decision_id": secret_id,
                 "options": ("value_x", "other"),
                 "risk": 0.1, "reversible": True}))
    resolved = [e for e in kernel.events
                if e.event_type == "decision.resolved"]
    assert resolved and resolved[-1].payload["chosen_option"] == "value_x"
    assert _HASH_RE.match(resolved[-1].payload["decision_id"])
    # Resolver-emitted events only (the inbound event is the caller's).
    emitted = repr([(e.event_type, e.payload)
                    for e in kernel.events[before + 1:]])
    assert secret_id not in emitted


def test_mutated_decision_point_raw_secret_id_resolves(tmp_path):
    kernel, pref_mem, _router, resolver = _setup(
        tmp_path, autonomous_threshold=0.1, ask_threshold=0.05)
    secret_id = "password=hunter2xyz"
    resolver.learn_preference(secret_id, "value_x")
    dp = DecisionPoint(decision_id="placeholder",
                       options=("value_x", "other"),
                       risk=0.1, reversible=True)
    object.__setattr__(dp, "decision_id", secret_id)  # fake/mutated dp
    result = resolver.resolve_sync(dp)
    assert result["chosen_option"] == "value_x"
    assert _HASH_RE.match(result["decision_id"])
    assert secret_id not in kernel.blob()
    assert secret_id not in repr(dp.to_dict())


def test_bare_numeric_id_round_trips_everywhere(tmp_path):
    kernel, pref_mem, _router, resolver = _setup(
        tmp_path, autonomous_threshold=0.1, ask_threshold=0.05)
    resolver.learn_preference("1234567890123", "value_x")
    assert resolver.explain("1234567890123")["source"] == "explicit"
    assert [r.key for r in pref_mem.all()] == ["1234567890123"]
    dp = DecisionPoint(decision_id="1234567890123",
                       options=("value_x", "other"),
                       risk=0.1, reversible=True)
    assert dp.decision_id == "1234567890123"
    assert DecisionPoint.from_dict(dp.to_dict()).decision_id == \
        "1234567890123"
    result = resolver.resolve_sync(dp)
    assert result["decision_id"] == "1234567890123"
    assert result["chosen_option"] == "value_x"


def test_decision_point_secret_id_hash_stable_round_trip():
    secret_id = "sk-" + "F" * 24
    dp = DecisionPoint(decision_id=secret_id, options=("a", "b"))
    assert _HASH_RE.match(dp.decision_id)
    assert secret_id not in repr(dp)
    assert secret_id not in repr(dp.to_dict())
    dp2 = DecisionPoint.from_dict(dp.to_dict())
    assert dp2.decision_id == dp.decision_id


def test_secret_values_still_rejected(tmp_path):
    kernel, pref_mem, _router, resolver = _setup(tmp_path)
    # Scenario G value-side boundary, unchanged.
    resolver.learn_preference("api_key", "<redacted>")
    assert pref_mem.get("api_key") is None
    # Secret value under a secret-shaped id: nothing stored at all.
    resolver.learn_preference("password=hunter2xyz", "sk-" + "G" * 24)
    assert pref_mem.all() == []
    resolver.learn_preference("plain_key", "value_x")
    resolver.correct_preference("plain_key", "value_x", "<redacted>")
    assert pref_mem.get("plain_key").value == "value_x"
    resolver.supersede_preference("plain_key", "other_key", "<redacted>")
    assert pref_mem.get("other_key") is None
    resolver.apply_preference("plain_key", "password=hunter2xyz")
    assert pref_mem.get("plain_key").value == "value_x"
    assert "hunter2xyz" not in kernel.blob()


def test_overlong_and_empty_ids_still_rejected(tmp_path):
    _kernel, pref_mem, _router, resolver = _setup(tmp_path)
    overlong_secret = "password=" + "x" * 600
    overlong_plain = "k" * 513
    for bad in (overlong_secret, overlong_plain, "", "   "):
        resolver.learn_preference(bad, "value_x")
        assert resolver.explain(bad) == {}
    assert pref_mem.all() == []
    with pytest.raises(ValueError):
        DecisionPoint(decision_id=overlong_secret, options=("a",))
    with pytest.raises(ValueError):
        DecisionPoint(decision_id="   ", options=("a",))
    # Exactly 512 secret-shaped chars still canonicalise and store.
    edge = "password=" + "y" * (512 - len("password="))
    assert len(edge) == 512
    resolver.learn_preference(edge, "value_x")
    assert resolver.explain(edge)["source"] == "explicit"
