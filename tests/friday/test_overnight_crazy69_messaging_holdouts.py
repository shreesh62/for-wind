"""crazy69 messaging/email gating round: unseen holdouts.

Base defects probed at 2a1bc423: the fast-DM parser swallowed
negation/deferral/draft tails into the message text itself
("saying hi, don't send yet" would send that whole string),
invented recipients out of deferrals ("Aarav later"), broadcast
and multi-recipient slots ("everyone", "Aarav and Priya"), and
attachment nouns ("the photo report.pdf" sent as text).  The
conversation parser left email/reply-all/forward/cc/bcc,
mute/block/archive/clear-chat/leave-group, unsend/edit and
scheduled messages ungated, and parsed "mute/block/clear chat
... on whatsapp" as enabling the messaging toggle.  The planner
typed whole messaging instructions into the focused app and
Googled search-in-chat queries.

General rules asserted: a send is consequential and bound to an
exact recipient + exact text; negation/deferral/draft-only never
sends; quoted message content is literal; ambiguous identity
plans nothing in the fast lane; read-only state questions stay
ungated.  Fakes only -- nothing here sends anything.
"""
from __future__ import annotations

import pytest

from friday.brain.planner import GoalPlanner
from friday.conversation.parser import parse
from friday.human.fast_dm import build_dm_plan, parse_dm_command


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def no_steps(text):
    p = plan(text)
    assert p is None or not p.steps, (text, p)


# -- fast DM: negation / deferral / draft tails never send ---------

@pytest.mark.parametrize("text", [
    "message Aarav on whatsapp saying hi but don't send it",
    "message Aarav on whatsapp saying hi, don't send yet",
    "message Aarav on whatsapp saying hi, do not send",
    "message Aarav on whatsapp saying hi but wait",
    "message Aarav on whatsapp saying hi, draft only",
    "message Aarav on whatsapp saying hi, just draft it",
    "whatsapp pe Aarav ko message karo hi par bhejo mat",
    "whatsapp pe Aarav ko message karo: hi, abhi mat bhejo",
    "whatsapp pe Aarav ko message karo hi, draft rakho",
    "message Aarav later on whatsapp saying hi",
    "message Aarav tomorrow on whatsapp saying hi",
    "send hi to Aarav on whatsapp later",
    "send hi to Aarav on whatsapp tomorrow",
    "send hi to Aarav on whatsapp at 9pm",
    "message Aarav on whatsapp saying hi and also message "
    "Priya saying hello",
])
def test_fast_dm_refuses_negated_deferred_draft(text):
    assert parse_dm_command(text) is None, text


@pytest.mark.parametrize("text,msg", [
    # Quoted content is the literal message, however it reads.
    ("send 'don't send it yet' to Aarav on whatsapp",
     "don't send it yet"),
    ("message Aarav on whatsapp saying 'don't send the file'",
     "don't send the file"),
    ("send 'meet at 5 to discuss' to Aarav on whatsapp",
     "meet at 5 to discuss"),
])
def test_fast_dm_quoted_content_is_literal(text, msg):
    dm = parse_dm_command(text)
    assert dm is not None and dm.message == msg
    assert dm.recipient == "Aarav"


# -- fast DM: recipient identity ------------------------------------

@pytest.mark.parametrize("text", [
    "send hi to everyone on whatsapp",
    "send hi to all contacts on whatsapp",
    "send hi to everybody on whatsapp",
    "message Aarav and Priya on whatsapp saying hi",
    "message Aarav, Priya on whatsapp saying hi",
    # @handle exactness only exists on instagram; stripping it
    # elsewhere invents a display-name recipient.
    "message @aarav on whatsapp saying hi",
    "message @aarav on gmail saying hi",
    # Attachment identity is not message text.
    "send the photo report.pdf to Aarav on whatsapp",
    "send report.pdf to Aarav on whatsapp",
    "send the file to Aarav on whatsapp",
    "send the document to Priya on gmail",
])
def test_fast_dm_refuses_ambiguous_identity(text):
    assert parse_dm_command(text) is None, text


@pytest.mark.parametrize("text,app,who,msg", [
    ("message Aarav Sharma on whatsapp saying practice at 6",
     "whatsapp", "Aarav Sharma", "practice at 6"),
    ("message @aarav.sharma on instagram saying hi",
     "instagram", "aarav.sharma", "hi"),
    ("message mom on whatsapp saying dinner ready",
     "whatsapp", "mom", "dinner ready"),
    ("whatsapp pe Aarav ko message karo: kal aana",
     "whatsapp", "Aarav", "kal aana"),
])
def test_fast_dm_exact_identity_neighbours(text, app, who, msg):
    dm = parse_dm_command(text)
    assert dm is not None
    assert (dm.app, dm.recipient, dm.message) == (app, who, msg)


def test_dm_steps_never_enter_and_send_is_exact():
    dm = build_dm_plan("whatsapp", "Aarav Sharma", "hi there")
    pre = dm.pre_confirm_steps
    # Draft lane: exact recipient click, exact composer text,
    # existing draft preserved, no Enter, no Send click.
    assert not any(s.action == "key" for s in pre)
    assert not any(s.target == "Send" for s in pre)
    click = [s for s in pre if s.action == "click"]
    assert len(click) == 1 and click[0].target == "Aarav Sharma"
    assert click[0].exact is True
    draft = [s for s in pre if s.action == "type"
             and s.text == "hi there"]
    assert len(draft) == 1 and draft[0].exact is True
    assert draft[0].preserve_draft is True
    assert draft[0].expect == "hi there"
    # Send lane: exact Send click then a read-back, nothing else.
    assert [(s.action, s.target) for s in dm.send_steps] == [
        ("click", "Send"), ("read", "")]
    assert dm.send_steps[0].exact is True
    assert "Aarav Sharma" in dm.confirm_prompt
    assert "hi there" in dm.confirm_prompt


def test_dm_approval_binding_mutation_invalidates():
    # Approval for one recipient/text/step-shape is never
    # reusable for another: any mutation voids the prompt,
    # the routine key and the decline cleanup.
    for mutate in (
            lambda d: setattr(d, "recipient", "Priya"),
            lambda d: setattr(d, "message", "different text"),
            lambda d: d.send_steps.__setitem__(
                0, d.pre_confirm_steps[2]),
            lambda d: d.pre_confirm_steps.pop()):
        dm = build_dm_plan("whatsapp", "Aarav", "hi")
        mutate(dm)
        assert dm.routine_key == "dm:invalid"
        assert "nothing to confirm" in dm.confirm_prompt
        assert dm.clear_steps == []


# -- parser: sends and chat commits are consequential --------------

@pytest.mark.parametrize("text", [
    "email Priya saying meeting moved",
    "email karo Priya ko meeting moved",
    "Priya ko email bhejo meeting moved",
    "Priya la email pathav meeting moved",
    "message aarav@example.com on gmail saying hi",
    "email priya@example.com cc rahul@example.com saying hi",
    "bcc Rahul on that email to Priya",
    "add cc rahul@example.com to the email",
    "reply all to that email saying thanks",
    "reply to Priya's email saying thanks",
    "reply to Aarav's message saying ok",
    "forward Priya's email to Rahul",
    "forward that message to Priya on whatsapp",
    "attach report.pdf and email Priya",
    "change the subject to Fees",
    "mute Aarav on whatsapp",
    "unmute Aarav on whatsapp",
    "block Aarav on whatsapp",
    "unblock Aarav on whatsapp",
    "mute the family group for 8 hours",
    "archive Aarav's chat on whatsapp",
    "clear chat with Aarav on whatsapp",
    "pin Aarav's chat on whatsapp",
    "leave the family group on whatsapp",
    "remove Priya from the group",
    "unsend that message to Aarav",
    "edit my last message to Aarav to say 7 instead",
    "schedule a message to Aarav on whatsapp at 9pm saying hi",
    "schedule send email to Priya tomorrow 9am",
])
def test_messaging_commits_are_consequential(text):
    p = parse(text)
    assert p.consequential is True, (text, p)
    # A chat action is never a capability toggle flip.
    assert p.intent != "toggle_set", (text, p)


@pytest.mark.parametrize("text", [
    "draft a message to Aarav on whatsapp saying hi, don't send",
    "message Aarav on whatsapp saying hi, draft only",
    "Aarav ko whatsapp pe hi likho par bhejo mat",
    "Aarav la whatsapp var hi liha pan pathvu nako",
    "email likho Priya ko par bhejo mat",
    "write an email to Priya but don't send it",
    "draft an email to Priya about fees",
    "don't message Aarav on whatsapp",
    "Aarav ko message mat bhejo",
])
def test_draft_and_negation_never_send(text):
    p = parse(text)
    assert p.intent != "operator_task" or \
        p.slots.get("no_send") is True, (text, p)
    assert parse_dm_command(text) is None, text


@pytest.mark.parametrize("text", [
    "did Aarav read my message",
    "has Priya seen my message",
    "how many unread messages from Aarav",
    "Aarav ne message padha kya",
])
def test_read_state_questions_stay_ungated(text):
    p = parse(text)
    assert p.consequential is False, (text, p)


def test_toggle_neighbours_still_toggle():
    for text in ("messaging on karo", "whatsapp on karo",
                 "messaging band karo"):
        p = parse(text)
        assert p.intent == "toggle_set", (text, p)


# -- planner: type/search lanes never fake a send -------------------

@pytest.mark.parametrize("text", [
    "type hi to Aarav on whatsapp but do not send",
    "write an email to Priya but don't send it",
    "type the message hi in Aarav's whatsapp chat but "
    "don't press enter",
    "type hi in the whatsapp composer",
])
def test_planner_never_types_messaging_instructions(text):
    no_steps(text)


@pytest.mark.parametrize("text", [
    "search whatsapp chat with Aarav for invoice",
    "search in chat with Aarav for invoice",
    "find invoice in Aarav's whatsapp chat",
    "whatsapp me Aarav ke chat me invoice dhundho",
])
def test_search_in_chat_never_googles(text):
    p = plan(text)
    steps = p.steps if p else []
    assert not any("google.com/search" in str(s.target)
                   for s in steps), text
    # No blind typing of a mangled query into a composer either.
    assert not any(s.action == "type" and
                   "chat" in str(s.text).lower()
                   for s in steps), text


def test_planner_neighbours_still_plan():
    p = plan("type hello world")
    assert p is not None and [s.text for s in p.steps
                              if s.action == "type"] == \
        ["hello world"]
    p = plan("Find 'deadline' on this page")
    assert p is not None and p.steps
    assert not any("google.com/search" in str(s.target)
                   for s in p.steps)
