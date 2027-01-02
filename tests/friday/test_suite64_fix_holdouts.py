"""Suite64 fix holdouts: a wall already on screen before
acting (inert quoted/reported mention or the goal-bound
page itself, judged by the pre-act fence) must not negate
a newly landed expect; a wall appearing only afterwards
still fails closed."""
from __future__ import annotations

import pytest

from friday.human.executor import _expect_scan


@pytest.mark.parametrize("prior,after,expect", [
    ('Chat "paywall" poster hi',
     'Chat "paywall" poster hi sent', "sent"),
    ("he mentioned captcha yesterday",
     "he mentioned captcha yesterday message sent", "sent"),
    ("she quoted session expired lol",
     "she quoted session expired lol hi sent", "hi sent"),
    ("Log in to continue", "Log in to continue welcome",
     "welcome"),
    ("Sign in to continue", "Sign in to continue inbox",
     "inbox"),
    ("Verify you are human",
     "Verify you are human verified done", "done"),
])
def test_prior_wall_does_not_negate_new_expect(
        prior, after, expect):
    assert _expect_scan(after, expect, prior=prior) is True


@pytest.mark.parametrize("after,expect", [
    ('Chat "paywall" poster hi sent', "sent"),
    ("Log in to continue welcome", "welcome"),
    ("please sign in to continue", "continue"),
    ("session expired please sign in again", "again"),
    ("verify you are human", "human"),
])
def test_new_wall_still_negates(after, expect):
    assert _expect_scan(after, expect) is False
    assert _expect_scan(
        after, expect, prior="Chat with Priya hi") is False


def test_different_prior_wall_does_not_exempt_new_wall():
    assert _expect_scan(
        "captcha poster paywall subscribe to read article",
        "article", prior="captcha poster") is False
