"""Suite38: preference secret-key lane lives in decision_point.

Suite37 fix-a moved contains_secret_material from
preference_resolver into decision_point; the resolver
re-exports the detector.  decision_point keeps two distinct
judgements: _is_secret_key (metadata keys, non-string fails
closed) and _is_secret_material_key (the old preference
lane, non-string False; pinned in test_run45_fix_holdouts).
These holdouts prove the preference boundary still judges
homoglyph and compound secret keys through that re-export.
"""
from friday.deliberation import preference_resolver
from friday.deliberation.decision_point import _is_secret_key


def test_preference_detector_is_decision_point_lane():
    from friday.deliberation import decision_point
    assert preference_resolver.contains_secret_material is \
        decision_point.contains_secret_material
    assert not hasattr(preference_resolver, "_is_secret_key")


def test_preference_boundary_homoglyph_and_compound_keys():
    contains = preference_resolver.contains_secret_material
    for key in ("p\u0430ssword", "\u0430pi_key", "t\u043eken",
                "s\u0435cret", "passw\u043erd",
                "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44",
                "accessToken", "my_password_value", "clientSecret"):
        assert _is_secret_key(key) is True, repr(key)
        assert contains({key: "some-value"}) is True, repr(key)
    for key in ("username", "theme", "token_count"):
        # token_count: parts lane fails closed on token names.
        expected = key == "token_count"
        assert _is_secret_key(key) is expected, repr(key)


def test_non_string_key_fails_closed_in_lane():
    assert _is_secret_key(None) is True
    assert _is_secret_key(123) is True
    # ...but a non-string dict key alone is not secret material.
    assert preference_resolver.contains_secret_material(
        {123: "plain"}) is False
