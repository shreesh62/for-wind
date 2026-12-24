"""Deterministic routines for basic desktop/media/app commands.

"Open Notepad", "pause music", "turn the volume up" and
"Open Spotify and play Yellow by Coldplay" are not novel goals
for a model planner: when the planner returned no steps (no key,
model declined, 0.04s) these used to die as
``no routine, steps or planner for goal`` and nothing happened.
This module matches the everyday desktop command shapes
deterministically -- anchored patterns, negation never matches --
and returns operator steps with a real verification expectation
for every step.  Anything it does not recognise returns None and
the planner/operator path handles it as before.

Step actions used: ``open`` (app/folder/URL, ``text`` = optional
URL argument for a browser app), ``media`` (GSMTC transport /
Spotify search-and-play, verified by playback state),
``volume`` (WASAPI read-back), plus the existing
``key``/``type``/``wait``/``screenshot``.
"""
from __future__ import annotations

import ast
import operator as _op
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from friday.human.routines import RoutineStep
from friday.windows.app_launch import (
    KNOWN_FOLDERS, canonical_app_name, display_name,
    is_generic_role_target, known_display_name, near_miss_app)

# Apps whose "open X and search for Y" launches the browser with
# a search URL argument (real installed browser, real profile).
_BROWSER_APPS = {"chrome", "brave", "edge", "firefox"}
# Sites that are really "open the site", not an installed app:
# leave those to the fast path / planner (Gmail, YouTube, ...).
_NOT_APPS = {"gmail", "youtube", "maps", "google maps", "inbox",
             "email", "mail", "website", "site", "page", "tab",
             "window", "it", "that", "this", "them", "file",
             "folder", "document", "link", "url"}
# Sites a typo can point at: correcting to one must route to the
# site/planner lane, never launch the misspelling as an app.
_SITE_NAMES = _NOT_APPS | {
    "instagram", "facebook", "twitter", "netflix", "amazon",
    "github", "chatgpt", "linkedin", "reddit", "twitch"}
# Hinglish/EN quantifiers that count the apps just named; they
# are never part of an app name ("notepad aur calculator dono").
_QUANTIFIERS = {"dono", "teeno", "chaaro", "charon", "both",
                "all", "saare", "sare", "sab"}
_SITE_URLS = {"gmail": ("https://mail.google.com", "Inbox",
                        "email"),
              "youtube": ("https://www.youtube.com",
                          "YouTube", "browser"),
              "maps": ("https://maps.google.com", "Maps",
                       "browser"),
              "google maps": ("https://maps.google.com",
                              "Maps", "browser")}


def _strip_quantifier(part: str) -> str:
    words = part.strip().split()
    while len(words) > 1 and words[-1] in _QUANTIFIERS:
        words.pop()
    return " ".join(words)


def _resolve_open_app(part: str) -> Optional[str]:
    """Canonical app for an open target, or None to fall through.

    Known names canonicalise, a unique typo of a known app
    corrects to that app, a typo of a site falls through (the
    site lane owns it), and a genuinely unknown short name
    passes through for installed-app discovery to judge."""
    part = _strip_quantifier(part.strip())
    if not part or "profile" in part.split():
        return None     # profile phrases are never app names
    app = canonical_app_name(part)
    if app in _NOT_APPS:
        return None
    if known_display_name(part) is not None \
            or is_generic_role_target(part):
        return app
    corrected = near_miss_app(part, extra=_SITE_NAMES)
    if corrected is not None:
        if corrected in _SITE_NAMES:
            return None
        app = canonical_app_name(corrected)
    if not isinstance(app, str) or not app or len(app) > 100 \
            or not re.fullmatch(
                r"[a-z0-9][a-z0-9 .+_-]*", app.lower()):
        return None
    return app


@dataclass(frozen=True)
class DesktopPlan:
    routine: str
    toggle: str
    steps: List[RoutineStep]
    args: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        from friday.human.routines import _KNOWN_TOGGLES
        if not isinstance(self.steps, (list, tuple)) \
                or len(self.steps) > 200 or not all(
                    isinstance(s, RoutineStep)
                    for s in self.steps) \
                or self.toggle not in _KNOWN_TOGGLES \
                or not isinstance(self.routine, str) \
                or not self.routine.strip() \
                or len(self.routine) > 128:
            raise ValueError("invalid desktop plan")
        object.__setattr__(
            self, "routine",
            self.routine[:128]
            if isinstance(self.routine, str) else "")
        object.__setattr__(self, "toggle", self.toggle)
        object.__setattr__(self, "steps", list(self.steps))
        args = {}

        def _scalar(v):
            if isinstance(v, bool) or v is None:
                return True
            if isinstance(v, int):
                return abs(v) <= 10 ** 15
            if isinstance(v, float):
                import math as _math
                return _math.isfinite(v) and abs(v) <= 10 ** 15
            return isinstance(v, str) and len(v) <= 4096

        if isinstance(self.args, dict):
            for key, value in list(self.args.items())[:64]:
                if not isinstance(key, str) or len(key) > 128:
                    continue
                if isinstance(value, (list, tuple)):
                    if len(value) > 200 or not all(
                            _scalar(v) for v in value):
                        continue
                    value = list(value)
                elif isinstance(value, dict):
                    if len(value) > 64 or not all(
                            isinstance(k, str) and len(k) <= 128
                            and _scalar(v)
                            for k, v in value.items()):
                        continue
                    value = dict(value)
                elif not _scalar(value):
                    continue  # huge/corrupt arg never rides along
                args[key] = value
        object.__setattr__(self, "args", args)


_WORD_NUM = {
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4,
    "paanch": 5, "panch": 5, "paach": 5, "chhe": 6, "saha": 6,
    "sahaa": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10,
    "daha": 10, "gyarah": 11, "barah": 12, "pandrah": 15,
    "pandhra": 15, "bees": 20, "vis": 20, "pachis": 25,
    "tees": 30, "paintees": 35, "chaalis": 40,
    "paintalis": 45, "pachaas": 50, "pannas": 50, "saath": 60,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "fifteen": 15, "twenty": 20, "twenty-five": 25,
    "thirty": 30, "forty": 40, "forty-five": 45, "sixty": 60,
}
_NUM = r"(?:[0-9]{1,3}|" + "|".join(
    sorted(_WORD_NUM, key=len, reverse=True)) + r")"


def _num_value(token: str) -> int:
    token = str(token or "").strip().lower()
    return int(token) if token.isdigit() else _WORD_NUM.get(token, 0)


def _clean(text: str) -> str:
    text = text[:4000] if isinstance(text, str) else ""
    import unicodedata as _ud
    text = _ud.normalize("NFKC", text)
    # Copy-paste/dictation decoration is not content: zero-width
    # separators split words, emoji around a command is noise.
    text = re.sub(r"[\u200b\ufeff\u00ad]", " ", text)
    text = re.sub(
        r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u20E3]",
        " ", text)
    text = " ".join(text.strip().split())
    text = text.rstrip(".!?")
    # Polite question frame: "kya chrome khol doge (kya)".
    text = re.sub(r"^kya\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+kya$", "", text, flags=re.IGNORECASE)
    # Leading address/politeness, trailing politeness.
    text = re.sub(r"^(?:hey\s+)?(?:jarvis|friday)[, ]+", "",
                  text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:please|kindly|can you|could you|"
                  r"would you|will you)\s+", "", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\s+please$", "", text, flags=re.IGNORECASE)
    # Same command-vocabulary canonicalisation as the parser
    # (bandh spelling, elongated typos, Devanagari/Marathi
    # media words), so a plan exists for every phrasing the
    # parser routes here.
    from friday.conversation.parser import (
        canonicalise_command_tokens)
    return canonicalise_command_tokens(text.strip())


_NEGATED = re.compile(
    r"\b(?:don'?t|do not|do-not|dont|never|stop|without|no longer|mat|nahi|nahin)\b",
    re.IGNORECASE)


def _open_step(app: str, argument: str = "") -> RoutineStep:
    return RoutineStep("open", app, text=argument,
                       expect=display_name(app))


def _media_step(action: str, text: str = "",
                expect: str = "") -> RoutineStep:
    return RoutineStep("media", action, text=text, expect=expect)


def _preferred_file_manager(preferred_apps) -> Optional[str]:
    """Profile's chosen file manager as a canonical app, or
    None.  Generic/explicit Explorer names resolve to it --
    the preference is the user's, never hardcoded here."""
    if not isinstance(preferred_apps, dict):
        return None
    _pref = preferred_apps.get("file_manager") \
        or preferred_apps.get("apps.file_manager")
    pref = _pref.strip() \
        if isinstance(_pref, str) and len(_pref.strip()) <= 100 \
        else ""
    if not pref:
        return None
    app = canonical_app_name(pref.lower())
    return app if app and app != "explorer" else None


def primary_chrome_directory_from_settings(settings) -> str:
    settings = settings if isinstance(settings, dict) else {}
    value = settings.get("browser.chrome_profile_directory")
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if value == "Default" or re.fullmatch(
            r"Profile [1-9][0-9]{0,3}", value):
        return value
    return ""


def preferred_apps_from_settings(settings) -> Dict[str, str]:
    settings = settings if isinstance(settings, dict) else {}
    result = {}
    for role in ("file_manager", "browser",
                 "media_player", "text_editor"):
        value = settings.get(f"apps.{role}")
        value = value.strip() if isinstance(value, str) else ""
        # Overlong identity is unknown, not a truncated app.
        result[role] = value if len(value) <= 100 else ""
    return result


def match_desktop_command(text: str,
                          preferred_apps=None,
                          primary_chrome_directory: str = ""
                          ) -> Optional[DesktopPlan]:
    """Match a basic desktop/media/app/file command, or None."""
    if not isinstance(text, str) or len(text) > 2000:
        # Oversized input is not a desktop command; anchored
        # regexes over it are a backtracking/memory risk.
        return None
    if not isinstance(primary_chrome_directory, str):
        primary_chrome_directory = ""
    raw = _clean(text)
    if not raw:
        return None
    low = raw.lower()
    # Scoped negation on a media/volume main clause keeps the
    # main action: "gaana pause karo, resume mat karo" pauses
    # and records the constraint.  Negating the main action
    # itself ("don't open spotify", "open spotify but don't
    # play") stays conversational -- no plan.
    if _NEGATED.search(low):
        # Space-separated scoped constraint: "youtube pe lofi
        # search karo play mat karo" searches, does not play.
        # The negated verb must differ from the main verb, else
        # it is a retraction of the whole command.
        _scoped = re.match(
            r"^(?P<main>.+?)\s+(?P<v>play|resume|chalao|bajao|"
            r"send|bhejo)\s+mat(?:\s+(?:karo|karna))?$", raw,
            re.IGNORECASE)
        if _scoped and not re.search(
                r"\b" + _scoped.group("v").lower() + r"\b",
                _scoped.group("main").lower()):
            _main = match_desktop_command(
                _scoped.group("main"),
                preferred_apps=preferred_apps,
                primary_chrome_directory=primary_chrome_directory)
            if _main is not None:
                _main.args["constraints"] = [
                    _scoped.group("v") + " mat karo"]
                return _main
        _split = re.split(
            r"[,;]\s*(?:phir\s+|then\s+|but\s+|lekin\s+)?",
            raw, maxsplit=1)
        if len(_split) == 2 and _NEGATED.search(_split[1].lower()):
            _main = match_desktop_command(
                _split[0], preferred_apps=preferred_apps)
            if _main is None and re.match(
                    r"^(?:gaana\s+|song\s+)?pause\s+karo$",
                    _split[0].strip().lower()) and re.search(
                    r"\b(resume|play|chalu)\b",
                    _split[1].lower()):
                _main = DesktopPlan(
                    "media_control", "system_control",
                    [_media_step("pause", expect="paused")],
                    {"action": "pause"})
            if _main is not None and _main.routine in (
                    "media_control", "volume"):
                _main.args["constraints"] = [_split[1].strip()]
                return _main
        if not re.match(r"^(?:stop|pause)\b", low):
            return None
    if re.search(r"\b(?:if|when|unless)\b", low):
        return None
    # JARVIS-internal collections are conversation, not apps:
    # "show my reminders" lists schedules, never opens an app
    # named reminders (actual-work round17).
    if re.match(r"^(?:show|list|open)\s+(?:my\s+|mere\s+)?"
                r"(?:reminders?|jobs?|schedules?|memories|memory|"
                r"approvals?|toggles?)\b", low):
        return None

    # Simple window controls before open: "show desktop" is
    # Win+D, not the Desktop folder, and "close the window" is
    # Alt+F4, not an app named window.
    plan = (_match_chrome_profile(
                raw, low, primary_chrome_directory)
            or _match_capcut(raw, low)
            or _match_paint(raw, low)
            or _match_spotify_play(raw, low)
            or _match_media(raw, low)
            or _match_volume(raw, low)
            or _match_container_site(raw, low)
            or _match_site_search(raw, low)
            or _match_settings_page(raw, low)
            or _match_gmail_inbox(raw, low)
            or _match_folder(raw, low, preferred_apps)
            or _match_notepad_write(raw, low)
            or _match_multi_open(raw, low, preferred_apps)
            or _match_compound(raw, low, preferred_apps)
            or _match_simple(raw, low)
            or _match_open(raw, low, preferred_apps))
    return plan


# -------------------------------------------------------- chrome profile
def _match_chrome_profile(raw: str, low: str,
                          primary_directory: str = ""
                          ) -> Optional[DesktopPlan]:
    """ "open chrome profile 1" / "chrome profile 2 kholo" /
    "mera chrome profile kholo": Chrome on a named profile,
    never an app literally called "chrome profile 1".

    An explicit directory travels as the one validated launch
    argument; the desktop surface checks it against the
    configured/primary profile and refuses a mismatch instead
    of operating the wrong account.  "my/primary/main profile"
    carries no argument: the configured primary lane decides.
    A named (non-numeric) profile falls through to the
    profile-selection lane, which resolves display names."""
    sel = r"(?P<sel>\d{1,2}|default|primary|main)"
    patterns = (
        r"^(?:open|launch|start)\s+(?:google\s+)?chrome\s+"
        r"(?:with\s+)?(?:my\s+|mera\s+|meri\s+)?profile"
        rf"(?:\s+{sel})?$",
        r"^(?:open|launch|start)\s+(?:my\s+|mera\s+|meri\s+|"
        r"primary\s+|main\s+)(?:google\s+)?chrome\s+profile$",
        r"^(?:google\s+)?chrome\s+(?:ka\s+)?(?:my\s+|mera\s+|"
        rf"meri\s+)?profile(?:\s+{sel})?\s+"
        r"(?:kholo|khol\s+do|open\s+karo|start\s+karo|chalao)$",
        r"^(?:mera\s+|meri\s+|my\s+|primary\s+|main\s+)"
        r"(?:google\s+)?chrome\s+profile\s+"
        r"(?:kholo|khol\s+do|open\s+karo|start\s+karo|chalao)$",
        r"^(?:open|launch|start)\s+(?:my\s+|mera\s+|meri\s+)"
        rf"(?:google\s+)?chrome\s+profile(?:\s+{sel})?$",
        r"^(?:mera\s+|meri\s+|my\s+)(?:google\s+)?chrome\s+"
        rf"profile\s+{sel}\s+"
        r"(?:kholo|khol\s+do|open\s+karo|start\s+karo|chalao)$",
    )
    for pattern in patterns:
        m = re.match(pattern, low)
        if not m:
            continue
        choice = (m.groupdict().get("sel") or "").strip()
        if choice.isdigit():
            directory = f"Profile {int(choice)}"
        elif choice == "default":
            directory = "Default"
        else:
            directory = ""
        argument = (f"--profile-directory={directory}"
                    if directory else "")
        return DesktopPlan(
            "open_chrome_profile", "browser",
            [_open_step("chrome", argument=argument)],
            {"app": "chrome",
             "chrome_profile": directory or "primary",
             # Explicit profile other than the pinned primary
             # operates a different account: confirm before
             # launching. No hardcoded directory: with no pin
             # known, any explicit profile confirms.
             "confirm_required": bool(
                 directory and directory.lower() !=
                 (primary_directory or "").strip().lower())})
    return None


# --------------------------------------------------------------- paint
def _match_paint(raw: str, low: str) -> Optional[DesktopPlan]:
    """Paint drawing routine (motor layer): open Paint, then a
    paint_draw step that discovers canvas/tool/colour/size,
    draws held-button strokes, saves a PNG and verifies pixels.
    The spec travels as JSON in step.text; the subject is the
    step target. Foreground by nature (real pointer draws)."""
    import json as _json

    from friday.motor.paint import match_paint_command
    try:
        cmd = match_paint_command(raw)
    except Exception:  # noqa: BLE001 - matcher fault = no plan
        return None
    if cmd is None:
        return None
    subject = getattr(cmd, "subject", "")
    text = getattr(cmd, "text", "")
    save_path = getattr(cmd, "save_path", "")
    if not isinstance(subject, str) or not subject \
            or len(subject) > 500 \
            or not isinstance(text, str) or len(text) > 4000 \
            or not isinstance(save_path, str) \
            or len(save_path) > 4096:
        return None
    try:
        spec = _json.dumps(cmd.to_dict())
    except Exception:
        return None
    if len(spec) > 20000:
        return None
    return DesktopPlan(
        "paint_draw", "system_control",
        [_open_step("paint"),
         RoutineStep("paint_draw", subject,
                     text=spec,
                     expect="Paint drawing saved")],
        {"subject": subject, "text": text,
         "color": getattr(cmd, "color", "")[:64]
         if isinstance(getattr(cmd, "color", ""), str) else "",
         "save_path": save_path})


# -------------------------------------------------------------- capcut
def _match_capcut(raw: str, low: str) -> Optional[DesktopPlan]:
    """CapCut video-editing routine (motor layer): open CapCut,
    then a video_edit step that discovers the editor, imports,
    drags/splits/trims/transitions/texts/volumes with
    re-observation between steps, exports and verifies the
    exported file. The spec travels as JSON in step.text.
    Foreground by nature (real pointer drags clips)."""
    import json as _json

    from friday.motor.capcut import (
        match_capcut_command, validate_command)
    try:
        cmd = match_capcut_command(raw)
    except Exception:  # noqa: BLE001
        return None
    if cmd is None:
        return None
    subject = getattr(cmd, "subject", "")
    inputs = getattr(cmd, "inputs", None)
    export_path = getattr(cmd, "export_path", "")
    if not isinstance(subject, str) or not subject \
            or len(subject) > 500 \
            or not isinstance(inputs, (list, tuple)) \
            or len(inputs) > 200 \
            or any(not isinstance(i, str) or len(i) > 4096
                   for i in inputs) \
            or not isinstance(export_path, str) \
            or len(export_path) > 4096:
        return None
    try:
        spec = _json.dumps(cmd.to_dict())
    except Exception:
        return None
    if len(spec) > 50000:
        return None
    try:
        validate_command(cmd)
        steps = [_open_step("capcut")]
    except Exception:
        # Invalid spec (Pro/4K/no input/unknown transition):
        # surface the refusal from the video_edit step itself
        # without launching CapCut first.
        steps = []
    return DesktopPlan(
        "video_edit", "system_control",
        steps + [
         RoutineStep("video_edit", subject,
                     text=spec,
                     expect="CapCut video edit exported")],
        {"subject": subject, "inputs": list(inputs),
         "export_path": export_path})


# ------------------------------------------------------------- spotify
# Hindi title-openers that make "<word> ka <rest>" a song title,
# not an artist: "Dil Ka Jo Haal Hai" must not split into
# artist "Dil".  A capitalised left side is a proper name and
# always splits; a lower-case one splits only when it is not
# one of these and stays short.
_TITLE_OPENERS = {
    "dil", "mera", "meri", "mere", "tum", "ye", "yeh", "wo",
    "woh", "ek", "koi", "pyaar", "pyar", "ishq", "zindagi",
    "raat", "subah", "shaam", "aaj", "kal", "jab", "tere",
    "teri", "mere", "hamara", "apna", "suno", "dekho"}


def _split_track(query: str) -> tuple:
    """'Yellow by Coldplay' -> ('Yellow', 'Coldplay');
    artist-first Hinglish/possessive forms split the other way:
    '<Artist> ka <Title>', '<Artist> ka gaana <Title>',
    "<Artist>'s <Title>".

    Splits on the LAST " by " so a title containing "by"
    ("Stand by Me by Ben E. King") keeps its full title."""
    query = query.strip()
    m = re.match(r"^(?P<title>.+)\s+by\s+(?P<artist>.+)$",
                 query, re.IGNORECASE)
    if m:
        return m.group("title").strip(), m.group("artist").strip()
    m = re.match(
        r"^(?P<artist>.+?)\s+(?:ka|ki|ke)\s+"
        r"(?:gaana|gana|song|track)\s+(?P<title>.+)$",
        query, re.IGNORECASE)
    if m and len(m.group("artist").split()) <= 4:
        return (m.group("title").strip(),
                m.group("artist").strip())
    m = re.match(r"^(?P<artist>.+?)(?:'s|’s)\s+(?P<title>.+)$",
                 query)
    if m and len(m.group("artist").split()) <= 4:
        return (m.group("title").strip(),
                m.group("artist").strip())
    m = re.match(r"^(?P<artist>.+?)\s+(?:ka|ki|ke)\s+"
                 r"(?P<title>.+)$", query, re.IGNORECASE)
    if m:
        artist = m.group("artist").strip()
        title = m.group("title").strip()
        proper = all(w[:1].isupper()
                     for w in artist.split()
                     if w[:1].isalpha())
        if len(artist.split()) <= 3 and len(title.split()) >= 2 \
                and artist.lower().split()[0] \
                not in _TITLE_OPENERS \
                and (proper or len(artist.split()) <= 2):
            return title, artist
    return query, ""


def _spotify_plan(query: str) -> DesktopPlan:
    title, artist = _split_track(query)
    # Keep the title/artist boundary in the step text: the
    # surface ranks candidates and verifies GSMTC title AND
    # artist, which a flattened "<title> <artist>" query cannot
    # support (a slowed cover titled "<title> (<artist>)"
    # satisfies word overlap but is the wrong recording).
    search = f"{title} by {artist}" if artist else title
    return DesktopPlan(
        "spotify_play", "system_control",
        [_open_step("spotify"),
         _media_step("spotify_search_play", text=search,
                     expect=title)],
        {"app": "spotify", "query": search, "title": title,
         "artist": artist})


def _is_spotify_token(token: str) -> bool:
    """The app token in a play command is Spotify, allowing a
    unique typo of it -- never any other app word."""
    return token == "spotify" \
        or near_miss_app(token) == "spotify"


def _match_spotify_play(raw: str, low: str) -> Optional[DesktopPlan]:
    # The app word is captured and validated (typo-tolerant)
    # instead of baked into every pattern, so a misspelled
    # "spotfi pe ..." still routes here and no other app does.
    patterns = (
        r"^(?:open|launch|start)\s+(?P<app>[a-z]+)\s+and\s+"
        r"(?:then\s+)?play\s+(?P<q>.+)$",
        r"^play\s+(?P<q>.+?)\s+on\s+(?P<app>[a-z]+)$",
        r"^(?:open|launch|start)\s+(?P<app>[a-z]+)\s+and\s+"
        r"(?:then\s+)?search\s+(?:for\s+)?(?P<q>.+?)"
        r"(?:\s+and\s+play\s+it)?$",
        r"^play\s+(?P<q>.+?)\s+in\s+(?P<app>[a-z]+)$",
        r"^(?P<app>[a-z]+)\s+(?:pe|par|me|mein)\s+(?P<q>.+?)\s+"
        r"(?:chalao|bajao|lagao|play\s+karo)$",
        r"^(?P<q>.+?)\s+(?:chalao|bajao|lagao)\s+(?P<app>[a-z]+)"
        r"(?:\s+(?:pe|par|me|mein))?$",
        # Artist/title first, app + verb last: "<q> spotify pe
        # bajao" is the same command with the verb at the end.
        r"^(?P<q>.+?)\s+(?P<app>[a-z]+)\s+(?:pe|par|me|mein)\s+"
        r"(?:chalao|bajao|lagao|play\s+karo)$",
    )
    for pattern in patterns:
        m = re.match(pattern, low)
        if m and _is_spotify_token(m.group("app")):
            query = raw[m.start("q"):m.end("q")].strip(" \"'")
            if re.fullmatch(
                    r"(?:next|agla|agli|agle|agla wala|"
                    r"agli wali|agle wale|baad wala|baad wali|"
                    r"(?:uske|usse|iske|isse) baad (?:wala|wali)|"
                    r"previous|pichla|pichli|pichle|"
                    r"pichle wale|pichla wala|pichli wali|"
                    r"pehle wala|pehli wali|"
                    r"(?:uske|usse|iske|isse) pehle wala|"
                    r"prev|last)"
                    r"(?:\s+(?:gaana|gana|song|track|video|"
                    r"wala|wali|wale)(?:\s+ko)?)?",
                    query.lower()):
                return None  # transport, handled by _match_media
            if query and query.lower() not in (
                    "music", "a song", "something", "it",
                    "gaana", "gana", "song"):
                return _spotify_plan(query)
    return None


# ------------------------------------------------------------- media
_MEDIA_PATTERNS = (
    (r"^(?:pause|stop)(?:\s+(?:the|this|any|all))?"
     r"(?:\s+(?:music|song|track|video|playback|playing|"
     r"spotify|audio|episode|podcast|ad|advertisement|reel|"
     r"media)(?:\s+or\s+(?:music|video|audio|media))?"
     r"(?:\s+that(?:'s|\s+is)\s+playing)?)?$", "pause"),
    (r"^(?:play|resume|unpause|continue)(?:\s+the)?\s+"
     r"(?:music|song|track|playback|playing|spotify|audio)$", "play"),
    (r"^(?:next|skip)(?:\s+the)?\s+(?:song|track|one)?$", "next"),
    (r"^(?:previous|prev|last|go back(?:\s+to)?(?:\s+the)?)\s+"
     r"(?:song|track)?$", "previous"),
    (r"^skip\s+this(?:\s+song|\s+track)?$", "next"),
    (r"^(?:what'?s|what is)\s+(?:playing|this song|the song)$",
     "now_playing"),
    (r"^now playing$", "now_playing"),
    (r"^(?:gaana|gana|song|music|track|video|podcast|"
     r"album|reel)\s+(?:pause|band)\s+(?:karo|kar\s+do)$",
     "pause"),
    (r"^(?:gaana|song|music)\s+(?:resume|play|chalu)\s+karo$",
     "play"),
    # Bare transport resumes/steps the current item: "gaana
    # chalao", "music bajao", "song lagao", "play karo",
    # "next karo", "previous kar do".  Anchored bare shapes
    # only, so titled requests still search and statements
    # ("gaana achha hai") never become transport.
    # The media-object class is one shape: podcast/album/
    # reel play and show exactly like gaana/track/video
    # ("podcast suna do", "album baja do", "reel chala
    # do", "video dikha do").
    (r"^(?:gaana|gana|gaane|song|music|track|video|"
     r"podcast|album|reel)\s+"
     r"(?:chalao|bajao|lagao|sunao|dikhao|play\s+karo|"
     r"chalu\s+karo)(?:\s+(?:mujhe|humein|hamein))?$",
     "play"),
    (r"^(?:chalao|bajao|lagao|sunao|dikhao)\s+"
     r"(?:gaana|gana|gaane|song|music|track|video|"
     r"podcast|album|reel)"
     r"(?:\s+(?:mujhe|humein|hamein))?$", "play"),
    (r"^play\s+(?:karo|kar\s+do)$", "play"),
    (r"^(?:next|agla)\s+(?:karo|kar\s+do)$", "next"),
    (r"^(?:previous|prev|pichla)\s+(?:karo|kar\s+do)$",
     "previous"),
    (r"^(?:next|agla)\s+(?:gaana|song|track|video|"
     r"podcast|album|reel)"
     r"(?:\s+(?:lagao|chalao|bajao|karo|kar\s+do|"
     r"play\s+karo|chalu\s+karo))?$",
     "next"),
    (r"^(?:previous|pichla|pehle\s+wala)\s+"
     r"(?:gaana|song|track|video|podcast|album|reel)"
     r"(?:\s+(?:lagao|chalao|bajao|karo|kar\s+do|"
     r"play\s+karo|chalu\s+karo))?$",
     "previous"),
    # App-context transport, any word order: "spotify par agla
    # track lagao", "pichla gaana chalao spotify pe",
    # "spotify pause karo", "next song on spotify".
    (r"^(?:spotify|music)\s+(?:par|pe|mein|me|on|in)\s+"
     r"(?:next|agla)\s+(?:gaana|song|track)"
     r"(?:\s+(?:lagao|chalao|bajao|play\s+karo))?$", "next"),
    (r"^(?:spotify|music)\s+(?:par|pe|mein|me|on|in)\s+"
     r"(?:previous|pichla|pehle\s+wala)\s+(?:gaana|song|track)"
     r"(?:\s+(?:lagao|chalao|bajao|play\s+karo))?$",
     "previous"),
    (r"^(?:spotify|music)(?:\s+ko)?\s+"
     r"(?:pause|rok\s+do|roko)(?:\s+karo|\s+kar\s+do)?$",
     "pause"),
    (r"^(?:spotify|music)(?:\s+ko)?\s+"
     r"(?:resume|play|chalu)(?:\s+karo|\s+kar\s+do)?$",
     "play"),
    (r"^(?:gaana|song|music|track|video|podcast|album|"
     r"reel)\s+(?:rok\s+do|roko|rok\s+karo)$",
     "pause"),
    (r"^(?:next|skip)\s+(?:song|track)\s+on\s+spotify$",
     "next"),
    (r"^(?:previous|prev)\s+(?:song|track)\s+on\s+spotify$",
     "previous"),
    # Paraphrase transport, any app-context order: "uske
    # baad wala gaana", "agla wala chalao", "pichle wala",
    # "prev track spotify pe", "skip this song spotify par",
    # "gaana skip karo".  Anchored full shapes only, so
    # titles ("next to me...", "previous life...") search.
    (r"^(?:(?:spotify|music|youtube)\s+"
     r"(?:par|pe|mein|me|on|in)\s+)?"
     r"(?:next|agla|agli|agle|agla\s+wala|agli\s+wali|"
     r"agle\s+wale|baad\s+wala|baad\s+wali|"
     r"(?:uske|usse|iske|isse)\s+baad\s+(?:wala|wali))"
     r"(?:\s+(?:gaana|gaane|gana|song|track|video|podcast|album|reel|wala|"
     r"wali|wale)"
     r"(?:\s+ko)?)?"
     # Repeat adverb either side of the verb: "pehle wala
     # phir se chalao", "pichla gaana dobara chalao",
     # "pichla gaana chalao phir se" are previous, never a
     # restart of the current track or a title search.
     r"(?:\s+(?:phir(?:\s+se)?|dobara|dubara|again))?"
     r"(?:\s+(?:lagao|chalao|bajao|sunao|dikhao|"
     r"play\s+karo))?"
     r"(?:\s+(?:phir(?:\s+se)?|dobara|dubara|again))?"
     r"(?:\s+(?:spotify|music|youtube)\s+"
     r"(?:par|pe|mein|me|on|in))?$",
     "next"),
    (r"^(?:(?:spotify|music|youtube)\s+"
     r"(?:par|pe|mein|me|on|in)\s+)?"
     # Oblique/feminine direction + object marking is the
     # same transport: "pichle gaane ko phir se chalao",
     # "pichli wali ko chalao", "pichle video ko sunao",
     # "agle gaane ko chalao" (agle in the next pattern).
     r"(?:previous|prev|pichla|pichli|pichle|peeche\s+wala|peeche\s+wali|pichhe\s+wala|"
     r"pichle\s+wale|pichla\s+wala|pichli\s+wali|"
     r"pehle\s+wala|pehli\s+wali|"
     r"(?:uske|usse|iske|isse)\s+pehle\s+wala|last)"
     r"(?:\s+(?:gaana|gaane|gana|song|track|video|podcast|album|reel|wala|"
     r"wali|wale)"
     r"(?:\s+ko)?)?"
     # Repeat adverb either side of the verb: "pehle wala
     # phir se chalao", "pichla gaana dobara chalao",
     # "pichla gaana chalao phir se" are previous, never a
     # restart of the current track or a title search.
     r"(?:\s+(?:phir(?:\s+se)?|dobara|dubara|again))?"
     r"(?:\s+(?:lagao|chalao|bajao|sunao|dikhao|"
     r"play\s+karo))?"
     r"(?:\s+(?:phir(?:\s+se)?|dobara|dubara|again))?"
     r"(?:\s+(?:spotify|music|youtube)\s+"
     r"(?:par|pe|mein|me|on|in))?$",
     "previous"),
    # Motion transport: "agle track par jao", "pichle
    # track par wapas jao", "go to the next track" are
    # next/previous, anchored so titles stay searches.
    (r"^(?:(?:spotify|music|youtube)\s+"
     r"(?:par|pe|mein|me|on|in)\s+)?"
     r"(?:next|agla|agli|agle)(?:\s+(?:gaana|gaane|gana|"
     r"song|track|video|wala|wali|wale))?\s+(?:par|pe)\s+"
     r"(?:wapas\s+)?(?:jao|le\s+jao)$", "next"),
    (r"^(?:(?:spotify|music|youtube)\s+"
     r"(?:par|pe|mein|me|on|in)\s+)?"
     r"(?:previous|prev|pichla|pichli|pichle)"
     r"(?:\s+(?:gaana|gaane|gana|song|track|video|podcast|album|reel|wala|"
     r"wali|wale))?\s+(?:par|pe)\s+"
     r"(?:wapas\s+)?(?:jao|le\s+jao)$", "previous"),
    (r"^go\s+to\s+(?:the\s+)?next\s+(?:track|song|gaana)$",
     "next"),
    (r"^go\s+to\s+(?:the\s+)?(?:previous|prev)\s+"
     r"(?:track|song|gaana)$", "previous"),
    (r"^(?:(?:spotify|music)\s+(?:par|pe|mein|me|on|in)\s+)?"
     r"(?:skip\s+this(?:\s+(?:song|track|gaana))?|"
     r"(?:yeh|ye|is|iss)\s+wala\s+skip\s+(?:karo|kar\s+do)|"
     # Object-marked skip: "is gaane ko skip karo", "is
     # track ko skip karo", "agla gaana skip kar do".
     r"(?:yeh\s+|ye\s+|is\s+|iss\s+|this\s+)?"
     r"(?:gaana|gaane|gana|song|track)(?:\s+ko)?\s+"
     r"skip\s+(?:karo|kar\s+do)|"
     r"(?:agla|agle|next)\s+(?:gaana|gaane|gana|song|"
     r"track)(?:\s+ko)?\s+skip\s+(?:karo|kar\s+do)|"
     r"skip\s+(?:karo|kar\s+do)(?:\s+(?:(?:yeh|ye|is|"
     r"iss|this|agla|next)\s+)?(?:gaana|gaane|song|track)"
     r"(?:\s+ko)?|\s+(?:isko|ise|usko|use|yeh\s+wala|"
     r"is\s+wala))?|"
     r"(?:isko|ise|usko|agla\s+wala|yeh\s+wala|"
     r"is\s+wala)\s+skip\s+(?:karo|kar\s+do)|"
     r"this\s+(?:song|track)\s+skip\s+karo)"
     r"(?:\s+(?:spotify|music)\s+(?:par|pe|mein|me|on|in))?$",
     "next"),
)


def _match_media(raw: str, low: str) -> Optional[DesktopPlan]:
    # Direction-aware transport with trailing app context:
    # "pichla gaana chalao spotify pe" is previous, never a
    # search for a song literally called "pichla gaana".
    _dir = (r"(?P<d>next|agla|agli|agle|previous|peeche\s+wala|peeche\s+wali|pichla|"
            r"pichli|pichle|pehle\s+wala|pehli\s+wali|prev)")
    _obj = r"(?:gaana|gaane|gana|song|track|video|podcast|album|reel|wali|wala)"
    _verb = r"(?:chalao|bajao|lagao|sunao|dikhao|play\s+karo)"
    _trans = re.match(
        r"^" + _dir + r"\s+" + _obj + r"(?:\s+ko)?"
        r"(?:\s+" + _verb + r")?"
        r"(?:\s+spotify(?:\s+(?:par|pe|mein|me))?)?$", low) \
        or re.match(
            r"^spotify\s+(?:par|pe|mein|me)\s+"
            + _dir + r"\s+" + _obj + r"(?:\s+ko)?"
            r"(?:\s+" + _verb + r")?$", low) \
        or re.match(
            r"^" + _dir + r"\s+" + _obj + r"(?:\s+ko)?"
            r"\s+spotify\s+"
            r"(?:par|pe|mein|me)\s+" + _verb + r"$", low)
    if _trans:
        _action = ("next" if _trans.group("d") in (
            "next", "agla", "agli", "agle") else "previous")
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step(_action)],
            {"action": _action})
    # Restart the track from the beginning: seek to zero
    # (clamped by the backend) and play.  "gaana dobara chalao
    # shuru se", "song restart karo", "play from the start",
    # "phir se chalao ye gaana", "dubara sunao ye track".
    # A direction word first ("pichla gaana phir se chalao")
    # is previous, handled by the transport patterns below:
    # this shape anchors on the repeat word / media object.
    if re.match(
            r"^(?:gaana|gana|song|music|track|spotify)?\s*"
            r"(?:dobara|dubara|phir\s+se|restart|shuru\s+se)\b.*"
            r"\b(?:chalao|bajao|lagao|sunao|play|karo|kar\s+do|"
            r"shuru)\b.*$", low) and re.search(
                r"\b(?:dobara|dubara|restart|shuru\s+se|"
                r"phir\s+se|from\s+the\s+"
                r"(?:start|beginning))\b", low) or re.match(
            r"^(?:gaana|gana|song|music|track)\s+"
            r"(?:phir\s+se\s+shuru|shuru)\s*"
            r"(?:karo|kar\s+do|chalao)?$", low) or re.match(
            r"^(?:restart|replay)\s+(?:the\s+)?"
            r"(?:song|track|music|gaana)$", low) or re.match(
            # Repeat-this-track shapes are the same replay:
            # "repeat karo ye gaana", "gaana repeat karo",
            # "repeat this song", "dubara chalao ye gaana"
            # (dubara handled by the first shape above).
            r"^(?:repeat\s+(?:karo|kar\s+do)\s+"
            r"(?:(?:yeh|ye|is|iss)\s+|this\s+)?"
            r"(?:gaana|gana|song|track|music)|"
            r"(?:gaana|gana|song|track|music)\s+repeat"
            r"(?:\s+(?:karo|kar\s+do))?|"
            r"repeat\s+(?:this\s+)?"
            r"(?:gaana|gana|song|track|music))$", low) or \
            re.match(
            r"^play\s+(?:it\s+)?from\s+the\s+"
            r"(?:start|beginning)$", low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_back", text="3600",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart"})
    # Compound seek: "gaana 1 minute 30 second aage karo",
    # "2 minute peeche karo", "seek forward 1 minute 15
    # seconds" -- minute+second parts sum, either order.
    _dur = (rf"(?:(?P<m1>{_NUM})\s*(?:minutes?|mins?)"
            rf"(?:\s+(?P<s1>{_NUM})\s*seconds?)?"
            rf"|(?P<s2>{_NUM})\s*seconds?"
            rf"(?:\s+(?P<m2>{_NUM})\s*(?:minutes?|mins?))?)")
    _cseek = (
        re.match(rf"^(?:gaana|song|music|track|spotify)"
                 rf"(?:\s+(?:pe|par))?\s+{_dur}\s+"
                 rf"(?P<d>peeche|pichhe|aage|back|forward)"
                 rf"(?:\s+karo|\s+kar do|\s+le jao|\s+badhao)?$", low)
        or re.match(rf"^{_dur}\s+"
                    rf"(?P<d>peeche|pichhe|aage|back|forward)"
                    rf"(?:\s+karo|\s+kar do|\s+le jao|\s+badhao)?"
                    rf"(?:\s+(?:gaana|song|music|track|"
                    rf"spotify))?$", low)
        or re.match(rf"^(?:seek|skip|go)\s+"
                    rf"(?P<d>back|forward|ahead)\s+{_dur}$", low)
        or re.match(rf"^(?:rewind|fast forward)\s+{_dur}$", low))
    if _cseek and any(_cseek.groupdict().get(k)
                      for k in ("m1", "m2")):
        _g = _cseek.groupdict()
        _secs = 60 * _num_value(_g.get("m1") or _g.get("m2")) \
            + _num_value(_g.get("s1") or _g.get("s2") or "0")
        _dir = _g.get("d") or (
            "back" if low.startswith("rewind") else "forward")
        _action = ("seek_back" if _dir in (
            "peeche", "pichhe", "back", "ahead") and
            _dir != "ahead" else "seek_forward")
        _secs = max(1, min(3600, _secs))
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step(_action, text=str(_secs),
                         expect="position")],
            {"action": _action, "seconds": _secs})
    # Verb-first artist: "gaana chalao arijit ka",
    # "chalao shreya ka gaana", "song bajao coldplay ka".
    _va = re.match(
        r"^(?:(?:gaana|song|music)\s+)?"
        r"(?:chalao|bajao|lagao|play\s+karo)\s+"
        r"(?P<a>[a-z][a-z .'-]*?)\s+(?:ka|ki|ke)"
        r"(?:\s+(?:gaana|gana|song|track))?$", low)
    if _va and len(_va.group("a").split()) <= 4:
        artist = raw[_va.start("a"):_va.end("a")].strip()
        return DesktopPlan(
            "spotify_play", "system_control",
            [_open_step("spotify"),
             _media_step("spotify_search_play", text=artist,
                         expect=artist)],
            {"app": "spotify", "query": artist, "title": "",
             "artist": artist})
    # Relative seek: "30 second peeche karo gaana", "gaana das
    # second aage karo", "seek back 15 seconds".
    _seek = (
        re.match(rf"^(?:gaana|song|music|track|spotify)"
                 rf"(?:\s+(?:pe|par))?\s+(?P<n>{_NUM})\s+"
                 rf"seconds?\s+(?P<d>peeche|pichhe|aage|back|"
                 rf"forward)(?:\s+karo|\s+kar do|\s+le jao|\s+badhao)?$", low)
        or re.match(rf"^(?P<n>{_NUM})\s+seconds?\s+"
                    rf"(?P<d>peeche|pichhe|aage|back|forward)"
                    rf"(?:\s+karo|\s+kar do|\s+le jao|\s+badhao)?"
                    rf"(?:\s+(?:gaana|song|music|track|spotify))?$",
                    low)
        or re.match(rf"^(?:seek|skip|go)\s+"
                    rf"(?P<d>back|forward|ahead)\s+"
                    rf"(?P<n>{_NUM})(?:\s+seconds?)?$", low)
        or re.match(rf"^(?:rewind|fast forward)\s+"
                    rf"(?P<n>{_NUM})(?:\s+seconds?)?$", low)
        or re.match(rf"^spotify\s+(?:pe|par)\s+(?P<n>{_NUM})\s+"
                    rf"seconds?\s+(?P<d>peeche|pichhe|aage)"
                    rf"(?:\s+karo|\s+le jao)?$", low))
    if _seek:
        _dir = _seek.groupdict().get("d") or (
            "back" if low.startswith("rewind") else "forward")
        _action = ("seek_back" if _dir in (
            "peeche", "pichhe", "back") else "seek_forward")
        _secs = max(1, min(3600, _num_value(_seek.group("n"))))
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step(_action, text=str(_secs),
                         expect="position")],
            {"action": _action, "seconds": _secs})
    for pattern, action in _MEDIA_PATTERNS:
        if re.match(pattern, low):
            expect = {"pause": "paused", "play": "playing",
                      "next": "", "previous": "",
                      "now_playing": ""}[action]
            return DesktopPlan(
                "media_control", "system_control",
                [_media_step(action, expect=expect)],
                {"action": action})
    # "play Yellow by Coldplay" with no app named: Spotify is the
    # music app routine (search + play, verified by playback).
    m = re.match(r"^play\s+(?P<q>.+?)\s+by\s+(?P<a>.+)$", low)
    if m:
        query = raw[m.start("q"):].strip(" \"'")
        return _spotify_plan(query)
    # Artist-first Hinglish with no app named ("<Artist> ka
    # <Title> chalao"): only when the split is confident, so a
    # bare title or a transport phrase never becomes a search.
    m = re.match(r"^(?P<q>.+?)\s+(?:chalao|bajao|lagao)$", low)
    if m:
        query = raw[m.start("q"):m.end("q")].strip(" \"'")
        _title, artist = _split_track(query)
        if artist:
            return _spotify_plan(query)
    return None


# ------------------------------------------------------------- volume
def _match_volume(raw: str, low: str) -> Optional[DesktopPlan]:
    def plan(action: str, text: str = "") -> DesktopPlan:
        return DesktopPlan(
            "volume", "system_control",
            [RoutineStep("volume", action, text=text,
                         expect="volume")],
            {"action": action, "value": text})

    # App-scoped volume: "spotify pe volume 45 percent karo"
    # is the same volume command with a context prefix, and
    # "spotify unmute karo" / "youtube par mute kar do" are
    # the same mute command with the service named first.
    # Possessive service is the same context: "spotify ka
    # volume badhao", "spotify ki awaaz badhao", "youtube
    # ka volume kam karo".
    _pref = re.match(
        r"^(?:spotify|youtube|chrome|brave|edge|firefox|vlc|"
        r"music|tv|laptop|pc|computer|phone|mobile|speaker|"
        r"ghar|room|kamra|office|car|system)"
        r"(?:\s+(?:pe|par|mein|me|in|on|ka|ki|ke))?\s+"
        r"(?P<rest>(?:volume|awaaz|awaz|sound|mute|unmute)"
        r"\b.*)$", low) or re.match(
        # Any device/place possessive is the same context:
        # "hall ka sound kam karo", "kamre ki awaaz badhao"
        # (the rest must still be a real volume shape, so
        # statements like "hall ka sound achha hai" miss).
        # Two-word devices are the same possessive:
        # "bluetooth speaker ki awaaz kam karo", "wireless
        # headphone ka volume badhao".
        r"^(?:[a-z]+\s+){1,3}(?:ka|ki|ke)\s+"
        r"(?P<rest>(?:volume|awaaz|awaz|sound|mute|unmute)"
        r"\b.*)$", low) or re.match(
        # Person-possessive is the same context: "mera
        # volume badhao", "meri awaaz kam karo", "apna
        # sound band karo", "my volume 40 karo", and the
        # rest of the possessive ring ("hamara volume
        # badhao", "tumhara volume kam karo", "uska
        # sound band karo").
        r"^(?:mera|meri|mere|apna|apni|apne|my|hamara|"
        r"hamari|hamare|humara|humari|humare|tumhara|"
        r"tumhari|tumhare|uska|uski|uske|iska|iski|"
        r"iske|aapka|aapki|aapke|tera|teri|tere|unka|"
        r"unki|unke|inka|inki|inke|sabka|sabki|sabke|"
        r"your|his|her|their|our)\s+"
        r"(?P<rest>(?:volume|awaaz|awaz|sound|mute|unmute)"
        r"\b.*)$", low)
    if _pref:
        return _match_volume(raw, _pref.group("rest"))
    # App-context suffix is the same command: "volume zero
    # kar do spotify pe", "awaaz band karo youtube par",
    # "unmute kar do spotify", "unmute karo spotify pe".
    _suff = re.match(
        r"^(?P<rest>(?:volume|awaaz|awaz|sound|mute|unmute)"
        r"\b(?:\s+.+?)?)\s+"
        r"(?:spotify|youtube|chrome|brave|edge|firefox|vlc|"
        r"music)(?:\s+(?:pe|par|mein|me|in|on))?$", low)
    if _suff:
        return _match_volume(raw, _suff.group("rest"))
    # Unmute paraphrases have a plan, not a dead end:
    # "mute hatao", "awaaz wapas chalu karo", "sound wapas
    # lao", "mute band karo".
    if re.match(
            r"^(?:mute\s+(?:hatao|hata\s+do|band\s+karo|"
            r"off\s+karo)|"
            r"(?:awaaz|awaz|sound|volume)\s+wapas\s+"
            r"(?:chalu\s+(?:karo|kar\s+do)|lao|le\s+aao|"
            r"on\s+karo)|"
            r"(?:awaaz|awaz|sound)\s+(?:chalu|on)\s+"
            r"(?:karo|kar\s+do))$", low):
        return plan("unmute")
    # Object-marked volume noun: "mere sound ko kam karo",
    # "volume ko badhao" -- ko marks the same noun.
    _ko = re.match(
        r"^(?P<noun>volume|awaaz|awaz|sound)\s+ko\s+"
        r"(?P<rest>.*)$", low)
    if _ko:
        return _match_volume(
            raw, _ko.group("noun") + " " + _ko.group("rest"))
    # "sound" is the volume noun in "sound pura band karo" /
    # "sound zero kar do": normalise it to volume and reuse
    # every volume shape instead of duplicating them.
    if low.startswith("sound "):
        return _match_volume(raw, "volume " + low[6:])
    # Half / a-little variants: "volume aadha kar do" is set
    # 50, "awaaz thodi kam karo" is a small step down.
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:aadha|aadhi|half)(?:\s+kar\s+do|\s+karo|"
                r"\s+rakho)?$", low) or re.match(
            r"^(?:aadha|aadhi)\s+(?:volume|awaaz|awaz)"
            r"(?:\s+kar\s+do|\s+karo)?$", low):
        return plan("set", "50")
    _little = re.match(
        r"^(?:volume|awaaz|awaz)\s+"
        r"(?:thodi|thoda|zara|thora|slightly|a\s+little)\s+"
        r"(?P<d>kam|kum|dhire|dheere|badhao|badao|tez)"
        r"(?:\s+karo|\s+kar\s+do)?$", low) or re.match(
        r"^(?:thodi|thoda|zara)\s+(?:volume|awaaz|awaz)\s+"
        r"(?P<d>kam|kum|badhao|badao)"
        r"(?:\s+karo|\s+kar\s+do)?$", low)
    if _little:
        return plan("down" if _little.group("d") in (
            "kam", "kum", "dhire", "dheere") else "up", "10")
    # Signed relative: "volume minus 20 kar do",
    # "awaaz plus das kar do".
    _signed = re.match(
        rf"^(?:volume|awaaz|awaz)\s+(?P<sign>plus|minus|"
        rf"\+|-)\s*(?P<n>{_NUM})\s*(?:%|percent)?\s*"
        rf"(?:kar\s+do|karo)?$", low)
    if _signed:
        return plan(
            "down" if _signed.group("sign") in ("minus", "-")
            else "up",
            str(max(1, min(100,
                           _num_value(_signed.group("n"))))))
    m = re.match(
        r"^(?:volume|awaaz|awaz)\s+(?:set|change)\s+"
        r"(?:karo|kar\s+do)\s+(?P<n>\d{1,3})\s*"
        r"(?:%|percent)?$", low) or re.match(
        r"^(?:set|change)\s+(?:the\s+)?(?:volume|awaaz|awaz)"
        r"\s+(?:to\s+)?(?P<n>\d{1,3})\s*(?:%|percent)?"
        r"(?:\s+karo|\s+kar\s+do)?$", low)
    if m:
        return plan("set", str(min(100, int(m.group("n")))))
    if re.match(r"^(?:mute)(?:\s+the)?(?:\s+volume|\s+sound|"
                r"\s+audio|\s+music|\s+pc|\s+laptop)?"
                r"(?:\s+karo|\s+kar do|\s+le jao|\s+badhao)?$", low):
        return plan("mute")
    if re.match(r"^(?:unmute)(?:\s+the)?(?:\s+volume|\s+sound|"
                r"\s+audio|\s+music|\s+pc|\s+laptop)?"
                r"(?:\s+karo|\s+kar do|\s+le jao|\s+badhao)?$", low):
        return plan("unmute")
    m = re.match(
        r"^(?:set|change)?\s*(?:the\s+)?volume\s+(?:to\s+)?"
        r"(?P<n>\d{1,3})\s*(?:%|percent)?$", low)
    if m:
        return plan("set", str(min(100, int(m.group("n")))))
    m = re.match(
        r"^(?:turn\s+)?(?:the\s+)?volume\s+"
        r"(?P<dir>up|down|louder|quieter|lower|higher)"
        r"(?:\s+by\s+(?P<n>\d{1,3})\s*(?:%|percent)?)?$", low)
    if m:
        direction = "up" if m.group("dir") in (
            "up", "louder", "higher") else "down"
        return plan(direction, str(max(1, min(
            100, int(m.group("n"))))) if m.group("n") else "10")
    m = re.match(
        r"^(?:increase|raise|decrease|lower|reduce)\s+"
        r"(?:the\s+)?volume(?:\s+by\s+(?P<n>\d{1,3})"
        r"\s*(?:%|percent)?)?$", low)
    if m:
        direction = "down" if low.split()[0] in (
            "decrease", "lower", "reduce") else "up"
        return plan(direction, str(max(1, min(
            100, int(m.group("n"))))) if m.group("n") else "10")
    m = re.match(
        r"^(?:volume|awaaz|awaz)\s+(?P<n>\d{1,3})\s*"
        r"(?:%|percent)?\s*(?:set\s+karo|set\s+kar\s+do|"
        r"kar\s+do|karo|rakho)?$", low)
    if m:
        return plan("set", str(min(100, int(m.group("n")))))
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:badhao|badao|badha\s+do|"
                r"tez\s+(?:karo|kar\s+do|kar))$",
                low):
        return plan("up", "10")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:ghatao|ghata\s+do)$", low):
        return plan("down", "10")
    # Dheere (slowly/softly) is the down direction word,
    # either spelling, karo or kar do: "awaaz dheere
    # karo", "sound dheere kar do" (sound normalised
    # above), "volume dhire kar do".
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:kam|kum|dhire|dheere)(?:\s+se)?\s+"
                r"(?:karo|kar\s+do|kar|करो|कर)$", low):
        return plan("down", "10")
    # Marathi/Hindi "zyada kar" is the up direction word:
    # "awaaz zyada kar", "volume zyada karo".
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:zyada|jada)(?:\s+se)?\s+"
                r"(?:karo|kar\s+do|kar|करो|कर)$", low):
        return plan("up", "10")
    _set = re.match(
        rf"^(?:volume|awaaz|awaz)\s+(?P<n>{_NUM})\s*"
        rf"(?:%|percent)?\s+(?:set karo|set kar do|karo|"
        rf"kar do|rakho)$", low)
    if _set:
        return plan("set", str(min(100, _num_value(
            _set.group("n")))))
    # Relative by amount, digits or word numbers, either order:
    # "volume das percent badhao", "volume 25 percent kam karo",
    # "increase the volume by fifteen percent".
    _rel = (
        re.match(rf"^(?:volume|awaaz|awaz)\s+(?P<n>{_NUM})\s*"
                 rf"(?:%|percent)?\s+"
                 rf"(?P<d>badhao|badao|badha do|kam karo|"
                 rf"kum karo|ghatao|ghata do|kam|badha)$", low)
        or re.match(rf"^(?:increase|raise|decrease|lower|"
                    rf"reduce)\s+(?:the\s+)?volume\s+by\s+"
                    rf"(?P<n>{_NUM})\s*(?:%|percent)$", low)
        or re.match(rf"^(?P<n>{_NUM})\s*(?:%|percent)\s+"
                    rf"(?:volume|awaaz|awaz)\s+"
                    rf"(?P<d>badhao|kam karo|ghatao)$", low))
    if _rel:
        _d = _rel.groupdict().get("d") or low.split()[0]
        _down = _d.startswith(("kam", "kum", "ghata",
                               "decrease", "lower", "reduce"))
        return plan("down" if _down else "up",
                    str(max(1, min(100,
                                    _num_value(_rel.group("n"))))))
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:full|max|maximum|poora|pura)"
                r"(?:\s+(?:kar\s+do|karo|rakho))?$", low):
        return plan("set", "100")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:zero|0|min|minimum|lowest|sabse\s+kam)"
                r"(?:\s+(?:kar\s+do|karo|rakho))?$",
                low):
        return plan("set", "0")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:(?:pura|poora|poori|puri|bilkul|full)\s+)?"
                r"(?:band|mute)(?:\s+(?:kar\s+do|karo))?$", low):
        return plan("mute")
    if re.match(r"^(?:louder|quieter)$", low):
        return plan("up" if low == "louder" else "down", "10")
    return None


# ------------------------------------------------- container / site search
def _match_container_site(raw: str, low: str) -> Optional[DesktopPlan]:
    """ "<browser> mein <site> kholo" / "<site> <browser> mein
    kholo" / "open <site> in <browser>": the site opens in that
    browser, never an app literally named "chrome mein
    youtube".  Unknown contents fall through to the planner."""
    _browsers = "|".join(sorted(_BROWSER_APPS))
    _sites = "|".join(sorted(_SITE_URLS, key=len, reverse=True))
    _verb = r"(?:kholo|khol\s+do|open\s+karo|chalao|lagao|open)"
    m = re.match(
        rf"^(?:google\s+)?(?P<b>{_browsers})\s+"
        rf"(?:mein|me|pe|par|in)\s+(?P<s>{_sites})\s+{_verb}$",
        low) or re.match(
        rf"^(?P<s>{_sites})\s+(?:google\s+)?(?P<b>{_browsers})"
        rf"\s+(?:mein|me|pe|par|in)\s+{_verb}$", low) or re.match(
        rf"^(?:open|launch)\s+(?P<s>{_sites})\s+in\s+"
        rf"(?:google\s+)?(?P<b>{_browsers})$", low)
    if not m:
        return None
    url, expect, _toggle = _SITE_URLS[m.group("s")]
    app = canonical_app_name(m.group("b"))
    return DesktopPlan(
        f"open_{m.group('s').replace(' ', '_')}", "browser",
        [_open_step(app, argument=url)],
        {"app": app, "site": m.group("s"), "url": url})


def _match_site_search(raw: str, low: str) -> Optional[DesktopPlan]:
    """ "youtube pe lofi search karo" / "search lofi on
    youtube": a site search, not a play and not a chat answer."""
    m = re.match(
        r"^(?P<s>youtube|gmail)\s+(?:pe|par|mein|me|in|on)\s+"
        r"(?P<q>.+?)\s+(?:search\s+karo|search\s+kar\s+do|"
        r"search)$", low) or re.match(
        r"^search\s+(?:for\s+)?(?P<q>.+?)\s+on\s+"
        r"(?P<s>youtube|gmail)$", low)
    if not m:
        return None
    query = raw[m.start("q"):m.end("q")].strip(" \"'")
    if not query:
        return None
    if m.group("s") == "youtube":
        url = ("https://www.youtube.com/results?search_query="
               + quote_plus(query))
        expect, toggle = "YouTube", "browser"
    else:
        url = ("https://mail.google.com/mail/u/0/#search/"
               + quote_plus(query))
        expect, toggle = "Inbox", "email"
    return DesktopPlan(
        f"search_{m.group('s')}", toggle,
        [RoutineStep("open", url, expect=expect)],
        {"site": m.group("s"), "query": query, "url": url})


# ------------------------------------------- settings / gmail / folder
_SETTINGS_PAGES = {
    "bluetooth": "ms-settings:bluetooth",
    "wifi": "ms-settings:network-wifi",
    "wi-fi": "ms-settings:network-wifi",
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "privacy": "ms-settings:privacy",
    "apps": "ms-settings:appsfeatures",
    "update": "ms-settings:windowsupdate",
    "windows update": "ms-settings:windowsupdate",
}


def _match_settings_page(raw: str, low: str) -> Optional[DesktopPlan]:
    """ "settings kholo bluetooth wali" / "bluetooth settings
    kholo" / "settings me wifi kholo": a known Settings page,
    never an app literally named "settings bluetooth wali"."""
    pages = "|".join(sorted(_SETTINGS_PAGES, key=len,
                            reverse=True))
    m = re.match(
        rf"^settings\s+(?:kholo|khol\s+do|open\s+karo)\s+"
        rf"(?P<p>{pages})\s+(?:wali|wala|page)$", low) or \
        re.match(
            rf"^(?P<p>{pages})\s+settings\s+"
            rf"(?:kholo|khol\s+do|open\s+karo|open)$", low) or \
        re.match(
            rf"^settings\s+(?:mein|me|in)\s+(?P<p>{pages})\s+"
            rf"(?:kholo|khol\s+do|open\s+karo)$", low) or \
        re.match(
            rf"^(?:open|show)\s+(?:the\s+)?(?P<p>{pages})\s+"
            rf"settings(?:\s+page)?$", low)
    if not m:
        return None
    page = m.group("p")
    return DesktopPlan(
        "open_settings_page", "system_control",
        [RoutineStep("open", _SETTINGS_PAGES[page],
                     expect="Settings")],
        {"app": "settings", "page": page,
         "url": _SETTINGS_PAGES[page]})


def _match_gmail_inbox(raw: str, low: str) -> Optional[DesktopPlan]:
    """ "check gmail inbox" / "gmail inbox kholo" / "inbox
    check karo": read-only inbox open.  Send/compose shapes
    are anchored out and stay with the operator."""
    if re.match(
            r"^(?:check|open|show|dekho|dikhao)\s+"
            r"(?:my\s+|mera\s+)?(?:gmail\s+)?inbox"
            r"(?:\s+karo|\s+kar\s+do)?$", low) or re.match(
            r"^(?:gmail\s+)?inbox\s+"
            r"(?:check\s+karo|kholo|khol\s+do|dikhao|dekho)$",
            low) or re.match(
            r"^gmail\s+(?:check\s+karo|kholo|khol\s+do|"
            r"dikhao)$", low):
        return DesktopPlan(
            "open_gmail", "email",
            [RoutineStep("open", "https://mail.google.com",
                         expect="Inbox")],
            {"app": "gmail", "read_only": True})
    return None


def _match_folder(raw: str, low: str,
                  preferred_apps=None) -> Optional[DesktopPlan]:
    """Known-folder opens in Hinglish shapes: "downloads wala
    folder kholo", "file manager mein downloads kholo",
    "downloads folder kholo" -- the folder, in the preferred
    file manager, never an app with that whole phrase as name."""
    folders = "|".join(sorted(
        (k for k in KNOWN_FOLDERS if k not in ("home",)),
        key=len, reverse=True))
    m = re.match(
        rf"^(?:file\s+manager|explorer|rustyfiles|"
        rf"rusty\s+files)\s+(?:mein|me|in)\s+"
        rf"(?P<f>{folders})(?:\s+folder)?\s+"
        rf"(?:kholo|khol\s+do|dikhao|open\s+karo)$", low) or \
        re.match(
            rf"^(?P<f>{folders})\s+(?:wala|wali)\s+folder\s+"
            rf"(?:kholo|khol\s+do|dikhao|open\s+karo)$", low) or \
        re.match(
            rf"^(?P<f>{folders})\s+folder\s+"
            rf"(?:kholo|khol\s+do|dikhao|open\s+karo)$", low)
    if not m:
        return None
    name = m.group("f").strip()
    _pref = _preferred_file_manager(preferred_apps)
    return DesktopPlan(
        "open_folder", "files",
        [RoutineStep("open", name, expect=display_name(name))],
        {"folder": name,
         **({"file_manager": _pref} if _pref else {})})


def _match_notepad_write(raw: str, low: str) -> Optional[DesktopPlan]:
    """ "notepad me shopping list likho" / "notepad kholo aur
    hello likho": open Notepad and type the named text."""
    m = re.match(
        r"^notepad\s+(?:mein|me|par|in)\s+(?P<t>.+?)\s+"
        r"(?:likho|likh\s+do)$", raw, re.IGNORECASE) or re.match(
        r"^notepad\s+(?:kholo|khol\s+do|open\s+karo)\s+"
        r"(?:aur|and)\s+(?P<t>.+?)\s+"
        r"(?:likho|likh\s+do)$", raw, re.IGNORECASE)
    if not m:
        return None
    text = m.group("t").strip(" \"'")
    if not text or len(text.split()) > 12:
        return None
    return DesktopPlan(
        "open_app_type", "system_control",
        [_open_step("notepad"),
         RoutineStep("type", "", text=text,
                     expect=text, preserve_draft=True)],
        {"app": "notepad", "typed_chars": len(text),
         "text": text})


# ------------------------------------------------------------- multi-open
_MULTI_OPEN_VERBS = {
    "calculate", "compute", "search", "play", "type", "write",
    "go", "visit", "open", "close", "save", "send", "read",
    "show", "find", "download", "upload", "delete", "create",
}


def _clean_open_part(part: str) -> str:
    part = part.strip(" \t,.;")
    part = re.sub(r"^(?:the|my|mera|meri)\s+", "", part)
    part = re.sub(
        r"\s+(?:for me|please|at once|simultaneously|together|"
        r"ek saath|ek sath)$", "", part)
    return _strip_quantifier(part.strip())


def _match_multi_open(raw: str, low: str,
                      preferred_apps=None) -> Optional[DesktopPlan]:
    """"Open Calculator, Paint and my file manager for me" is a
    deterministic multi-open, not a planner goal: each part is a
    plain app/folder/role name.  A part carrying a verb or an
    argument ("calculate 2+2", "search for x", "type hello")
    is a compound command and falls through to the compound /
    planner grammar instead of opening an app with that name."""
    m = re.match(
        r"^(?:open|launch|start|show)\s+(?:the\s+|my\s+)?"
        r"(?P<target>.+)$", low) or re.match(
        r"^(?P<target>.+?)\s+(?:kholo|khol\s+do|khol\s+doge|"
        r"khol\s+dijiye|open\s+karo|start\s+karo)$", low)
    if not m:
        return None
    target = re.sub(
        r"\s+(?:for me|please|at once|simultaneously|together|"
        r"ek saath|ek sath)$", "", m.group("target").strip())
    target = _strip_quantifier(target)
    if "," not in target and not re.search(
            r"\s+(?:and|aur)\s+", target):
        return None
    parts = [_clean_open_part(t) for t in re.split(
        r"\s*,\s*(?:and\s+|aur\s+)?|\s+(?:and|aur)\s+", target)
        if t.strip()]
    if len(parts) < 2 or len(parts) > 6:
        return None
    steps = []
    apps = []
    for part in parts:
        if not part or any(ch.isdigit() for ch in part):
            return None
        words = part.split()
        if words[0] in _MULTI_OPEN_VERBS or len(words) > 3:
            return None
        folder_key = re.sub(r"\s+(?:folder|directory)$", "", part)
        if folder_key in KNOWN_FOLDERS:
            steps.append(RoutineStep(
                "open", folder_key,
                expect=display_name(folder_key)))
            apps.append(folder_key)
            continue
        app = _resolve_open_app(part)
        if not app:
            return None
        if app == "explorer":
            app = _preferred_file_manager(
                preferred_apps) or app
        # Known app / generic role, or a short name-like phrase.
        # Long unknown phrases are instructions, not app names.
        if known_display_name(app) is None and \
                not is_generic_role_target(app) and \
                len(words) > 2:
            return None
        steps.append(_open_step(app))
        apps.append(app)
    if len(set(apps)) != len(apps):
        # "open paint and paint" -- dedupe, keep order.
        seen, uniq_steps, uniq_apps = set(), [], []
        for step, app in zip(steps, apps):
            if app not in seen:
                seen.add(app)
                uniq_steps.append(step)
                uniq_apps.append(app)
        steps, apps = uniq_steps, uniq_apps
    return DesktopPlan("open_apps", "system_control", steps,
                       {"apps": apps})


# ------------------------------------------------------------- compound
def _match_compound(raw: str, low: str,
                    preferred_apps=None) -> Optional[DesktopPlan]:
    m = re.match(
        r"^(?:open|launch|start)\s+(?P<app>[a-z0-9][a-z0-9 .+_-]*?)"
        r"\s+and\s+(?:then\s+)?(?P<rest>.+)$", low)
    if not m:
        return None
    app = _resolve_open_app(m.group("app"))
    rest = raw[m.start("rest"):].strip()
    rest_low = rest.lower()
    if not app:
        return None
    # open <browser> and search for / go to ...
    if app in _BROWSER_APPS:
        search = re.match(
            r"^(?:search(?:\s+for)?|google)\s+(?P<q>.+)$", rest_low)
        if search:
            query = rest[search.start("q"):].strip(" \"'")
            url = ("https://www.google.com/search?q="
                   + quote_plus(query))
            return DesktopPlan(
                "open_app_search", "browser",
                [_open_step(app, argument=url)],
                {"app": app, "query": query})
        goto = re.match(
            r"^(?:go to|visit|open)\s+(?P<site>\S+)$", rest_low)
        if goto:
            site = goto.group("site").strip(" \"'")
            # Only a plain host or http(s) URL: userinfo
            # ("user:pass@evil"), other schemes, and control
            # characters are not a site the user named.
            _host = re.sub(r"^https?://", "", site)
            _port = re.search(
                r"^[a-z0-9.-]+:(\d{1,5})(?:/|$)", _host)
            if len(site) > 2048 or "@" in _host \
                    or "://" in _host \
                    or (_port and not 1 <= int(
                        _port.group(1)) <= 65535) \
                    or re.search(
                        r"[?&](?:token|password|secret|api[_-]?key)=",
                        site, re.IGNORECASE) \
                    or not re.fullmatch(
                        r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
                        r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+"
                        r"(?::\d{1,5})?(?:/\S*)?",
                        _host):
                return None
            url = site if site.startswith(("http://", "https://")) \
                else "https://" + site
            return DesktopPlan(
                "open_app_site", "browser",
                [_open_step(app, argument=url)],
                {"app": app, "url": url})
        return None
    # open notepad and type/write "..." -- but a write with a
    # save/close/second-line clause is the planner's write+save
    # grammar; typing the whole instruction into Notepad (the
    # merged-routing failure) is never the task.
    if app == "notepad" and re.search(
            r"\b(?:save|exactly|then|second line|two lines|"
            r"close|reopen)\b", rest_low):
        return None
    if app == "notepad":
        typed = re.match(
            r"^(?:type|write)\s+(?P<t>.+)$", rest, re.IGNORECASE)
        if typed:
            text = typed.group("t").strip()
            if len(text) >= 2 and text[0] == text[-1] \
                    and text[0] in "\"'":
                text = text[1:-1]
            return DesktopPlan(
                "open_app_type", "system_control",
                [_open_step(app),
                 RoutineStep("type", "", text=text,
                             expect=text,
                             preserve_draft=True)],
                {"app": app, "typed_chars": len(text)})
        return None
    # open calculator and calculate/work out verbal or
    # symbolic arithmetic ("17.5 percent of 8640 plus the
    # square root of 529", "2+2")
    if app == "calculator":
        calc = re.match(
            r"^(?:work\s+out|calculate|compute|type|what is|solve)"
            r"\s+(?P<e>.+)$", rest_low)
        if calc:
            from friday.human.arithmetic import verbal_arithmetic
            converted = verbal_arithmetic(
                calc.group("e").replace("×", "*").replace("÷", "/"))
            if converted is not None:
                expr, expect = converted
                steps = [_open_step(app),
                         RoutineStep("wait", "0.8"),
                         RoutineStep("key", "escape"),
                         RoutineStep("type", "", text=expr),
                         RoutineStep("key", "Enter",
                                     expect=expect),
                         RoutineStep("wait", "0.4")]
                return DesktopPlan(
                    "open_app_calculate", "system_control", steps,
                    {"app": app, "expression": expr})
        return None
    # open explorer and go to downloads / open downloads in explorer
    if app == "explorer":
        folder = re.match(
            r"^(?:go to|open|show)\s+(?:the\s+)?(?P<f>[a-z ]+?)"
            r"(?:\s+folder)?$", rest_low)
        if folder and folder.group("f").strip() in KNOWN_FOLDERS:
            name = folder.group("f").strip()
            _pref = _preferred_file_manager(preferred_apps)
            return DesktopPlan(
                "open_folder", "files",
                [RoutineStep("open", name,
                             expect=display_name(name))],
                {"folder": name,
                 **({"file_manager": _pref} if _pref else {})})
        return None
    # open <app> and play ... only Spotify has a play routine;
    # anything else compound stays with the planner rather than
    # opening the app and silently dropping the second half.
    return None


def _eval_expr(expr: str) -> str:
    """Safe arithmetic for a calculator expectation (no eval())."""
    if not isinstance(expr, str) or len(expr) > 200:
        return ""
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return ""
    if sum(1 for _ in ast.walk(tree)) > 100:
        return ""
    ops = {ast.Add: _op.add, ast.Sub: _op.sub, ast.Mult: _op.mul,
           ast.Div: _op.truediv, ast.USub: _op.neg,
           ast.UAdd: _op.pos}

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) \
                and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool):
            if isinstance(node.value, int) \
                    and abs(node.value) > 10 ** 15:
                raise ValueError("too large")
            return node.value
        if isinstance(node, ast.BinOp) \
                and type(node.op) in ops:
            return ops[type(node.op)](walk(node.left),
                                      walk(node.right))
        if isinstance(node, ast.UnaryOp) \
                and type(node.op) in ops:
            return ops[type(node.op)](walk(node.operand))
        raise ValueError("unsupported")

    try:
        value = walk(tree)
    except Exception:
        return ""
    import math as _math
    if isinstance(value, float):
        if not _math.isfinite(value):
            return ""
        if value.is_integer():
            value = int(value)
    if isinstance(value, int) and abs(value) > 10 ** 18:
        return ""
    return str(value)


# ------------------------------------------------------------- open
def _match_open(raw: str, low: str,
                preferred_apps=None) -> Optional[DesktopPlan]:
    # "open downloads in explorer" is a folder open, never an
    # app literally named "downloads in explorer".
    _fin = re.match(
        r"^(?:open|show)\s+(?:the\s+)?(?P<f>[a-z ]+?)"
        r"(?:\s+folder)?\s+in\s+(?:file\s+)?"
        r"(?:explorer|rustyfiles|rusty files)$", low)
    if _fin and _fin.group("f").strip() in KNOWN_FOLDERS:
        _name = _fin.group("f").strip()
        _pref = _preferred_file_manager(preferred_apps)
        return DesktopPlan(
            "open_folder", "files",
            [RoutineStep("open", _name,
                         expect=display_name(_name))],
            {"folder": _name,
             **({"file_manager": _pref} if _pref else {})})
    m = re.match(
        r"^(?:open|launch|start|show)\s+(?:the\s+|my\s+)?"
        r"(?P<target>[a-z0-9][a-z0-9 .+_-]*)$", low)
    if not m:
        m = re.match(
            r"^(?P<target>[a-z0-9][a-z0-9 .+_-]*?)\s+"
            r"(?:kholo|khol\s+do|khol\s+doge|khol\s+dijiye|"
            r"khol\s+sakoge|khol\s+sakte\s+ho|khol\s+sakti\s+ho|open\s+karo|start\s+karo)$",
            low)
    if not m:
        return None
    target = _clean_open_part(m.group("target").strip())
    parts = [_clean_open_part(t) for t in re.split(
        r"\s*,\s*(?:and\s+|aur\s+)?|\s+(?:and|aur)\s+", target)
        if t.strip()]
    if len(parts) > 1:
        # A verb-first or container part ("close spotify",
        # "spotify band karo", "chrome mein youtube") is a
        # compound clause for the planner, never an app name.
        if any(t.split()[0] in _MULTI_OPEN_VERBS
               or re.search(r"\b(?:mein|me|pe|par|in)\b", t)
               or t.endswith(("band karo", "close karo"))
               for t in parts if t.split()):
            return None
        apps = [_resolve_open_app(t) for t in parts]
        _pref = _preferred_file_manager(preferred_apps)
        if _pref:
            apps = [_pref if a == "explorer" else a
                    for a in apps]
        if all(apps) and all(len(a.split()) <= 3 for a in apps):
            seen, uniq = set(), []
            for a in apps:
                if a not in seen:
                    seen.add(a)
                    uniq.append(a)
            return DesktopPlan(
                "open_apps", "system_control",
                [_open_step(a) for a in uniq], {"apps": uniq})
        return None     # a part is a site/profile phrase: planner
    # Known folder: "open downloads", "open downloads folder".
    folder_key = re.sub(r"\s+(?:folder|directory)$", "", target)
    if folder_key in KNOWN_FOLDERS:
        return DesktopPlan(
            "open_folder", "files",
            [RoutineStep("open", folder_key,
                         expect=display_name(folder_key))],
            {"folder": folder_key})
    # A typo of a known site resolves to that site (same URL
    # step the fast path emits for the exact name), never to a
    # shell guess at the misspelling.
    _site_urls = _SITE_URLS
    corrected = near_miss_app(target, extra=_SITE_NAMES)
    if corrected in _site_urls:
        url, expect, toggle = _site_urls[corrected]
        return DesktopPlan(
            f"open_{corrected}", toggle,
            [RoutineStep("open", url, expect=expect)],
            {"app": corrected, "url": url})
    if re.search(r"\b(?:mein|me|pe|par)\b", target):
        return None     # container phrase: planner, not an app
    app = _resolve_open_app(target)
    if not app:
        return None
    # A bare domain is a site visit, handled elsewhere.
    if " " not in target and "." in target \
            and not target.endswith("++"):
        return None
    # Long unknown phrases are probably not an app name; let the
    # planner deal with them instead of launching a guess.  Known
    # multi-word apps (file explorer, task manager, visual studio
    # code) are canonicalised above.
    if len(app.split()) > 3:
        return None
    # Explicit Explorer/file-manager name resolves to the
    # profile's preferred file manager when one is set (the
    # surface redirect is the backstop, the plan itself must
    # not claim literal Explorer).  No preference = Explorer.
    _pref = _preferred_file_manager(preferred_apps)
    if app == "explorer" and _pref:
        return DesktopPlan(
            "open_app", "files", [_open_step(_pref)],
            {"app": _pref, "requested": "explorer",
             "file_manager": _pref})
    toggle = "browser" if app in _BROWSER_APPS else \
        "files" if app == "explorer" else "system_control"
    return DesktopPlan("open_app", toggle, [_open_step(app)],
                       {"app": app})


# ------------------------------------------------------------- simple
def _match_simple(raw: str, low: str) -> Optional[DesktopPlan]:
    if re.match(r"^(?:take\s+(?:a\s+)?)?screenshot$", low):
        return DesktopPlan(
            "screenshot", "system_control",
            [RoutineStep("screenshot")], {})
    if re.match(r"^lock(?:\s+the)?\s+(?:laptop|computer|screen|pc)$",
                low):
        return DesktopPlan(
            "lock_screen", "system_control",
            [RoutineStep("key", "win+l")], {})
    if re.match(r"^(?:screen|pc|laptop|computer)\s+lock\s+"
                r"(?:karo|kar\s+do)$", low) or re.match(
            r"^lock\s+(?:karo|kar\s+do)$", low):
        return DesktopPlan(
            "lock_screen", "system_control",
            [RoutineStep("key", "win+l")], {})
    if re.match(r"^(?:show|go to)\s+(?:the\s+)?desktop$", low) \
            or re.match(r"^desktop\s+(?:dikhao|show\s+karo)$",
                        low):
        return DesktopPlan(
            "show_desktop", "system_control",
            [RoutineStep("key", "win+d")], {})
    if re.match(r"^(?:close|minimise|minimize|maximise|maximize)"
                r"(?:\s+the)?\s+(?:window|app|application)$", low):
        action = low.split()[0]
        key = {"close": "alt+f4", "minimise": "win+down",
               "minimize": "win+down", "maximise": "win+up",
               "maximize": "win+up"}[action]
        return DesktopPlan(
            "window_control", "system_control",
            [RoutineStep("key", key)], {"action": action})
    return None
