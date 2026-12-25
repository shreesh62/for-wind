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
    is_generic_role_target, known_display_name, near_miss_app,
    preferred_file_manager)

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
    # A recency description ("recent file", "latest
    # download") names no app and no file identity; which
    # file it is needs a listing/read-back, not a launch of
    # an app named the description (crazy75).
    if re.fullmatch(
            r"(?:the\s+)?(?:recent|latest|newest|last|"
            r"downloaded)\s+(?:file|download|document|photo|"
            r"image|video|folder)", part.lower()):
        return None
    # An unknown multi-word phrase carrying an action verb is
    # a compound command the planner must decompose (or leave
    # honestly unplanned), never an app named the whole tail:
    # "notepad write hello", "chrome then youtube",
    # "report.pdf download karke", "downloaded file".
    if " " in part and set(part.lower().split()) & {
            "write", "play", "then", "download", "downloaded",
            "install", "print", "scan", "paste", "copy", "cut",
            "undo", "redo", "share", "send", "search", "save",
            "screenshot", "compare", "snap", "likho", "liha",
            "chalao", "kholo", "ughda", "karke", "side"}:
        return None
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
    # One validated identity everywhere (files25): the local
    # copy accepted "RustyFiles.exe" (identity never matches a
    # window), "explorer.exe" as a preference, and path-shaped
    # values canonicalised into spawnable app names.
    pref = preferred_file_manager(preferred_apps)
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
            # "play X and stop after 30 minutes" / "play
            # music for 30 minutes then stop": the stop is
            # a sleep timer, not a negation (crazy108).
            _compound = _match_media_compound(raw, low)
            if _compound is not None:
                return _compound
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
    # A deferred play ("play X by Y later / tomorrow / at
    # 9 pm / baad me chalao") schedules, it never plays
    # now, and the deferral words are never part of the
    # artist identity (crazy108).  Compound tails (volume /
    # device / timer / like / repeat) are exact extra
    # steps, never artist words either.
    if _is_deferred_play(raw, low):
        return None
    if _play_tail_veto(raw, low):
        return None
    plan = (_match_chrome_profile(
                raw, low, primary_chrome_directory)
            or _match_capcut(raw, low)
            or _match_paint(raw, low)
            or _match_media_compound(raw, low)
            or _match_spotify_play(raw, low)
            or _match_media(raw, low)
            or _match_volume(raw, low)
            or _match_form(raw, low)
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
    "teri", "hamara", "apna", "suno", "dekho"}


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


def _is_deferred_play(raw: str, low: str) -> bool:
    """Play-later shapes: the schedule lane owns these, so
    no deterministic plan may play them now (crazy108).
    A compound stop-after timer is not a deferral."""
    if re.search(r"\band\s+(?:stop|pause)\s+after\s+\d+\s+"
                 r"minutes?$", low):
        return False
    # "play X by Y after this song" is queue-next, an
    # exact compound step, not a schedule (crazy130).
    if re.match(r"^play\s+.+\s+by\s+.+\s+after\s+this\s+"
                r"(?:song|track|gaana|episode)$", low):
        return False
    return bool(
        re.match(r"^play\s+.+\s+by\s+.+\s+(?:later|tomorrow|"
                 r"tonight|twice|but\s+not\s+now|not\s+now|"
                 r"at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?|"
                 r"after\s+.+)$", low)
        or re.match(r"^.+\s+by\s+.+\s+baad\s+(?:me|mein)\s+"
                    r"(?:chalao|bajao|lagao)$", low)
        or re.match(r"^(?:kal|tomorrow)\s+.+\s+by\s+.+\s+"
                    r"(?:chalao|bajao|lagao)$", low))


def _play_tail_veto(raw: str, low: str) -> bool:
    """Play tails no step can express (crazy130): an
    exception naming what NOT to play, a deferral, a
    repeat count, an unquantified manner, or a gated
    messaging tail.  Swallowing any of these into the
    artist identity plays the wrong thing now; honest
    no-plan leaves them to the general lane."""
    if not re.match(r"^play\s+.+\s+by\s+.+", low):
        return False
    if re.search(
            r"(?:\s+but\s+not|,\s*not|\s+except|"
            r"\s+in\s+\d+\s+minutes?|"
            r"\s+twice(?:\s+in\s+a\s+row)?|\s+quietly|"
            r"\s+loudly)\b.*$", low):
        return True
    if re.search(r"\s+(?:and|aur)\s+(?:message|send|text|"
                 r"call|whatsapp|dm)\b.*$", low):
        return True
    m = re.search(r"\s+at\s+(\d+(?:\.\d+)?)x\s+speed$", low)
    if m and not 0.25 <= float(m.group(1)) <= 4.0:
        return True
    m = re.search(r"\s+and\s+open\s+([a-z]+)$", low)
    if m:
        app = canonical_app_name(m.group(1))
        if not app or app in _NOT_APPS:
            return True
    return False


def _match_media_compound(raw: str, low: str
                          ) -> Optional[DesktopPlan]:
    """Compound media commands (crazy108): play + exact
    volume / cast device / repeat / like / sleep timer.
    Each tail is its own verified step; contradictory or
    gated tails (pause + message) plan nothing here."""
    m = re.match(
        r"^play\s+(?:the\s+)?(?:music|song|gaana|track)\s+"
        r"for\s+(?P<n>[0-9]+)\s+minutes?\s+(?:then|and\s+then)"
        r"\s+stop$", low)
    if m and 1 <= int(m.group("n")) <= 720:
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("play", expect="playing"),
             _media_step("sleep_timer", text=m.group("n"),
                         expect="sleep timer")],
            {"action": "play_sleep_timer",
             "value": m.group("n")})
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+(?:and|aur)\s+"
        r"(?:set\s+)?volume\s+(?:to\s+)?(?P<n>[0-9]{1,3})"
        r"\s*(?:%|percent)?(?:\s+karo)?$", raw,
        re.IGNORECASE) or re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+at\s+volume\s+"
        r"(?P<n>[0-9]{1,3})\s*(?:%|percent)?$", raw,
        re.IGNORECASE)
    if m:
        if int(m.group("n")) > 100:
            return None
        plan = _spotify_plan(m.group("q").strip(" \"'"))
        return DesktopPlan(
            plan.routine, plan.toggle,
            list(plan.steps) + [RoutineStep(
                "volume", "set", text=m.group("n"),
                expect="volume")],
            {**plan.args, "volume": m.group("n")})
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+(?:and|aur)\s+"
        r"(?:stop|pause)\s+after\s+(?P<n>[0-9]+)\s+minutes?$",
        raw, re.IGNORECASE)
    if m and 1 <= int(m.group("n")) <= 720:
        plan = _spotify_plan(m.group("q").strip(" \"'"))
        return DesktopPlan(
            plan.routine, plan.toggle,
            list(plan.steps) + [_media_step(
                "sleep_timer", text=m.group("n"),
                expect="sleep timer")],
            {**plan.args, "sleep_timer": m.group("n")})
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+on\s+repeat$",
        raw, re.IGNORECASE)
    if m:
        plan = _spotify_plan(m.group("q").strip(" \"'"))
        return DesktopPlan(
            plan.routine, plan.toggle,
            list(plan.steps) + [_media_step(
                "loop_one", expect="repeat one")],
            {**plan.args, "loop": "one"})
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+(?:and\s+like\s+it|"
        r"aur\s+like\s+karo)$", raw, re.IGNORECASE)
    if m:
        plan = _spotify_plan(m.group("q").strip(" \"'"))
        return DesktopPlan(
            plan.routine, plan.toggle,
            list(plan.steps) + [_media_step(
                "like", expect="like")],
            {**plan.args, "like": True})
    # Round-6 tails (crazy130): shuffle / loop / speed /
    # queue-add / after-this-song / open-app are exact
    # extra steps, never artist words.
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+after\s+this\s+"
        r"(?:song|track|gaana|episode)$", raw, re.IGNORECASE)
    if m:
        query = m.group("q").strip(" \"'")
        title, artist = _split_track(query)
        search = f"{title} by {artist}" if artist else title
        return DesktopPlan(
            "media_control", "system_control",
            [_open_step("spotify"),
             _media_step("queue_next", text=search,
                         expect="up next")],
            {"app": "spotify", "query": search,
             "action": "queue_next"})
    for pattern, action, expect in (
            (r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+"
             r"(?:on\s+shuffle|shuffled)$",
             "shuffle_on", "shuffle on"),
            (r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+on\s+loop$",
             "loop_one", "repeat one")):
        m = re.match(pattern, raw, re.IGNORECASE)
        if m:
            plan = _spotify_plan(m.group("q").strip(" \"'"))
            return DesktopPlan(
                plan.routine, plan.toggle,
                list(plan.steps) + [_media_step(
                    action, expect=expect)],
                {**plan.args, action: True})
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+at\s+"
        r"(?:speed\s+)?(?P<r>[0-9]+(?:\.[0-9]+)?)x"
        r"(?:\s+speed)?$", raw, re.IGNORECASE)
    if m and 0.25 <= float(m.group("r")) <= 4.0:
        plan = _spotify_plan(m.group("q").strip(" \"'"))
        rate = "%g" % float(m.group("r"))
        return DesktopPlan(
            plan.routine, plan.toggle,
            list(plan.steps) + [_media_step(
                "set_speed", text=rate,
                expect=f"speed {rate}x")],
            {**plan.args, "speed": rate})
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+(?:and|aur)\s+"
        r"(?:add\s+(?:it|this)\s+to\s+(?:the\s+)?queue|"
        r"queue\s+(?:it|this))$", raw, re.IGNORECASE)
    if m:
        plan = _spotify_plan(m.group("q").strip(" \"'"))
        return DesktopPlan(
            plan.routine, plan.toggle,
            list(plan.steps) + [_media_step(
                "queue_add", text=plan.args["query"],
                expect="queue")],
            {**plan.args, "queue_add": True})
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+(?:and|aur)\s+"
        r"open\s+(?P<app>[a-z]+)$", raw, re.IGNORECASE)
    if m:
        app = canonical_app_name(m.group("app").lower())
        if app and app not in _NOT_APPS:
            plan = _spotify_plan(m.group("q").strip(" \"'"))
            return DesktopPlan(
                plan.routine, plan.toggle,
                list(plan.steps) + [_open_step(app)],
                {**plan.args, "open": app})
        return None
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+on\s+(?P<dev>.+)$",
        raw, re.IGNORECASE)
    if m:
        device = m.group("dev").strip(" \"'")
        if device.lower() in ("spotify", "youtube"):
            return None  # app context, spotify lane owns it
        if re.search(r"\b(?:speaker|headphones?|tv|"
                     r"chromecast|soundbar|echo|homepod|"
                     r"earbuds?)\b", device, re.IGNORECASE) \
                or (len(device.split()) >= 2 and all(
                    w[:1].isupper() for w in device.split())):
            plan = _spotify_plan(m.group("q").strip(" \"'"))
            return DesktopPlan(
                plan.routine, plan.toggle,
                list(plan.steps) + [_media_step(
                    "cast_to", text=device,
                    expect="casting")],
                {**plan.args, "cast_to": device})
    return None


def _match_media(raw: str, low: str) -> Optional[DesktopPlan]:
    # Playback-state shapes (crazy57): speed, loop-one vs
    # loop-all, shuffle, download-for-offline and chapter
    # steps are state changes on the current item, verified
    # by read-back of that state -- never a search for a song
    # named "1.5x", never a one-off restart for loop-one, and
    # never a generic next for a chapter step.  Anchored
    # shapes only; a bare "loop karo" (one or all?) and a
    # named chapter ("chapter 12 chalao") stay unplanned for
    # the general lane rather than guessing the state.
    def _state_plan(action, text="", expect=""):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step(action, text=text, expect=expect)],
            {"action": action,
             **({"value": text} if text else {})})

    # Media round 6 (crazy130): skip-ad, playlist play,
    # shuffle-queue, queue move-to-bottom, Hinglish named
    # queue-add, named like/unlike, watch-later remove,
    # language-first subtitle/audio, hour sleep timers,
    # show-first episode, chapter play, play-from and
    # device-switch shapes.  Anchored only; an unnamed
    # playlist/language/device stays unplanned.
    if re.match(r"^(?:skip\s+(?:this\s+)?(?:ad|ads|"
                r"advertisement|advertisements)|"
                r"(?:ye|yeh|is|iss)\s+ad\s+skip\s+"
                r"(?:karo|kar\s+do)|ad\s+skip\s+"
                r"(?:karo|kar\s+do))$", low):
        return _state_plan("skip_ad", expect="ad skipped")
    _m6 = re.match(
        r"^(?:shuffle\s+play|play)\s+playlist\s+(?P<x>.+?)"
        r"(?P<sh>\s+(?:shuffled|on\s+shuffle))?$", raw,
        re.IGNORECASE) or re.match(
        r"^shuffle\s+playlist\s+(?P<x>.+)$", raw,
        re.IGNORECASE) or re.match(
        r"^(?P<x>.+?)\s+playlist\s+(?P<sh>shuffle\s+)?"
        r"(?:chalao|bajao|lagao|play\s+karo)$", raw,
        re.IGNORECASE) or re.match(
        r"^play\s+(?P<x>.+?)\s+playlist"
        r"(?P<sh>\s+(?:shuffled|on\s+shuffle))?$", raw,
        re.IGNORECASE)
    if _m6:
        _name = _m6.group("x").strip(" \"'")
        if _name and _name.lower() not in (
                "the", "a", "my", "this"):
            _steps = [_media_step(
                "playlist_play", text=_name,
                expect="playlist playing")]
            if _m6.groupdict().get("sh") or \
                    low.startswith("shuffle"):
                _steps.append(_media_step(
                    "shuffle_on", expect="shuffle on"))
            return DesktopPlan(
                "media_control", "system_control", _steps,
                {"action": "playlist_play", "value": _name})
    if re.match(r"^(?:shuffle\s+(?:the\s+)?queue|queue\s+"
                r"shuffle\s+(?:karo|kar\s+do))$", low):
        return _state_plan("shuffle_on", expect="shuffle on")
    _m6 = re.match(
        r"^move\s+(?P<q>.+?)\s+to\s+(?:the\s+)?bottom\s+"
        r"of\s+(?:the\s+)?queue$", raw, re.IGNORECASE)
    if _m6:
        return _state_plan(
            "queue_move_bottom",
            _m6.group("q").strip(" \"'"),
            expect="queue order")
    _m6 = re.match(
        r"^queue\s+(?:me|mein)\s+(?P<q>.+?)\s+add\s+"
        r"(?:karo|kar\s+do)$", raw, re.IGNORECASE) or \
        re.match(
            r"^(?P<q>.+?)\s+ko\s+queue\s+(?:me|mein)\s+"
            r"(?:daalo|dalo|add\s+karo|lagao)$", raw,
            re.IGNORECASE)
    if _m6:
        return _state_plan(
            "queue_add", _m6.group("q").strip(" \"'"),
            expect="queue")
    if re.match(r"^(?:unlike\s+(?:this|the)\s+"
                r"(?:song|track|gaana|video)|remove\s+like\s+"
                r"from\s+(?:this|the)\s+(?:song|track|gaana))$",
                low):
        return _state_plan("unlike", expect="not liked")
    _m6 = re.match(
        r"^(?:like\s+(?P<q>.+?\s+by\s+.+)|add\s+"
        r"(?P<r>.+?)\s+to\s+liked\s+songs)$", raw,
        re.IGNORECASE)
    if _m6:
        return _state_plan(
            "like",
            (_m6.group("q") or _m6.group("r")).strip(" \"'"),
            expect="liked")
    _this6 = (r"(?:this|the|ye|yeh|is|iss)\s+"
              r"(?:gaana|gana|song|track|music|video|episode)")
    _m6 = re.match(
        rf"^remove\s+{_this6}\s+from\s+watch\s+later$",
        low) or re.match(
        r"^watch\s+later\s+(?:se|mein\s+se)\s+"
        rf"(?:{_this6}\s+)?(?:hatao|nikalo)$", low)
    if _m6:
        return _state_plan("watch_later_remove",
                           expect="watch later")
    _m6 = re.match(
        r"^remove\s+(?P<q>.+?)\s+from\s+watch\s+later$",
        raw, re.IGNORECASE)
    if _m6:
        return _state_plan(
            "watch_later_remove",
            _m6.group("q").strip(" \"'"),
            expect="watch later")
    _m6 = re.match(
        r"^(?P<x>[A-Za-z]+(?:\s+[A-Za-z]+)?)\s+"
        r"(?:subtitles|captions)\s+(?:lagao|karo|kar\s+do)$",
        raw) or re.match(
        r"^(?:subtitles|captions)\s+(?P<x>[A-Za-z]+"
        r"(?:\s+[A-Za-z]+)?)\s+(?:karo|kar\s+do|lagao)$",
        raw)
    if _m6:
        _name = " ".join(_m6.group("x").split())
        if _name.lower() not in ("on", "off", "band") and \
                not _name.lower().endswith((" me", " mein")):
            return _state_plan("subtitles_language", _name,
                               expect="subtitles")
    _m6 = re.match(
        r"^(?P<x>[A-Za-z]+(?:\s+[A-Za-z]+)?)\s+audio\s+"
        r"(?:lagao|karo|kar\s+do)$", raw) or re.match(
        r"^audio\s+(?P<x>[A-Za-z]+(?:\s+[A-Za-z]+)?)\s+"
        r"(?:me|mein)\s+(?:sunao|karo|kar\s+do|lagao)$",
        raw)
    if _m6:
        _name = " ".join(_m6.group("x").split())
        if _name.lower() not in (
                "track", "language", "original"):
            return _state_plan("audio_track", _name,
                               expect="audio track")
    _m6 = re.match(
        r"^(?:set\s+)?sleep\s+timer\s+(?:for\s+)?"
        r"(?P<n>[0-9]+(?:\.[0-9]+)?)\s+hours?"
        r"(?:\s+(?:lagao|karo|kar\s+do))?$", low) or \
        re.match(
            r"^(?P<n>[0-9]+)\s+ghante?\s+baad\s+"
            r"(?:gaana|song|music)\s+(?:band|stop)\s+"
            r"(?:karo|kar\s+do)$", low) or re.match(
            r"^(?:stop|pause)(?:\s+(?:the\s+)?(?:music|"
            r"song|gaana))?\s+after\s+(?P<n>[0-9]+)\s+"
            r"hours?$", low)
    if _m6:
        _mins = int(round(float(_m6.group("n")) * 60))
        if not 1 <= _mins <= 720:
            return None
        return _state_plan("sleep_timer", str(_mins),
                           expect="sleep timer")
    _m6 = re.match(
        r"^(?:play\s+)?season\s+(?P<s>[0-9]{1,2})\s+"
        r"episode\s+(?P<e>[0-9]{1,3})\s+of\s+(?P<show>.+)$",
        raw, re.IGNORECASE) or re.match(
        r"^(?:play\s+)?episode\s+(?P<e>[0-9]{1,3})\s+of\s+"
        r"season\s+(?P<s>[0-9]{1,2})"
        r"(?:\s+of\s+(?P<show>.+))?$", raw,
        re.IGNORECASE) or re.match(
        r"^(?P<show>.+?)\s+season\s+(?P<s>[0-9]{1,2})\s+"
        r"episode\s+(?P<e>[0-9]{1,3})"
        r"(?:\s+(?:chalao|lagao|karo))?$", raw,
        re.IGNORECASE)
    if _m6:
        _code = "S%02dE%02d" % (int(_m6.group("s")),
                                int(_m6.group("e")))
        _show = (_m6.groupdict().get("show") or "").strip(
            " \"'")
        if not _show.lower().startswith(
                ("go to", "play ", "chalao")):
            return _state_plan(
                "episode_to",
                _code + (f"|{_show}" if _show else ""),
                expect="episode")
    _m6 = re.match(
        r"^(?:play\s+chapter|chapter)\s+(?P<n>[0-9]+)"
        r"(?:\s+(?:chalao|lagao|sunao))?$", low)
    if _m6 and low.startswith(("play chapter", "chapter")) \
            and ("chalao" in low or "lagao" in low
                 or "sunao" in low
                 or low.startswith("play chapter")):
        if int(_m6.group("n")) < 1:
            return None
        return _state_plan("chapter_to", _m6.group("n"),
                           expect="chapter")
    _m6 = re.match(
        r"^(?:play|resume|continue)\s+from\s+"
        r"(?:(?P<h>[0-9]{1,2}):(?P<hm>[0-9]{2})"
        r"|(?P<m>[0-9]{1,3})):(?P<s>[0-9]{2})$", low)
    if _m6:
        _g = _m6.groupdict()
        _minutes = int(_g["h"]) * 60 + int(_g["hm"]) \
            if _g.get("h") else int(_g["m"])
        _secs = _minutes * 60 + int(_g["s"])
        if int(_g["s"]) > 59 or _secs > 36000:
            return None
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_to", text=str(_secs),
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "play_from", "seconds": _secs})
    if re.match(r"^restart\s+(?:the\s+|this\s+)?episode$",
                low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_to", text="0",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart_episode"})
    if re.match(r"^(?:disconnect\s+cast|cast\s+disconnect"
                r"\s*(?:karo|kar\s+do)?)$", low):
        return _state_plan("cast_stop", expect="cast_stop")
    _dev6 = (r"(?:headphones?|earbuds?|speaker|soundbar|"
             r"tv|chromecast|bluetooth\s+\w+|"
             r"\w+\s+(?:speaker|headphones?|tv))")
    _m6 = re.match(
        rf"^switch\s+(?:audio\s+)?to\s+(?P<x>{_dev6})$",
        raw, re.IGNORECASE) or re.match(
        rf"^(?P<x>{_dev6})\s+(?:par|pe)\s+"
        rf"(?:sunao|chalao|bajao)$", raw, re.IGNORECASE)
    if _m6:
        return _state_plan(
            "audio_output",
            _m6.group("x").strip(" \"'"),
            expect="audio output")
    _m6 = re.match(
        r"^add\s+(?:this\s+|it\s+)?to\s+(?:the\s+)?"
        r"playlist\s+(?P<x>.+)$", raw, re.IGNORECASE) or \
        re.match(
            r"^save\s+(?:this\s+|it\s+)?to\s+(?P<x>.+?)\s+"
            r"playlist$", raw, re.IGNORECASE)
    if _m6:
        return _state_plan(
            "playlist_add", _m6.group("x").strip(" \"'"),
            expect="playlist")

    # Media round 5 (crazy108): queue remove/clear/move,
    # playlist remove, audio-track language, percent seek,
    # fullscreen, quality, skip segment, watch-later,
    # sleep timer and exact episode shapes.  Anchored only;
    # an unnamed identity/language/rung/duration stays
    # unplanned rather than guessing.
    _this5 = (r"(?:this|the|ye|yeh|is|iss)\s+"
              r"(?:gaana|gana|song|track|music|video|episode)")
    _m5 = re.match(
        r"^remove\s+(?P<q>.+?)\s+from\s+(?:the\s+)?queue$",
        raw, re.IGNORECASE)
    if _m5:
        _query = _m5.group("q").strip(" \"'")
        if re.fullmatch(_this5, _query, re.IGNORECASE):
            _query = ""
        return _state_plan("queue_remove", _query,
                           expect="queue")
    if re.match(rf"^(?:{_this5}\s+queue\s+(?:se|mein\s+se)\s+"
                rf"(?:hatao|nikalo)|queue\s+se\s+{_this5}\s+"
                rf"(?:hatao|nikalo))$", low):
        return _state_plan("queue_remove", expect="queue")
    if re.match(r"^(?:clear\s+(?:the\s+|my\s+)?queue|queue\s+"
                r"(?:clear|khali|khaali)\s+(?:karo|kar\s+do))$",
                low):
        return _state_plan("queue_clear", expect="queue")
    _m5 = re.match(
        r"^move\s+(?P<q>.+?)\s+to\s+(?:the\s+)?top\s+of\s+"
        r"(?:the\s+)?queue$", raw, re.IGNORECASE) or re.match(
        r"^queue\s+(?:me|mein)\s+(?P<q>.+?)\s+ko\s+pehle\s+"
        r"(?:lagao|rakho)$", raw, re.IGNORECASE)
    if _m5:
        return _state_plan(
            "queue_move_top", _m5.group("q").strip(" \"'"),
            expect="queue order")
    _m5 = re.match(
        rf"^remove\s+{_this5}\s+from\s+(?:the\s+)?playlist\s+"
        r"(?P<x>.+)$", raw, re.IGNORECASE)
    if _m5:
        return _state_plan(
            "playlist_remove", _m5.group("x").strip(" \"'"),
            expect="playlist")
    _m5 = re.match(
        r"^(?P<x>.+?)\s+playlist\s+(?:se|mein\s+se)\s+"
        rf"(?:{_this5}\s+)?(?:hatao|nikalo)$", raw,
        re.IGNORECASE)
    if _m5:
        return _state_plan(
            "playlist_remove", _m5.group("x").strip(" \"'"),
            expect="playlist")
    _m5 = re.match(
        r"^remove\s+(?P<q>.+?)\s+from\s+(?:the\s+)?playlist"
        r"\s+(?P<x>.+)$", raw, re.IGNORECASE)
    if _m5:
        return _state_plan(
            "playlist_remove",
            _m5.group("x").strip(" \"'") + "|"
            + _m5.group("q").strip(" \"'"),
            expect="playlist")
    _m5 = re.match(
        r"^(?:set\s+)?audio\s+(?:track|language)\s+"
        r"(?:to\s+)?(?P<x>[A-Za-z][A-Za-z \-]*?"
        r"(?:\s*\([A-Za-z \-]+\))?)(?:\s+(?:karo|kar\s+do))?$",
        raw) or re.match(
        r"^audio\s+(?:track\s+)?(?P<x>[A-Za-z]+"
        r"(?:\s+[A-Za-z]+)?)\s+(?:me|mein)\s+"
        r"(?:karo|kar\s+do|lagao)$", raw)
    if _m5:
        _name = " ".join(_m5.group("x").split())
        if _name.lower() not in ("track", "language", "karo"):
            return _state_plan("audio_track", _name,
                               expect="audio track")
    if re.match(r"^original\s+audio\s+(?:karo|kar\s+do|"
                r"lagao)$", low):
        return _state_plan("audio_track", "Original",
                           expect="audio track")
    _m5 = re.match(
        r"^(?:seek|go)\s+to\s+(?P<n>[0-9]{1,3})\s*"
        r"(?:%|percent)$", low) or re.match(
        r"^(?:video|gaana|song|music|track)\s+"
        r"(?P<n>[0-9]{1,3})\s*(?:%|percent)\s+(?:par|pe)\s+"
        r"(?:le\s+jao|chalao|karo)$", low)
    if _m5:
        if int(_m5.group("n")) > 100:
            return None  # past the end is not a position
        return _state_plan("seek_percent", _m5.group("n"),
                           expect="position")
    if re.match(r"^(?:skip|go)\s+to\s+(?:the\s+)?"
                r"(?:halfway|middle)(?:\s+of\s+(?:the\s+)?"
                r"(?:song|track|video|gaana))?$", low):
        return _state_plan("seek_percent", "50",
                           expect="position")
    for _pattern, _action in (
            (r"^(?:turn\s+)?full[-\s]?screen\s+(?:on|chalu)\s*"
             r"(?:karo|kar\s+do)?$|^full[-\s]?screen\s+"
             r"(?:karo|kar\s+do)$|^(?:open|go)\s+"
             r"full[-\s]?screen$", "fullscreen_on"),
            (r"^(?:turn\s+)?full[-\s]?screen\s+(?:off|band)\s*"
             r"(?:karo|kar\s+do)?$|^exit\s+full[-\s]?screen$|"
             r"^close\s+full[-\s]?screen$",
             "fullscreen_off")):
        if re.match(_pattern, low):
            return _state_plan(_action, expect="fullscreen")
    _m5 = re.match(
        r"^(?:set\s+)?(?:video\s+)?quality\s+(?:to\s+)?"
        r"(?P<x>144p|240p|360p|480p|720p|1080p|1440p|"
        r"2160p|4k|auto)(?:\s+(?:karo|kar\s+do))?$", low)
    if _m5:
        return _state_plan("quality_set", _m5.group("x"),
                           expect="quality")
    _m5 = re.match(
        r"^(?:skip\s+(?P<x>intro|recap|credits|outro)|"
        r"(?P<y>intro|recap|credits|outro)\s+skip\s+"
        r"(?:karo|kar\s+do))(?:\s+of\s+(?:this|the)\s+"
        r"(?:episode|video|song))?$", low)
    if _m5:
        return _state_plan(
            "skip_segment",
            _m5.group("x") or _m5.group("y"),
            expect="skipped")
    _m5 = re.match(
        r"^add\s+(?P<q>.+?)\s+to\s+watch\s+later$", raw,
        re.IGNORECASE)
    if _m5:
        _query = _m5.group("q").strip(" \"'")
        if re.fullmatch(_this5, _query, re.IGNORECASE):
            _query = ""
        return _state_plan("watch_later_add", _query,
                           expect="watch later")
    if re.match(rf"^(?:watch\s+later\s+(?:me|mein)\s+add\s+"
                rf"(?:karo|kar\s+do)|save\s+{_this5}\s+for\s+"
                rf"later)$", low):
        return _state_plan("watch_later_add",
                           expect="watch later")
    if re.match(r"^(?:sleep\s+timer\s+(?:off|band)\s*"
                r"(?:karo|kar\s+do)?|cancel\s+(?:the\s+)?"
                r"sleep\s+timer)$", low):
        return _state_plan("sleep_timer_off",
                           expect="sleep timer")
    if re.match(r"^(?:stop|pause)\s+after\s+this\s+"
                r"(?:song|track|episode|gaana)$|"
                r"^(?:gaana|song)\s+khatam\s+hone\s+par\s+"
                r"(?:band|stop)\s+(?:karo|kar\s+do)$", low):
        return _state_plan("sleep_timer", "end_of_track",
                           expect="sleep timer")
    _m5 = re.match(
        r"^(?:set\s+)?sleep\s+timer\s+(?:for\s+)?"
        r"(?P<n>[0-9]+)\s+minutes?(?:\s+(?:lagao|karo|"
        r"kar\s+do|set\s+karo))?$", low) or re.match(
        r"^(?:stop|pause)(?:\s+(?:the\s+)?(?:music|song|"
        r"gaana|track|playback))?\s+after\s+(?P<n>[0-9]+)\s+"
        r"minutes?$", low) or re.match(
        r"^(?P<n>[0-9]+)\s+minutes?\s+baad\s+(?:gaana|song|"
        r"music)\s+(?:band|stop)\s+(?:karo|kar\s+do)$", low)
    if _m5:
        if not 1 <= int(_m5.group("n")) <= 720:
            return None
        return _state_plan("sleep_timer", _m5.group("n"),
                           expect="sleep timer")
    if re.match(r"^(?:play\s+)?(?:next|agla)\s+episode"
                r"(?:\s+(?:chalao|lagao|karo))?$", low):
        return _state_plan("episode_next", expect="episode")
    if re.match(r"^(?:play\s+)?(?:previous|prev|pichla)\s+"
                r"episode(?:\s+(?:chalao|lagao|karo))?$", low):
        return _state_plan("episode_previous",
                           expect="episode")
    _m5 = re.match(
        r"^(?:go\s+to\s+|play\s+)?season\s+(?P<s>[0-9]{1,2})"
        r"\s+episode\s+(?P<e>[0-9]{1,3})"
        r"(?:\s+(?:chalao|lagao|karo))?$", low) or re.match(
        r"^(?:go\s+to\s+)?s(?P<s>[0-9]{1,2})e(?P<e>[0-9]{1,3})"
        r"(?:\s+(?:chalao|lagao|karo))?$", low)
    if _m5:
        return _state_plan(
            "episode_to",
            "S%02dE%02d" % (int(_m5.group("s")),
                            int(_m5.group("e"))),
            expect="episode")
    _m5 = re.match(
        r"^play\s+(?P<show>.+?)\s+s(?P<s>[0-9]{1,2})"
        r"e(?P<e>[0-9]{1,3})$", raw, re.IGNORECASE)
    if _m5:
        return _state_plan(
            "episode_to",
            "S%02dE%02d|%s" % (
                int(_m5.group("s")), int(_m5.group("e")),
                _m5.group("show").strip(" \"'")),
            expect="episode")

    # Media round 4 (crazy82): queue/up-next, autoplay,
    # crossfade/gapless, lyrics/karaoke, subtitles, audio
    # output, cast, miniplayer/PiP, like/dislike/save,
    # playlist create/add, resume-position, live-edge,
    # premiere notify and exact-chapter shapes.  Anchored
    # only; an unnamed device/language/playlist/chapter
    # stays unplanned rather than guessing the identity.
    _this = (r"(?:this|the|ye|yeh|is|iss)\s+"
             r"(?:gaana|gana|song|track|music|video|episode)")
    _q = re.match(r"^add\s+(?P<q>.+?)\s+to\s+(?:the\s+)?"
                  r"queue$", raw, re.IGNORECASE) or re.match(
        r"^play\s+(?P<q>.+?)\s+next$", raw, re.IGNORECASE)
    if _q and _q.group("q").strip().lower() not in (
            "next", "the next", "agla"):
        _query = _q.group("q").strip(" \"'")
        _action = ("queue_next" if low.startswith("play ")
                   else "queue_add")
        if re.fullmatch(_this, _query, re.IGNORECASE):
            _query = ""
        return _state_plan(_action, _query, expect="queue")
    if re.match(rf"^(?:queue\s+{_this}|{_this}\s+queue\s+"
                rf"(?:me|mein)\s+(?:add\s+)?(?:karo|kar\s+do)|"
                rf"add\s+this\s+to\s+(?:the\s+)?queue)$", low):
        return _state_plan("queue_add", expect="queue")
    if re.match(rf"^play\s+{_this}\s+next$", low):
        return _state_plan("queue_next", expect="up next")
    if re.match(r"^(?:what(?:'s| is)\s+up\s+next|up\s+next\s+"
                r"kya\s+hai|agla\s+(?:gaana\s+)?kya\s+hai)$",
                low):
        return _state_plan("up_next", expect="up next")
    if re.match(r"^(?:show|open)\s+(?:the\s+)?queue|"
                r"queue\s+(?:dikhao|kholo)$", low):
        return _state_plan("queue_show", expect="queue")
    for _pattern, _action in (
            (r"^(?:turn\s+)?autoplay\s+(?:on|chalu)\s*"
             r"(?:karo|kar\s+do)?$|^autoplay\s+on\s+karo$",
             "autoplay_on"),
            (r"^(?:turn\s+)?autoplay\s+(?:off|band)\s*"
             r"(?:karo|kar\s+do)?$", "autoplay_off"),
            (r"^(?:turn\s+)?crossfade\s+(?:on|chalu)\s*"
             r"(?:karo|kar\s+do)?$", "crossfade_on"),
            (r"^(?:turn\s+)?crossfade\s+(?:off|band)\s*"
             r"(?:karo|kar\s+do)?$", "crossfade_off"),
            (r"^(?:turn\s+)?gapless(?:\s+playback)?\s+"
             r"(?:on|chalu)\s*(?:karo|kar\s+do)?$",
             "gapless_on"),
            (r"^(?:turn\s+)?gapless(?:\s+playback)?\s+"
             r"(?:off|band)\s*(?:karo|kar\s+do)?$",
             "gapless_off"),
            (r"^(?:show|open)\s+(?:the\s+)?lyrics|"
             r"lyrics\s+(?:dikhao|kholo)$", "lyrics_show"),
            (r"^(?:hide|close)\s+(?:the\s+)?lyrics|"
             r"lyrics\s+(?:band|hide)\s+(?:karo|kar\s+do)$",
             "lyrics_hide"),
            (r"^(?:turn\s+)?karaoke(?:\s+mode)?\s+"
             r"(?:on|chalu)\s*(?:karo|kar\s+do)?$",
             "karaoke_on"),
            (r"^(?:turn\s+)?karaoke(?:\s+mode)?\s+"
             r"(?:off|band)\s*(?:karo|kar\s+do)?$",
             "karaoke_off"),
            (r"^(?:turn\s+)?(?:subtitles|captions|cc)\s+"
             r"(?:on|chalu)\s*(?:karo|kar\s+do)?$",
             "subtitles_on"),
            (r"^(?:turn\s+)?(?:subtitles|captions|cc)\s+"
             r"(?:off|band)\s*(?:karo|kar\s+do)?$",
             "subtitles_off"),
            (r"^(?:turn\s+)?miniplayer\s+(?:on|chalu)\s*"
             r"(?:karo|kar\s+do)?$|^(?:open|show)\s+"
             r"(?:the\s+)?miniplayer$", "miniplayer_on"),
            (r"^(?:turn\s+)?miniplayer\s+(?:off|band)\s*"
             r"(?:karo|kar\s+do)?$|^(?:close|hide)\s+"
             r"(?:the\s+)?miniplayer$", "miniplayer_off"),
            (r"^(?:turn\s+)?picture[-\s]in[-\s]picture\s+"
             r"(?:on|chalu)\s*(?:karo|kar\s+do)?$|^pip\s+"
             r"(?:on|chalu)\s*(?:karo|kar\s+do)?$", "pip_on"),
            (r"^(?:turn\s+)?picture[-\s]in[-\s]picture\s+"
             r"(?:off|band)\s*(?:karo|kar\s+do)?$|^pip\s+"
             r"(?:off|band)\s*(?:karo|kar\s+do)?$", "pip_off"),
            (r"^stop\s+casting$|^cast\s+(?:band|off)\s+"
             r"(?:karo|kar\s+do)$|^casting\s+band\s+karo$",
             "cast_stop"),
            (rf"^like\s+{_this}$|^(?:ye|yeh|is|iss)\s+"
             rf"(?:gaana|gana|song|track)\s+like\s+"
             rf"(?:karo|kar\s+do)$", "like"),
            (rf"^dislike\s+{_this}$|^(?:ye|yeh|is|iss)\s+"
             rf"(?:gaana|gana|song|track)\s+dislike\s+"
             rf"(?:karo|kar\s+do)$", "dislike"),
            (rf"^save\s+{_this}\s+to\s+(?:my\s+|the\s+)?"
             rf"library$|^(?:ye|yeh|is|iss)\s+"
             rf"(?:gaana|gana|song|track)\s+library\s+"
             rf"(?:me|mein)\s+save\s+(?:karo|kar\s+do)$",
             "save_library"),
            (r"^resume\s+where\s+i\s+left\s+off$|^continue\s+"
             r"where\s+i\s+left\s+off$|^jahan\s+chhoda\s+tha\s+"
             r"wahan\s+se\s+(?:resume|chalao|continue)\s*"
             r"(?:karo|kar\s+do)?$", "resume_position"),
            (r"^(?:jump|go)\s+to\s+(?:the\s+)?live(?:\s+edge)?$"
             r"|^live(?:\s+edge)?\s+(?:par|pe)\s+jao$",
             "live_edge"),
            (r"^notify\s+me\s+for\s+(?:the\s+)?premiere$|"
             r"^premiere\s+ka\s+reminder\s+lagao$|"
             r"^set\s+(?:a\s+)?reminder\s+for\s+(?:the\s+)?"
             r"premiere$", "premiere_notify")):
        if re.match(_pattern, low):
            return _state_plan(_action, expect=_action)
    _xf = re.match(r"^crossfade\s+(?P<n>[0-9]+(?:\.[0-9]+)?)"
                   r"\s*(?:seconds?|secs?|s)\s*"
                   r"(?:karo|kar\s+do)?$", low)
    if _xf:
        _secs = float(_xf.group("n"))
        if not 1 <= _secs <= 12:
            return None  # no player offers a 60s crossfade
        return _state_plan("crossfade_on", "%g" % _secs,
                           expect="crossfade")
    _lang = re.match(
        r"^(?:set\s+)?(?:subtitles|captions)\s+(?:to\s+)"
        r"(?P<x>[A-Za-z][A-Za-z \-]*"
        r"(?:\s*\([A-Za-z \-]+\))?)$", raw) or re.match(
        r"^(?:subtitles|captions)\s+(?P<x>[A-Za-z]+"
        r"(?:\s+[A-Za-z]+)?)\s+(?:me|mein)\s+"
        r"(?:karo|kar\s+do|lagao)$", raw)
    if _lang:
        _name = " ".join(_lang.group("x").split())
        if _name.lower() not in ("on", "off", "band"):
            return _state_plan("subtitles_language", _name,
                               expect="subtitles")
    _dev = re.match(
        r"^(?:switch\s+)?audio\s+output\s+(?:to\s+)"
        r"(?P<x>.+)$", raw, re.IGNORECASE) or re.match(
        r"^audio\s+output\s+(?P<x>.+?)\s+(?:par|pe)\s+"
        r"(?:karo|kar\s+do|lagao)$", raw, re.IGNORECASE)
    if _dev:
        _name = _dev.group("x").strip(" \"'")
        if _name.lower() not in ("change", "change karo"):
            return _state_plan("audio_output", _name,
                               expect="audio output")
    _cast = re.match(r"^cast\s+(?:to\s+)(?P<x>.+)$", raw,
                     re.IGNORECASE) or re.match(
        r"^(?P<x>.+?)\s+(?:par|pe)\s+cast\s+"
        r"(?:karo|kar\s+do)$", raw, re.IGNORECASE)
    if _cast:
        _name = _cast.group("x").strip(" \"'")
        if _name.lower() not in ("karo", "kar do"):
            return _state_plan("cast_to", _name,
                               expect="casting")
    _pl = re.match(
        rf"^add\s+{_this}\s+to\s+(?:the\s+)?playlist\s+"
        r"(?P<x>.+)$", raw, re.IGNORECASE) or re.match(
        r"^(?P<x>.+?)\s+playlist\s+(?:me|mein)\s+"
        rf"(?:{_this}\s+)?add\s+(?:karo|kar\s+do)$",
        raw, re.IGNORECASE)
    if _pl:
        return _state_plan(
            "playlist_add",
            _pl.group("x").strip(" \"'"), expect="playlist")
    _pl = re.match(
        r"^(?:create|make|banao)\s+(?:a\s+)?playlist\s+"
        r"(?P<x>.+)$", raw, re.IGNORECASE) or re.match(
        r"^(?P<x>.+?)\s+naam\s+ki\s+playlist\s+"
        r"(?:banao|create\s+karo)$", raw, re.IGNORECASE)
    if _pl:
        _name = _pl.group("x").strip(" \"'")
        if _name:
            return _state_plan("playlist_create", _name,
                               expect="playlist")
    _ch = re.match(r"^(?:go\s+to\s+)?chapter\s+(?P<n>[0-9]+)$",
                   low) if low.startswith("go to") else \
        re.match(r"^chapter\s+(?P<n>[0-9]+)\s+(?:par|pe)\s+"
                 r"(?:jao|le\s+jao)$", low)
    if _ch:
        if int(_ch.group("n")) < 1:
            return None
        return _state_plan("chapter_to", _ch.group("n"),
                           expect="chapter")

    _rate = r"(?P<r>[0-9]+(?:\.[0-9]+)?)\s*x"
    _speed = (
        re.match(rf"^(?:play|chalao|bajao)\s+(?:at\s+)?{_rate}"
                 rf"(?:\s+speed)?$", low)
        or re.match(rf"^(?:set\s+)?(?:playback\s+)?speed\s+"
                    rf"(?:to\s+|par\s+|pe\s+)?{_rate}$", low)
        or re.match(rf"^speed\s+{_rate}\s+(?:karo|kar\s+do)$",
                    low)
        or re.match(rf"^(?:gaana|song|music|track|podcast|"
                    rf"video|episode|audiobook)\s+{_rate}\s+"
                    rf"(?:speed\s+)?(?:pe|par)\s+"
                    rf"(?:chalao|bajao|lagao|sunao)$", low)
        or re.match(rf"^{_rate}\s+(?:speed\s+)?(?:par|pe)\s+"
                    rf"(?:chalao|bajao|lagao|sunao)$", low)
        or re.match(rf"^{_rate}\s+speed\s+(?:karo|kar\s+do)$",
                    low)
        or re.match(r"^(?:set\s+)?(?:playback\s+)?speed\s+"
                    r"(?:to\s+)?(?P<r>[0-9]+(?:\.[0-9]+)?)$",
                    low))
    if _speed:
        _value = float(_speed.group("r"))
        if not 0.25 <= _value <= 4.0:
            return None  # no player offers 0x/10x; not a rate
        _text = ("%g" % _value)
        return _state_plan("set_speed", _text,
                           expect=f"speed {_text}x")
    for _pattern, _value in (
            (r"^(?:double|2\s*times?)\s+speed\s+"
             r"(?:par\s+|pe\s+)?(?:chalao|bajao|karo)$", "2"),
            (r"^half\s+speed\s+(?:par\s+|pe\s+)?"
             r"(?:chalao|bajao|karo)$", "0.5"),
            (r"^(?:playback\s+)?speed\s+normal\s+"
             r"(?:karo|kar\s+do)$", "1"),
            (r"^normal\s+speed\s+(?:par\s+|pe\s+)?"
             r"(?:chalao|bajao|karo)$", "1")):
        if re.match(_pattern, low):
            return _state_plan("set_speed", _value,
                               expect=f"speed {_value}x")
    if re.match(r"^(?:speed\s+(?:badhao|increase|up)|"
                r"play\s+faster|faster\s+karo)$", low):
        return _state_plan("speed_up", expect="speed")
    if re.match(r"^(?:speed\s+(?:kam\s+karo|decrease|down)|"
                r"play\s+slower|slower\s+karo)$", low):
        return _state_plan("speed_down", expect="speed")
    _obj = (r"(?:gaana|gana|song|track|music|video|podcast|"
            r"episode)")
    if re.match(rf"^(?:loop\s+(?:this\s+)?{_obj}|"
                rf"put\s+(?:this\s+)?{_obj}\s+on\s+repeat|"
                rf"(?:ye|yeh|is|iss)\s+{_obj}\s+loop\s+"
                rf"(?:par|pe)\s+(?:lagao|chalao|karo)|"
                rf"{_obj}\s+loop\s+(?:par|pe)\s+"
                rf"(?:lagao|chalao|karo)|"
                r"repeat\s+one(?:\s+on)?(?:\s+karo)?|"
                r"loop\s+one(?:\s+on)?(?:\s+karo)?)$", low):
        return _state_plan("loop_one", expect="repeat one")
    if re.match(r"^(?:loop\s+(?:the\s+)?(?:playlist|album|"
                r"queue|all)|repeat\s+all(?:\s+karo)?|"
                r"loop\s+all(?:\s+karo)?|"
                r"(?:playlist|album)\s+loop\s+"
                r"(?:par\s+|pe\s+)?(?:lagao|chalao|karo))$",
                low):
        return _state_plan("loop_all", expect="repeat all")
    if re.match(r"^(?:loop|repeat)\s+(?:off|band)\s*"
                r"(?:karo|kar\s+do)?$|"
                r"^(?:loop|repeat)\s+band\s+karo$", low):
        return _state_plan("loop_off", expect="repeat off")
    if re.match(r"^shuffle\s+(?:on|chalu)\s*"
                r"(?:karo|kar\s+do)?$", low):
        return _state_plan("shuffle_on", expect="shuffle on")
    if re.match(r"^shuffle\s+(?:off|band)\s*"
                r"(?:karo|kar\s+do)?$", low):
        return _state_plan("shuffle_off", expect="shuffle off")
    # Download-for-offline is the audio item's own control;
    # "download this video" is a file download with no
    # verified surface and stays an honest no-plan (crazy48).
    _dl_obj = (r"(?:gaana|gana|song|track|music|podcast|"
               r"episode)")
    if re.match(rf"^(?:download\s+(?:this\s+|the\s+)?{_dl_obj}|"
                rf"(?:ye|yeh|is|iss)\s+{_dl_obj}\s+download\s+"
                rf"(?:karo|kar\s+do)|{_dl_obj}\s+download\s+"
                rf"(?:karo|kar\s+do)|"
                r"make\s+(?:this|it)\s+available\s+offline|"
                r"offline\s+(?:ke\s+liye\s+)?download\s+"
                r"(?:karo|kar\s+do))$", low):
        return _state_plan("download", expect="downloaded")
    if re.match(r"^(?:(?:skip\s+to\s+)?(?:the\s+)?next\s+"
                r"chapter|agla\s+chapter|"
                r"agla\s+chapter\s+(?:chalao|lagao|sunao)|"
                r"next\s+chapter\s+(?:chalao|lagao|sunao))$",
                low):
        return _state_plan("chapter_next", expect="chapter")
    if re.match(r"^(?:(?:go\s+to\s+)?(?:the\s+)?previous\s+"
                r"chapter|pichla\s+chapter|"
                r"pichla\s+chapter\s+(?:chalao|lagao|sunao)|"
                r"previous\s+chapter\s+"
                r"(?:chalao|lagao|sunao))$", low):
        return _state_plan("chapter_previous",
                           expect="chapter")
    # Counted transport: "skip 2 songs", "2 gaane skip karo",
    # "do baar next karo", "next gaana do baar chalao" are
    # exactly N next steps (each identity-verified), never
    # one next and never a search for a song named "2".
    _count = (
        re.match(rf"^skip\s+(?P<n>{_NUM})\s+"
                 rf"(?:songs?|tracks?|gaane|gaana)$", low)
        or re.match(rf"^(?P<n>{_NUM})\s+"
                    rf"(?:gaane|gaana|songs?|tracks?)\s+skip\s+"
                    rf"(?:karo|kar\s+do)$", low)
        or re.match(rf"^(?P<n>{_NUM})\s+baar\s+"
                    rf"(?P<d>next|previous|prev)\s+"
                    rf"(?:karo|kar\s+do|chalao)$", low)
        or re.match(rf"^(?P<d>next|previous|prev)\s+"
                    rf"(?:gaana|gaane|song|track)\s+"
                    rf"(?P<n>{_NUM})\s+baar\s+"
                    rf"(?:chalao|karo|kar\s+do)$", low))
    if _count:
        _n = _num_value(_count.group("n"))
        if 2 <= _n <= 10:
            _action = "previous" if _count.groupdict().get(
                "d") in ("previous", "prev") else "next"
            return DesktopPlan(
                "media_control", "system_control",
                [_media_step(_action) for _ in range(_n)],
                {"action": _action, "count": _n})
        return None
    # Seek-to timestamp: "seek to 1:30", "gaana 2:05 par le
    # jao" is an absolute position, not a relative seek and
    # not a search.
    # m:ss (minutes keep counting past the hour: 62:03) and
    # h:mm:ss (1:02:03) name the same absolute position.
    _ts = (r"(?:(?P<h>[0-9]{1,2}):(?P<hm>[0-9]{2})"
           r"|(?P<m>[0-9]{1,3})):(?P<s>[0-9]{2})")
    _seek_to = re.match(
        r"^(?:seek\s+to|go\s+to)\s+" + _ts + r"$", low) \
        or re.match(
            r"^(?:gaana|song|music|track|spotify)\s+" + _ts
            + r"\s+(?:par|pe)\s+(?:le\s+jao|chalao|karo)$",
            low)
    if _seek_to:
        _g = _seek_to.groupdict()
        _minutes = int(_g["h"]) * 60 + int(_g["hm"]) \
            if _g.get("h") else int(_g["m"])
        _secs = _minutes * 60 + int(_g["s"])
        if int(_g["s"]) > 59 or (
                _g.get("hm") and int(_g["hm"]) > 59) \
                or _secs > 36000:
            return None
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_to", text=str(_secs),
                         expect="position")],
            {"action": "seek_to", "seconds": _secs})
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
    if (re.match(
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
            r"(?:start|beginning)$", low)) and not (
            # Bare "restart karo" is power-ambiguous (the PC,
            # not the track): power shapes are gated, never
            # faked as a media seek (crazy43).
            re.match(r"^restart\b", low) and not re.search(
                r"\b(?:gaana|gana|song|music|track|spotify)\b",
                low)):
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
        if _secs <= 0:
            return None  # zero seek moves nothing; never 1s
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
        if _num_value(_seek.group("n")) <= 0:
            return None  # zero seek moves nothing; never 1s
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
        # Out-of-range amounts are refused by callers
        # returning None; plan() itself never clamps.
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
    # Only the spoken plus/minus words are relative signs
    # (crazy136): "volume -10 karo" is an out-of-range
    # absolute level, refused like 101, not a down-step.
    _signed = re.match(
        rf"^(?:volume|awaaz|awaz)\s+(?P<sign>plus|minus)"
        rf"\s*(?P<n>{_NUM})\s*(?:%|percent)?\s*"
        rf"(?:kar\s+do|karo)?$", low)
    if _signed:
        _v = _num_value(_signed.group("n"))
        if not 1 <= _v <= 100:
            return None
        return plan(
            "down" if _signed.group("sign") in ("minus", "-")
            else "up", str(_v))
    m = re.match(
        r"^(?:volume|awaaz|awaz)\s+(?:set|change)\s+"
        r"(?:karo|kar\s+do)\s+(?P<n>\d{1,3})\s*"
        r"(?:%|percent)?$", low) or re.match(
        r"^(?:set|change)\s+(?:the\s+)?(?:volume|awaaz|awaz)"
        r"\s+(?:to\s+)?(?P<n>\d{1,3})\s*(?:%|percent)?"
        r"(?:\s+karo|\s+kar\s+do)?$", low)
    if m:
        return plan("set", str(int(m.group("n")))) \
            if int(m.group("n")) <= 100 else None
    if re.match(r"^(?:mute)(?:\s+the)?(?:\s+volume|\s+sound|"
                r"\s+audio|\s+music|\s+pc|\s+laptop)?"
                r"(?:\s+karo|\s+kara|\s+kar do|\s+le jao|"
                r"\s+badhao)?$", low) or re.match(
            r"^(?:volume|awaaz|awaz|sound)\s+mute"
            r"(?:\s+karo|\s+kara|\s+kar\s+do)?$", low):
        return plan("mute")
    if re.match(r"^(?:unmute)(?:\s+the)?(?:\s+volume|\s+sound|"
                r"\s+audio|\s+music|\s+pc|\s+laptop)?"
                r"(?:\s+karo|\s+kara|\s+kar do|\s+le jao|"
                r"\s+badhao)?$", low) or re.match(
            r"^(?:volume|awaaz|awaz|sound)\s+unmute"
            r"(?:\s+karo|\s+kara|\s+kar\s+do)?$", low):
        return plan("unmute")
    m = re.match(
        r"^(?:set|change)?\s*(?:the\s+)?volume\s+(?:to\s+)?"
        r"(?P<n>\d{1,3})\s*(?:%|percent)?$", low)
    if m:
        return plan("set", str(int(m.group("n")))) \
            if int(m.group("n")) <= 100 else None
    m = re.match(
        r"^(?:turn\s+)?(?:the\s+)?volume\s+"
        r"(?P<dir>up|down|louder|quieter|lower|higher)"
        r"(?:\s+by\s+(?P<n>\d{1,3})\s*(?:%|percent)?)?$", low)
    if m:
        direction = "up" if m.group("dir") in (
            "up", "louder", "higher") else "down"
        if m.group("n") and not 1 <= int(m.group("n")) <= 100:
            return None
        return plan(direction, m.group("n") or "10")
    m = re.match(
        r"^(?:increase|raise|decrease|lower|reduce)\s+"
        r"(?:the\s+)?volume(?:\s+by\s+(?P<n>\d{1,3})"
        r"\s*(?:%|percent)?)?$", low)
    if m:
        direction = "down" if low.split()[0] in (
            "decrease", "lower", "reduce") else "up"
        if m.group("n") and not 1 <= int(m.group("n")) <= 100:
            return None
        return plan(direction, m.group("n") or "10")
    m = re.match(
        r"^(?:volume|awaaz|awaz)\s+(?P<n>\d{1,3})\s*"
        r"(?:%|percent)?\s*(?:(?:var|par)\s+)?"
        r"(?:set\s+karo|set\s+kara|set\s+kar\s+do|"
        r"kar\s+do|karo|kara|rakho|theva)?$", low)
    if m:
        return plan("set", str(int(m.group("n")))) \
            if int(m.group("n")) <= 100 else None
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:badhao|badao|badha\s+do|"
                r"tez\s+(?:karo|kar\s+do|kar))$",
                low):
        return plan("up", "10")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:ghatao|ghata\s+do|kami\s+(?:kara|karo|kar)|"
                r"kam\s+(?:kara|karo))$", low):
        return plan("down", "10")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:vadha|vadhav|vadhva)$", low):
        return plan("up", "10")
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
    # Marathi intensifiers (crazy136): jast canonicalises to
    # zyada, so "volume jast vadha" arrives as zyada+badhao;
    # "volume khup kami kara" as khup+kam+kara.
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:zyada|khup)\s+(?:badhao|vadha|vadhav)$",
                low):
        return plan("up", "10")
    if re.match(r"^(?:volume|awaaz|awaz)\s+khup\s+"
                r"(?:kam|kami)\s+(?:kara|karo|kar)$", low):
        return plan("down", "10")
    _set = re.match(
        rf"^(?:volume|awaaz|awaz)\s+(?P<n>{_NUM})\s*"
        rf"(?:%|percent)?\s+(?:set karo|set kar do|karo|"
        rf"kar do|rakho)$", low)
    if _set:
        _v = _num_value(_set.group("n"))
        return plan("set", str(_v)) if _v <= 100 else None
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
        _v = _num_value(_rel.group("n"))
        if not 1 <= _v <= 100:
            return None
        return plan("down" if _down else "up", str(_v))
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
    # Trailing amount: "volume badhao 10 percent",
    # "volume kam karo 20" -- the amount after the verb is
    # the same relative step as before it.
    _trail = re.match(
        rf"^(?:volume|awaaz|awaz)\s+"
        rf"(?P<d>badhao|badao|badha\s+do|kam\s+karo|"
        rf"kum\s+karo|ghatao|ghata\s+do)\s+"
        rf"(?P<n>{_NUM})\s*(?:%|percent)?$", low)
    if _trail:
        _down = _trail.group("d").startswith(
            ("kam", "kum", "ghata"))
        _v = _num_value(_trail.group("n"))
        if not 1 <= _v <= 100:
            return None
        return plan("down" if _down else "up", str(_v))
    return None


# ------------------------------------------------------------ forms
def _match_form(raw: str, low: str) -> Optional[DesktopPlan]:
    """Form/input controls on the current page/app (crazy58).

    Anchored shapes only, each step carrying a ``form:...``
    expectation the executor verifies by exact read-back of
    the control's value/state -- never by substring presence.
    Ambiguous values (03/04/2027, bare 7:30), secret fields
    (OTP/password: human lane, never typed or guessed) and
    valueless commands plan nothing here.  Quantity (cart
    total moves), upload (a file leaves the machine) and
    submit are confirm-required."""
    from friday.human.forms import parse_form_date, parse_form_time

    def plan(steps, action, value="", confirm=False):
        return DesktopPlan(
            "form_control", "browser", steps,
            {"action": action, "value": value,
             **({"confirm_required": True} if confirm else {})})

    # Secret fields are never a deterministic type step, with
    # or without the secret named in the command.
    if re.search(r"\b(otp|password|passcode|one[-\s]time|"
                 r"verification code|authenticator|cvv|pin)\b",
                 low):
        return None

    # Opening a picker is a click on its field, never an app
    # literally named "date picker".
    if re.match(r"^(?:date\s*picker|calendar\s+picker)\s+"
                r"(?:kholo|khol\s+do|open\s+karo)$", low) or \
            re.match(r"^open\s+(?:the\s+)?date\s*picker$", low):
        return plan([RoutineStep("click", "date")],
                    "open_date_picker")

    # --- date / time -------------------------------------------------
    _date_words = (r"(?:\d{4}-\d{1,2}-\d{1,2}|"
                   r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}|"
                   r"\d{1,2}(?:st|nd|rd|th)?\s+[a-z]+\s+\d{4}|"
                   r"[a-z]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})")
    _date = (
        re.match(rf"^(?:select|choose|pick|set)\s+"
                 rf"(?P<d>{_date_words})"
                 rf"(?:\s+in\s+the\s+date\s*picker|\s+date)?$", low)
        or re.match(rf"^(?:date|tarikh|tareekh)\s+"
                    rf"(?:select\s+karo|chuno|nivda|daal\s+do|"
                    rf"bhar\s+do|set\s+karo)\s+(?P<d>{_date_words})$",
                    low)
        or re.match(rf"^(?P<d>{_date_words})\s+"
                    rf"(?:date\s+)?(?:select\s+karo|chuno|nivda|"
                    rf"daal\s+do|bhar\s+do)$", low)
        or re.match(rf"^(?:date|tarikh|tareekh)\s+"
                    rf"(?P<d>{_date_words})\s+"
                    rf"(?:select\s+karo|chuno|nivda|daal\s+do|"
                    rf"bhar\s+do|set\s+karo)$", low))
    if _date:
        iso, why = parse_form_date(_date.group("d"))
        if why != "ok":
            return None
        return plan([RoutineStep(
            "type", "date", text=iso, expect=f"form:date={iso}")],
            "set_date", iso)
    _time = re.match(
        r"^(?:set\s+)?(?:the\s+)?time\s+(?:to\s+|par\s+)?"
        r"(?P<t>\d{1,2}:\d{2}\s*(?:am|pm)?)"
        r"(?:\s+(?:karo|kar\s+do|set\s+karo))?$", low) or \
        re.match(r"^time\s+(?P<t>\d{1,2}:\d{2}\s*(?:am|pm)?)"
                 r"\s+(?:karo|kar\s+do|set\s+karo)$", low)
    if _time:
        value, why = parse_form_time(_time.group("t"))
        if why != "ok":
            return None
        return plan([RoutineStep(
            "type", "time", text=value,
            expect=f"form:time={value}")], "set_time", value)

    # --- slider ------------------------------------------------------
    # Named OS sliders (volume/brightness) belong to their own
    # lanes; a generic/named page slider is a form control.
    _slider = (
        re.match(r"^(?:set\s+)?(?:the\s+)?slider\s+(?:to\s+|par\s+)?"
                 r"(?P<n>\d{1,3})\s*(?:%|percent)?"
                 r"(?:\s+(?:karo|kar\s+do))?$", low)
        or re.match(r"^slider\s+(?P<n>\d{1,3})\s*(?:%|percent)?"
                    r"\s+(?:par\s+|pe\s+)?(?:karo|kar\s+do|rakho)$",
                    low)
        or re.match(r"^slider\s+ko\s+(?P<n>\d{1,3})\s*"
                    r"(?:%|percent)?\s+(?:karo|kar\s+do)$", low)
        or re.match(r"^(?P<name>[a-z][a-z ]*?)\s+slider\s+"
                    r"(?P<n>\d{1,3})\s*(?:%|percent)?\s+"
                    r"(?:par\s+|pe\s+)?(?:karo|kar\s+do|rakho)$",
                    low))
    if _slider:
        n = int(_slider.group("n"))
        name = (_slider.groupdict().get("name") or "").strip()
        if n > 100 or name in ("volume", "brightness",
                               "sound", "awaaz", "awaz"):
            return None   # percent-shaped/OS lane; no clamp
        return plan([RoutineStep(
            "type", name or "slider", text=str(n),
            expect=f"form:slider={n}")], "set_slider", str(n))
    if re.match(r"^slider\s+(?:aadha|aadhi|half)"
                r"(?:\s+(?:karo|kar\s+do|rakho))?$", low) or \
            re.match(r"^(?:aadha|aadhi|half)\s+slider"
                     r"(?:\s+(?:karo|kar\s+do))?$", low):
        return plan([RoutineStep(
            "type", "slider", text="50",
            expect="form:slider_percent=50")],
            "set_slider", "50%")

    # --- dropdown / autocomplete option ------------------------------
    _option = (
        re.match(r"^dropdown\s+(?:se|madhun|madhe)\s+"
                 r"(?P<o>.+?)\s+(?:chuno|nivda|select\s+karo)$",
                 raw, re.IGNORECASE)
        or re.match(r"^(?:select|choose|pick)\s+(?P<o>.+?)\s+"
                    r"from\s+the\s+dropdown$", raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+dropdown\s+"
                    r"(?:me|mein|madhe)\s+(?P<o>.+?)\s+"
                    r"(?:select\s+karo|chuno|nivda)$",
                    raw, re.IGNORECASE))
    if _option:
        option = " ".join(_option.group("o").split())
        field = (_option.groupdict().get("f") or "").strip()
        if not option or len(option) > 80 or \
                option.lower() in ("chuno", "nivda", "select"):
            return None
        steps = []
        if field:
            steps.append(RoutineStep("click", field, exact=True))
        steps.append(RoutineStep(
            "click", option, expect=f"form:option={option}",
            exact=True))
        return plan(steps, "select_option", option)

    # --- checkbox / radio --------------------------------------------
    _check = (
        re.match(r"^(?P<f>[a-z][a-z ]*?)\s+wala\s+checkbox\s+"
                 r"(?P<v>tick|check|uncheck)\s+karo$",
                 raw, re.IGNORECASE)
        or re.match(r"^(?P<v>check|uncheck|tick)\s+(?:the\s+)?"
                    r"(?P<f>[a-z][a-z ]*?)\s+checkbox$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+checkbox\s+"
                    r"(?P<v>tick|check|uncheck)\s+karo$",
                    raw, re.IGNORECASE))
    if _check:
        field = " ".join(_check.group("f").split()).lower()
        on = _check.group("v").lower() != "uncheck"
        if field in ("the", "a", ""):
            return None
        return plan([RoutineStep(
            "click", field,
            expect=f"form:checkbox:{field}="
                   f"{'on' if on else 'off'}")],
            "set_checkbox", f"{field}={'on' if on else 'off'}")
    if re.match(r"^checkbox\s+(?P<v>tick|check|uncheck)\s+karo$",
                low):
        # The single unnamed checkbox; ambiguity in the
        # inventory refuses at resolve time, never guesses.
        on = "uncheck" not in low
        return plan([RoutineStep(
            "click", "checkbox",
            expect=f"form:checkbox:={'on' if on else 'off'}")],
            "set_checkbox", "on" if on else "off")
    _radio = (
        re.match(r"^radio\s+(?:me|mein|madhe)\s+(?P<o>.+?)\s+"
                 r"(?:select\s+karo|chuno|nivda)$",
                 raw, re.IGNORECASE)
        or re.match(r"^(?:select|choose)\s+(?:the\s+)?(?P<o>.+?)"
                    r"\s+radio(?:\s+button)?$", raw, re.IGNORECASE)
        or re.match(r"^(?P<o>.+?)\s+radio\s+"
                    r"(?:select\s+karo|chuno|nivda)$",
                    raw, re.IGNORECASE))
    if _radio:
        option = " ".join(_radio.group("o").split())
        if not option or len(option) > 80:
            return None
        return plan([RoutineStep(
            "click", option, expect=f"form:radio={option}",
            exact=True)], "set_radio", option)

    # --- quantity stepper (cart total moves: confirm) ----------------
    _qty = (
        re.match(rf"^(?:cart\s+(?:me|mein)\s+)?quantity\s+"
                 rf"(?:badha\s+ke\s+|set\s+karo\s+)?(?P<n>{_NUM})"
                 rf"(?:\s+(?:karo|kar\s+do|rakho))?$", low)
        or re.match(rf"^(?:set|change)\s+(?:the\s+)?quantity\s+"
                    rf"to\s+(?P<n>{_NUM})$", low)
        or re.match(rf"^quantity\s+(?:to\s+)?(?P<n>{_NUM})$", low))
    if _qty:
        n = _num_value(_qty.group("n"))
        if not 1 <= n <= 999:
            return None
        return plan([RoutineStep(
            "type", "quantity", text=str(n),
            expect=f"form:quantity={n}")],
            "set_quantity", str(n), confirm=True)

    # --- file upload (a file leaves the machine: confirm) ------------
    _upload = (
        re.match(r"^(?:file\s+)?upload\s+(?:karo\s+)?"
                 r"(?P<f>\S+\.[a-z0-9]{1,8})$", raw, re.IGNORECASE)
        or re.match(r"^file\s+upload\s+karo\s+"
                    r"(?P<f>\S+\.[a-z0-9]{1,8})$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<f>\S+\.[a-z0-9]{1,8})\s+upload\s+"
                    r"(?:karo|kara|kar\s+do)$", raw, re.IGNORECASE)
        or re.match(r"^upload\s+(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"(?:karo|kara|kar\s+do)$", raw, re.IGNORECASE))
    if _upload:
        name = _upload.group("f")
        base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if base.startswith(".") or base in (
                "id_rsa", "id_ed25519") or any(
                token in base for token in (
                    "credential", "secret", ".env", "password")):
            return None   # secret-shaped file: human lane
        return plan([RoutineStep(
            "type", "file", text=name,
            expect=f"form:upload={base}")],
            "upload_file", base, confirm=True)

    # --- find in page --------------------------------------------------
    _find = (
        re.match(r"^(?:page\s+(?:me|mein|var|madhe)\s+)"
                 r"(?P<q>.+?)\s+(?:dhundho|dhoondho|shodha|"
                 r"search\s+karo)$", raw, re.IGNORECASE)
        or re.match(r"^(?:find|search)\s+(?P<q>.+?)\s+"
                    r"(?:on\s+this\s+page|in\s+this\s+page|"
                    r"on\s+the\s+page)$", raw, re.IGNORECASE)
        or re.match(r"^ctrl\s*\+?\s*f\s+karke\s+(?P<q>.+?)\s+"
                    r"(?:dhundho|dhoondho|shodha)$",
                    raw, re.IGNORECASE)
        or re.match(r"^search\s+this\s+page\s+for\s+(?P<q>.+)$",
                    raw, re.IGNORECASE))
    if _find:
        query = " ".join(_find.group("q").split())
        if not query or len(query) > 120:
            return None
        # Exact-case / whole-word identity cannot be proven
        # by a plain ctrl+f, and a secret typed into a find
        # box lands wherever focus is: honest no-plan, same
        # as the planner lane (crazy62/crazy74).  This lane
        # is the planner's fallback, so it must not resurrect
        # a find the planner explicitly refused.
        if re.search(r"\b(?:exact\s+case|case[-\s]sensitive|"
                     r"whole\s+word|match\s+case)\b",
                     raw, re.IGNORECASE):
            return None
        from friday.secrets_text import contains_secret
        if contains_secret(query):
            return None
        return plan([
            RoutineStep("key", "ctrl+f"),
            RoutineStep("type", "", text=query,
                        expect=f"form:find={query}")],
            "find_in_page", query)

    # --- submit (consequential: confirm + exact read-back) -----------
    if re.match(r"^(?:form\s+submit\s+karo|submit\s+(?:the\s+)?"
                r"form|form\s+submit\s+kar\s+do|submit\s+karo|"
                r"submit\s+kar\s+do)$", low):
        return plan([RoutineStep(
            "click", "Submit", expect="form:submitted",
            exact=True)], "submit_form", "", confirm=True)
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
    "network": "ms-settings:network",
    "notifications": "ms-settings:notifications",
    "notification": "ms-settings:notifications",
    "hotspot": "ms-settings:network-mobilehotspot",
    "camera": "ms-settings:privacy-webcam",
    "mic": "ms-settings:privacy-microphone",
    "microphone": "ms-settings:privacy-microphone",
    "location": "ms-settings:privacy-location",
    "default apps": "ms-settings:defaultapps",
    "startup": "ms-settings:startupapps",
    "power": "ms-settings:powersleep",
    "accessibility": "ms-settings:easeofaccess",
    "language": "ms-settings:regionlanguage",
    "time": "ms-settings:dateandtime",
    "date": "ms-settings:dateandtime",
    # Exact pages that had no landing (crazy113).
    "accounts": "ms-settings:emailandaccounts",
    "storage": "ms-settings:storagesense",
    "battery": "ms-settings:batterysaver",
    "mouse": "ms-settings:mousetouchpad",
    "keyboard": "ms-settings:typing",
    "printer": "ms-settings:printers",
    "printers": "ms-settings:printers",
    "fonts": "ms-settings:fonts",
    "font": "ms-settings:fonts",
    "region": "ms-settings:regionlanguage",
    "personalization": "ms-settings:personalization",
    "gaming": "ms-settings:gaming-gamebar",
    "about": "ms-settings:about",
    "clipboard": "ms-settings:clipboard",
    # Round3 exact pages (crazy136).
    "installed apps": "ms-settings:appsfeatures",
    "sign-in options": "ms-settings:signinoptions",
    "sign in options": "ms-settings:signinoptions",
    "lock screen": "ms-settings:personalization-lock",
    "themes": "ms-settings:themes",
    "taskbar": "ms-settings:taskbar",
    "start": "ms-settings:personalization-start",
    "search": "ms-settings:search",
    "backup": "ms-settings:backup",
    "recovery": "ms-settings:recovery",
    "activation": "ms-settings:activation",
    "troubleshoot": "ms-settings:troubleshoot",
}


def _match_settings_page(raw: str, low: str) -> Optional[DesktopPlan]:
    """ "settings kholo bluetooth wali" / "bluetooth settings
    kholo" / "settings me wifi kholo": a known Settings page,
    never an app literally named "settings bluetooth wali"."""
    if re.fullmatch(
            r"(?:windows\s+)?settings\s+"
            r"(?:kholo|khola|khol\s+do|ughda|ughad|"
            r"open\s+karo)", low) or re.fullmatch(
            r"(?:open|show)\s+(?:the\s+)?"
            r"(?:windows\s+)?settings", low):
        # Settings home is bare ms-settings:, not Display.
        return DesktopPlan(
            "open_settings_page", "system_control",
            [RoutineStep("open", "ms-settings:",
                         expect="Settings")],
            {"app": "settings", "page": "home",
             "url": "ms-settings:"})
    pages = "|".join(sorted(_SETTINGS_PAGES, key=len,
                            reverse=True))
    _open = (r"(?:kholo|khola|khol\s+do|ughda|ughad|"
             r"open\s+karo|open)")
    m = re.match(
        rf"^settings\s+(?:kholo|khol\s+do|open\s+karo)\s+"
        rf"(?P<p>{pages})\s+(?:wali|wala|page)$", low) or \
        re.match(
            rf"^(?P<p>{pages})\s+(?:chi\s+|wali\s+|wala\s+)?"
            rf"settings\s+{_open}$", low) or \
        re.match(
            rf"^settings\s+(?:mein|me|madhe|in)\s+"
            rf"(?P<p>{pages})\s+{_open}$", low) or \
        re.match(
            rf"^(?:open|show)\s+(?:the\s+)?(?P<p>{pages})\s+"
            rf"settings(?:\s+page)?$", low) or \
        re.match(
            # Bare page noun: "wifi ughda" / "display kholo"
            # is that Settings page, never a fake app named
            # wifi/display (crazy76). Only unambiguous nouns:
            # bare "notifications" is the Win+N panel and
            # bare "camera" is the Camera app, so those need
            # the word "settings" to land on a page.
            r"^(?P<p>wifi|wi-fi|bluetooth|display|sound|"
            r"privacy|network|installed\s+apps|lock\s+screen|"
            r"themes|taskbar|backup|recovery|activation|"
            rf"troubleshoot|accounts|storage|battery)\s+{_open}$",
            low) or \
        re.match(
            r"^(?:open|show)\s+(?:the\s+)?"
            r"(?P<p>wifi|wi-fi|bluetooth|display|sound|"
            r"privacy|network|installed\s+apps|lock\s+screen|"
            r"themes|taskbar|backup|recovery)$", low)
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
        rf"^(?P<mgr>file\s+manager|explorer|rustyfiles|"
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
    # An explicitly named manager is the identity (crazy109):
    # "RustyFiles me Downloads kholo" must not open Explorer
    # (or the profile preference) instead. The generic
    # "file manager" keeps the preferred-manager lane.
    _mgr = (m.groupdict().get("mgr") or "").replace(" ", "")
    _text = (f"open-with:{_mgr}"
             if _mgr in ("explorer", "rustyfiles") else "")
    return DesktopPlan(
        "open_folder", "files",
        [RoutineStep("open", name, text=_text,
                     expect=display_name(name))],
        {"folder": name,
         **({"file_manager": _mgr} if _text else
            {"file_manager": _pref} if _pref else {})})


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
    # Action clauses riding on an open ("open settings and
    # turn on bluetooth", "open terminal and run ipconfig")
    # are compound work for the planner, never app names.
    "turn", "switch", "run", "execute", "enable", "disable",
    "toggle", "set", "increase", "decrease", "skip", "pause",
    "resume", "stop", "connect", "disconnect",
    "rename", "move", "copy", "paste", "click", "press",
    "scroll", "install", "uninstall", "update", "check",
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
        r"(?P<mgr>explorer|rustyfiles|rusty files)$", low)
    if _fin and _fin.group("f").strip() in KNOWN_FOLDERS:
        _name = _fin.group("f").strip()
        _mgr = _fin.group("mgr").replace(" ", "")
        return DesktopPlan(
            "open_folder", "files",
            [RoutineStep("open", _name,
                         text=f"open-with:{_mgr}",
                         expect=display_name(_name))],
            {"folder": _name, "file_manager": _mgr})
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
    if "settings" in target.split():
        # Known pages were claimed by _match_settings_page;
        # an unknown/in-app "<x> settings" phrase is operator
        # navigation, never an app literally named that.
        return None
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
                r"(?:karo|kara|kar\s+do)$", low) or re.match(
            r"^lock\s+(?:karo|kara|kar\s+do)$", low):
        return DesktopPlan(
            "lock_screen", "system_control",
            [RoutineStep("key", "win+l")], {})
    def _window_plan(action, keys):
        # Every window chord carries its end-state expectation
        # (crazy59): the executor verifies identity + geometry
        # read-back, a bare "key sent" never claims a window
        # moved/minimized/closed.
        steps = [RoutineStep("key", key) for key in keys[:-1]]
        steps.append(RoutineStep(
            "key", keys[-1], expect=f"window:{action}"))
        return DesktopPlan(
            "window_control", "system_control", steps,
            {"action": action})

    if re.match(r"^(?:show|go to)\s+(?:the\s+)?desktop$", low) \
            or re.match(r"^desktop\s+(?:dikhao|show\s+karo)$",
                        low):
        return DesktopPlan(
            "show_desktop", "system_control",
            [RoutineStep("key", "win+d",
                         expect="window:show_desktop")],
            {"action": "show_desktop"})
    if re.match(r"^(?:close|minimise|minimize|maximise|maximize)"
                r"(?:\s+the)?\s+(?:window|app|application)$", low):
        action = low.split()[0]
        key = {"close": "alt+f4", "minimise": "win+down",
               "minimize": "win+down", "maximise": "win+up",
               "maximize": "win+up"}[action]
        canon = {"minimise": "minimize",
                 "maximise": "maximize"}.get(action, action)
        return _window_plan(canon, [key])
    # Window shapes EN/HI/MR (crazy43/crazy59): snap and
    # move-to-monitor are fixed OS chords; minimize/maximize
    # verb-final.  Restore, always-on-top, fullscreen, taskbar
    # pinning and virtual-desktop moves stay unplanned: they
    # depend on unobserved window state / non-native features,
    # and a blind chord flips instead.  A named app's window
    # ("chrome minimize karo") also stays unplanned: the chord
    # would hit whatever is foreground, not that app.
    _tokens = low.split()
    _side_words = {"left": "left", "davikade": "left",
                   "davi": "left", "davya": "left",
                   "right": "right",
                   "ujavikade": "right", "ujavi": "right",
                   "ujvya": "right"}
    _vert_words = {"top": "top", "upar": "top", "var": "top",
                   "bottom": "bottom", "khali": "bottom",
                   "niche": "bottom", "neeche": "bottom"}
    _snap_allowed = (
        {"snap", "window", "the", "this", "to", "ko", "side",
         "karo", "kara", "kar", "do", "aadhi", "aadha",
         "screen", "la", "bajula", "baju"}
        | set(_side_words) | set(_vert_words))
    if "snap" in _tokens or "aadhi" in _tokens \
            or "aadha" in _tokens:
        sides = {_side_words[t] for t in _tokens
                 if t in _side_words}
        verts = {_vert_words[t] for t in _tokens
                 if t in _vert_words}
        # Half-screen without a side is ambiguous; unknown
        # tokens mean this is not a pure snap shape at all.
        # Bare "snap left karo" names the chord by itself
        # (crazy136); aadhi/aadha still need window/screen.
        if len(sides) == 1 and len(verts) <= 1 \
                and set(_tokens) <= _snap_allowed \
                and ("window" in _tokens
                     or "screen" in _tokens
                     or "snap" in _tokens):
            side = next(iter(sides))
            if verts:
                vert = next(iter(verts))
                return _window_plan(
                    f"snap_{vert}_{side}",
                    [f"win+{side}",
                     "win+up" if vert == "top" else "win+down"])
            return _window_plan(f"snap_{side}", [f"win+{side}"])
    if re.fullmatch(
            r"(?:move\s+(?:this\s+|the\s+)?window\s+to\s+"
            r"(?:the\s+)?(?:second|next|other)\s+"
            r"(?:monitor|screen|display)|"
            r"window\s+(?:ko\s+)?(?:dusri|dusrya|dusre)\s+"
            r"(?:screen|monitor)\s+(?:pe|par|var)\s+"
            r"(?:bhejo|pathav|bhej\s+do|pathva))", low):
        # Win+Shift+Right cycles to the next display; with one
        # display it no-ops and read-back verification fails
        # honestly instead of claiming a move.
        return _window_plan("move_monitor", ["win+shift+right"])
    if re.fullmatch(
            r"(?:move\s+(?:this\s+|the\s+)?window\s+to\s+"
            r"(?:the\s+)?left\s+(?:monitor|screen|display)|"
            r"left\s+(?:wali\s+)?(?:screen|monitor)\s+"
            r"(?:pe|par)\s+window\s+(?:bhejo|bhej\s+do))", low):
        return _window_plan("move_monitor_left",
                            ["win+shift+left"])
    if re.fullmatch(
            r"(?:show\s+task\s+view|task\s+view\s+"
            r"(?:kholo|dikhao|open\s+karo))", low):
        # Task View is Win+Tab, never an app to launch.
        return _window_plan("task_view", ["win+tab"])
    if re.fullmatch(
            r"(?:alt\s*tab\s+(?:karo|kar\s+do)|"
            r"switch\s+to\s+(?:the\s+)?previous\s+window|"
            r"dusri\s+window\s+(?:pe|par)\s+jao)", low):
        return _window_plan("switch_previous", ["alt+tab"])
    _win = re.fullmatch(
        r"(?:(minimize|minimise|maximize|maximise)"
        r"\s+(?:this\s+|the\s+)?window|"
        r"window\s+(minimize|minimise|maximize|maximise)"
        r"\s+(?:karo|kara|kar\s+do)|"
        r"(minimize|minimise|maximize|maximise)"
        r"\s+(?:karo|kara|kar\s+do))", low)
    if _win:
        action = next(g for g in _win.groups() if g)
        canon = {"minimise": "minimize",
                 "maximise": "maximize"}.get(action, action)
        key = "win+down" if canon == "minimize" else "win+up"
        return _window_plan(canon, [key])
    # Clipboard history / notification panel are OS chords,
    # not apps to launch by those names.
    if re.fullmatch(
            r"(?:open\s+)?clipboard(?:\s+history)?"
            r"(?:\s+(?:kholo|khol\s+do|dikhao|dikha\s+do|"
            r"open\s+karo|open\s+kar|ughda|ughad|show\s+karo))?",
            low) and ("history" in low or re.search(
                r"\b(?:kholo|dikhao|ughda|open)\b", low)):
        return DesktopPlan(
            "clipboard_history", "system_control",
            [RoutineStep("key", "win+v")], {})
    if re.fullmatch(
            r"(?:open\s+)?notifications?"
            r"(?:\s+panel)?(?:\s+(?:kholo|khol\s+do|dikhao))?",
            low) and ("panel" in low or "kholo" in low
                      or low.startswith("open")):
        return DesktopPlan(
            "notification_panel", "system_control",
            [RoutineStep("key", "win+n")], {})
    return None
