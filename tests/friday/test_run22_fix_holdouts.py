"""Run22 fix holdouts: vault backend selection is host-independent.

Windows run22 shard0 failed
test_vault_bad_fallback_path_does_not_crash with
``assert 'keyring' == 'memory'``: the test deleted
FRIDAY_DRY_RUN and assumed no usable OS keychain, but the
GitHub Windows runner has Windows Credential Manager
(keyring priority > 0), so the vault correctly selected
the keyring backend. The malformed legacy fallback_path
is never written on either lane and must not crash
construction or demote a usable keychain.

Every lane here is simulated with a fake keyring module;
no real credential store is touched.
"""
import sys
from types import SimpleNamespace as NS

import pytest


def _clear_dry_run(monkeypatch):
    monkeypatch.delenv("FRIDAY_DRY_RUN", raising=False)
    monkeypatch.delenv("JARVIS_DRY_RUN", raising=False)


def _fake_keyring(monkeypatch, priority):
    store = {}
    fake = NS(
        get_keyring=lambda: NS(priority=priority),
        set_password=lambda s, k, v: store.__setitem__((s, k), v),
        get_password=lambda s, k: store.get((s, k)),
        delete_password=lambda s, k: store.pop((s, k), None),
    )
    monkeypatch.setitem(sys.modules, "keyring", fake)
    _clear_dry_run(monkeypatch)
    return store


BAD_FALLBACKS = [12345, 12.5, ["x"], {"x": 1}, b"/tmp/vault.enc",
                 "bad\x00path", "x" * 5000, object()]


@pytest.mark.parametrize("fallback", BAD_FALLBACKS)
def test_bad_fallback_with_usable_keychain_selects_keyring(
        monkeypatch, fallback):
    """Run22 exact shape: usable keychain + malformed legacy
    fallback -> keyring backend, no crash, round-trips."""
    from friday.safety.vault import SecretVault

    _fake_keyring(monkeypatch, priority=5)
    vault = SecretVault(fallback_path=fallback)
    assert vault._backend == "keyring"
    assert vault.set("api_key", "s3cret") is True
    assert vault.get("api_key") == "s3cret"
    assert "s3cret" not in repr(vault)


@pytest.mark.parametrize("fallback", BAD_FALLBACKS)
def test_bad_fallback_without_keychain_falls_back_to_memory(
        monkeypatch, fallback):
    from friday.safety.vault import SecretVault

    monkeypatch.setitem(sys.modules, "keyring", None)
    _clear_dry_run(monkeypatch)
    vault = SecretVault(fallback_path=fallback)
    assert vault._backend == "memory"
    assert vault.set("api_key", "s3cret") is False
    assert vault.get("api_key") == "s3cret"
    assert vault.persisted("api_key") is False


@pytest.mark.parametrize("priority", [0, -1, float("nan"),
                                      float("inf"), True, "5", None])
def test_bad_fallback_with_unusable_keyring_is_memory(
        monkeypatch, priority):
    """Fail/garbage-priority backends are no keychain, on
    every host, whatever the fallback_path shape."""
    from friday.safety.vault import SecretVault

    _fake_keyring(monkeypatch, priority=priority)
    vault = SecretVault(fallback_path=12345)
    assert vault._backend == "memory"


def test_bad_fallback_keyring_probe_raising_is_memory(monkeypatch):
    from friday.safety.vault import SecretVault

    def boom():
        raise RuntimeError("no session bus")

    monkeypatch.setitem(sys.modules, "keyring",
                        NS(get_keyring=boom))
    _clear_dry_run(monkeypatch)
    vault = SecretVault(fallback_path=12345)
    assert vault._backend == "memory"
    assert "RuntimeError" in vault.last_error
