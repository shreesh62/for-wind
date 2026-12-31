"""Run58 holdouts: redirect credential stripping and Windows
8.3-vs-long path identity.

The reported run58 failures named tests absent from the
candidate tree; the mechanisms they described (X-Api-Key
riding a cross-host / scheme-downgrade redirect, and a
scratch path spelled through an 8.3 alias comparing unequal
to its long form) are pinned here generally so any real
regression in either is caught by name.
"""
import pytest

from friday import bounded_subprocess as bs
from friday.safety.web_fetch import (
    SSRFRefusal, _is_sensitive_header, _redirect_next)

_HEADERS = {
    "X-Api-Key": "v1",
    "X-Auth-Token": "v2",
    "Authorization": "Bearer v3",
    "Cookie": "sid=v4",
    "User-Agent": "friday-test",
    "Accept": "text/html",
}
_KEPT = {"User-Agent": "friday-test", "Accept": "text/html"}


@pytest.mark.parametrize("name", [
    "X-Api-Key", "x-api-key", "X_API_KEY", "Api-Key",
    "X-ApiKey", "X-Api-Key2", "X-Subscription-Key",
])
def test_api_key_spellings_are_sensitive(name):
    assert _is_sensitive_header(name) is True


def test_redirect_new_host_strips_api_key():
    _url, _method, _body, headers = _redirect_next(
        "http://example.com/a", "GET", None, dict(_HEADERS),
        302, "http://other.example/b")
    assert headers == _KEPT


def test_redirect_scheme_downgrade_refused():
    # https->http never sends the second request at all, so
    # no credential header can ride the downgrade.
    with pytest.raises(SSRFRefusal):
        _redirect_next(
            "https://example.com/a", "GET", None,
            dict(_HEADERS), 302, "http://example.com/b")
    with pytest.raises(SSRFRefusal):
        _redirect_next(
            "https://example.com/a", "GET", None,
            dict(_HEADERS), 301, "http://other.example/b")


def test_redirect_scheme_upgrade_strips_api_key():
    # Origin includes scheme/port: http->https on the same
    # host is still a different origin for credentials.
    _url, _method, _body, headers = _redirect_next(
        "http://example.com/a", "GET", None, dict(_HEADERS),
        302, "https://example.com/b")
    assert headers == _KEPT


def test_redirect_same_origin_keeps_api_key():
    _url, _method, _body, headers = _redirect_next(
        "https://example.com/a", "GET", None, dict(_HEADERS),
        302, "/b")
    assert headers == _HEADERS


def test_short_scratch_spelling_expands_to_long(monkeypatch):
    # TEMP spelled through the 8.3 alias (RUNNER~1) and a
    # tempfile result spelled long (runneradmin) name the
    # same directory; identity judges the expanded form.
    monkeypatch.setattr(
        bs, "_long_path_name",
        lambda p: p.replace("RUNNER~1", "runneradmin")
        if "RUNNER~1" in p else None)
    scratch = bs._expanded_path(
        r"C:\Users\RUNNER~1\AppData\Local\Temp\jarvis-scratch")
    landed = (r"C:\Users\runneradmin\AppData\Local\Temp"
              r"\jarvis-scratch\tmpabc123.txt")
    assert scratch == (
        r"C:\Users\runneradmin\AppData\Local\Temp"
        r"\jarvis-scratch")
    assert landed.startswith(scratch + "\\")


def test_short_spelling_preserved_when_unexpandable(
        monkeypatch):
    # No expansion available: the short spelling is kept
    # (case-canonicalised), never dropped or mangled.
    monkeypatch.setattr(bs, "_long_path_name", lambda p: None)
    assert bs._expanded_path(
        r"C:\Users\RUNNER~1\AppData\Local\Temp") == (
        r"C:\Users\RUNNER~1\AppData\Local\Temp")
    assert bs._canonical_short_case(
        r"C:\Users\runner~1\AppData\Local\Temp") == (
        r"C:\Users\RUNNER~1\AppData\Local\Temp")
