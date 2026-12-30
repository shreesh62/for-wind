"""Suite42 fix-a holdouts: encoded preference keys vs the
dotted-card screen.

prod5-d taught redact() that dotted digit groups are card
numbers.  The preference store's dot-chunked hex key
encoding then read as a dotted card whenever the hex body
was all digits -- numeric ids, long single-character keys,
and every canonical ``id-sha256:<hex>`` identity a
secret-shaped decision id canonicalises to -- so the store
screen masked the encoded key's middle and the record was
silently lost.  The encoding now chunks with a separator
the screen does not join digit runs across, legacy
dot-chunked rows migrate on load, and real dotted cards
still redact.
"""
from __future__ import annotations

import base64
import json
import re

import pytest

from friday.deliberation.decision_point import DecisionPoint
from friday.deliberation.preference_resolver import (
    PreferenceResolver, contains_secret_material)
from friday.memory.interfaces import MemoryTier
from friday.memory.preference_memory import (
    PreferenceMemory, _decode_key, _encode_key)
from friday.memory.retrieval_router import RetrievalRouter
from friday.secrets_text import contains_secret, redact

_HASH_RE = re.compile(r"^id-sha256:[0-9a-f]{32}$")

# Keys whose hex body is all digits (the suite42 class),
# plus label-shaped, unicode and boundary neighbours.
ALL_DIGIT_HEX_KEYS = [
    "9" * 13, "9" * 16, "9" * 19, "0123456789" * 5,
    "abcdef" * 10, "deadbeef" * 8, "cafe" * 30,
    "p" * 500, "x" * 499, "0" * 500,
    "id-sha256:" + "0123456789abcdef" * 2,
    "id-sha256:" + "f" * 32,
]
NEIGHBOUR_KEYS = [
    "browser", "goal:build", "otp", "pin", "password",
    "a.b.c.d", "pref_fake", "prefh_fake", "कुंजी-१२३",
    "𝚡3ௐ", "key with spaces", "trailing ", " leading",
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
    pref_mem = PreferenceMemory(
        store_path=str(tmp_path / "pref.json"))
    router = RetrievalRouter()
    router.register_source(
        "preference", MemoryTier.PREFERENCE, pref_mem)
    resolver = PreferenceResolver(**resolver_kwargs)
    resolver.attach(kernel, preference_memory=pref_mem,
                    retrieval_router=router)
    return kernel, pref_mem, resolver


@pytest.mark.parametrize(
    "key", ALL_DIGIT_HEX_KEYS + NEIGHBOUR_KEYS)
def test_encoded_key_survives_store_screen_and_reload(
        key, tmp_path):
    encoded = _encode_key(key)
    assert redact(encoded) == encoded
    assert not contains_secret(encoded)
    # Embedded in a JSON-shaped row the screen still leaves
    # the encoded identity whole.
    row = json.dumps({"key": encoded, "tags": [encoded]})
    assert redact(row) == row
    assert _decode_key(encoded) == key
    mem = PreferenceMemory(store_path=str(tmp_path / "p.json"))
    mem.record_preference(
        key=key, value="value_x", provenance="explicit")
    assert mem.get(key).value == "value_x"
    # A fresh instance reloads through the load-time screen.
    reloaded = PreferenceMemory(
        store_path=str(tmp_path / "p.json"))
    record = reloaded.get(key)
    assert record is not None and record.key == key
    assert record.value == "value_x"


def test_generated_keys_never_encode_to_a_secret_shape(tmp_path):
    # Deterministic sweep over key alphabets whose hex
    # bodies mix digits and a-f letters in every position.
    keys = []
    for alphabet in ("0123456789", "abcdef", "0123456789abcdef",
                     "px", "a0f9"):
        for length in (1, 7, 13, 16, 19, 40, 128, 500):
            keys.append("".join(
                alphabet[i % len(alphabet)]
                for i in range(length)))
    for key in keys:
        encoded = _encode_key(key)
        assert redact(encoded) == encoded, key
        assert not contains_secret(encoded), key
        assert _decode_key(encoded) == key


def test_distinct_numeric_and_secret_ids_do_not_alias(tmp_path):
    _kernel, pref_mem, resolver = _setup(tmp_path)
    resolver.learn_preference("1234567890123", "value_x")
    resolver.learn_preference("1234567890124", "value_y")
    resolver.learn_preference("password=alpha12345", "value_x")
    resolver.learn_preference("password=alpha12346", "value_y")
    assert resolver.explain("1234567890123")["source"] == "explicit"
    assert pref_mem.get("1234567890123").value == "value_x"
    assert pref_mem.get("1234567890124").value == "value_y"
    keys = [record.key for record in pref_mem.all()]
    assert len(keys) == 4 and len(set(keys)) == 4
    assert sum(1 for k in keys if _HASH_RE.match(k)) == 2


@pytest.mark.parametrize("secret_id", [
    "api_key: Zebra9Kite77",
    "private_key: abcdef123456",
    "xoxb-" + "Z" * 16,
    "session=abcdef123456",
    "otp is 482913",
    "deploy token: abcdef123456 now",
])
def test_unseen_secret_ids_hash_and_round_trip(
        tmp_path, secret_id):
    assert contains_secret_material(secret_id) is True
    kernel, pref_mem, resolver = _setup(
        tmp_path, autonomous_threshold=0.1, ask_threshold=0.05)
    resolver.learn_preference(
        secret_id, "value_x", context_scope="goal:build")
    info = resolver.explain(secret_id)
    assert info["source"] == "explicit"
    assert info["context"] == "goal:build"
    keys = [record.key for record in pref_mem.all()]
    assert len(keys) == 1 and _HASH_RE.match(keys[0]), keys
    resolver.apply_preference(secret_id, "value_x", confidence=0.9)
    assert resolver.explain(secret_id)["reuse_count"] == 1
    resolver.correct_preference(secret_id, "value_x", "value_y")
    assert resolver.explain(secret_id)["corrections"] == 1
    dp = DecisionPoint(
        decision_id=secret_id, goal_context="goal:build",
        options=("value_y", "other"),
        risk=0.1, reversible=True)
    result = resolver.resolve_sync(dp)
    assert result["chosen_option"] == "value_y"
    assert result["decision_id"] == keys[0]
    stored = (tmp_path / "pref.json").read_text(encoding="utf-8")
    assert secret_id not in stored
    assert secret_id not in kernel.blob()
    assert secret_id not in repr(result)
    # Reload: the canonical identity still finds its record.
    reloaded = PreferenceMemory(
        store_path=str(tmp_path / "pref.json"))
    assert reloaded.get(keys[0]).value == "value_y"


def _legacy_row(key, value, entry_id):
    body = key.encode("utf-8").hex()
    encoded = "prefh_" + ".".join(
        body[i:i + 4] for i in range(0, len(body), 4))
    return encoded, {
        "content": "Preference record",
        "tier": "preference",
        "timestamp": 1700000000.0,
        "relevance_score": 0.0,
        "tags": ["preference", encoded],
        "metadata": {
            "key": encoded, "value": value, "description": "",
            "context_scope": "goal:build",
            "preference_class": "contextual",
            "confidence": 0.9, "reuse_count": 0,
            "last_verified": 0.0, "corrections": 0,
            "superseded_by": "", "provenance": "explicit"},
        "entry_id": entry_id, "expires_at": None}


def test_legacy_dot_chunked_rows_migrate_on_load(tmp_path):
    path = tmp_path / "pref.json"
    canonical = "id-sha256:" + "cd34" * 8
    rows = []
    legacy_forms = []
    for index, (key, value) in enumerate([
            ("9876543210987", "value_x"),
            (canonical, "value_y"),
            ("x" * 500, "value_z")]):
        encoded, row = _legacy_row(key, value, f"legacy{index}")
        legacy_forms.append(encoded)
        rows.append(row)
    path.write_text(json.dumps(rows), encoding="utf-8")
    mem = PreferenceMemory(store_path=str(path))
    assert mem.get("9876543210987").value == "value_x"
    assert mem.get(canonical).value == "value_y"
    assert mem.get("x" * 500).value == "value_z"
    # The next save persists the current encoding; no
    # dot-chunked key remains for the screen to mask.
    mem.record_preference(
        key="browser", value="chrome", provenance="explicit")
    stored = path.read_text(encoding="utf-8")
    for encoded in legacy_forms:
        assert encoded not in stored
    assert _encode_key("9876543210987") in stored
    reloaded = PreferenceMemory(store_path=str(path))
    assert reloaded.get(canonical).value == "value_y"


def test_legacy_base64_rows_migrate_on_load(tmp_path):
    path = tmp_path / "pref.json"
    body = base64.urlsafe_b64encode(
        "9876543210987".encode("utf-8")).decode(
            "ascii").rstrip("=")
    encoded = "pref_" + ".".join(
        body[i:i + 4] for i in range(0, len(body), 4))
    _unused, row = _legacy_row("placeholder", "value_x", "legacyb64")
    row["tags"] = ["preference", encoded]
    row["metadata"]["key"] = encoded
    path.write_text(json.dumps([row]), encoding="utf-8")
    mem = PreferenceMemory(store_path=str(path))
    assert mem.get("9876543210987").value == "value_x"


def test_corrupt_encoded_keys_stay_verbatim():
    assert _decode_key("prefh_zzzz") == "prefh_zzzz"
    assert _decode_key("prefh_abc") == "prefh_abc"
    assert _decode_key("prefh_31_32") == "12"
    assert _decode_key("prefh_3132.33") == "123"


@pytest.mark.parametrize("card", [
    "4111.1111.1111.1111",
    "3782.822463.10005",
    "6011.1111.1111.1117",
    "card 4111.1111.1111.1111.",
    "(4111.1111.1111.1111)",
    "4111 1111 1111 1111",
    "4111-1111-1111-1111",
    "4111111111111111",
])
def test_real_card_shapes_still_redact(card):
    assert contains_secret(card)
    out = redact(card)
    assert "4111" not in out and "3782" not in out
    assert "6011" not in out


def test_overlong_secret_and_numeric_ids_still_rejected(tmp_path):
    _kernel, pref_mem, resolver = _setup(tmp_path)
    for bad in ("password=" + "x" * 600, "9" * 513, "", "   "):
        resolver.learn_preference(bad, "value_x")
        assert resolver.explain(bad) == {}
    assert pref_mem.all() == []
