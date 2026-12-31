"""Suite50 lane-B holdouts: quarantine-failure preservation
and wrong-destination write decline, unseen variants.

(1) A corrupt profile.toml whose quarantine fails must
never be overwritten -- not at boot, not by a later panel
save, not by a rename save, not by a direct store save.
Once quarantine works again the corrupt original is kept
aside and the fresh profile persists. A save over an
unloadable file with working quarantine preserves the
corrupt copy instead of destroying it.

(2) A model plan writing a clean filename different from
the one the goal named declines whole, in English,
Hinglish and Marathi-roman frames, bare or pathed. Only
a descriptive label target ("summary yadi.md", a bare
label, a template) retargets to the goal-named file;
the correct destination (any case, either separator)
and an unnamed-destination summary stay planned.
Mocked/offline only, voice never starts.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from friday.api.routes.panel import PanelState
from friday.brain.planner import GoalPlanner
from friday.profile import Profile, ProfileStore


@pytest.fixture(autouse=True)
def _dry(monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    monkeypatch.setenv("FRIDAY_DRY_RUN", "1")
    monkeypatch.setenv("JARVIS_DISABLE_VOICE_AUTOSTART", "1")


def _corrupt_profile(tmp_path, name="Friend Example",
                     body="broken"):
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name=name))
    folder = next(
        p for p in root.iterdir()
        if (p / "profile.toml").is_file())
    target = folder / "profile.toml"
    target.write_text(body, encoding="utf-8")
    return root, folder, target


def _boom(*args, **kwargs):
    raise OSError("read-only folder")


# ------------------------------------------------ quarantine
def test_quarantine_folder_failure_then_saves_refuse(
        tmp_path, monkeypatch):
    root, folder, target = _corrupt_profile(tmp_path)
    store = ProfileStore(root)
    monkeypatch.setattr(store, "quarantine_folder", _boom)
    panel = PanelState(store=store)
    assert panel.onboarded is False
    assert target.read_text(encoding="utf-8") == "broken"
    assert any("left untouched" in n
               for n in panel.degraded_notices)
    # An unrelated later save must not destroy the only
    # copy the degraded notice promised to preserve.
    # (Read-only folder: the one quarantine operation
    # itself fails, whichever entry point reaches it.)
    monkeypatch.setattr(store, "quarantine", _boom)
    with pytest.raises(OSError):
        panel.save()
    assert target.read_text(encoding="utf-8") == "broken"
    # Neither may a rename save into the same folder.
    panel.profile = Profile(
        user_name="Renamed Person",
        settings={"onboarded": False})
    with pytest.raises(OSError):
        panel.save()
    assert target.read_text(encoding="utf-8") == "broken"


def test_quarantine_recovery_keeps_corrupt_and_persists(
        tmp_path, monkeypatch):
    root, folder, target = _corrupt_profile(
        tmp_path, body="half-written [identity")
    store = ProfileStore(root)
    monkeypatch.setattr(store, "quarantine", _boom)
    panel = PanelState(store=store)
    assert target.read_text(
        encoding="utf-8") == "half-written [identity"
    with pytest.raises(OSError):
        panel.save()
    # Folder writable again: the next save quarantines
    # the corrupt original aside and persists fresh.
    monkeypatch.undo()
    panel.save()
    kept = list(folder.glob("profile.toml.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_text(
        encoding="utf-8") == "half-written [identity"
    assert ProfileStore(root).load(
        panel.profile.user_name) is not None


@pytest.mark.parametrize("body", [
    "broken", "", "   \n", "[identity]\nuser_name = 7\n",
    "schema_version = 1\n"])
def test_store_save_over_unloadable_preserves_it(
        tmp_path, body):
    root, folder, target = _corrupt_profile(
        tmp_path, body=body)
    store = ProfileStore(root)
    store.save(Profile(user_name="Friend Example"),
               set_active=False)
    kept = list(folder.glob("profile.toml.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_text(encoding="utf-8") == body
    assert store.load("Friend Example").user_name == \
        "Friend Example"


def test_store_save_quarantine_failure_untouched(
        tmp_path, monkeypatch):
    root, folder, target = _corrupt_profile(tmp_path)
    store = ProfileStore(root)
    monkeypatch.setattr(store, "quarantine", _boom)
    with pytest.raises(OSError):
        store.save(Profile(user_name="Friend Example"),
                   set_active=False)
    assert target.read_text(encoding="utf-8") == "broken"
    assert not list(folder.glob("profile.toml.corrupt-*"))


def test_store_save_over_symlinked_profile_preserves_link(
        tmp_path):
    root, folder, target = _corrupt_profile(tmp_path)
    elsewhere = tmp_path / "elsewhere.toml"
    elsewhere.write_text("someone elses file",
                         encoding="utf-8")
    target.unlink()
    target.symlink_to(elsewhere)
    store = ProfileStore(root)
    store.save(Profile(user_name="Friend Example"),
               set_active=False)
    # The link target was never written through; the link
    # itself is kept aside and a real profile stands here.
    assert elsewhere.read_text(
        encoding="utf-8") == "someone elses file"
    assert not target.is_symlink()
    kept = list(folder.glob("profile.toml.corrupt-*"))
    assert len(kept) == 1 and kept[0].is_symlink()


def test_collision_boot_quarantines_exact_folder_only(
        tmp_path):
    root = tmp_path / "profiles"
    store = ProfileStore(root)
    store.create(Profile(user_name="A B"))
    store.create(Profile(user_name="a-b"))
    slug_folder = root / "a-b"
    hashed = next(
        p for p in root.iterdir()
        if p.name != "a-b"
        and (p / "profile.toml").is_file())
    healthy = (hashed / "profile.toml").read_text(
        encoding="utf-8")
    (slug_folder / "profile.toml").write_text(
        "corrupt slug copy", encoding="utf-8")
    store.set_active_folder("a-b")
    panel = PanelState(store=ProfileStore(root))
    assert panel.onboarded is False
    # The healthy collision twin was never moved/touched.
    assert (hashed / "profile.toml").read_text(
        encoding="utf-8") == healthy
    kept = list(slug_folder.glob("profile.toml.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_text(
        encoding="utf-8") == "corrupt slug copy"
    # A panel for the hashed-folder person keeps its
    # home there; saving never lands in the slug folder.
    slug_now = (slug_folder / "profile.toml").read_text(
        encoding="utf-8")
    twin = PanelState(
        profile=ProfileStore(root).load("a-b"),
        store=ProfileStore(root))
    assert twin.profile_dir == hashed
    twin.save()
    assert (slug_folder / "profile.toml").read_text(
        encoding="utf-8") == slug_now


# ------------------------------------------------ planner
class _Router:
    def __init__(self, text):
        self.text = text

    def get_available_providers(self):
        return ["nvidia"]

    async def complete(self, prompt, **kwargs):
        return SimpleNamespace(text=self.text)


def _plan(goal, steps):
    text = json.dumps({"rationale": "ok", "steps": steps})
    planner = GoalPlanner(privacy_router=_Router(text))
    return asyncio.run(planner.plan(goal))


def _write(target):
    return {"action": "write_file", "target": target,
            "text": "steps"}


def _open(target="chrome"):
    return {"action": "open", "target": target}


_EN = ("search for monsoon roof care and save the "
       "checklist to monsoon-checklist.txt")


@pytest.mark.parametrize("target", [
    "archive.txt", "docs/archive.txt",
    "docs\\archive.txt", "monsoon.txt",
    "monsoon-checklist.md"])
def test_wrong_destination_declines_unseen(target):
    plan = _plan(_EN, [_open(), _write(target)])
    assert plan.source == "none" and plan.steps == []


def test_wrong_destination_declines_indic_frames():
    plan = _plan(
        "brave kholo, barsaat me chhat tapakne ke upay "
        "khojo aur summary chhat-upay.md me save karo",
        [_open("brave"), _write("notes.md")])
    assert plan.source == "none" and plan.steps == []
    plan = _plan(
        "firefox ughad, unhalyat panyachi bachat "
        "karnyache upay shodha ani yadi paani-bachat.md "
        "madhe jatan kara",
        [_open("firefox"), _write("summary.md")])
    assert plan.source == "none" and plan.steps == []


def test_label_targets_retarget_to_goal_file():
    for target in ("checklist summary.txt", "checklist",
                   "{output}.txt", ""):
        plan = _plan(_EN, [_open(), _write(target)])
        assert plan.source == "model", target
        written = [s for s in plan.steps
                   if s.action == "write_file"]
        assert written[0].target == \
            "monsoon-checklist.txt", target
    plan = _plan(
        "firefox ughad, unhalyat panyachi bachat "
        "karnyache upay shodha ani yadi paani-bachat.md "
        "madhe jatan kara",
        [_open("firefox"), _write("summary yadi.md")])
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].target == "paani-bachat.md"


def test_correct_destination_stays_planned():
    goal = ("search for garden watering and save the "
            "log to garden-log.md")
    for target in ("garden-log.md", "notes/garden-log.md",
                   "NOTES\\GARDEN-LOG.MD"):
        plan = _plan(goal, [_open(), _write(target)])
        assert plan.source == "model", target


def test_extra_wrong_write_beside_correct_declines():
    goal = ("search for garden watering and save the "
            "log to garden-log.md")
    plan = _plan(goal, [_open(), _write("garden-log.md"),
                        _write("archive.md")])
    assert plan.source == "none" and plan.steps == []


def test_two_named_destinations_wrong_write_declines():
    plan = _plan(
        "search for garden watering, save the log to "
        "garden-log.md and a backup to garden-backup.md",
        [_open(), _write("other.md")])
    assert plan.source == "none" and plan.steps == []


def test_input_file_only_summary_stays_planned():
    plan = _plan(
        "brave kholo, bijli bill kam karne ke upay khojo, "
        "meter readings.csv se lo aur summary save karo",
        [_open("brave"), _write("bijli-summary.md")])
    assert plan.source == "model", plan.rationale
    written = [s for s in plan.steps
               if s.action == "write_file"]
    assert written[0].target == "bijli-summary.md"
