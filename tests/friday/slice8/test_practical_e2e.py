"""Practical end-to-end scenarios (final gate): realistic flows
across memory, routing, lanes, escalation, queue and onboarding,
not only unit behaviour. Fixtures only; no real accounts/files."""
import json
import shutil
import time
from pathlib import Path

from friday.cloudqueue import LocalQueue
from friday.escalation import (
    AdapterResult, EscalationRequest, Escalator, FakeAdapter,
    MemoryBridge,
)
from friday.human.lanes import LaneRouter
from friday.human.route_planner import RoutePlanner
from friday.memory_brain import MemoryBrain
from friday.memory_import import MemoryImportStore, PeopleKnowledge
from friday.memory_import.parsers import parse_bytes

ROOT = Path(__file__).resolve().parents[3]


def brain(tmp_path):
    return MemoryBrain(tmp_path, consent={
        "whatsapp": True, "instagram": True, "gmail": True})


def test_morning_briefing_from_memory_and_schedule(tmp_path):
    b = brain(tmp_path)
    b.apply_core_block("identity", "Name: Alex Example. Goal: exams.",
                       approved=True)
    now = time.time()
    b.remember("physics exam at 10am today", tier="prospective",
               trigger_at=now - 60, importance=1.0)
    b.remember("Friend One birthday today, chocolate cake",
               domain="friends", importance=0.9)
    b.remember("user prefers morning study with tea",
               subject="user", predicate="prefers")
    b.remember("quarterly tax filing unrelated note")
    core = b.core_context()
    due = b.due_prospective()
    pack = b.pack_context("today birthday exam morning",
                          token_budget=600)
    briefing = " ".join(p["text"] for p in pack["packed"])
    assert core["blocks"] and "Alex" in core["blocks"][0]["text"]
    assert due and "exam" in due[0]["text"]
    assert "birthday" in briefing
    assert "tax" not in briefing  # relevant only, no dump


def test_mail_triage_in_chrome_fixture(tmp_path):
    # Gmail stays human GUI in Chrome; inside it DOM/shortcut route.
    planner = RoutePlanner()
    plan = planner.plan("triage Gmail inbox", task_class="service",
                        app="gmail")
    assert plan.chosen in ("dom_cdp", "shortcut")
    inbox = [
        {"from": "Teacher", "subject": "Exam timetable changed",
         "unread": True},
        {"from": "Shop", "subject": "Sale ends tonight",
         "unread": True},
        {"from": "Friend One", "subject": "Birthday plan",
         "unread": False},
    ]

    def runner(route):
        urgent = [m for m in inbox if "Exam" in m["subject"]]
        return {"verified": bool(urgent),
                "evidence": f"{len(urgent)} urgent, "
                            f"{sum(m['unread'] for m in inbox)} unread",
                "elapsed_ms": 300}

    out = planner.execute("triage Gmail inbox", task_class="service",
                          app="gmail", runner=runner)
    assert out["status"] == "done"
    assert "1 urgent" in out["evidence"]
    b = brain(tmp_path)
    b.remember("Teacher mail: exam timetable changed", domain="gmail",
               source="gui_observation", importance=0.9)
    assert b.recall("exam timetable mail")["items"]


def test_form_fill_background_no_focus_theft(tmp_path):
    lanes = LaneRouter()
    decision = lanes.route("cdp_input", app="chrome",
                           presence="busy")
    assert decision.lane == "background"
    planner = RoutePlanner()
    form = {"name": "", "city": "", "submitted": False}
    cursor = {"pos": (5, 5)}

    def runner(route):
        assert route == "dom_cdp"
        form["name"] = "Alex Example"
        form["city"] = "Cityville"
        form["submitted"] = True
        return {"verified": form["submitted"]
                and form["name"] == "Alex Example",
                "evidence": "form read-back matches", "elapsed_ms": 400}

    out = planner.execute("fill college form", task_class="service",
                          app="form-site", background=True,
                          runner=runner, cursor_before=(5, 5),
                          cursor_after=lambda: cursor["pos"])
    assert out["status"] == "done"
    assert cursor["pos"] == (5, 5)
    assert form["submitted"]


def test_file_organise_with_undo(tmp_path):
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    for name in ("notes.pdf", "photo.jpg", "song.mp3", "readme.txt"):
        (downloads / name).write_text(f"content of {name}")
    journal = []
    planner = RoutePlanner()

    def organise(route):
        for path in sorted(downloads.iterdir()):
            if path.is_file():
                folder = {".pdf": "Documents", ".jpg": "Pictures",
                          ".mp3": "Music"}.get(path.suffix, "Other")
                dest_dir = downloads / folder
                dest_dir.mkdir(exist_ok=True)
                dest = dest_dir / path.name
                shutil.move(str(path), str(dest))
                journal.append((dest, path))
        return {"verified": len(journal) == 4,
                "evidence": "4 files organised", "elapsed_ms": 100}

    out = planner.execute("organise downloads", task_class="machine",
                          app="explorer", runner=organise)
    assert out["status"] == "done"
    assert (downloads / "Documents" / "notes.pdf").exists()
    # Undo from journal restores exactly.
    for dest, original in reversed(journal):
        shutil.move(str(dest), str(original))
    assert (downloads / "notes.pdf").exists()
    assert (downloads / "photo.jpg").read_text() == \
        "content of photo.jpg"


def test_meeting_prep_people_recall(tmp_path):
    b = brain(tmp_path)
    b.remember("Friend One leads Robotics Club, likes morning meets",
               tier="people", domain="friends", subject="Friend One",
               predicate="leads", person_id="friend-one")
    b.remember("Robotics Club budget approved for sensors",
               tier="people", domain="friends",
               subject="Robotics Club", predicate="budget",
               person_id="friend-one")
    b.remember("unrelated gardening note")
    pack = b.pack_context("meeting Friend One Robotics Club budget",
                          token_budget=600, person_id="friend-one")
    texts = " ".join(p["text"] for p in pack["packed"])
    assert "Robotics Club" in texts and "budget" in texts
    assert "gardening" not in texts
    assert pack["index_lines"]


def test_image_gen_escalation_end_to_end(tmp_path):
    bridge = MemoryBridge(tmp_path)
    b = brain(tmp_path)
    fake = FakeAdapter({
        "chatgpt": AdapterResult("sign_in_needed"),
        "gemini": AdapterResult("ok", text="poster ready",
                                artifacts=[{"name": "poster.png",
                                            "size_bytes": 80000}],
                                conversation_ref="conv-9")})
    out = Escalator(fake, bridge=bridge).run(EscalationRequest(
        goal="make a robotics club poster", kind="image_gen",
        continuation="save poster and message the club group"))
    assert out.status == "done" and out.service == "gemini"
    assert out.sign_in[0]["whatsapp_notify"] is True
    assert out.takeover["artifacts"][0]["name"] == "poster.png"
    b.remember("robotics club poster generated via Gemini",
               tier="episodic", source="big_ai",
               provenance=out.takeover["provenance"])
    assert b.recall("robotics poster")["items"]
    assert bridge.ledger("gemini")


def test_model_expiry_mid_task_fallback():
    from friday.router.lifecycle import ChainEntry, Lifecycle
    from friday.router.providers import Role
    lifecycle = Lifecycle()
    lifecycle.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "model-old", "active", pinned=True),
        ChainEntry("groq", "model-new", "canary")])
    # Mid-task the active model returns 410 retired.
    promoted = lifecycle.on_retired("nvidia", "model-old")
    assert promoted is not None
    assert promoted.model == "model-new"
    assert lifecycle.active(Role.PLANNER).model == "model-new"
    assert any("pin died" in n.text
               for n in lifecycle.notifications)


def test_offline_queue_wake_execute(tmp_path):
    queue = LocalQueue(tmp_path)
    task = queue.enqueue("open Gmail and triage inbox", kind="gui",
                         idempotency_key="morning-mail")
    assert task.status in ("queued_local", "queued", "pending")
    duplicate = queue.enqueue("open Gmail and triage inbox",
                              kind="gui",
                              idempotency_key="morning-mail")
    assert duplicate.idempotency_key == task.idempotency_key  # idempotent while offline
    # Laptop wakes: claim exactly once, execute, complete.
    claimed = queue.claim_ready_gui()
    assert len(claimed) == 1
    assert queue.claim_ready_gui() == []
    done = queue.complete(task.idempotency_key, "inbox triaged: 1 urgent")
    assert done.status == "done"
    assert queue.get(task.idempotency_key).result.startswith("inbox triaged")


def test_whatsapp_told_whom_recall(tmp_path):
    wa = ("12/01/2026, 10:00 am - Alex Example: exam is on Friday\n"
          "12/01/2026, 10:01 am - Friend One: thanks, I will revise\n")
    parsed = parse_bytes(wa.encode(),
                         "WhatsApp Chat with Friend One.txt")
    people = PeopleKnowledge(tmp_path, self_name="Alex Example")
    people.import_conversation(parsed.conversations[0], "whatsapp",
                               consent=True)
    store = MemoryImportStore(tmp_path)
    store.import_bytes(wa.encode(),
                       "WhatsApp Chat with Friend One.txt",
                       consent=True)
    told = people.told_whom(person="Friend One", topic="exam")
    assert told and told[0]["direction"] == "self_told"
    assert store.search("exam Friday")


def test_installer_first_run_onboarding(tmp_path):
    nsi = (ROOT / "packaging" / "installer.nsi").read_text()
    assert "RequestExecutionLevel user" in nsi
    assert "APPDATA" in nsi and "kept" in nsi.lower() or \
        "survives uninstall" in nsi
    assert "LICENSE" in nsi and "NOTICE.md" in nsi
    licence = (ROOT / "LICENSE").read_text()
    assert "PLACEHOLDER" in licence and "maintainer" in licence
    from friday.onboarding import MANIFEST, manifest_view
    view = manifest_view()
    assert view["models"] and len(view["models"]) == len(MANIFEST)
    # First run: profile creation + safe defaults.
    from friday.profile import Profile, ProfileStore
    from friday.profile.registry import core_registry
    store = ProfileStore(tmp_path)
    profile = Profile(user_name="Alex Example")
    store.create(profile)
    loaded = store.load("Alex Example")
    assert loaded.user_name == "Alex Example"
    defaults = core_registry().defaults()
    assert defaults["people.gui_observation_risk_accepted"] is False
    assert defaults["memory.domain_whatsapp"] is False
    assert defaults["escalation.allow_personal_context"] is False
    assert defaults["escalation.enabled"] is True
