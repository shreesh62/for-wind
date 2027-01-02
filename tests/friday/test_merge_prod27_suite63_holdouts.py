"""Merge prod27+suite63: planner prompt must not read as
secret (prod27 comma list of credential nouns despaced
into an assignment shape, upgrading every plan), while
real credential values after a comma still mask."""
from friday.brain.planner import GoalPlanner
from friday.router.routing import _messages_contain_secret
from friday.secrets_text import contains_secret


def test_planner_prompt_not_secret_after_merge():
    assert not _messages_contain_secret(
        [{"role": "system",
          "content": GoalPlanner._system_prompt()}])


def test_credential_noun_enumeration_is_prose():
    assert not contains_secret(
        "username,passwordorplaceholder")
    assert not contains_secret(
        "type a username, password or placeholder")


def test_comma_credential_value_still_masks():
    assert contains_secret("password, abcdef123456")
    assert contains_secret("secret,neverplan")
