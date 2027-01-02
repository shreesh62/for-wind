"""Run74 merge holdouts: pagination tokens stay usable while
prod31 credential nouns (incl. two-factor spellings) refuse,
even beside a pagination token."""
from friday.router.adapter import _credential_query_key


def test_pagination_tokens_usable():
    for q in ("page_token=abc", "pageToken=abc", "next_token=abc",
              "continuation_token=abc", "skip_token=abc",
              "cursor=abc&page=2"):
        assert _credential_query_key(q) is False, q


def test_credential_beside_pagination_refuses():
    for q in ("page_token=abc&passcode=x", "next_token=abc&cookie=x",
              "page_token=abc&two_factor=x",
              "page_token=abc&magic_link=x"):
        assert _credential_query_key(q) is True, q


def test_two_factor_spellings_refuse():
    for q in ("two_factor=x", "twofactor=x", "two-factor=x",
              "2fa=x", "twoFactor=x"):
        assert _credential_query_key(q) is True, q


def test_benign_factor_usable():
    for q in ("scale_factor=2", "factor=2", "two=2"):
        assert _credential_query_key(q) is False, q
