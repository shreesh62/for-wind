"""Suite63 fix lane B holdouts (base af1bf65a).

Two merge regressions, fixed at the mechanism:

- Planner: prod26-b added ordinal demonstratives
  (first/second/third/last) to the demonstrative
  wala/generic click ring, whose generic nouns overlap
  the search-anchored list nouns (video/photo/document/
  page). That ring had no search-anchored exemption, so
  "in firefox, open youtube, search for tabla, open the
  first video" declined whole while "first result"
  planned. The ring now carries the same exemption as
  the ordinal arm: only a positional click anchored by
  a search this plan performs for a search the goal
  ordered before the ordinal. Standalone, corrected,
  same/other and wala referents still decline.
- Installer: prod26-d put the xz/bzip2 magics on the
  blanket unprovable-magic list, condemning the clean
  embedded streams the prod18-d lane had just
  decompressed and prose-judged. Both formats have
  stdlib readers, so the magic is now provable only
  as a stream that decompresses cleanly to EOF and is
  judged: clean ships, secret-bearing fails, and
  bare/truncated/corrupt magic (the prod26-d shape)
  still fails closed.

Unseen browsers, queries, phrasings, levels and
containers throughout. Planner/installer level only:
PC untouched, voice off, master untouched.
"""
from __future__ import annotations

import bz2
import gzip
import importlib.util
import lzma
from pathlib import Path

import pytest

from friday.brain.planner import GoalPlanner, _polluted_step_reason
from friday.human.routines import RoutineStep
from friday.profile.fastpath import FastPathRouter


def _plan(text):
    planner = GoalPlanner(
        fastpath=FastPathRouter(), routines=None,
        privacy_router=None,
        preferred_apps={"file_manager": "RustyFiles"})
    return planner.heuristic_plan(text)


def _steps(text):
    plan = _plan(text)
    assert plan is not None and plan.steps, text
    return [(s.action, s.target, s.text) for s in plan.steps]


def _declined(text):
    plan = _plan(text)
    return plan is None or plan.steps == []


# ---- planner: unseen vehicle/site/query first-video plans
@pytest.mark.parametrize("text,browser,query", [
    ("launch brave and search for pottery, "
     "open the first video", "brave", "pottery"),
    ("search for sitar lessons in microsoft edge, "
     "open the first video", "edge", "sitar"),
    ("in microsoft edge, open youtube, search for "
     "orchid care, open the first video",
     "edge", "orchid"),
    ("in google chrome, open youtube, search for "
     "monsoon treks, open the first video",
     "chrome", "monsoon"),
    ("search in edge for visa interviews, "
     "open the first video", "edge", "visa"),
    ("in brave open youtube and search for jazz piano "
     "and open the first video", "brave", "jazz"),
    ("in edge search for orchid care and open the "
     "first video", "edge", "orchid"),
])
def test_first_video_vehicle_search_unseen(
        text, browser, query):
    steps = _steps(text)
    opens = [i for i, (a, t, _x) in enumerate(steps)
             if a == "open" and t == browser]
    clicks = [i for i, (a, t, _x) in enumerate(steps)
              if a == "click" and t == "first video"]
    assert opens and clicks and opens[0] < clicks[0], steps
    assert any(query in (t + x) and "search" in (t + x)
               for _a, t, x in steps[:clicks[0]]), steps
    assert not any(a == "open" and t.startswith("http")
                   for a, t, _x in steps), steps


# ---- planner: the exemption is search-anchored only.
# A positional click with no search this plan performs,
# a correction between search and ordinal, and
# same/other/wala referents name no list position in a
# list this plan creates and must still decline.
@pytest.mark.parametrize("text", [
    "open the first video",
    "click the first video",
    "in chrome, open the first video",
    "search for cats, wait, open the first video",
    "in chrome, search for cats, open the same video",
    "in chrome, search for cats, open the other video",
    "in chrome, search for cats, "
    "open the first wala video",
    "open yehi wala video",
])
def test_first_video_unanchored_declines(text):
    assert _declined(text), text


# ---- planner mechanism: every list noun the
# demonstrative ring overlaps (video/photo/document/
# page) and every ordinal it gained is exempt only
# with the search anchor, at the guard level.
@pytest.mark.parametrize("target", [
    "first video", "second photo", "third document",
    "last page", "top video", "bottom photo",
])
def test_search_anchored_list_click_guard(target):
    goal = f"search for orchids, open the {target}"
    anchored = [
        RoutineStep(
            "type", "",
            "https://www.google.com/search?q=orchids"),
        RoutineStep("click", target)]
    assert _polluted_step_reason(goal, anchored) == ""
    unanchored = [RoutineStep("click", target)]
    assert _polluted_step_reason(goal, unanchored) != ""
    corrected = (
        "search for orchids, wait, open the " + target)
    assert _polluted_step_reason(
        corrected, anchored) != ""


# ---- installer: bz2/xz judged as streams, bare
# magic unprovable, at unseen levels/containers.
def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_suite63b",
        Path(__file__).resolve().parents[2]
        / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_bz2_xz_stream_judged(tmp_path):
    bi = _installer()
    secret = b"password: " + b"Qw9!" + b"mango7River"
    clean = b"y " * 400 + b"a quiet morning"
    plain_secret = b"y " * 400 + secret
    cases = [
        ("a.jpg", b"\xff\xd8" + bz2.compress(clean, 1)
         + b"\xff\xd9", False),
        ("a.dat", bz2.compress(plain_secret, 9), True),
        ("a.jpg", b"\xff\xd8" + lzma.compress(
            clean, format=lzma.FORMAT_XZ, preset=0)
         + b"\xff\xd9", False),
        ("a.dat", lzma.compress(
            plain_secret, format=lzma.FORMAT_XZ), True),
        # Bare magic, no stream behind it: unprovable.
        ("a.jpg", b"\xff\xd8BZh1" + b"\x00" * 200
         + b"\xff\xd9", True),
        ("a.dat", b"BZh5" + b"\x11" * 200, True),
        ("a.jpg", b"\xff\xd8\xfd7zXZ\x00" + b"\x00" * 200
         + b"\xff\xd9", True),
        # Truncated clean streams never reach EOF.
        ("a.jpg", b"\xff\xd8" + bz2.compress(clean)[:30]
         + b"\xff\xd9", True),
        ("a.jpg", b"\xff\xd8" + lzma.compress(
            clean, format=lzma.FORMAT_XZ)[:40]
         + b"\xff\xd9", True),
        # Two clean streams ship; one clean stream
        # does not launder a bare magic beside it.
        ("a.jpg", b"\xff\xd8" + bz2.compress(clean)
         + lzma.compress(clean, format=lzma.FORMAT_XZ)
         + b"\xff\xd9", False),
        ("a.jpg", b"\xff\xd8" + bz2.compress(clean)
         + b"BZh9" + b"\x00" * 50 + b"\xff\xd9", True),
        # Empty streams are clean streams.
        ("a.jpg", b"\xff\xd8" + bz2.compress(b"")
         + b"\xff\xd9", False),
        ("a.jpg", b"\xff\xd8" + lzma.compress(
            b"", format=lzma.FORMAT_XZ) + b"\xff\xd9",
         False),
        # Nested in gzip, the same stream rule recurses.
        ("a.jpg", b"\xff\xd8" + gzip.compress(
            bz2.compress(clean)) + b"\xff\xd9", False),
        ("a.jpg", b"\xff\xd8" + gzip.compress(
            bz2.compress(plain_secret)) + b"\xff\xd9",
         True),
        ("a.jpg", b"\xff\xd8" + gzip.compress(
            b"BZh9" + b"\x00" * 200) + b"\xff\xd9", True),
    ]
    for name, data, expected in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is expected, \
            (name, expected)
        assert bi._entry_has_secret(
            name, data, 0) is expected, (name, expected)
