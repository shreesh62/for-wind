"""Suite52 fix A holdouts: CLI username selector vs secret.

A bare username selector in an authentication command
segment states who is logging in, not a credential --
the same statement the --username/-u flag spellings
have always made.  The identity assignment lane still
owns a standalone username assignment, and a real
password/token value in the same command (assignment,
colon-joined, credential-shaped selector value, or a
bare token in the positional credential slot) stays
masked.  Synthetic fixtures only, split literals.
"""
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from friday.secrets_text import contains_secret, redact  # noqa: E402

V = "Xq7!" + "zebra9Kite"

_BENIGN_SELECTORS = [
    "vault login -method=userpass username=alice.smith",
    "vault login username=alice",
    "vault login username='carol'",
    "vault login username=EXAMPLE\\dave",
    "vault login user_name=erin@example.com",
    "vault login login_username=frank-01",
    "tool auth login username=svc_backup_02",
    "somecli signin username=grace.hopper",
    "somecli logon dbUsername=heidi",
    "cargo login username=ivan",
    "bw unlock username=judy",
    "bw login judy@example.com username=judy",
    "tool login --username mallory",
    "oc login https://api.example.com -u niaj",
]

_MASKED = [
    "vault login -method=userpass username=alice "
    "password=" + V,
    "vault login username=alice token=" + V,
    "vault login username=alice:" + V,
    "vault login username=" + V,
    'vault login username="alice ' + V + '"',
    "vault login username=alice " + V,
    "vault login -method=userpass username=alice " + V,
    "vault login " + V,
    "cargo login " + V,
    "bw unlock " + V,
    "bw login alice@example.com " + V,
    "tool login --username alice:" + V,
    "tool login email=person@example.invalid",
    "tool login client_id=" + V,
    "USERNAME=alice",
    "USERNAME=" + V,
    "username: alice",
    "config login_username=alice",
    "echo login; config username=alice",
    "echo login && config username=alice",
    "echo login | config username=alice",
]


@pytest.mark.parametrize("text", _BENIGN_SELECTORS)
def test_cli_username_selector_benign(text):
    assert not contains_secret(text), text
    assert redact(text) == text, text


@pytest.mark.parametrize("text", _MASKED)
def test_real_credential_values_still_masked(text):
    assert contains_secret(text), text
    out = redact(text)
    assert V not in out, (text, out)
    assert not contains_secret(out), (text, out)


def test_selector_repeat_shapes_fast():
    redact("vault login username=alice")  # warm caches
    for unit in (
            "vault login -method=userpass username=alice ",
            "vault login username=alice ",
            "tool auth login username=svc_backup_02 "):
        text = unit * 1500
        start = time.perf_counter()
        assert not contains_secret(text), unit
        redact(text)
        assert time.perf_counter() - start < 2.0, unit


def test_holdout_file_encoding_explicit():
    source = Path(__file__).read_text(encoding="utf-8")
    assert "coding:" not in source.splitlines()[0]
    assert 'encoding="utf-8"' in source
