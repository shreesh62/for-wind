"""Production interfaces: background lane, memory import,
people knowledge (wired slice-8 implementations; the brain.*
duplicates were retired in the quarantine cleanup)."""
import json

from friday.human.background import BackgroundSession, capability_report
from friday.memory_import import (
    MemoryImportStore, PeopleKnowledge, parse_bytes)


def test_background_lane_zero_focus_theft_and_orb_state():
    s = BackgroundSession()
    assert s.orb_state() == "idle"
    s.begin("t1", "research in background tab")
    assert s.busy and s.orb_state() == "background_busy"
    assert s.orb_state("waiting") == "waiting"
    s.end("t1")
    assert s.orb_state() == "idle"
    assert s.check_action("cdp_dom") is None
    assert s.check_action("uia_pattern") is None
    assert "steal focus" in s.check_action("send_input")
    assert s.check_action("mouse_move")
    assert s.check_action("unknown_thing")
    report = {r["surface"]: r["feasible"]
              for r in capability_report()}
    assert report["chrome_cdp_background_tab"] == "yes"
    assert report["sendinput_foreground"] == "no"
    assert report["virtual_desktop_placement"] == "partial"


def test_memory_import_chatgpt_shape_dedupe_source_consent(tmp_path):
    export = json.dumps([{
        "title": "College plans", "current_node": "b",
        "mapping": {
            "a": {"parent": None, "children": ["b"], "message": {"id": "m1",
                              "author": {"role": "user"},
                              "content": {"parts": [
                                  "I live in Thane and want "
                                  "electrical engineering"]}}},
            "b": {"parent": "a", "children": [], "message": {"id": "m2",
                              "author": {"role": "assistant"},
                              "content": {"parts": ["Sure!"]}}},
        }}]).encode()
    parsed = parse_bytes(export, "conversations.json")
    assert parsed.source == "chatgpt"
    store = MemoryImportStore(tmp_path)
    assert store.import_bytes(
        export, "conversations.json",
        consent=False)["status"] == "needs_consent"
    out = store.import_bytes(export, "conversations.json",
                             consent=True)
    # Two messages in the export, both imported once.
    assert out["status"] == "ok" and out["imported"] == 2
    again = store.import_bytes(export, "conversations.json",
                               consent=True)
    assert again["imported"] == 0 and again["duplicates"] == 2
    assert store.search("electrical engineering")
    garbage = parse_bytes(b"garbage {{{", "conversations.json")
    assert garbage.message_count == 0


def test_people_knowledge_governance_and_forget(tmp_path):
    wa = ("12/01/2026, 10:00 am - Alex Example: told them about "
          "the college deadline\n"
          "12/01/2026, 10:01 am - Friend: thanks for telling me\n")
    parsed = parse_bytes(wa.encode(),
                         "WhatsApp Chat with Friend.txt")
    people = PeopleKnowledge(tmp_path, self_name="Alex Example")
    assert people.import_conversation(
        parsed.conversations[0], "whatsapp",
        consent=False)["status"] == "needs_consent"
    out = people.import_conversation(
        parsed.conversations[0], "whatsapp", consent=True)
    assert out["imported"] == 2
    told = people.told_whom(person="Friend", topic="deadline")
    assert told and told[0]["direction"] == "self_told"
    assert any(p["name"] == "Friend"
               for p in people.people()["people"])
    people.forget(person="Friend")
    assert people.told_whom(person="Friend") == []
