"""Suite62 fix holdouts: colon alias headers are alias
headers, not colon-joined group lists; exact alias
recipient still typed, different alias never typed,
colon group list still blocks. Simulated only."""
from __future__ import annotations

import dataclasses

import pytest

from tests.friday.test_prod_e2e_b_holdouts import Site
from tests.friday.test_prod19_b_holdouts import _draft


@pytest.mark.parametrize("extra", [
    "\nMention: Priya", "\nTagged: Priya",
    "\nAttn: Priya", "\nAddressee: Priya",
    "\nWhatsApp: Priya", "\nTelegram: Priya",
    "\nSignal: Priya", "\nप्राप्तकर्ता: Priya",
])
def test_exact_colon_alias_still_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []


@pytest.mark.parametrize("extra", [
    "\nMention: Rahul", "\nTagged: Rahul",
    "\nWhatsApp: Rahul", "\nPriya: Rahul",
    "\nRahul: Priya",
])
def test_other_colon_alias_never_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    result = _draft(site)
    assert not result.ok, extra
    assert site.typed == "" and site.sent == []
