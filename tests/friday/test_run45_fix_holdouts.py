"""Run45 fix holdouts: preference secret lane after the move.

Suite37 moved ``contains_secret_material`` (and with it the
preference lane's material-key judgement) from
``preference_resolver`` into ``decision_point`` so decision
ids canonicalise consistently.  The old private wrapper is
gone on purpose; these holdouts pin that the lane's final
behaviour survived the move, on unseen spellings.
"""
from __future__ import annotations


def test_preference_lane_detector_lives_in_decision_point():
    from friday.deliberation import decision_point, preference_resolver

    # One detector, re-exported by the resolver; no dead
    # private wrapper left behind in the resolver.
    assert preference_resolver.contains_secret_material is \
        decision_point.contains_secret_material
    assert not hasattr(preference_resolver, "_is_secret_key")
    # The two decision_point judgements keep their distinct
    # non-string verdicts: metadata keys fail closed, the
    # material lane (old preference semantics) does not.
    assert decision_point._is_secret_key(None) is True
    assert decision_point._is_secret_material_key(None) is False
    assert decision_point._is_secret_material_key(12345) is False


def test_preference_material_lane_unseen_spellings():
    from friday.deliberation.decision_point import (
        _is_secret_material_key as key,
        contains_secret_material)

    for name in ("refreshTokenValue", "my-session_id",
                 "clientSecret", "otp_code", "bearerValue",
                 "p\u0430ssphrase", "\uff41\uff50\uff49_key",
                 # Parts lane fails closed on token-bearing
                 # names, metadata spellings included.
                 "tokenizer", "token_count"):
        assert key(name) is True, name
    for name in ("username", "theme", "download_directory",
                 "author"):
        assert key(name) is False, name
    # Final output through the moved detector: homoglyph and
    # compound keys with values are secret material, plain
    # preference records are not.
    assert contains_secret_material(
        {"nested": [{"p\u0430ssword": "x"}]}) is True
    assert contains_secret_material(
        {"refresh_token": "x"}) is True
    assert contains_secret_material(
        {"theme": "dark", "volume": 3}) is False
    assert contains_secret_material("download_directory") is False
