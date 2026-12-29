"""Foreground/visibility holdouts (overlay12 smoke).

The failures, generalised: the media window sat behind another
app while search text and candidate clicks were aimed at it,
so the queue stayed paused on an earlier track and the exact
track "would not start"; evidence screenshots were mostly
redaction black yet judged valid/non-blank from the taskbar
and covering window, while a crowded desktop's shot was
withheld outright.  Songs, apps, rects and wordings here
appear nowhere in the implementation: the rules are bring the
declared target forward and verify it, never type or
coordinate-click into a known-background window, distinguish
a candidate verified wrong (playback changed) from one that
never started (escalate, do not exclude), and judge visual
evidence by the target's exposed fraction and crop content.
"""
from __future__ import annotations

import pytest

import pc_text20_tasks as harness
from friday.human.surfaces import DesktopSurface
from friday.windows.app_launch import LaunchSpec, WindowInfoLite, \
    match_window
from friday.windows.audio import MediaState

SCREEN = (0, 0, 1920, 1080)
FULL = [0, 0, 1920, 1040]


# ---------------------------------------------------------------- fakes
class Rect:
    def __init__(self, left=300, top=200, width=240, height=44):
        self.left, self.top = left, top
        self._w, self._h = width, height

    def width(self):
        return self._w

    def height(self):
        return self._h


class FakeInfo:
    def __init__(self, name, role="", rect=None):
        self.name = name
        self.control_type = role
        self.rectangle = rect or Rect()


class FakeElement:
    """Records which activation pattern was used; coordinate
    clicks and pointer-free invoke can behave differently,
    as they do when another window covers the control."""

    def __init__(self, name, role="", on_invoke=None,
                 on_click=None, value="", rect=None):
        self.element_info = FakeInfo(name, role, rect)
        self._on_invoke = on_invoke
        self._on_click = on_click
        self.value = value
        self.methods = []

    def click_input(self):
        self.methods.append("click_input")
        if self._on_click:
            self._on_click()

    def double_click_input(self):
        self.methods.append("double_click_input")
        if self._on_click:
            self._on_click()

    def invoke(self):
        self.methods.append("invoke")
        if self._on_invoke:
            self._on_invoke()
        elif self._on_click:
            self._on_click()

    def select(self):
        self.methods.append("select")
        if self._on_invoke:
            self._on_invoke()


class FakeWindow:
    def __init__(self):
        self.elements = []
        self.keys = []
        self.typed = []
        self.on_type = None

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return "Spotify Free"

    def set_focus(self):
        pass

    def descendants(self):
        return list(self.elements)

    def rectangle(self):
        return Rect(0, 0, 1400, 900)

    def type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if keys != "{ENTER}" and not keys.startswith("{") \
                and "^" not in keys:
            self.typed.append(keys)
            if self.on_type:
                self.on_type(keys)


class FakeDesktop:
    def __init__(self, window):
        self._window = window

    def window(self, handle=None, title_re=None):
        return self._window

    def active(self):
        return self._window


class FakeAudio:
    def __init__(self, media=None):
        self.media_state = media or MediaState(
            "Earlier Tune", "Earlier Singer", False,
            "Spotify.exe", position_s=94.0, duration_s=240.0)
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append(action)
        if action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"

    def advance(self, seconds):
        media = self.media_state
        if media.playing and media.position_s is not None:
            media.position_s += seconds


def plays(audio, title, artist):
    def _play():
        audio.media_state = MediaState(
            title, artist, True, "Spotify.exe",
            position_s=0.4, duration_s=210.0)
    return _play


def make_surface(audio, window, windows, focuser=None,
                 launched=None, on_launch=None):
    now = [0.0]

    def sleeper(seconds):
        now[0] += seconds
        audio.advance(seconds)

    def launcher(target, argument="", approved_target=None):
        if launched is not None:
            launched.append(target)
        if on_launch:
            on_launch(target)
        return f"opened {target}"

    surface = DesktopSurface(
        desktop_factory=lambda: FakeDesktop(window),
        launcher=launcher,
        window_lister=lambda: list(windows),
        audio=audio, sleeper=sleeper, clock=lambda: now[0],
        window_focuser=focuser)
    return surface, now


def search_box():
    return FakeElement("What do you want to play?", "ComboBox")


SPOTIFY_WIN = WindowInfoLite(
    42, "Earlier Tune - Earlier Singer", 2, "spotify.exe",
    rect=(100, 50, 1500, 950))
COVER_WIN = WindowInfoLite(
    77, "Calculator", 3, "calculatorapp.exe",
    foreground=True, rect=(200, 100, 700, 800))


# ------------------------------------------------- foreground / occlusion
def test_covered_target_brought_forward_before_typing():
    # Another app is foreground over the media window; the
    # focuser can bring the target forward.  The query must be
    # typed only after that, and the exact track plays.
    audio = FakeAudio()
    window = FakeWindow()
    exact = FakeElement(
        "Play Glass Meadow by The Ferns", "Button",
        on_invoke=plays(audio, "Glass Meadow", "The Ferns"))
    window.elements = [search_box(), exact]
    windows = [COVER_WIN, SPOTIFY_WIN]
    focused = []

    def focuser(hwnd):
        focused.append(hwnd)
        if hwnd == 42:
            windows[0] = WindowInfoLite(
                77, "Calculator", 3, "calculatorapp.exe",
                rect=(200, 100, 700, 800))
            windows[1] = WindowInfoLite(
                42, SPOTIFY_WIN.title, 2, "spotify.exe",
                foreground=True, rect=SPOTIFY_WIN.rect)
            return True
        return False

    surface, _now = make_surface(
        audio, window, windows, focuser=focuser)
    out = surface.media_control(
        "spotify_search_play", "Glass Meadow by The Ferns")
    assert "Glass Meadow" in out
    assert focused and focused[0] == 42
    assert window.typed == ["Glass Meadow by The Ferns"]
    assert surface._spotify_foreground_state == "foreground"


def test_background_target_never_typed_into_uri_invoke_plays():
    # Foreground is refused and the covering window sits over
    # the candidate: typed search would go to the covering
    # app and a coordinate click would hit it.  The URI
    # strategy plus pointer-free invoke must still play the
    # exact track, with no typing at all.
    audio = FakeAudio()
    window = FakeWindow()
    coordinate_hits = []
    exact = FakeElement(
        "Play Velvet Static by June Harbor", "Button",
        on_invoke=plays(audio, "Velvet Static", "June Harbor"),
        on_click=lambda: coordinate_hits.append("cover"),
        rect=Rect(300, 200, 240, 44))
    window.elements = [search_box(), exact]
    windows = [COVER_WIN, SPOTIFY_WIN]
    launched = []
    surface, _now = make_surface(
        audio, window, windows,
        focuser=lambda hwnd: False, launched=launched)
    out = surface.media_control(
        "spotify_search_play", "Velvet Static by June Harbor")
    assert "Velvet Static" in out
    assert window.typed == []
    assert launched and launched[0].startswith("spotify:search:")
    assert exact.methods == ["invoke"]
    assert coordinate_hits == []
    assert surface._spotify_foreground_state == "background"


def test_occluded_point_click_dropped_for_invoke_only():
    # Unit shape of the same rule for any owner window.
    audio = FakeAudio()
    window = FakeWindow()
    windows = [COVER_WIN, SPOTIFY_WIN]
    surface, _now = make_surface(audio, window, windows)
    hits = []
    covered = FakeElement(
        "Play Something", "Button",
        on_click=lambda: hits.append("coordinate"),
        rect=Rect(300, 200, 240, 44))
    covered.invoke = None  # no pointer-free pattern exposed
    covered.select = None
    assert surface._click_control(
        covered, owner_hwnd=42) is False
    assert hits == []
    exposed = FakeElement(
        "Play Elsewhere", "Button",
        on_click=lambda: hits.append("exposed"),
        rect=Rect(1200, 200, 240, 44))
    assert surface._click_control(
        exposed, owner_hwnd=42) is True
    assert hits == ["exposed"]


def test_exposed_fraction_geometry():
    frac = DesktopSurface._exposed_fraction
    assert frac((0, 0, 100, 100), []) == 1.0
    assert frac((0, 0, 100, 100), [(0, 0, 100, 100)]) == 0.0
    assert frac((0, 0, 100, 100),
                [(0, 0, 50, 100)]) == pytest.approx(0.5)
    assert frac(None, []) == 0.0


# ------------------------------------------- candidate outcome handling
def test_unchanged_candidate_escalated_not_excluded():
    # The row's coordinate double-click starts nothing (queue
    # stays paused on the earlier track); pointer-free
    # activation of the SAME candidate plays it.  One typed
    # navigation only -- no re-search, no exclusion.
    audio = FakeAudio()
    window = FakeWindow()
    row = FakeElement(
        "Copper Skyline", "ListItem",
        on_invoke=plays(audio, "Copper Skyline", "Alder Vale"),
        on_click=lambda: None)
    window.elements = [search_box(), row]
    windows = [WindowInfoLite(
        42, "Spotify Free", 2, "spotify.exe",
        foreground=True, rect=(0, 0, 1500, 950))]
    surface, _now = make_surface(audio, window, windows)
    out = surface.media_control(
        "spotify_search_play", "Copper Skyline by Alder Vale")
    assert "Copper Skyline" in out
    assert row.methods == ["double_click_input", "invoke"]
    assert window.typed == ["Copper Skyline by Alder Vale"]


def test_unchanged_candidate_survives_to_flat_strategy():
    # Nothing starts under the "by" form even after invoke
    # escalation; the flat form surfaces a working row.  The
    # candidate was never verified wrong, so it stays eligible.
    audio = FakeAudio()
    window = FakeWindow()

    def maybe_play():
        if window.typed and " by " not in window.typed[-1]:
            plays(audio, "Paper Lanterns", "Moss & Pine")()

    row = FakeElement(
        "Paper Lanterns", "ListItem",
        on_invoke=maybe_play, on_click=maybe_play)
    window.elements = [search_box(), row]
    windows = [WindowInfoLite(
        42, "Spotify Free", 2, "spotify.exe",
        foreground=True, rect=(0, 0, 1500, 950))]
    surface, _now = make_surface(audio, window, windows)
    out = surface.media_control(
        "spotify_search_play", "Paper Lanterns by Moss & Pine")
    assert "Paper Lanterns" in out
    # Quick search first, then the search box, then the flat
    # form: the candidate stays eligible across all of them.
    assert window.typed == [
        "Paper Lanterns by Moss & Pine",
        "Paper Lanterns by Moss & Pine",
        "Paper Lanterns Moss & Pine"]


def test_changed_wrong_candidate_excluded_next_plays():
    audio = FakeAudio()
    window = FakeWindow()
    exact = FakeElement(
        "Play Harbor Lights by The Quays", "Button",
        on_invoke=plays(audio, "Harbor Lights", "The Quays"))
    # Bare-title row ranks below the exact Play control, so
    # put the wrong recording in a Play-shaped control with a
    # bare title the parser accepts but GSMTC refutes.
    wrong = FakeElement(
        "Play Harbor Lights", "Button",
        on_invoke=plays(audio, "Harbor Lights", "Cover Club"))
    window.elements = [search_box(), wrong, exact]
    windows = [WindowInfoLite(
        42, "Spotify Free", 2, "spotify.exe",
        foreground=True, rect=(0, 0, 1500, 950))]
    surface, _now = make_surface(audio, window, windows)
    out = surface.media_control(
        "spotify_search_play", "Harbor Lights by The Quays")
    assert "The Quays" in out
    assert exact.methods  # exact candidate eventually clicked


def test_typing_landing_elsewhere_fails_strategy_fast():
    # Keystrokes land in another app: the search box value
    # read-back proves it, typed strategies fail fast, and
    # the URI strategy (no typing) plays the exact track.
    audio = FakeAudio()
    window = FakeWindow()
    box = search_box()
    exact = FakeElement(
        "Play Northern Arcade by Pixel Parade", "Button",
        on_invoke=plays(
            audio, "Northern Arcade", "Pixel Parade"))
    window.elements = [box, exact]
    window.on_type = lambda text: setattr(box, "value", "8640")
    windows = [WindowInfoLite(
        42, "Spotify Free", 2, "spotify.exe",
        foreground=True, rect=(0, 0, 1500, 950))]
    launched = []

    def on_launch(target):
        window.on_type = None
        box.value = "Northern Arcade by Pixel Parade"

    surface, _now = make_surface(
        audio, window, windows, launched=launched,
        on_launch=on_launch)
    out = surface.media_control(
        "spotify_search_play",
        "Northern Arcade by Pixel Parade")
    assert "Northern Arcade" in out
    assert launched and launched[0].startswith("spotify:search:")


def test_modal_promo_dismiss_fallback_general_recovery():
    # The promo dismiss control ignores the promo path's
    # attempts; one bounded general recovery pass closes it
    # (never the purchase CTA) and the exact track plays.
    audio = FakeAudio()
    window = FakeWindow()
    purchase = FakeElement("primaryCta", "Button")
    modal_text = FakeElement(
        "In-App Message Modal: Premium offer, ad-free "
        "listening, limited time.", "Text")
    exact = FakeElement(
        "Play Winter Cartography by Atlas June", "Button",
        on_invoke=plays(
            audio, "Winter Cartography", "Atlas June"))
    clicks = [0]

    def dismiss():
        clicks[0] += 1
        if clicks[0] >= 5:
            window.elements = [search_box(), exact]

    dismiss_el = FakeElement(
        "tertiaryCtaDismiss", "Button",
        on_invoke=dismiss, on_click=dismiss)
    window.elements = [modal_text, purchase, dismiss_el,
                       search_box(), exact]
    windows = [WindowInfoLite(
        42, "Spotify Free", 2, "spotify.exe",
        foreground=True, rect=(0, 0, 1500, 950))]
    surface, _now = make_surface(audio, window, windows)
    out = surface.media_control(
        "spotify_search_play",
        "Winter Cartography by Atlas June")
    assert "Winter Cartography" in out
    assert purchase.methods == []


def test_main_play_needs_exact_title_evidence():
    # A bare page Play with no exact-title evidence would
    # resume the paused queue track: refused.  With the
    # requested title on the page it is allowed.
    audio = FakeAudio()
    window = FakeWindow()
    main_play = FakeElement(
        "Play", "Button",
        on_invoke=plays(audio, "Earlier Tune", "Earlier Singer"),
        rect=Rect(300, 200, 80, 80))
    window.elements = [search_box(), main_play]
    windows = [WindowInfoLite(
        42, "Spotify Free", 2, "spotify.exe",
        foreground=True, rect=(0, 0, 1500, 950))]
    surface, _now = make_surface(audio, window, windows)
    surface._focus_spotify_window()
    assert surface._click_main_play_button(
        query="Glass Meadow by The Ferns") is False
    assert main_play.methods == []
    window.elements.append(FakeElement(
        "Glass Meadow", "Text"))
    assert surface._click_main_play_button(
        query="Glass Meadow by The Ferns") is True


# ------------------------------------------------------- window reuse
def test_match_window_prefers_foreground_large_existing():
    spec = LaunchSpec(
        "Paint", "mspaint.exe", "exe",
        ("mspaint.exe",), ("paint",), "test")
    minimized = WindowInfoLite(
        1, "Untitled - Paint", 10, "mspaint.exe",
        minimized=True, rect=(0, 0, 800, 600))
    background = WindowInfoLite(
        2, "Untitled - Paint", 11, "mspaint.exe",
        rect=(0, 0, 1200, 800))
    foreground = WindowInfoLite(
        3, "Untitled - Paint", 12, "mspaint.exe",
        foreground=True, rect=(0, 0, 600, 400))
    assert match_window(
        spec, [minimized, background, foreground]).hwnd == 3
    assert match_window(
        spec, [minimized, background]).hwnd == 2


def test_open_file_manager_generic_arg_reuses_existing():
    # Preferred file manager already open; a generic home
    # argument must refocus it, not stack another window.
    windows = [WindowInfoLite(
        9, "Home", 100, "rustyfiles.exe",
        rect=(0, 0, 1200, 800))]
    launched = []

    def focuser(hwnd):
        windows[0] = WindowInfoLite(
            9, "Home", 100, "rustyfiles.exe",
            foreground=True, rect=(0, 0, 1200, 800))
        return True

    def resolver(name):
        if "rusty" in name.lower():
            return LaunchSpec(
                "RustyFiles", "rustyfiles.exe", "exe",
                ("rustyfiles.exe",), ("rustyfiles",), "test")
        return LaunchSpec(
            "File Explorer", "explorer.exe", "exe",
            ("explorer.exe",), ("file explorer",), "test")

    surface = DesktopSurface(
        desktop_factory=lambda: object(),
        launcher=lambda target, argument="",
        approved_target=None: launched.append(target)
        or "opened",
        window_lister=lambda: list(windows),
        window_focuser=focuser, sleeper=lambda s: None,
        app_resolver=resolver,
        file_manager="rustyfiles")
    out = surface.open("file explorer")
    assert launched == []
    assert "already open" in out


# ---------------------------------------------------- harness visibility
def win(title, exe, rect, **kw):
    return {"title": title, "exe": exe, "rect": rect, **kw}


def test_plan_target_covered_by_safe_app_fraction_low():
    cover = win("Calculator", "calculatorapp.exe",
                [200, 100, 1500, 1000], foreground=True)
    target = win("Some Track - Some Singer", "spotify.exe",
                 FULL)
    plan = harness.redaction_plan(
        [cover, target], screen_rect=SCREEN,
        expect_exe="spotify.exe")
    assert plan["withhold"] is False
    assert plan["target_visible_fraction"] < 0.5
    assert plan["target_foreground"] is False
    assert plan["target_exe"] == "spotify.exe"


def test_plan_target_foreground_over_clutter_fraction_full():
    target = win("Some Track - Some Singer", "spotify.exe",
                 FULL, foreground=True)
    clutter = [win(f"Window {i}", f"app{i}.exe", FULL)
               for i in range(40)]
    plan = harness.redaction_plan(
        [target] + clutter, screen_rect=SCREEN,
        expect_exe="spotify.exe")
    assert plan["target_visible_fraction"] == 1.0
    assert plan["target_foreground"] is True
    assert plan["rects"] == []


def test_visual_check_target_covered_not_passed_by_taskbar():
    # Valid, globally non-blank, cursor label visible -- but
    # the declared target was covered.  Not visual evidence.
    records = [{
        "name": "mid", "valid": True, "blank": False,
        "declared_target": True,
        "target_visible_fraction": 0.21,
        "target_crop_nonblank": True,
        "target_content_visible": False,
        "reason": "ok"}]
    check = harness.visual_evidence_check(records)
    assert check.ok is None
    assert "not visibly shown" in check.evidence
    records.append({
        "name": "final", "valid": True, "blank": False,
        "declared_target": True,
        "target_visible_fraction": 0.97,
        "target_foreground": True,
        "target_crop_nonblank": True,
        "target_content_visible": True,
        "target_crop_path": "final-target.png",
        "reason": "ok"})
    assert harness.visual_evidence_check(records).ok is True


def test_choose_declared_target_largest_eligible():
    small = win("Calculator", "calculatorapp.exe",
                [0, 0, 400, 600], hwnd=1)
    large = win("Untitled - Paint", "mspaint.exe",
                [0, 0, 1600, 1000], hwnd=2)
    vault = win("Vault", "bitwarden.exe", FULL, hwnd=3)
    other_doc = win("diary.md - Notepad", "notepad.exe",
                    FULL, hwnd=4)
    chosen = harness.choose_declared_target(
        [small, vault, other_doc, large],
        expect_title=("Calculator", "Paint"),
        expect_exe=("calculatorapp.exe,mspaint.exe,"
                    "bitwarden.exe,notepad.exe"))
    assert chosen["hwnd"] == 2
    # Already-foreground beats larger background.
    small_fg = dict(small, foreground=True)
    chosen = harness.choose_declared_target(
        [small_fg, large], expect_title=("Calculator", "Paint"),
        expect_exe="calculatorapp.exe,mspaint.exe")
    assert chosen["hwnd"] == 1


def test_rects_cover_except_own_overlay_movement():
    before = [(0, 0, 1000, 800)]
    # After-plan wants the strip the card covered during
    # capture; excused only inside the own rect.
    after = [(0, 0, 1000, 800), (1500, 850, 1900, 1030)]
    own = [(1500, 850, 1900, 1030)]
    assert harness.rects_cover_except(before, after, own)
    # A strip exposed outside the own rect still withholds.
    after2 = [(0, 0, 1000, 800), (1200, 850, 1900, 1030)]
    assert not harness.rects_cover_except(before, after2, own)


def test_target_crop_stats_black_vs_dark_theme(tmp_path):
    from PIL import Image
    black = tmp_path / "black.png"
    Image.new("RGB", (1920, 1080), (0, 0, 0)).save(black)
    stats = harness.target_crop_stats(
        black, (100, 50, 1600, 1000), SCREEN)
    assert stats["target_crop_nonblank"] is False
    assert stats["target_crop_near_black_fraction"] == 1.0
    dark = tmp_path / "dark.png"
    img = Image.new("RGB", (1920, 1080), (18, 18, 18))
    for x in range(200, 900, 40):
        for y in range(150, 700, 40):
            img.putpixel((x, y), (220, 220, 220))
    img.save(dark)
    stats = harness.target_crop_stats(
        dark, (100, 50, 1600, 1000), SCREEN)
    assert stats["target_crop_nonblank"] is True
    crop = harness.save_target_crop(
        dark, (100, 50, 1600, 1000), SCREEN,
        tmp_path / "crop.png")
    assert crop is not None and crop.exists()
    rec = harness.validate_screenshot(black)
    assert rec["near_black_fraction"] == 1.0


def _bare_harness(tmp_path):
    h = harness.Harness.__new__(harness.Harness)
    h.shots = tmp_path / "screenshots"
    h.shots.mkdir(parents=True)
    h.shots_taken = []
    h._exe_cache = {}
    h.logs = []
    h.log = lambda kind, **kw: h.logs.append((kind, kw))
    return h


def test_shot_plan_withhold_transient_retries_once(
        tmp_path, monkeypatch):
    # First enumeration is raced/incomplete (sentinel), the
    # retry sees a clean desktop: one bounded retry, then a
    # real shot with target metrics.  Nothing was captured
    # on the withheld attempt.
    from PIL import Image
    h = _bare_harness(tmp_path)
    target = win("Track - Singer", "spotify.exe", FULL,
                 foreground=True, hwnd=42)
    broken = {"title": "", "exe": "", "rect": None,
              "enumeration_error": True}
    enumerations = iter([[broken], [target], [target]])
    monkeypatch.setattr(
        harness, "windows",
        lambda *a, **k: next(enumerations))
    monkeypatch.setattr(
        harness, "virtual_screen_rect", lambda: SCREEN)

    def fake_screenshot(path, redact_rects=(), verify=None,
                        screen_rect=None):
        # Capture-time re-verification is mandatory:
        # a shot without a verify callback is unverified.
        assert verify is not None and verify()
        Image.new("RGB", (1920, 1080), (30, 30, 60)).save(path)
        return "digest"

    monkeypatch.setattr(harness, "screenshot", fake_screenshot)
    out = h.shot("evidence", expect_exe="spotify.exe")
    assert out is not None and out.exists()
    rec = h.shots_taken[-1]
    assert rec["target_visible_fraction"] == 1.0
    assert rec["target_content_visible"] is True
    assert rec["target_crop_path"].endswith(
        "evidence-target.png")


def test_shot_bring_target_forward_settled(
        tmp_path, monkeypatch):
    from PIL import Image
    h = _bare_harness(tmp_path)
    cover = win("Calculator", "calculatorapp.exe",
                [200, 100, 1500, 1000], foreground=True,
                hwnd=77)
    target = win("Track - Singer", "spotify.exe", FULL,
                 hwnd=42)
    state = {"wins": [cover, target]}
    monkeypatch.setattr(
        harness, "windows", lambda *a, **k: list(state["wins"]))
    monkeypatch.setattr(
        harness, "virtual_screen_rect", lambda: SCREEN)
    brought = []

    def fake_bring(hwnd):
        brought.append(hwnd)
        state["wins"] = [
            dict(target, foreground=True),
            dict(cover, foreground=False)]
        return True, "foreground"

    monkeypatch.setattr(
        harness, "bring_window_forward", fake_bring)

    def fake_screenshot(path, redact_rects=(), verify=None,
                        screen_rect=None):
        # Capture-time re-verification is mandatory:
        # a shot without a verify callback is unverified.
        assert verify is not None and verify()
        Image.new("RGB", (1920, 1080), (30, 30, 60)).save(path)
        return "digest"

    monkeypatch.setattr(harness, "screenshot", fake_screenshot)
    out = h.shot("final", expect_exe="spotify.exe",
                 bring_target_forward=True)
    assert out is not None
    assert brought == [42]
    rec = h.shots_taken[-1]
    assert rec["target_brought_forward"] is True
    assert rec["target_foreground"] is True
    assert rec["target_content_visible"] is True
