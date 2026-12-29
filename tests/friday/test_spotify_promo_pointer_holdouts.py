"""Promo-modal / pointer / budget holdouts (PC smoke
20261221-141326 T02).

The failure: a Premium upsell modal ("In-App Message Modal",
buttons ``primaryCta`` / ``tertiaryCtaDismiss``) blocked the
search results, the search box held a literal
"Title+by+Artist", one candidate was tried in 111.67s, and
the real pointer was stranded where the click landed.

These holdouts use songs, apps and promo wordings that appear
nowhere in the implementation: promo dismissal must pick the
dismiss/no-thanks/close button (visible text or internal id)
and never the purchase CTA, typed search keeps real spaces,
an encoding-mangled search value is repaired, several exact
candidates retry from one results surface, the whole routine
is time-bounded, and the pointer returns on success, failure
and cancel.
"""
import pytest

from friday.human.dialogs import (
    DialogSnapshot, classify_dialog, is_purchase_cta,
    safe_dismiss_button)
from friday.human.pointer_layout import PointerReturn
from friday.human.surfaces import DesktopSurface, SurfaceUnavailable
from friday.windows.app_launch import WindowInfoLite
from friday.windows.audio import MediaState


# ------------------------------------------------------------- fakes
class FakeInfo:
    def __init__(self, name, role=""):
        self.name = name
        self.control_type = role

        class Rect:
            left, top = 300, 200

            def width(self):
                return 240

            def height(self):
                return 44
        self.rectangle = Rect()


class FakeElement:
    def __init__(self, name, role="", on_click=None, value="",
                 pointer=None):
        self.element_info = FakeInfo(name, role)
        self._on_click = on_click
        self.value = value
        self._pointer = pointer
        self.clicked = 0
        self.invoked = 0

    def _activate(self):
        self.clicked += 1
        if self._pointer is not None:
            # click_input lands offset from the element centre
            # (DPI/modal intercept): not where the guard was
            # told to expect it.
            self._pointer.pos = (815, 1079)
        if self._on_click:
            self._on_click()

    def click_input(self):
        self._activate()

    double_click_input = click_input

    def invoke(self):
        self.invoked += 1
        self.clicked += 1
        if self._on_click:
            self._on_click()


class FakeWindow:
    def __init__(self):
        self.elements = []
        self.keys = []
        self.typed = []
        self.on_enter = None
        self.descendants_calls = 0
        self.on_descendants = None

    def exists(self, timeout=0):
        return True

    def window_text(self):
        return "Spotify Free"

    def set_focus(self):
        pass

    def descendants(self):
        self.descendants_calls += 1
        if self.on_descendants:
            self.on_descendants()
        return list(self.elements)

    def rectangle(self):
        class Rect:
            left, top = 0, 0

            def width(self):
                return 1400

            def height(self):
                return 900
        return Rect()

    def type_keys(self, keys, with_spaces=False):
        self.keys.append(keys)
        if keys == "{ENTER}":
            if self.on_enter:
                self.on_enter()
        elif not keys.startswith("{") and "^" not in keys:
            self.typed.append(keys)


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
            "Previous Track", "Someone Else", False,
            "Spotify.exe")
        self.actions = []

    def now_playing(self, prefer_app=""):
        return self.media_state

    def media(self, action, prefer_app=""):
        self.actions.append((action, prefer_app))
        if action == "play":
            self.media_state.playing = True
        elif action == "pause":
            self.media_state.playing = False
        return "evidence: playback"


class FakePointer:
    def __init__(self, pos=(241, 483)):
        self.pos = pos

    def guard_factory(self, **kwargs):
        return PointerReturn(
            lambda: self.pos,
            lambda p: setattr(self, "pos", tuple(p)), **kwargs)


def make_surface(audio, window, launched=None, pointer=None,
                 clock=None, sleeper=None):
    desktop = FakeDesktop(window)
    return DesktopSurface(
        desktop_factory=lambda: desktop,
        launcher=lambda target, argument="",
        approved_target=None: (launched.append(target)
                               if launched is not None else None)
        or f"opened {target}",
        window_lister=lambda: [
            WindowInfoLite(42, "Spotify Free", 2, "spotify.exe",
                           foreground=True)],
        audio=audio,
        sleeper=sleeper or (lambda s: None),
        clock=clock,
        pointer_guard_factory=(
            pointer.guard_factory if pointer else None))


def plays(audio, title, artist):
    def _play():
        audio.media_state = MediaState(
            title, artist, True, "Spotify.exe")
    return _play


def search_box(pointer=None, value=""):
    return FakeElement(
        "What do you want to play?", "ComboBox", value=value,
        pointer=pointer)


# ------------------------------------------------- classifier holdouts
@pytest.mark.parametrize("snap,button", [
    # Internal-id buttons, in-app-message shape (unseen app).
    (DialogSnapshot(
        title="In-App Message Modal",
        texts=["Last chance: 3 months of Plus for $4.99. "
               "Ad-free listening with Plus."],
        buttons=["primaryCta", "tertiaryCtaDismiss"]),
     "tertiary cta dismiss"),
    # Visible-text variants across app families.
    (DialogSnapshot(
        title="Go Premium",
        texts=["Upgrade to Premium for offline downloads."],
        buttons=["Get Premium", "No thanks"]), "no thanks"),
    (DialogSnapshot(
        title="Try Pro free",
        texts=["Start your free trial of Pro today."],
        buttons=["Start free trial", "Maybe later"]),
     "maybe later"),
    (DialogSnapshot(
        title="Special offer",
        texts=["50% off the annual subscription, offer ends "
               "soon."],
        buttons=["Claim your discount", "Dismiss"]), "dismiss"),
    (DialogSnapshot(
        title="Unlock unlimited",
        texts=["Subscribe for unlimited skips."],
        buttons=["Subscribe", "Not now"]), "not now"),
    (DialogSnapshot(
        title="Limited time",
        texts=["Welcome back offer: 2 months free."],
        buttons=["GET 2 MONTHS FOR ₹69", "DISMISS"]), "dismiss"),
    (DialogSnapshot(
        title="Upgrade your plan",
        texts=["The paid plan removes ads."],
        buttons=["Upgrade now", "Close"]), "close"),
    (DialogSnapshot(
        title="Premium",
        texts=["Ad-free music with Premium Standard."],
        buttons=["primaryCta", "dismissButton"]), "dismiss button"),
])
def test_classifier_dismisses_promo_never_purchase(snap, button):
    decision = classify_dialog(snap, goal="play a song")
    assert decision.kind == "promo_upsell"
    assert decision.is_safe_click
    assert decision.button == button
    assert not is_purchase_cta(decision.button)


@pytest.mark.parametrize("snap", [
    # Promo with only a purchase CTA: human, never clicked.
    DialogSnapshot(
        title="Go Premium",
        texts=["Upgrade to Premium today."],
        buttons=["primaryCta"]),
    DialogSnapshot(
        title="Special offer",
        texts=["Subscribe and save 50% off."],
        buttons=["Subscribe now"]),
    # A real payment step stays human even with a Cancel.
    DialogSnapshot(
        title="Checkout",
        texts=["Confirm payment to continue? Enter your "
               "credit card."],
        buttons=["Pay now", "Cancel"]),
    DialogSnapshot(
        title="Billing",
        texts=["Payment method required. Total due $9.99."],
        buttons=["Dismiss", "Update billing"]),
])
def test_classifier_promo_without_dismiss_is_human(snap):
    decision = classify_dialog(snap, goal="play a song")
    assert decision.action == "human"
    assert not decision.is_safe_click


def test_classifier_promo_goal_is_users_decision():
    snap = DialogSnapshot(
        title="Go Premium",
        texts=["Upgrade to Premium for offline downloads."],
        buttons=["Get Premium", "No thanks"])
    decision = classify_dialog(
        snap, goal="upgrade my account to premium")
    assert decision.action == "human"
    assert not decision.is_safe_click


def test_safe_dismiss_button_excludes_purchase_ctas():
    assert safe_dismiss_button(
        ["primaryCta", "tertiaryCtaDismiss"]) == \
        "tertiary cta dismiss"
    assert safe_dismiss_button(["Get Premium"]) == ""
    assert safe_dismiss_button(["btnCloseIcon", "Buy now"]) == \
        "btn close icon"


# ------------------------------------------- Spotify routine holdouts
def test_in_app_modal_dismissed_exact_track_plays_pointer_back():
    audio = FakeAudio()
    window = FakeWindow()
    pointer = FakePointer()
    exact = FakeElement(
        "Play Levitating by Dua Lipa", "Button",
        on_click=plays(audio, "Levitating", "Dua Lipa"),
        pointer=pointer)
    purchase = FakeElement("primaryCta", "Button")
    modal = [
        FakeElement("In-App Message Modal", "Window"),
        FakeElement(
            "Last chance: 2 months of Premium Standard. "
            "Ad-free listening.", "Text"),
        purchase,
    ]

    def dismiss():
        window.elements = [e for e in window.elements
                           if e not in modal and e is not dismiss_el]

    dismiss_el = FakeElement(
        "tertiaryCtaDismiss", "Button", on_click=dismiss)
    window.elements = modal + [dismiss_el, search_box(pointer),
                               exact]
    launched = []
    surface = make_surface(audio, window, launched, pointer)
    out = surface.media_control(
        "spotify_search_play", "Levitating by Dua Lipa")
    assert "playback playing: Levitating by Dua Lipa" in out
    assert dismiss_el.clicked == 1
    assert purchase.clicked == 0
    assert exact.clicked == 1
    # Typed with real spaces, no URI launch, no literal '+'.
    assert window.typed == ["Levitating by Dua Lipa"]
    assert launched == []
    # Pointer landed offset during the click and still came back.
    assert pointer.pos == (241, 483)


def test_visible_dismiss_modal_via_ctrl_k_unseen_song():
    audio = FakeAudio()
    window = FakeWindow()
    exact = FakeElement(
        "Play Blinding Lights by The Weeknd", "Button",
        on_click=plays(audio, "Blinding Lights", "The Weeknd"))
    purchase = FakeElement("GET 3 MONTHS FOR $0.99", "Button")
    modal = [FakeElement(
        "Limited time: Premium for less. Subscribe today.",
        "Text"), purchase]

    def dismiss():
        window.elements = [exact]

    dismiss_el = FakeElement("DISMISS", "Button",
                             on_click=dismiss)
    window.elements = modal + [dismiss_el, exact]
    surface = make_surface(audio, window)
    out = surface.media_control(
        "spotify_search_play", "Blinding Lights by The Weeknd")
    assert "Blinding Lights by The Weeknd" in out
    assert dismiss_el.clicked == 1
    assert purchase.clicked == 0
    assert window.typed == ["Blinding Lights by The Weeknd"]


def test_multiple_candidates_retry_without_renavigating():
    audio = FakeAudio()
    window = FakeWindow()
    first = FakeElement(
        "Play Stay With Me by Sam Smith", "Button",
        on_click=plays(audio, "Stay With Me - Slowed Down",
                       "Various Artists"))
    second = FakeElement(
        "Stay With Me by Sam Smith", "ListItem",
        on_click=plays(audio, "Stay With Me", "Cover Singer"))
    pointer = FakePointer()
    first._pointer = pointer
    second._pointer = pointer
    # Exact title+artist row (bare-title rows are refused by
    # design: they could be any artist's version).
    third = FakeElement(
        "Stay With Me Sam Smith 3:12", "Text",
        on_click=plays(audio, "Stay With Me", "Sam Smith"),
        pointer=pointer)
    window.elements = [search_box(pointer), first, second, third]
    # Pointer-return proof is required before activation
    # routes run; on the VM the real pointer is unknown.
    surface = make_surface(audio, window, pointer=pointer)
    out = surface.media_control(
        "spotify_search_play", "Stay With Me by Sam Smith")
    assert "playback playing: Stay With Me by Sam Smith" in out
    assert (first.clicked, second.clicked, third.clicked) == \
        (1, 1, 1)
    # One navigation: the query was typed exactly once
    # (key chords the fake records as typed do not count).
    assert [t for t in window.typed
            if not t.startswith("+")] == [
        "Stay With Me by Sam Smith"]


@pytest.mark.parametrize("mangled", [
    "Heat+Waves+by+Glass+Animals",
    "Heat%20Waves%20by%20Glass%20Animals",
])
def test_encoding_mangled_search_value_repaired(mangled):
    audio = FakeAudio()
    window = FakeWindow()
    window.elements = [search_box(value=mangled)]
    surface = make_surface(audio, window)
    assert surface._repair_search_query(
        "Heat Waves by Glass Animals") is True
    assert window.typed == ["Heat Waves by Glass Animals"]
    assert "{ENTER}" in window.keys


def test_search_value_other_text_not_repaired():
    audio = FakeAudio()
    window = FakeWindow()
    window.elements = [search_box(value="some other search")]
    surface = make_surface(audio, window)
    assert surface._repair_search_query(
        "Heat Waves by Glass Animals") is False
    assert window.typed == []


def test_routine_bounded_by_budget_with_slow_tree():
    audio = FakeAudio()
    window = FakeWindow()
    pointer = FakePointer()
    window.elements = [search_box(pointer)]
    now = [0.0]

    def slow_scan():
        now[0] += 3.0  # each accessibility scan costs 3s

    window.on_descendants = slow_scan
    surface = make_surface(
        audio, window, pointer=pointer,
        clock=lambda: now[0],
        sleeper=lambda s: now.__setitem__(0, now[0] + s))
    with pytest.raises(SurfaceUnavailable) as err:
        surface.media_control(
            "spotify_search_play", "Peaches by Justin Bieber")
    assert "18s budget" in str(err.value)
    # Bounded: budget plus at most one in-flight scan, and a
    # handful of scans rather than strategies x polls x scans.
    assert now[0] <= 24.0
    assert window.descendants_calls <= 10
    assert pointer.pos == (241, 483)


def test_pointer_returned_on_failure():
    audio = FakeAudio()
    window = FakeWindow()
    pointer = FakePointer()
    wrong = FakeElement(
        "Play Golden Hour - Slowed Down by JVKE", "Button",
        on_click=plays(audio, "Golden Hour - Slowed Down",
                       "JVKE"),
        pointer=pointer)
    window.elements = [search_box(pointer), wrong]
    surface = make_surface(audio, window, pointer=pointer)
    with pytest.raises(SurfaceUnavailable):
        surface.media_control(
            "spotify_search_play", "Golden Hour by JVKE")
    assert wrong.clicked == 0  # wrong version never clicked
    assert pointer.pos == (241, 483)


def test_pointer_returned_on_cancel():
    audio = FakeAudio()
    window = FakeWindow()
    pointer = FakePointer()
    cancelled = [False]
    exact = FakeElement(
        "Play As It Was by Harry Styles", "Button",
        on_click=lambda: cancelled.__setitem__(0, True),
        pointer=pointer)
    window.elements = [search_box(pointer), exact]
    surface = make_surface(audio, window, pointer=pointer)
    surface.set_cancel_check(lambda: cancelled[0])
    with pytest.raises(SurfaceUnavailable) as err:
        surface.media_control(
            "spotify_search_play", "As It Was by Harry Styles")
    assert getattr(err.value, "cancelled", False)
    assert pointer.pos == (241, 483)


def test_general_recovery_dismisses_promo_in_known_host():
    audio = FakeAudio()
    window = FakeWindow()
    purchase = FakeElement("primaryCta", "Button")
    modal_text = FakeElement(
        "In-App Message Modal: Premium offer, ad-free "
        "listening, limited time.", "Text")

    def dismiss():
        window.elements = []

    dismiss_el = FakeElement(
        "tertiaryCtaDismiss", "Button", on_click=dismiss)
    window.elements = [modal_text, purchase, dismiss_el]
    surface = make_surface(audio, window)
    result = surface.recover_dialogs(
        goal="play a song", purpose="media", top_win=window,
        budget_s=3.0)
    assert purchase.clicked == 0
    assert dismiss_el.clicked == 1
    assert [e["kind"] for e in result["recovered"]] == \
        ["promo_upsell"]
    assert result["recovered"][0]["verified_gone"] is True
