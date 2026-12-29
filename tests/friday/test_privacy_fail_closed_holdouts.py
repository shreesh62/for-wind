"""Privacy fail-closed holdouts for evidence screenshots.

Generalised from the overlay10 smoke defect (an unrelated
sensitive editor tab was foregrounded and captured): the gaps
were structural, not task-shaped -- a sensitive window with a
missing/invalid rect produced no redaction, an empty windows()
enumeration (indistinguishable from enumeration failure) produced
a raw shot, and only editors/sensitive titles were judged, so
mail/chat/file-manager/terminal bodies under innocuous titles
were captured raw.  Varied apps/titles/rects throughout; a fix
that special-cases one app, filename or task fails here.
"""
from __future__ import annotations

import math
import sys
import types
from pathlib import Path

import pytest

import pc_text20_tasks as harness

RECT = [100, 100, 1100, 800]
BAD_RECTS = [
    None, [], [0, 0, 0, 100], [0, 0, 100, 0],
    [500, 100, 100, 800], [100, 800, 1100, 100],
    [0, 0, 100], [0, 0, 100, 100, 100],
    ["0", "0", "100", "100"], [0, 0, math.nan, 100],
    [0, 0, math.inf, 100], [True, 0, 100, 100],
    {"l": 0, "t": 0, "r": 100, "b": 100}, "100,100,1100,800",
]
SENSITIVE_WINDOWS = [
    {"title": "Passwords - Browser", "exe": "chrome.exe"},
    {"title": "family-budget.xlsx - Excel", "exe": "excel.exe"},
    {"title": "Inbox - Proton Mail", "exe": "firefox.exe"},
    {"title": "Chats", "exe": "telegram.exe"},
    {"title": "Documents", "exe": "explorer.exe"},
    {"title": "htop", "exe": "mysteryterm.exe"},
    {"title": "Ledger Live", "exe": "ledger-live.exe"},
    {"title": "Home", "exe": "brave.exe"},
]


@pytest.mark.parametrize("rect", BAD_RECTS)
@pytest.mark.parametrize("win", SENSITIVE_WINDOWS)
def test_sensitive_window_bad_rect_withholds(win, rect):
    win = {**win, "rect": rect}
    assert harness.redaction_rects(win, "declared.txt") is None
    assert harness.sensitive_window_reason(win, "declared.txt")
    plan = harness.redaction_plan([win], "declared.txt")
    assert plan["withhold"] is True
    assert plan["rects"] == []


def test_sensitive_window_missing_rect_key_withholds():
    win = {"title": "Vault", "exe": "bitwarden.exe"}
    assert harness.redaction_rects(win) is None
    assert harness.redaction_plan([win])["withhold"] is True


def test_safe_window_bad_rect_does_not_withhold():
    # Fail-closed is about unredactable private bodies, not a
    # blanket refusal: a calculator needs no redaction rect.
    win = {"title": "Calculator", "exe": "calculatorapp.exe",
           "rect": None}
    assert harness.redaction_rects(win) == []
    plan = harness.redaction_plan([win])
    assert plan["withhold"] is False
    assert plan["rects"] == []


@pytest.mark.parametrize("wins", [None, [], (), "windows", 42])
def test_empty_or_malformed_enumeration_withholds(wins):
    plan = harness.redaction_plan(wins)
    assert plan["withhold"] is True
    assert plan["rects"] == []


@pytest.mark.parametrize("win", [
    {"title": "", "exe": "", "rect": None,
     "enumeration_error": True},
    {"title": "", "exe": "chrome.exe", "rect": RECT,
     "title_unknown": True},
    "not-a-window",
    None,
    42,
])
def test_incomplete_enumeration_withholds(win):
    safe = {"title": "Calculator", "exe": "calc.exe",
            "rect": [0, 0, 400, 600]}
    plan = harness.redaction_plan([safe, win])
    assert plan["withhold"] is True
    assert plan["rects"] == []


@pytest.mark.parametrize("win,action", [
    # Non-editor private bodies under innocuous titles: whole.
    ({"title": "Inbox (3) - Gmail", "exe": "chrome.exe",
      "rect": RECT}, "whole"),
    ({"title": "WhatsApp", "exe": "whatsapp.exe",
      "rect": RECT}, "whole"),
    ({"title": "Quarterly review", "exe": "acrobat.exe",
      "rect": RECT}, "whole"),
    ({"title": "IMG_2041 - Photos",
      "exe": "microsoft.photos.exe", "rect": RECT}, "whole"),
    ({"title": "Windows PowerShell", "exe": "powershell.exe",
      "rect": RECT}, "whole"),
    ({"title": "Downloads", "exe": "rustyfiles.exe",
      "rect": RECT}, "whole"),
    ({"title": "Settings", "exe": "systemsettings.exe",
      "rect": RECT}, "whole"),
    ({"title": "Home", "exe": "chrome.exe",
      "rect": RECT}, "whole"),
    ({"title": "Dashboard", "exe": "msedge.exe",
      "rect": RECT}, "whole"),
    ({"title": "Something new", "exe": "brandnewapp.exe",
      "rect": RECT}, "whole"),
    # A safe-sounding title on an unknown process is not identity.
    ({"title": "Calculator", "exe": "renamed-private.exe",
      "rect": RECT}, "whole"),
    # Public-looking browser page: body shown, tab strip hidden.
    ({"title": "How to tie knots - YouTube", "exe": "brave.exe",
      "rect": RECT}, "band"),
    ({"title": "max30100 sensor - Search", "exe": "brave.exe",
      "rect": RECT}, "band"),
    # Safe utility/media bodies: shown.
    ({"title": "Calculator", "exe": "calculatorapp.exe",
      "rect": RECT}, "show"),
    ({"title": "Yellow - Spotify", "exe": "spotify.exe",
      "rect": RECT}, "show"),
    ({"title": "Weather", "exe": "bingweather.exe",
      "rect": RECT}, "show"),
    # Packaged-app identity via frame host.
    ({"title": "Calculator",
      "exe": "applicationframehost.exe", "rect": RECT}, "show"),
    ({"title": "Settings",
      "exe": "applicationframehost.exe", "rect": RECT}, "whole"),
    ({"title": "Notepad",
      "exe": "applicationframehost.exe", "rect": RECT}, "whole"),
    # Minimised/cloaked bodies are not displayed.
    ({"title": "private-diary.md - Notepad",
      "exe": "notepad.exe", "rect": RECT,
      "minimized": True}, "show"),
    ({"title": "Vault", "exe": "bitwarden.exe", "rect": RECT,
      "cloaked": True}, "show"),
])
def test_non_editor_body_classification(win, action):
    decision = harness.window_redaction(win)
    assert decision["action"] == action
    if action == "whole":
        assert decision["rects"] == [tuple(RECT)]
    elif action == "band":
        (x0, y0, x1, y1), = decision["rects"]
        assert (x0, y0, x1) == (RECT[0], RECT[1], RECT[2])
        assert y1 < RECT[3]  # body stays visible
    else:
        assert decision["rects"] == []


def test_declared_surface_shown_but_credentials_never():
    mail = {"title": "Inbox - Gmail", "exe": "chrome.exe",
            "rect": RECT}
    # Declared browser surface: body shown, strip still hidden.
    assert harness.window_redaction(
        mail, expect_title_re=r"gmail")["action"] == "band"
    chat = {"title": "WhatsApp", "exe": "whatsapp.exe",
            "rect": RECT}
    assert harness.window_redaction(
        chat, expect_title="WhatsApp")["action"] == "show"
    vault = {"title": "Vault", "exe": "bitwarden.exe",
             "rect": RECT}
    assert harness.window_redaction(
        vault, expect_title="Vault")["action"] == "whole"
    signin = {"title": "Sign in - Bank", "exe": "chrome.exe",
              "rect": RECT}
    assert harness.window_redaction(
        signin, expect_title="Bank")["action"] == "whole"
    # A too-short or invalid matcher declares nothing.
    assert harness.window_redaction(
        chat, expect_title="Wh")["action"] == "whole"
    assert harness.window_redaction(
        chat, expect_title_re="[unclosed")["action"] == "whole"


def test_editor_exact_document_matching():
    base = {"exe": "notepad.exe", "rect": RECT}
    # Substring of a longer private name is not the target.
    assert harness.window_redaction(
        {**base, "title": "note.txt.bak - Notepad"},
        "note.txt")["action"] == "whole"
    assert harness.window_redaction(
        {**base, "title": "my-note.txt - Notepad"},
        "note.txt")["action"] == "whole"
    # Exact document, other tab behind it: band only.
    assert harness.window_redaction(
        {**base, "title": "note.txt - Notepad",
         "tabs": ["note.txt", "diary.md"]},
        "note.txt")["action"] == "band"
    # Exact document, known sole tab: full evidence.
    assert harness.window_redaction(
        {**base, "title": "note.txt - Notepad",
         "tabs": ["note.txt"]},
        "note.txt")["action"] == "show"
    # Unknown/empty tab list cannot prove the strip is clean.
    for tabs in (None, [], "note.txt", [None]):
        assert harness.window_redaction(
            {**base, "title": "note.txt - Notepad",
             "tabs": tabs}, "note.txt")["action"] == "band"
    # Untitled editor: private body unless a document task is
    # declared, in which case only the strip is hidden.
    untitled = {**base, "title": "Untitled - Notepad"}
    assert harness.window_redaction(untitled)["action"] == "whole"
    assert harness.window_redaction(
        untitled, "note.txt")["action"] == "band"


def test_own_overlay_identity_is_window_class():
    own = {"title": "JARVIS overlay", "exe": "python.exe",
           "class_name": "JarvisVirtualCursor", "rect": RECT}
    assert harness.window_redaction(own)["action"] == "show"
    card = {**own, "class_name": "JarvisProgressCard"}
    assert harness.window_redaction(card)["action"] == "show"
    # Another app borrowing the title is not the overlay.
    spoof = {**own, "exe": "mystery.exe",
             "class_name": "SomeOtherClass"}
    assert harness.window_redaction(spoof)["action"] == "whole"


def test_band_without_usable_rect_withholds():
    # Safe editor body, unknown tabs: the strip needs a band, and
    # a band that cannot be drawn withholds the whole shot.
    win = {"title": "note.txt - Notepad", "exe": "notepad.exe",
           "rect": None}
    assert harness.redaction_rects(win, "note.txt") is None
    assert harness.redaction_plan(
        [win], "note.txt")["withhold"] is True


def test_offscreen_window_not_in_shot():
    win = {"title": "Vault", "exe": "bitwarden.exe",
           "rect": [3000, 100, 4000, 800]}
    screen = (0, 0, 1920, 1080)
    assert harness.window_redaction(
        win, screen_rect=screen)["action"] == "show"
    # Without a known screen, assume it may be captured.
    assert harness.window_redaction(win)["action"] == "whole"
    # Partially on screen still redacts whole.
    win["rect"] = [1800, 100, 2600, 800]
    assert harness.window_redaction(
        win, screen_rect=screen)["action"] == "whole"


def test_rects_cover_reverification():
    before = [(0, 0, 1000, 800), (100, 0, 900, 96)]
    assert harness.rects_cover(before, [(0, 0, 1000, 800)])
    assert harness.rects_cover(before, [(100, 0, 900, 80)])
    assert harness.rects_cover(before, [])
    # Moved, grown, new or invalid after-rects are not covered.
    assert not harness.rects_cover(before, [(10, 0, 1010, 800)])
    assert not harness.rects_cover(before, [(0, 0, 1000, 900)])
    assert not harness.rects_cover(
        before, [(1200, 0, 1800, 600)])
    assert not harness.rects_cover(before, [None])
    assert not harness.rects_cover([None], [])


# ------------------------------------------------------------ screenshot
class _FakeImage:
    def __init__(self, width=1920, height=1080):
        self.width, self.height = width, height
        self.saved_to = None

    def save(self, path):
        self.saved_to = Path(path)
        Path(path).write_bytes(b"\x89PNG-fake-image-bytes")


class _FakeDraw:
    drawn = []

    def __init__(self, img):
        self.img = img

    def rectangle(self, box, fill=None):
        _FakeDraw.drawn.append((list(box), fill))


def _fake_pil(monkeypatch, img=None):
    img = img or _FakeImage()
    pil = types.ModuleType("PIL")
    pil.ImageDraw = types.SimpleNamespace(Draw=_FakeDraw)
    pil.ImageGrab = types.SimpleNamespace(
        grab=lambda all_screens=True: img)
    monkeypatch.setitem(sys.modules, "PIL", pil)
    _FakeDraw.drawn = []
    return img


def test_screenshot_invalid_rect_withholds_and_removes_stale(
        tmp_path, monkeypatch):
    _fake_pil(monkeypatch)
    path = tmp_path / "shot.png"
    path.write_bytes(b"stale raw shot")
    for bad in (None, [(0, 0, 0, 10)], [(0, 0, math.nan, 10)],
                ["nope"]):
        path.write_bytes(b"stale raw shot")
        assert harness.screenshot(
            path, redact_rects=bad) is None
        assert not path.exists()


def test_screenshot_verify_failure_never_saves(
        tmp_path, monkeypatch):
    img = _fake_pil(monkeypatch)
    path = tmp_path / "shot.png"
    path.write_bytes(b"stale raw shot")
    assert harness.screenshot(
        path, redact_rects=((0, 0, 500, 500),),
        verify=lambda: False,
        screen_rect=(0, 0, 1920, 1080)) is None
    assert not path.exists()
    assert img.saved_to is None

    def boom():
        raise RuntimeError("enumeration died")

    assert harness.screenshot(
        path, verify=boom) is None
    assert not path.exists()
    assert img.saved_to is None


def test_screenshot_dpi_scale_and_clipping(tmp_path, monkeypatch):
    _fake_pil(monkeypatch, _FakeImage(1920, 1080))
    path = tmp_path / "shot.png"
    # Window coords at half the image scale (DPI virtualisation):
    # the black box must land scaled, not at raw coordinates.
    digest = harness.screenshot(
        path, redact_rects=((100, 100, 200, 200),),
        screen_rect=(0, 0, 960, 540))
    assert digest and path.exists()
    (box, fill), = _FakeDraw.drawn
    assert fill == (0, 0, 0)
    assert box[0] <= 200 and box[1] <= 200
    assert box[2] >= 399 and box[3] >= 399


def test_screenshot_anisotropic_mapping_withholds(
        tmp_path, monkeypatch):
    _fake_pil(monkeypatch, _FakeImage(1920, 1080))
    path = tmp_path / "shot.png"
    path.write_bytes(b"stale")
    assert harness.screenshot(
        path, redact_rects=((0, 0, 500, 500),),
        screen_rect=(0, 0, 960, 1080)) is None
    assert not path.exists()


def test_screenshot_offscreen_rect_under_verified_map(
        tmp_path, monkeypatch):
    _fake_pil(monkeypatch)
    path = tmp_path / "shot.png"
    digest = harness.screenshot(
        path, redact_rects=((3000, 100, 4000, 800),),
        screen_rect=(0, 0, 1920, 1080))
    assert digest and path.exists()
    assert _FakeDraw.drawn == []


# ------------------------------------------------------------ Harness.shot
def _bare_harness(tmp_path):
    h = harness.Harness.__new__(harness.Harness)
    h.shots = tmp_path / "screenshots"
    h.shots.mkdir(parents=True)
    h.shots_taken = []
    h._exe_cache = {}
    h.logs = []
    h.log = lambda kind, **kw: h.logs.append((kind, kw))
    return h


SAFE = {"title": "Calculator", "exe": "calc.exe",
        "rect": [0, 0, 400, 600]}
PRIVATE = {"title": "private-diary.md - Notepad",
           "exe": "notepad.exe", "rect": [100, 100, 1100, 800]}


def test_shot_empty_enumeration_withholds_without_capture(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    stale = h.shots / "evidence.png"
    stale.write_bytes(b"stale raw shot")
    monkeypatch.setattr(
        harness, "windows", lambda *a, **k: [])
    monkeypatch.setattr(
        harness, "virtual_screen_rect",
        lambda: (0, 0, 1920, 1080))
    captured = []
    monkeypatch.setattr(
        harness, "screenshot",
        lambda *a, **k: captured.append(a) or "digest")
    assert h.shot("evidence") is None
    assert captured == []
    assert not stale.exists()
    assert "withheld" in h.shots_taken[-1]["reason"]


def test_shot_sensitive_bad_rect_withholds_without_capture(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    bad = {**PRIVATE, "rect": [0, 0, 0, 0]}
    monkeypatch.setattr(
        harness, "windows", lambda *a, **k: [SAFE, bad])
    monkeypatch.setattr(
        harness, "virtual_screen_rect",
        lambda: (0, 0, 1920, 1080))
    captured = []
    monkeypatch.setattr(
        harness, "screenshot",
        lambda *a, **k: captured.append(a) or "digest")
    assert h.shot("evidence", expect_title="note.txt") is None
    assert captured == []


def test_shot_private_window_appearing_mid_capture_withholds(
        tmp_path, monkeypatch):
    # TOCTOU: plan made on a clean desktop, private window
    # appears before the image is saved -> no file at all.
    h = _bare_harness(tmp_path)
    _fake_pil(monkeypatch)
    enumerations = iter([[SAFE], [SAFE, PRIVATE]])
    monkeypatch.setattr(
        harness, "windows",
        lambda *a, **k: next(enumerations))
    monkeypatch.setattr(
        harness, "virtual_screen_rect",
        lambda: (0, 0, 1920, 1080))
    assert h.shot("evidence") is None
    assert not (h.shots / "evidence.png").exists()
    assert "withheld" in h.shots_taken[-1]["reason"]


def test_shot_private_window_moving_mid_capture_withholds(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    _fake_pil(monkeypatch)
    moved = {**PRIVATE, "rect": [200, 100, 1200, 800]}
    enumerations = iter([[SAFE, PRIVATE], [SAFE, moved]])
    monkeypatch.setattr(
        harness, "windows",
        lambda *a, **k: next(enumerations))
    monkeypatch.setattr(
        harness, "virtual_screen_rect",
        lambda: (0, 0, 1920, 1080))
    assert h.shot("evidence") is None
    assert not (h.shots / "evidence.png").exists()


def test_shot_stable_private_window_redacted_and_not_logged(
        tmp_path, monkeypatch):
    h = _bare_harness(tmp_path)
    _fake_pil(monkeypatch)
    monkeypatch.setattr(
        harness, "windows", lambda *a, **k: [SAFE, PRIVATE])
    monkeypatch.setattr(
        harness, "virtual_screen_rect",
        lambda: (0, 0, 1920, 1080))
    out = h.shot("evidence")
    assert out is not None and out.exists()
    assert _FakeDraw.drawn, "private window must be blacked out"
    rec = h.shots_taken[-1]
    assert rec["whole_windows"] == 1
    blob = repr(h.logs) + repr(h.shots_taken)
    assert "private-diary" not in blob
