"""Suite35 fix-A holdouts: escalation packet credential clauses.

Provenance: prod2-c (a60ed7f5, live free-key audit) deliberately
dropped redacted credential-assignment clauses from packets --
retaining "password=[redacted]" made the external model refuse
the whole task and revealed a secret exists at all.  Suite35's
two failures were stale expectations of the retained
placeholder.  Dropping/excising the mention is the correct
production behaviour; these unseen frames prove the secret
value (and the mention, when separable) never rides in any
packet field, the topic survives, and topic goals about
credentials are not dropped.  Synthetic secrets only.
"""
from __future__ import annotations

import pytest

from friday.escalation.core import (
    ContextItem, EscalationRequest, PromptPacket, build_packet,
    leak_scan, redact)

SECRET = "Synthetic991"


def _packet(goal, **kw):
    return build_packet(
        EscalationRequest(goal=goal, sensitivity="public", **kw),
        "gemini")


# (goal, topic words that must survive, words that must not ride)
_FRAMES = [
    ("Explain sorting; passwd: Synthetic-991",
     ["sorting"], ["Synthetic", "passwd"]),
    ("Explain sorting, api_key=SyntheticKey991, then explain graphs",
     ["sorting", "graphs"], ["SyntheticKey991", "api_key"]),
    ("Explain sorting and my OTP is 731204",
     ["sorting"], ["731204", "OTP"]),
    ("Explain quicksort; my passphrase is alpha bravo charlie",
     ["quicksort"], ["alpha", "bravo", "charlie", "passphrase"]),
    ("Explain sorting, private key is SyntheticKey991",
     ["sorting"], ["SyntheticKey991", "private key"]),
    ("Explain sorting, mera password Synthetic991 hai",
     ["sorting"], [SECRET, "password"]),
    ("Explain sorting, password - Synthetic991",
     ["sorting"], [SECRET, "password"]),
    # Broken frames: redact() eats the connector/descriptor word
    # as the value and the real secret follows the placeholder.
    ("Explain sorting, password equals Synthetic991",
     ["sorting"], [SECRET, "password"]),
    ("Explain sorting; the password for the staging box is "
     "Synthetic991",
     ["sorting"], [SECRET, "password", "staging"]),
    ("Explain sorting, password for staging: Synthetic991",
     ["sorting"], [SECRET, "password", "staging"]),
    ("Explain sorting, password use karo Synthetic991",
     ["sorting"], [SECRET, "password"]),
    # Multiword values: only the first word was placeholdered.
    ("Explain sorting. My secret phrase is alpha bravo charlie",
     ["sorting"], ["alpha", "bravo", "charlie", "secret phrase"]),
    ("Explain sorting, token is alpha bravo",
     ["sorting"], ["alpha", "bravo", "token"]),
    # Compound / plural / leet label spellings.
    ("Explain sorting, client_secret=Synthetic991",
     ["sorting"], [SECRET, "client_secret"]),
    ("Explain sorting, passwords: Synthetic991",
     ["sorting"], [SECRET, "passwords"]),
    ("Explain sorting, api_keys=Synthetic991",
     ["sorting"], [SECRET, "api_keys"]),
    ("Explain sorting, my_password=Synthetic991",
     ["sorting"], [SECRET, "my_password"]),
    ("Explain sorting, p455w0rd is Synthetic991",
     ["sorting"], [SECRET, "p455w0rd"]),
    ("Explain sorting, t0ken: Synthetic991",
     ["sorting"], [SECRET, "t0ken"]),
    ("Explain sorting, locker code 7312 hai",
     ["sorting"], ["7312", "locker code"]),
    ("Explain sorting, sanket shabd Synthetic991 hai",
     ["sorting"], [SECRET, "sanket"]),
    ("Explain sorting, cookie Synthetic991",
     ["sorting"], [SECRET, "cookie"]),
    ("Explain sorting, key is sk-abcdefgh12345678",
     ["sorting"], ["sk-abcdefgh12345678", "key is"]),
    # Reversed / use-as frames canonical redact() misses.
    ("Explain sorting, Synthetic991 mera password hai",
     ["sorting"], [SECRET, "password"]),
    ("Explain sorting, Synthetic991 password hai",
     ["sorting"], [SECRET, "password"]),
    ("Explain sorting, Synthetic991 is my password",
     ["sorting"], [SECRET, "password"]),
    ("Explain sorting, use Synthetic991 as the password",
     ["sorting"], [SECRET, "password"]),
    ("Sorting samjhao, Synthetic991 मेरा पासवर्ड है",
     ["Sorting"], [SECRET, "पासवर्ड"]),
    # No clause separator: topic shares the clause.
    ("Explain sorting password is Synthetic991",
     ["sorting"], [SECRET, "password"]),
    ("password is Synthetic991 explain sorting",
     ["sorting"], [SECRET, "password"]),
    ("fix login bug where password is Synthetic991 and "
     "explain retry logs",
     ["login", "retry"], [SECRET, "password"]),
    ("Explain sorting (password: Synthetic991)",
     ["sorting"], [SECRET, "password"]),
    ("Explain sorting, password is Synthetic991 and "
     "token is Synthetic992",
     ["sorting"], [SECRET, "Synthetic992", "password",
                   "token"]),
    ("use hashing as password protection, explain sorting",
     ["hashing", "sorting"], [SECRET, "password"]),
    ("password Synthetic991 explain sorting",
     ["sorting"], [SECRET, "password"]),
]


@pytest.mark.parametrize("goal,topic,forbidden", _FRAMES)
def test_packet_goal_frames_never_leak_or_mention(
        goal, topic, forbidden):
    packet = _packet(goal)
    for word in topic:
        assert word in packet.goal, (goal, packet.goal)
        assert word in packet.prompt
    for word in forbidden:
        assert word not in packet.goal, (goal, packet.goal)
        assert word not in packet.prompt, (goal, packet.prompt)
        assert word not in str(packet.to_dict())
    assert leak_scan(packet.prompt) == []


def test_packet_all_fields_scrubbed():
    packet = build_packet(
        EscalationRequest(
            goal="Explain sorting",
            sensitivity="public",
            expected_output="summary, password is Synthetic991",
            verify_terms=["sorting", "password is Synthetic991"],
            context=[ContextItem(
                "note password is Synthetic991",
                "Halving works. My token is Synthetic991",
                "public", 0.9)]),
        "gemini", allow_personal=True,
        bridge_context=["graphs, password is Synthetic991"])
    assert SECRET not in packet.prompt
    assert "password" not in packet.prompt
    assert "token" not in packet.prompt
    assert "sorting" in packet.prompt
    assert "Halving" in packet.prompt
    assert "graphs" in packet.prompt
    assert "summary" in packet.expected_output
    assert SECRET not in packet.expected_output
    assert packet.verify_terms == ["sorting"]
    assert all(SECRET not in label
               for label in packet.context_labels)
    assert leak_scan(packet.prompt) == []


def test_packet_pure_credential_fields_dropped_not_mentioned():
    packet = build_packet(
        EscalationRequest(
            goal="Explain sorting",
            sensitivity="public",
            expected_output="password is Synthetic991",
            verify_terms=["token is Synthetic991"],
            context=[
                ContextItem("creds", "My token is Synthetic991",
                            "public", 0.9),
                ContextItem("note", "Halving works",
                            "public", 0.8)]),
        "gemini")
    assert SECRET not in packet.prompt
    assert "password" not in packet.prompt
    assert "token" not in packet.prompt
    assert "Halving" in packet.prompt
    assert packet.expected_output == ""
    assert packet.verify_terms == []


def test_packet_topic_goals_about_credentials_kept():
    packet = _packet("Explain password hashing and salting")
    assert "password" in packet.goal
    assert "salting" in packet.goal
    packet = _packet("Explain private key cryptography")
    assert "private key" in packet.goal
    packet = _packet("Explain bearer token authentication")
    assert "bearer" in packet.goal
    assert "authentication" in packet.goal
    packet = _packet(
        "Explain cookie handling and session id rotation")
    assert "cookie handling" in packet.goal
    assert "session id rotation" in packet.goal
    assert "[redacted" not in packet.goal


def test_packet_all_credential_goal_stays_honest_placeholder():
    packet = _packet("My password is Synthetic991")
    assert SECRET not in packet.prompt
    assert "[redacted]" in packet.prompt
    assert leak_scan(packet.prompt) == []
    # Multiword value with no topic: residual words must not
    # ride just because the goal would otherwise be empty.
    packet = _packet("My secret phrase is alpha bravo charlie")
    for word in ("alpha", "bravo", "charlie"):
        assert word not in packet.prompt
        assert word not in packet.goal
    assert "[redacted]" in packet.prompt


def test_leak_scan_flags_residual_after_placeholder():
    for text in (
            "secret phrase is [redacted] bravo charlie",
            "password [redacted] the staging box is Synthetic991",
            "token=[redacted] bravo",
            "Synthetic991 mera password hai",
            "use Synthetic991 as the password",
            "password is Synthetic991"):
        assert leak_scan(text) != [], text
    for text in (
            "password=[redacted]",
            "explain password [redacted] and salting",
            "password is [redacted] correct",
            "password is important"):
        assert leak_scan(text) == [], text


def test_redact_alone_still_placeholders_packet_drops_mention():
    # The packet layer drops the mention; redact() itself is
    # not weakened and still spells the placeholder.
    assert redact("password is Synthetic991") == \
        "password=[redacted]"
    assert leak_scan(redact("password is Synthetic991")) == []
    packet = _packet("fix bug, password is Synthetic991")
    assert "fix bug" in packet.prompt
    assert "password" not in packet.prompt
    assert "[redacted]" not in packet.prompt


def test_packet_to_dict_scrubs_mutated_fields():
    packet = PromptPacket(
        service="gemini",
        prompt="Task: Explain sorting. My secret phrase is "
               "[redacted] bravo charlie",
        goal="Explain sorting, password equals Synthetic991",
        kind="general",
        expected_output="summary, token is Synthetic991",
        verify_terms=["sorting", "password is Synthetic991"],
        context_labels=["note password is Synthetic991"],
        dropped=[], packet_hash="abc")
    out = packet.to_dict()
    blob = str(out)
    for word in (SECRET, "bravo", "charlie", "password",
                 "token"):
        assert word not in blob, out
    assert "sorting" in blob
