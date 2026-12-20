"""New-requirement interfaces: background lane, memory import,
people graph (full builds slice 8/9)."""
import json

from friday.brain.memory import ProfileMemory
from friday.brain.memory_import import import_items, parse_generic
from friday.brain.people import Interaction, PeopleGraph
from friday.human.background import BackgroundSession, capability_report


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
        "title": "College plans",
        "mapping": {
            "a": {"message": {"author": {"role": "user"},
                              "content": {"parts": [
                                  "I live in Thane and want "
                                  "electrical engineering"]}}},
            "b": {"message": {"author": {"role": "assistant"},
                              "content": {"parts": ["Sure!"]}}},
        }}])
    items = parse_generic(export, provider="chatgpt")
    assert len(items) == 1
    assert items[0].source == "import:chatgpt"
    memory = ProfileMemory(tmp_path)
    assert import_items(memory, items, consent=False)["status"] == \
        "needs_consent"
    out = import_items(memory, items, consent=True)
    assert out == {"status": "ok", "imported": 1, "duplicates": 0,
                   "skipped": 0}
    # re-import same export: deduped, not doubled
    fact_items = parse_generic(
        "- I live in Thane and want electrical engineering\n",
        provider="gemini")
    out2 = import_items(memory, fact_items, consent=True)
    out3 = import_items(memory, fact_items, consent=True)
    assert out2["imported"] == 1 and out3["duplicates"] == 1
    assert parse_generic("garbage {{{", provider="claude") == []
    assert parse_generic("", provider="Muse") == []


def test_people_graph_governance_and_forget(tmp_path):
    graph = PeopleGraph(tmp_path)
    item = Interaction("Friend", "whatsapp",
                       "told them about the college deadline",
                       direction="told_them")
    assert graph.record(item, messaging_enabled=False,
                        learning_enabled=True) is None
    assert graph.record(item, messaging_enabled=True,
                        learning_enabled=False) is None
    assert graph.record(item, messaging_enabled=True,
                        learning_enabled=True)
    assert graph.people()[0]["person"] == "Friend"
    assert graph.for_person("Friend")[0].direction == "told_them"
    assert graph.forget_person("Friend") == 1
    assert graph.people() == []
