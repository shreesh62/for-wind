"""Crazy83: service-toggle vs app-action adjudication holdouts.

Semantics under test (general, no phrasing special-cases):
- A bare capability noun (email, messaging, browser, files,
  coding, shopping/payments, voice, proactive, system control)
  with an on/off frame flips that capability toggle, in
  English, Hinglish, Marathi and Devanagari alike.  The alias
  noun itself (email/message/mail) is the subject, never a
  chat-action object.
- A named app (chrome, gmail, whatsapp, instagram, spotify)
  with a close verb (band karo/kara, close, kholo/open) is an
  app/window action, never a capability flip.  Explicit
  capability frames for a named service (on karo, turn off,
  disable) keep the toggle lane (crazy69 precedent).
- A qualified sub-object (X notifications/alerts/permission)
  is scoped to that app/surface, never the broad toggle and
  never system notifications.
- Chat/email actions naming a person/group/recipient never
  flip a toggle, even when they contain band/on words.
- Media/music has no broad toggle among the nine, so its
  on/off frames are player/app operator tasks, not answers.
"""
import pytest

from friday.conversation.parser import parse


def _toggle(text, toggle, enabled):
    p = parse(text)
    assert p.intent == "toggle_set", (text, p.to_dict())
    assert p.slots.get("toggle") == toggle, (text, p.to_dict())
    assert p.slots.get("enabled") is enabled, (text, p.to_dict())


def _not_toggle(text):
    p = parse(text)
    assert p.intent != "toggle_set", (text, p.to_dict())
    assert p.intent == "operator_task", (text, p.to_dict())


# --- bare capability nouns toggle, every language frame -------
@pytest.mark.parametrize("text,toggle,enabled", [
    # email family: the flagged regression, all frames
    ("email band karo", "email", False),
    ("email band kara", "email", False),
    ("email bandh karo", "email", False),
    ("email band kar do", "email", False),
    ("email chalu karo", "email", True),
    ("email chalu kara", "email", True),
    ("turn off email", "email", False),
    ("turn on email", "email", True),
    ("disable email", "email", False),
    ("enable email", "email", True),
    ("switch off email", "email", False),
    ("switch email on", "email", True),
    ("email off karo", "email", False),
    ("email on karo", "email", True),
    ("mail band karo", "email", False),
    ("mail chalu kara", "email", True),
    ("turn off mail", "email", False),
    ("disable mail", "email", False),
    ("email ko band karo", "email", False),
    ("email access band karo", "email", False),
    ("email access band kara", "email", False),
    ("email access chalu kara", "email", True),
    ("email use karna band karo", "email", False),
    ("please email band karo", "email", False),
    ("email band karo please", "email", False),
    ("ईमेल बंद करो", "email", False),
    ("ईमेल बंद करा", "email", False),
    ("ईमेल चालू करा", "email", True),
    ("मेल बंद करा", "email", False),
    # messaging family
    ("messaging band karo", "messaging", False),
    # access names the capability itself, parity with
    # email access above (run9 suite4 adjudication): the
    # gerund guard must not read "access" as a person.
    ("messaging access band karo", "messaging", False),
    ("messaging access band kara", "messaging", False),
    ("messaging access chalu kara", "messaging", True),
    ("message band karo", "messaging", False),
    ("message band kara", "messaging", False),
    ("message chalu karo", "messaging", True),
    ("turn off message", "messaging", False),
    ("disable messaging", "messaging", False),
    ("मेसेज बंद करा", "messaging", False),
    ("मैसेज बंद करो", "messaging", False),
    # browser / files / coding / shopping / voice / proactive
    ("browser band kara", "browser", False),
    ("browser bandh kara", "browser", False),
    ("ब्राउझर बंद करा", "browser", False),
    ("files band kara", "files", False),
    ("file chalu karo", "files", True),
    ("फाइल बंद करा", "files", False),
    ("coding band kara", "coding", False),
    ("shopping band kara", "shopping_payments", False),
    ("payments chalu karo", "shopping_payments", True),
    ("voice band kara", "voice_listening", False),
    ("awaaz band kara", "voice_listening", False),
    ("आवाज बंद करा", "voice_listening", False),
    ("proactive band karo", "proactive_scheduled", False),
    ("system control band kara", "system_control", False),
    # named service + explicit capability frame (crazy69)
    ("whatsapp on karo", "messaging", True),
    ("turn off whatsapp", "messaging", False),
    ("disable gmail", "email", False),
    ("gmail on karo", "email", True),
    ("chrome on karo", "browser", True),
    ("turn off chrome", "browser", False),
    ("instagram off karo", "messaging", False),
])
def test_bare_service_on_off_toggles(text, toggle, enabled):
    _toggle(text, toggle, enabled)


# --- named app + close/open verb is an app action -------------
@pytest.mark.parametrize("text", [
    "chrome band karo", "chrome band kara", "chrome bandh kara",
    "क्रोम बंद करा", "gmail band karo", "gmail band kara",
    "whatsapp band karo", "whatsapp band kar do",
    "whatsapp band kara", "व्हाट्सएप बंद करा",
    "instagram band karo", "instagram band kara",
    "spotify band karo", "spotify band kara",
    "music band karo", "media band karo",
    "turn off spotify", "turn off music", "disable spotify",
    "switch off music", "music off karo", "spotify on karo",
    "open gmail", "gmail kholo", "close gmail",
    "gmail close karo", "open whatsapp", "whatsapp kholo",
    "close whatsapp", "whatsapp close karo", "chrome kholo",
    "close chrome", "open email", "email kholo",
    "close email", "email close karo", "browser kholo",
    "close browser", "files kholo", "close files",
    "spotify kholo", "close spotify",
])
def test_app_open_close_never_toggles(text):
    _not_toggle(text)


# --- qualified sub-objects never flip the broad toggle --------
@pytest.mark.parametrize("text", [
    "whatsapp notifications band karo",
    "email notifications band karo",
    "gmail notifications band karo",
    "chrome notifications band karo",
    "browser notifications band karo",
    "files notifications band karo",
    "messaging notifications band karo",
    "whatsapp che notifications band kara",
    "email che notifications band kara",
    "gmail che notifications band kara",
    "chrome che notifications band kara",
    "whatsapp ke notifications band karo",
    "email ke notifications band karo",
    "whatsapp alerts band kara",
    "email alerts band karo",
    "turn off email notifications",
    "disable whatsapp notifications",
    "whatsapp permission band karo",
    "email permission band karo",
    "notifications band karo",
    "turn off notifications",
])
def test_qualified_notifications_never_broad_toggle(text):
    _not_toggle(text)


# --- chat/email actions naming people never flip a toggle -----
@pytest.mark.parametrize("text", [
    "email Priya saying hi",
    "Priya ko email bhejo hi",
    "Priya ko email band karo",
    "Aarav ko message band karo",
    "Aarav ko whatsapp band karo",
    "Priya la email band kara",
    "Aarav la message band kara",
    "mute Aarav on whatsapp",
    "message Aarav on whatsapp saying hi",
    "whatsapp par Aarav ko message bhejo",
    "email bhejna band karo",
    "message bhejna band karo",
    "group me message band karo",
    "chat band karo",
    "email check karo",
    "check email",
])
def test_chat_actions_never_toggle(text):
    _not_toggle(text)


# --- status / negation neighbours keep their lanes ------------
def test_toggle_status_neighbours():
    for text, toggle in (("email band hai kya", "email"),
                         ("browser band hai kya", "browser"),
                         ("is email on", "email")):
        p = parse(text)
        assert p.intent == "toggle_status", (text, p.to_dict())
        assert p.slots.get("toggle") == toggle, (text, p.to_dict())


def test_negated_toggle_never_flips():
    p = parse("email band mat karo")
    assert p.intent != "toggle_set", p.to_dict()
    assert p.slots.get("answer_intent") == "negated_noop", \
        p.to_dict()
