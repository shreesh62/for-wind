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

from friday.re_gate import GatedRe as _GatedRe

# Shared compiled-pattern cache + long-text gates (see
# friday/re_gate.py): plain re.* thrashes the stdlib
# 512-entry cache across this lane's pattern inventory.
re = _GatedRe(re)  # type: ignore[assignment]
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
    "ek": 1, "do": 2, "don": 2, "teen": 3, "char": 4, "chaar": 4,
    "paanch": 5, "panch": 5, "paach": 5, "chhe": 6, "saha": 6,
    "sahaa": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10,
    "daha": 10, "gyarah": 11, "barah": 12, "pandrah": 15,
    "pandhra": 15, "bees": 20, "vis": 20, "pachis": 25,
    "pachvis": 25, "panchvis": 25, "pachchis": 25,
    "pach": 5, "dus": 10, "shunya": 0, "chalis": 40,
    "tees": 30, "paintees": 35, "chaalis": 40,
    "paintalis": 45, "pachaas": 50, "pachas": 50,
    "pannas": 50, "saath": 60, "sattar": 70, "assi": 80,
    "nabbe": 90, "navvad": 90, "sau": 100,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "fifteen": 15, "twenty": 20, "twenty-five": 25,
    "thirty": 30, "forty": 40, "forty-five": 45, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100,
    # Round9 Marathi/Hindi word numbers (crazy251).
    "akra": 11, "bara": 12, "tera": 13, "chauda": 14, "sola": 16, "satra": 17, "athara": 18, "ekonis": 19, "ekvis": 21, "bavis": 22, "tevis": 23, "chovis": 24, "savvis": 26, "satavis": 27, "athavis": 28, "ekontis": 29, "tis": 30, "ektis": 31, "battis": 32, "tehetis": 33, "chautis": 34, "pastis": 35, "chattis": 36, "sadatis": 37, "adtis": 38, "ekonchalis": 39, "ekkechalis": 41, "bechalis": 42, "trechalis": 43, "chavvechalis": 44, "panchechalis": 45, "sehechalis": 46, "sattecchalis": 47, "athtechalis": 48, "ekonpannas": 49, "ekavanna": 51, "bavanna": 52, "trepanna": 53, "chaupanna": 54, "panchavanna": 55, "shahanna": 56, "satavanna": 57, "athavanna": 58, "ekonsath": 59, "sath": 60, "eksath": 61, "basath": 62, "tresath": 63, "chausath": 64, "pasath": 65, "sahasath": 66, "sadsath": 67, "adsath": 68, "ekonsattar": 69, "ekahattar": 71, "bahattar": 72, "trehattar": 73, "chauhattar": 74, "panchahattar": 75, "shahattar": 76, "satyahattar": 77, "athyahattar": 78, "ekonainshi": 79, "ainshi": 80, "ekainshi": 81, "byainshi": 82, "tryainshi": 83, "chaurainshi": 84, "panchainshi": 85, "shahainshi": 86, "satyainshi": 87, "athyainshi": 88, "ekonnavvad": 89, "ekannav": 91, "byannav": 92, "tryannav": 93, "chauryannav": 94, "panchannav": 95, "shahannav": 96, "satyannav": 97, "athyannav": 98, "navvyanav": 99, "shambhar": 100, "terah": 13, "chaudah": 14, "pandrah": 15, "solah": 16, "satrah": 17, "atharah": 18, "unnis": 19, "ikkis": 21, "bais": 22, "teis": 23, "chaubees": 24, "chhabbis": 26, "sattais": 27, "atthais": 28, "untis": 29, "iktis": 31, "taintis": 33, "chauntis": 34, "paintis": 35, "chhattis": 36, "saintis": 37, "untalis": 39, "iktalis": 41, "bayalis": 42, "taintalis": 43, "chavalis": 44, "chhiyalis": 46, "saintalis": 47, "adtalis": 48, "unchas": 49, "ikyavan": 51, "bavan": 52, "tirpan": 53, "chauvan": 54, "pachpan": 55, "chhappan": 56, "satavan": 57, "athavan": 58, "unsath": 59, "iksath": 61, "tirsath": 63, "painsath": 65, "chhiyasath": 66, "unhattar": 69, "ikhattar": 71, "tihattar": 73, "pachhattar": 75, "chhihattar": 76, "satattar": 77, "athhattar": 78, "unasi": 79, "ikyasi": 81, "bayasi": 82, "tirasi": 83, "chaurasi": 84, "pachasi": 85, "chhiyasi": 86, "satasi": 87, "athasi": 88, "navasi": 89, "ikyanve": 91, "banve": 92, "tiranve": 93, "chauranve": 94, "pachanve": 95, "chhiyanve": 96, "satanve": 97, "athanve": 98, "ninyanve": 99, "adatis": 38, "ekonachalis": 39, "sechalis": 46, "sattechalis": 47, "chhatis": 36, "aathvan": 58,
    # Media round16 (crazy313): sattavis/panchavan and
    # the baara spelling canonicalisation emits.
    "sattavis": 27, "panchavan": 55, "baara": 12,
    # Round12 level spellings (crazy322).
    "aththavis": 28, "tehattis": 33, "sadtis": 37,
    "ekkyavan": 51, "trepan": 53, "choppan": 54,
    "sattavan": 57, "eksasht": 61, "basasht": 62,
    "tresasht": 63, "chaurasht": 64, "chausasht": 64, "pasasht": 65,
    "sahasasht": 66, "sadsasht": 67, "adusasht": 68,
    "ekkyahattar": 71, "tryahattar": 73,
    "chouryahattar": 74, "sattyahattar": 77,
    "aththyahattar": 78, "ekonashi": 79,
    "ekkyashi": 81, "byaashi": 82, "tryaashi": 83,
    "chouryaashi": 84, "panchyaashi": 85,
    "shahashi": 86, "sattyaashi": 87,
    "aththyaashi": 88, "ekkyanavvad": 91,
    "chouryannav": 94, "panchyannav": 95,
    # Media round17 (crazy331): vees/pandra spellings.
    "vees": 20, "pandra": 15,
    # Round13 level spellings (crazy340).
    "unchalis": 39, "unchaas": 49, "panchchalis": 45,
    "aththechalis": 48, "ekavan": 51,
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
    # Curly quotes are the same quoting as straight ones
    # (crazy279): "“<title> by <artist>” lav" left the
    # closing quote inside the artist identity.
    text = text.translate(str.maketrans(
        "“”‘’«»", "\"\"''\"\""))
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
    # "friday ko ..." is a weekday deferral, never the
    # assistant's name (crazy296): stripping it left a
    # fake song named "ko <title>".
    text = re.sub(r"^(?:hey\s+)?(?:jarvis|friday(?!\s+ko\b))"
                  r"[, ]+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:please|kindly|can you|could you|"
                  r"would you|will you)\s+", "", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"\s+please$", "", text, flags=re.IGNORECASE)
    # Same command-vocabulary canonicalisation as the parser
    # (bandh spelling, elongated typos, Devanagari/Marathi
    # media words), so a plan exists for every phrasing the
    # parser routes here.
    # Bare "resume kar" is media shorthand, bare "resume
    # karo" is JARVIS resume; canonicalisation folds a
    # final kar->karo and would erase that pinned
    # distinction.  Only the bare form needs protecting:
    # rewriting every "resume kar" left "resume kara do /
    # resume kara jithe sodla", which no resume pattern
    # knew, while kar-do and kar-plus-where-clause forms
    # canonicalise to shapes the patterns already accept.
    if re.fullmatch(r"resume\s+kar", text.strip(),
                    flags=re.IGNORECASE):
        text = "resume kara"
    from friday.conversation.parser import (
        canonicalise_command_tokens)
    text = canonicalise_command_tokens(text.strip())
    # Devanagari digits / takke (crazy186): "awaaz ४०
    # टक्के karo" is the same volume set as its roman
    # spelling, never an unplanned number.
    text = text.translate(str.maketrans(
        "०१२३४५६७८९", "0123456789"))
    return text.replace("टक्के", "takke")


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


# Bounded memo for the desktop matcher (run49-fix-c):
# the matcher is a pure function of (text, preferred
# apps, chrome directory) -- no clock, no surface, no
# profile state beyond those arguments -- but one panel
# command runs it up to twice (panel lane + operator
# lane) at ~1000 anchored regexes a time, and everyday
# commands repeat verbatim ("open notepad").  Same
# contract as the parser memo: secret-shaped text is
# never cached, callers get a deep copy so mutating a
# plan's args/steps cannot poison the next command, and
# the cache is bounded FIFO so it cannot grow or retain
# caller text without limit.
_MATCH_MEMO: Dict[tuple, Optional[DesktopPlan]] = {}
_MATCH_MEMO_MAX = 256
import threading as _match_memo_threading
_MATCH_MEMO_LOCK = _match_memo_threading.Lock()


def _match_memo_key(text, preferred_apps,
                    primary_chrome_directory):
    if not isinstance(text, str) or not text \
            or len(text) > 600:
        return None
    if preferred_apps is None:
        pref_key = None
    elif isinstance(preferred_apps, str):
        pref_key = ("str", preferred_apps)
    elif isinstance(preferred_apps, dict) and all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in preferred_apps.items()):
        pref_key = ("dict",
                    tuple(sorted(preferred_apps.items())))
    else:
        return None
    if not isinstance(primary_chrome_directory, str):
        primary_chrome_directory = ""
    from friday.secrets_text import contains_secret
    if contains_secret(text):
        return None
    return (text, pref_key, primary_chrome_directory)


def match_desktop_command(text: str,
                          preferred_apps=None,
                          primary_chrome_directory: str = ""
                          ) -> Optional[DesktopPlan]:
    """Match a basic desktop/media/app/file command, or None."""
    key = _match_memo_key(text, preferred_apps,
                          primary_chrome_directory)
    if key is None:
        return _match_desktop_command_uncached(
            text, preferred_apps=preferred_apps,
            primary_chrome_directory=primary_chrome_directory)
    import copy as _copy
    with _MATCH_MEMO_LOCK:
        if key in _MATCH_MEMO:
            hit = _MATCH_MEMO[key]
            return _copy.deepcopy(hit) \
                if hit is not None else None
    result = _match_desktop_command_uncached(
        text, preferred_apps=preferred_apps,
        primary_chrome_directory=primary_chrome_directory)
    with _MATCH_MEMO_LOCK:
        if len(_MATCH_MEMO) >= _MATCH_MEMO_MAX:
            _MATCH_MEMO.pop(next(iter(_MATCH_MEMO)), None)
        _MATCH_MEMO[key] = _copy.deepcopy(result) \
            if result is not None else None
    return result


def _match_desktop_command_uncached(
        text: str, preferred_apps=None,
        primary_chrome_directory: str = ""
        ) -> Optional[DesktopPlan]:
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
    # Bare "resume karo" is JARVIS resume (parser intent
    # resume), never media play.  Canonicalisation folds
    # kar/kara into karo, so judge the exact karo form
    # on the original text; "resume kar" stays media
    # transport.
    if " ".join(text.strip().lower().strip(".!?").split()) \
            == "resume karo":
        return None
    if re.fullmatch(
            # Round14 compound identity (crazy358): a
            # settings-toggle clause joined to media is
            # the planner's compound, never a Spotify
            # search for the whole sentence.  A level
            # clause (volume/brightness/sound) joined to
            # media is this lane's own media compound
            # below, which plans the level step beside
            # media play in order ("volume 60 kar do aur
            # gaana baja do" plans both halves).
            r"(?:wifi|bluetooth|dark mode|dnd|"
            r"night light|airplane mode)\b.*"
            r"\b(?:ani|aani|aur|mag|"
            r"pan)\b.*\b(?:gaana|gana|song|music|"
            r"video)\b.*", low):
        return None
    _page163 = _match_settings_page(raw, low)
    if _page163 is not None:
        return _page163
    # Admin surfaces and boot/login identity (crazy197):
    # "registry editor kholo" / "group policy kholo" opened
    # a fake app of that name and "login var chrome ughda"
    # an app called "login var chrome"; both are gated
    # human/operator work, never a desktop open.
    if re.fullmatch(
            r"(?:registry(?:\s+editor)?|group\s+policy|bios|"
            r"uefi|boot\s+menu|regedit|elevated\s+cmd|"
            r"powershell\s+admin|device\s+manager|"
            r"control\s+panel|task\s+manager|"
            r"disk\s+management|event\s+viewer|services|"
            r"computer\s+management|local\s+security\s+policy|"
            r"certificates|network\s+connections|uninstall|"
            r"firmware|tpm|secure\s+boot|bitlocker|"
            # Round10 admin tools (crazy269).
            r"cmd\s+admin\s+madhe|terminal\s+admin|"
            r"powershell\s+administrator\s+mhanun|"
            r"group\s+policy\s+editor|"
            r"local\s+group\s+policy|secpol|gpedit|"
            r"services\s+msc|diskpart|msconfig|"
            r"system\s+configuration|task\s+scheduler|"
            r"performance\s+monitor|resource\s+monitor|"
            r"reliability\s+monitor|"
            r"windows\s+memory\s+diagnostic|"
            r"credential\s+manager|certificate\s+manager|"
            r"uninstall\s+program|system\s+restore|"
            # Round11 admin surfaces (crazy304): admin-
            # mhanun, bare port/hosts and advanced-startup
            # fake-opened an app of that name.
            r"admin\s+mhanun|administrator\s+mhanun|"
            r"port|hosts\s+file|advanced\s+startup|"
            r"click\s+to\s+do)"
            r"(?:\s+settings)?\s+"
            r"(?:kholo|khol\s+do|ughda|ughad|open\s+karo|open)|"
            r"(?:safe|recovery|advanced\s+startup)\s+"
            r"(?:mode\s+)?(?:madhe|me|mein)\s+ja|"
            r"administrator\s+mhanun\s+chalu\s+kara|"
            r"registry\s+badla|"
            # Round12 admin shells (crazy322): sudo/bare
            # elevated shell opens fake-opened an app; the
            # settings-page spelling still lands its page.
            r"(?:sudo|windows\s+terminal\s+admin|powershell|"
            r"cmd|command\s+prompt|terminal|"
            r"regedit\s+admin)\s+"
            r"(?:kholo|khol\s+do|ughda|ughad|open\s+karo|open)",
            low) or re.match(
            r"(?:boot|login)\s+var\b", low) or re.fullmatch(
            # Dusri-window identity is unknown (crazy235):
            # never a fake app open of that name.
            r"(?:dusri|dusra|second|other)\s+window\s+"
            r"(?:ughda|ughad|kholo|open\s+karo|open)", low):
        return None
    # App/device identity (crazy269): an app/device
    # qualifier is that surface's setting, never the
    # system volume/brightness/toggle ("vlc volume vadhav"
    # raised system volume). Gated operator work upstream.
    if re.match(
            r"(?:chrome|youtube|whatsapp|spotify|gmail|"
            r"instagram|zoom|teams|maps|phone|mobile|tv|"
            r"speaker|headphone|earbuds|mouse|keyboard|"
            r"printer|router|edge|vlc|meet|discord|obs|"
            # Round11 app/device identity (crazy304):
            # firefox volume flipped system volume;
            # fridge/modem/camera/office/cafe/hotel/train
            # wifi is that surface, never this PC.
            r"firefox|telegram|fridge|modem|camera|"
            r"office|cafe|hotel|train|"
            # Round12 app/device identity (crazy322):
            # brave/opera/mpv/potplayer/slack/outlook app,
            # soundbar/theatre/projector/monitor/airpods
            # device and kindle/smartwatch/cctv/doorbell/
            # inverter/solar/library/hostel/college/bus/
            # flight/airport wifi is that surface.
            r"brave|opera|mpv|potplayer|slack|outlook|"
            r"soundbar|home\s+theatre|projector|monitor|"
            r"second\s+monitor|dusrya\s+monitor|airpods|"
            r"bluetooth\s+speaker|kindle|smartwatch|cctv|"
            r"doorbell|inverter|solar|library|hostel|"
            r"college|bus|flight|airport|"
            # Round13 app/device identity (crazy340).
            r"netflix|word|excel|powerpoint|photoshop|"
            r"figma|vscode|notion|twitter|facebook|reddit|"
            r"geyser|fan|shevaryacha|gym|mall|"
            r"set\s+top\s+box|"
            r"photos|tablet|watch|car|ac|school|gharcha|"
            r"jio|airtel|dusrya\s+laptop|"
            r"\w+\s+chya\s+(?:laptop|phone))\b[^.]*"
            r"\b(?:dark\s?mode|notifications?|wi[\s-]?fi|"
            r"bluetooth|hotspot|volume|awaaz|awaz|camera|"
            r"mic|location|brightness)\b[^.]*"
            r"\b(?:band|chalu|on|off|vadhav|kami|badhao|"
            r"kam)\b", low) and not re.match(
            # Possessive volume shape is the volume routine's
            # own context ("phone ki awaaz badhao"); the bare
            # device-identity shape ("phone volume badhao",
            # "vlc volume vadhav") stays that surface's.
            r"^(?:[a-z]+\s+){1,3}(?:ka|ki|ke)\s+"
            r"(?:volume|awaaz|awaz|sound)\b", low):
        return None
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
    if re.search(r"\b(?:if|when|unless)\b", low) and not \
            re.match(r"^notify\s+me\s+when\s+.+\s+"
                     r"premieres?$", low):
        # "notify me when X premieres" (crazy148) is the
        # premiere reminder itself, not a conditional play.
        return None
    # Reported Marathi speech (crazy186): "ti mhanali
    # gaana lav" reports someone else's words; swallowing
    # the reporter into a search title plays a fake track.
    # Hindi/Marathi reported verbs are the same frame
    # (crazy204): "usne kaha gaana bajao", "aai bollya
    # gaana lav" and "mitra bolala queue madhe tak" report
    # someone else's words, never a title or queue item.
    if re.search(r"\b(?:mhanali|mhanala|mhanale|"
                 r"sangitla|sangitle|sangitli|"
                 r"kaha|bola|boli|bole|bolala|bolali|"
                 r"bollya|bolle)\b", low) and \
            re.search(r"\b(?:gaana|gana|song|music|track|"
                      r"video|episode|queue|shuffle|"
                      r"playlist|premiere)\b", low):
        return None
    # Media round 11 inert frames: reported volume/queue/
    # pause words, deferred baad-me, conditional agar and
    # Marathi nako negation are never a fake song or a
    # live transport ("baad me gaana bajao", "agar mann
    # kare to gaana bajao", "aai mhanali awaaz kam karo",
    # "pause nako karu", "lyrics dakhva nako").
    if re.search(r"\b(?:mhanali|mhanala|mhanale|"
                 r"sangitla|sangitle|sangitli|kaha|bola|"
                 r"boli|bole|bolala|bolali|bollya|bolle)\b",
                 low) and re.search(
                     r"\b(?:awaaz|awaz|volume|pause|resume|"
                     r"shuffle|lyrics|subtitles?|speed|"
                     r"quality|cast|sleep)\b", low):
        return None
    if re.match(r"^(?:baad\s+(?:me|mein)|kal|tomorrow|"
                r"thodi\s+der\s+baad)\b.*\b(?:gaana|gana|"
                r"song|music|video|episode|pause|play)\b",
                low) or re.match(
                    r"^agar\b.*\b(?:gaana|gana|song|music|"
                    r"video|episode|bajao|chalao|lagao)\b",
                    low) or re.match(
                        r"^mujhe\s+(?:gaana|gana|song|music)"
                        r"\s+(?:sunna|suna)\s+hai$", low):
        return None
    # Scoped nako constraint (crazy331): "pause kar,
    # resume karu nako" / "shuffle chalu kar, band karu
    # nako" keeps the main clause and records what not
    # to do, like the mat-karo scoped form above.  A
    # negated clause naming the main action itself is
    # a retraction and stays inert below.
    _nako17 = re.split(r"[,;]\s*", raw, maxsplit=1)
    if len(_nako17) == 2:
        _neg17 = re.match(
            r"^(.+?)\s+(?:karu|lavu|chalvu)\s+nako$",
            _nako17[1].strip(), re.IGNORECASE)
        if _neg17:
            _main17 = match_desktop_command(
                _nako17[0].strip(),
                preferred_apps=preferred_apps,
                primary_chrome_directory=
                primary_chrome_directory)
            if _main17 is not None and _main17.routine \
                    in ("media_control", "volume",
                        "spotify_play"):
                _neg_plan17 = match_desktop_command(
                    _neg17.group(1).strip() + " kar",
                    preferred_apps=preferred_apps)
                _main_targets17 = {
                    s.target for s in _main17.steps}
                if _neg_plan17 is None or not (
                        _main_targets17 & {
                            s.target
                            for s in _neg_plan17.steps}):
                    _main17.args["constraints"] = [
                        _nako17[1].strip()]
                    return _main17
    if re.search(r"\bnako\b", low) and re.search(
            r"\b(?:pause|gaana|gana|song|shuffle|lyrics|"
            r"queue|volume|awaaz|awaz|speed|episode|play|"
            r"lav|lagao|chalao|bajao|dakhva)\b", low):
        return None
    # Media round 12 inert frames (crazy240): Marathi
    # deferred udya/parva, jevha...tevha and jar...tar
    # conditionals, and lavaycha/aikaycha desire are
    # never a fake song named after the frame word.
    if re.match(r"^(?:udya|parva|parwa)\b.*\b(?:gaana|"
                r"gana|song|music|video|episode|pause|"
                r"play|lav|chalao|bajao)\b", low) or \
            re.match(r"^jevha\b.*\btevha\b.*\b(?:gaana|"
                     r"gana|song|music|video|episode|lav|"
                     r"chalao|bajao)\b", low) or \
            re.match(r"^jar\b.*\btar\b.*\b(?:gaana|gana|"
                     r"song|music|video|episode|lav|"
                     r"chalao|bajao)\b", low) or \
            re.match(r"^(?:mala\s+)?(?:gaana|gana|song|"
                     r"music|video)?\s*(?:lavaycha|"
                     r"aikaycha|baghaycha)\s+ahe$", low):
        return None
    # Media round 13 inert frames (crazy258): lav
    # canonicalises to lagao, which the frames above never
    # listed, so a reported/deferred NAMED track ("mitra
    # mhanala <title> by <artist> lav", "udya <title> by
    # <artist> lav") became a fake song named after the
    # reporter/frame word.  A reporter verb, a deferral
    # opener, a desire frame or a jevha/jar/agar
    # conditional around any media verb/identity is
    # reported/deferred/conditional speech, never a live
    # command -- whatever identity it names.
    if not low.startswith("play ") and re.search(
            r"\b(?:mhanali|mhanala|mhanale|bolale|"
            r"sangitla|sangitle|sangitli|kaha|bola|boli|"
            r"bole|bolala|bolali|bollya|bolle)\b.*"
            r"\b(?:lagao|bajao|chalao|vajav|play|by|"
            r"queue|volume|pause|shuffle)\b", low):
        return None
    if re.match(
            r"^(?:udya|parva|parwa|nantar|thodya\s+velane|"
            r"thodi\s+der\s+(?:me|mein)|shaam\s+ko|"
            r"sham\s+ko|sandhyakali|"
            # Round 14 (crazy279): someday/weekday/
            # time-of-day openers are the same deferral;
            # "kadhi tari / somvari / monday ko / aaj
            # ratri <title> by <artist> lav" became a
            # fake song named after the frame.
            r"kadhi\s+tari|ek\s+divas|somvari|mangalvari|"
            r"budhvari|guruvari|shukravari|shanivari|"
            r"ravivari|(?:monday|tuesday|wednesday|"
            r"thursday|friday|saturday|sunday)\s+ko|"
            r"aaj\s+(?:ratri|shaam|sham|sandhyakali)|"
            r"kal\s+(?:subah|shaam|sham|ratri))\b.*"
            r"\b(?:lagao|bajao|chalao|vajav|play|gaana|"
            r"gana|song|video|episode|pause)\b", low) or \
            re.match(r"^(?:mala|mujhe)\b.*\b(?:aikaycha|"
                     r"sunna|baghaycha|dekhna)\b", low) or \
            re.match(r"^jevha\b.*\btevha\b.*\b(?:lagao|"
                     r"bajao|chalao|play|pause|skip|"
                     r"quality|volume)\b", low) or \
            re.match(r"^jar\b.*\btar\b.*\b(?:lagao|bajao|"
                     r"chalao|play|pause|skip|quality|"
                     r"volume)\b", low) or \
            re.match(r"^agar\b.*\bto\b.*\b(?:lagao|bajao|"
                     r"chalao|play|pause|skip|quality|"
                     r"volume)\b", low):
        return None
    # Conditional opener (crazy349): "kadachit/bahutek
    # <title> by <artist> lav" is maybe-speech, never a
    # fake song named after the frame word.
    if re.match(r"^(?:kadachit|bahutek|shayad|maybe)\b.*"
                r"\b(?:lagao|bajao|chalao|vajav|play|pause|"
                r"gaana|gana|song|video|episode|by)\b", low):
        return None
    # Unnamed cast device (crazy258): "speaker var vajav"
    # names no device identity; never a fake song named
    # "speaker var".
    if re.match(r"^(?:the\s+)?(?:speaker|tv|soundbar|"
                r"chromecast|echo|homepod|headphones?)\s+"
                r"var\s+(?:vajav|chalav|chalao|tak|lagao|"
                r"bajao)$", low):
        return None
    # JARVIS-internal collections are conversation, not apps:
    # "show my reminders" lists schedules, never opens an app
    # named reminders (actual-work round17).
    if re.match(r"^(?:show|list|open)\s+(?:my\s+|mere\s+)?"
                r"(?:reminders?|jobs?|schedules?|memories|memory|"
                r"approvals?|toggles?)\b", low):
        return None
    # Watch/listen history (crazy148): no verified surface
    # reads or clears it, and clearing is destructive; never
    # open a fake app named "watch history".
    if re.match(r"^(?:show|open|clear|delete|erase)\s+"
                r"(?:my\s+)?(?:watch|listening|listen)\s+"
                r"history$", low):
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
    # Contradictory aur-compound / two identities under
    # one verb (crazy258): "pause kar do aur <title> by
    # <artist> baja do" returned None from the compound
    # matcher and then fell through to a fake song named
    # after the whole compound, and "<title> by <artist>
    # aur <title> by <artist> baja do" merged two
    # recordings into one fake identity.  Both are
    # ambiguous sequences, never a search.
    if re.search(r"\s+(?:aur|ani)\s+", low):
        _parts13 = re.split(r"\s+(?:aur|ani)\s+", raw,
                            maxsplit=1, flags=re.IGNORECASE)
        if len(_parts13) == 2:
            _lp13 = match_desktop_command(
                _parts13[0].strip(),
                preferred_apps=preferred_apps,
                primary_chrome_directory=
                primary_chrome_directory)
            _rp13 = match_desktop_command(
                _parts13[1].strip(),
                preferred_apps=preferred_apps,
                primary_chrome_directory=
                primary_chrome_directory)
            if _lp13 is not None and _rp13 is not None:
                _tg13 = [s.target for s in
                         list(_lp13.steps) +
                         list(_rp13.steps)]
                if "pause" in _tg13 and any(
                        t in ("play", "spotify_search_play")
                        for t in _tg13):
                    return None
    _two13 = re.match(
        r"^(?:play\s+)?(?P<a>.+?\s+by\s+.+?)\s+"
        r"(?:aur|and|ani)\s+(?P<b>.+?\s+by\s+.+)$", low)
    if _two13 and not re.search(
            r"\b(?:bajao|chalao|lagao|play|karo|kar)\b",
            _two13.group("a")):
        return None
    plan = (_match_chrome_profile(
                raw, low, primary_chrome_directory)
            or _match_capcut(raw, low)
            or _match_paint(raw, low)
            or _match_media_compound(raw, low)
            or _match_spotify_play(raw, low)
            or _match_media(raw, low)
            or _match_volume(raw, low)
            # Inbox read before form controls: "check
            # gmail inbox" is not checking a checkbox
            # labelled "gmail inbox".
            or _match_gmail_inbox(raw, low)
            or _match_form(raw, low)
            or _match_container_site(raw, low)
            or _match_site_search(raw, low)
            or _match_settings_page(raw, low)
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
        # A quoted title (crazy148) is the title, not title
        # plus a stray quote in the search identity.
        return (m.group("title").strip().strip("\"'\u201c\u201d")
                .strip(),
                m.group("artist").strip().strip("\"'")
                .strip())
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
    (r"^(?:gaana|song|music)\s+(?:resume|play|chalu)\s+"
     r"(?:karo|kar|kara|kar\s+do|kara\s+do)$",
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
    # Bare "resume karo" is JARVIS resume, never media;
    # resume kar/kara and unpause karo keep transport.
    (r"^(?:resume\s+(?:kar|kara|kar\s+do|kara\s+do)|"
     r"unpause\s+(?:karo|kar|kara|kar\s+do|kara\s+do))$",
     "play"),
    (r"^(?:next|agla)\s+(?:karo|kar\s+do)$", "next"),
    (r"^(?:previous|prev|pichla)\s+(?:karo|kar\s+do)$",
     "previous"),
    # Marathi play verbs (prod3-b): vajav/aikav are the
    # same transport verb as chalao/lagao; without them
    # "pudcha gana vajav" (canonical "agla gaana vajav")
    # fell through to a Spotify title search. The oblique
    # direction forms pudche/magche are not canonicalised.
    (r"^(?:next|agla|pudche|pudhche)\s+"
     r"(?:gaana|gaane|song|track|video|"
     r"podcast|album|reel)"
     r"(?:\s+(?:lagao|chalao|bajao|vajav|vajva|aikav|"
     r"aikva|karo|kar\s+do|"
     r"play\s+karo|chalu\s+karo))?$",
     "next"),
    (r"^(?:previous|pichla|magche|pehle\s+wala)\s+"
     r"(?:gaana|gaane|song|track|video|podcast|album|reel)"
     r"(?:\s+(?:lagao|chalao|bajao|vajav|vajva|aikav|"
     r"aikva|karo|kar\s+do|"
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
     r"(?:resume|play|chalu)(?:\s+(?:karo|kar|kara|"
     r"kar\s+do|kara\s+do))?$",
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
     r"vajav|vajva|aikav|aikva|play\s+karo))?"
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
     r"vajav|vajva|aikav|aikva|play\s+karo))?"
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
    # Cancel-mid-play tail (crazy148): "play X by Y and
    # cancel" retracts the play; never artist words.
    if re.search(r"\s+(?:and|aur)\s+cancel(?:\s+it)?$",
                 low):
        return True
    # Exception tail (crazy168): "play X by Y not Z"
    # names what NOT to play; swallowing it into the
    # artist plays the wrong recording.
    if re.search(r"\s+not\s+.+$", low):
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
    # Round-7 tails (crazy148): fullscreen / mute /
    # subtitles are exact extra steps, never artist words.
    for pattern, step in (
            (r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+"
             r"(?:in\s+full[-\s]?screen|full[-\s]?screen\s+"
             r"(?:me|mein)|(?:and|aur)\s+full[-\s]?screen"
             r"(?:\s+(?:karo|kar\s+do))?)$",
             _media_step("fullscreen_on",
                         expect="fullscreen")),
            (r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+"
             r"(?:with\s+subtitles|subtitles\s+ke\s+saath|"
             r"(?:and|aur)\s+subtitles\s+on"
             r"(?:\s+(?:karo|kar\s+do))?)$",
             _media_step("subtitles_on",
                         expect="subtitles_on"))):
        m = re.match(pattern, raw, re.IGNORECASE)
        if m:
            plan = _spotify_plan(m.group("q").strip(" \"'"))
            return DesktopPlan(
                plan.routine, plan.toggle,
                list(plan.steps) + [step],
                {**plan.args, step.target: True})
    m = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+(?:and|aur)\s+"
        r"mute(?:\s+it|\s+karo|\s+kar\s+do)?$", raw,
        re.IGNORECASE)
    if m:
        plan = _spotify_plan(m.group("q").strip(" \"'"))
        return DesktopPlan(
            plan.routine, plan.toggle,
            list(plan.steps) + [RoutineStep(
                "volume", "mute", expect="volume")],
            {**plan.args, "mute": True})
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
    # Aur-compound (crazy204): two media/volume clauses
    # joined by "aur" are both exact steps in order --
    # "volume 60 kar do aur gaana baja do" is volume then
    # play, never a fake song named "volume 60 kar do
    # aur", and "gaana baja do aur volume 60 kar do" plans
    # both halves.  Each half must plan on its own as a
    # media/volume routine; a gated or unknown half
    # (message/send/call) plans nothing here, and a
    # contradictory pause+play pair is not a sequence.
    # Marathi "ani" joins the same two clauses as "aur"
    # (crazy223): "volume 60 kar do ani gaana baja do".
    # Phir/mag join the same two clauses in sequence
    # (crazy240): "pause karo phir volume badhao",
    # "volume 60 kar mag gaana baja do".
    # Karke/karun join the same two clauses (crazy279):
    # "pause karke volume badhao" / "pause karun volume
    # kami kar" is pause-first with its sibling held,
    # never pause alone or nothing.  Both halves must
    # still plan as media/volume on their own, so a
    # completive tail ("download karun tak") never splits.
    # Comma/semicolon join (crazy349): "pause kar,
    # volume kami kar" is the same two exact clauses;
    # both halves must still plan media/volume alone,
    # so a title comma or gated half never splits.
    if re.search(r"\s+(?:aur|ani|phir|mag|karke|karun)\s+"
                 r"|[,;]\s+", low):
        _parts = re.split(
            r"\s+(?:aur|ani|phir|mag|karke|karun)\s+"
            r"|[,;]\s+", raw,
            maxsplit=1, flags=re.IGNORECASE)
        _left, _right = _parts if len(_parts) == 2 \
            else (None, None)
        if _left and _right:
            _lp = match_desktop_command(_left.strip())
            _rp = match_desktop_command(_right.strip())
            if _lp is not None and _rp is not None and \
                    _lp.routine in ("media_control",
                                    "volume",
                                    "spotify_play") and \
                    _rp.routine in ("media_control",
                                    "volume",
                                    "spotify_play"):
                _targets = [s.target for s in
                            list(_lp.steps) + list(_rp.steps)]
                if "pause" in _targets and any(
                        t in ("play", "spotify_search_play")
                        for t in _targets):
                    return None
                return DesktopPlan(
                    _lp.routine, _lp.toggle,
                    list(_lp.steps) + list(_rp.steps),
                    {**_lp.args, **_rp.args,
                     "compound": True})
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

    # Anchored transport shapes are transport, never a
    # title search ("iske pehle wala gaana lagao" searched
    # Spotify for that phrase in a later round lane).
    for _pattern, _action in _MEDIA_PATTERNS:
        if re.match(_pattern, low):
            _expect = {"pause": "paused", "play": "playing",
                       "next": "", "previous": "",
                       "now_playing": ""}[_action]
            return DesktopPlan(
                "media_control", "system_control",
                [_media_step(_action, expect=_expect)],
                {"action": _action})

    # Media round 18 (crazy349): audio/chalu-thev/track
    # transport, Devanagari pudhche/magche, sagli-gaani
    # loop-all, fraction-minute seek, chaturthansh
    # volume, paune/triple/veg-pat speed, qhd/8k quality,
    # odia/assamese subtitle identity, queue/cast/pip/
    # fullscreen/sleep/episode/ad thev tails and ata
    # named play.  Anchored only; repeat chalu (one or
    # all?) and quality madhyam/changli (no rung) stay
    # unplanned.
    def _vol18(action, text=""):
        return DesktopPlan(
            "volume", "system_control",
            [RoutineStep("volume", action, text=text,
                         expect="volume")],
            {"action": action, "value": text})

    _K18 = r"(?:kara|karo|kar|kar\s+do)"
    _L18 = r"(?:lagao|lav|chalav|chalao|bajao|vajav)"
    if re.match(r"^audio\s+(?:chalu|suru)\s+" + _K18 + r"$",
                low) or re.match(
            r"^(?:playback|gaana|gana|gaane|sangeet|song|"
            r"music|video|track)\s+chalu\s+"
            r"(?:thev|theva)$", low) or re.match(
            r"^gaane\s+chalu\s+(?:thev|theva)$", low):
        return _state_plan("play", expect="playing")
    if re.match(r"^audio\s+(?:band\s+" + _K18 +
                r"|thamva|thambav|thambva)$", low):
        return _state_plan("pause", expect="paused")
    _m18 = re.match(
        r"^track\s+(?P<d>pudhcha|agla|magcha|pichla)\s+"
        r"(?:dabava|dabav|dabao)$", low) or re.match(
        r"^(?P<d>पुढचे|मागचे)\s+(?:gaane|गाणे)\s+" + _L18 +
        r"$", low)
    if _m18:
        return _state_plan(
            "next" if _m18.group("d") in (
                "pudhcha", "agla", "पुढचे") else "previous",
            expect="playing")
    if re.match(r"^(?:sagli|sagle|sarva|sarv|saari)\s+"
                r"(?:gaani|gaane|gani|songs|tracks)\s+"
                r"(?:loop|repeat)\s+(?:" + _K18 + r"|" +
                _L18 + r")$", low):
        return _state_plan("loop_all", expect="repeat all")
    if re.match(r"^shuffle\s+(?:laga|lagao|lavun)\s+"
                r"(?:thev|theva)$", low):
        return _state_plan("shuffle_on",
                           expect="shuffle on")
    if re.match(r"^(?:repeat|loop)\s+band\s+karun\s+"
                r"(?:thev|theva|tak|taka)$", low):
        return _state_plan("loop_off", expect="repeat off")
    # Seek fraction-minute, minute pe-jao, restart root.
    _frac18 = {"pav": 0.25, "ardha": 0.5, "ardhi": 0.5,
               "paune": 0.75, "sava": 1.25, "deed": 1.5,
               "dedh": 1.5, "adich": 2.5, "dhai": 2.5}
    _m18 = re.match(
        r"^(?P<f>pav|ardha|ardhi|paune|sava|deed|dedh|"
        r"adich|dhai)\s+minutes?\s+"
        r"(?P<d>pudhe|mage|maghe|aage|peeche)"
        r"(?:\s+(?:jao|ja|ghe))?$", low)
    if _m18:
        _secs18 = _frac18[_m18.group("f")] * 60
        return _state_plan(
            "seek_forward" if _m18.group("d") in (
                "pudhe", "aage") else "seek_back",
            "%g" % _secs18, expect="position")
    _m18 = re.match(
        r"^(?P<n>" + _NUM + r")\s+minutes?\s+"
        r"(?:pe|par|var)\s+(?:le\s+)?(?:jao|ja|ghe)$", low)
    if _m18:
        _secs18 = _num_value(_m18.group("n")) * 60
        if not 1 <= _secs18 <= 86400:
            return None
        return _state_plan("seek_to", str(_secs18),
                           expect="position")
    if re.match(r"^suruvatila\s+(?:gheun\s+)?"
                r"(?:jao|ja|ghe)$", low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_back", text="3600",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart"})
    # Volume chaturthansh counts, thoda-thoda, mute dabav.
    _m18 = re.match(
        r"^(?:awaaz|awaz|volume)\s+(?P<n>ek|don|do|teen|"
        r"char|chaar)\s+chaturthansh\s+(?:" + _K18 +
        r"|thev|theva)$", low)
    if _m18:
        return _vol18("set", str(
            {"ek": 25, "don": 50, "do": 50, "teen": 75,
             "char": 100, "chaar": 100}[_m18.group("n")]))
    if re.match(r"^(?:awaaz|awaz|volume)\s+thoda\s+thoda\s+"
                r"(?:vadva|vadhav|badhao)$", low):
        return _vol18("up", "10")
    if re.match(r"^(?:awaaz|awaz|volume)\s+thoda\s+thoda\s+"
                r"(?:kami|kam)(?:\s+" + _K18 + r")?$", low):
        return _vol18("down", "10")
    if re.match(r"^(?:awaaz|awaz|volume)\s+mute\s+"
                r"(?:dabava|dabav|dabao)$", low) or \
            re.match(r"^awaaz\s+band\s+(?:dabava|dabav|"
                     r"dabao|दबाव)$", low):
        return _vol18("mute")
    # Speed paune alone, triple, veg-pat, manner words
    # and the Devanagari gati fraction shape.
    if re.match(r"^(?:speed|veg|gati)\s+paune(?:\s+pat)?\s+"
                r"(?:" + _K18 + r"|thev|theva)$", low) or \
            re.match(r"^gati\s+पाऊण\s+(?:thev|theva|ठेव|कर)$",
                     low):
        return _state_plan("set_speed", "0.75",
                           expect="speed 0.75x")
    if re.match(r"^(?:speed|veg)\s+triple\s+(?:" + _K18 +
                r"|thev|theva)$", low):
        return _state_plan("set_speed", "3",
                           expect="speed 3x")
    _m18 = re.match(
        r"^veg\s+(?P<n>don|do|teen|char|chaar)\s+pat\s+"
        r"(?:" + _K18 + r"|thev|theva)$", low)
    if _m18:
        _rate18 = {"don": 2, "do": 2, "teen": 3,
                   "char": 4, "chaar": 4}[_m18.group("n")]
        return _state_plan("set_speed", str(_rate18),
                           expect=f"speed {_rate18}x")
    if re.match(r"^(?:gati|गती)\s+(?:दीड|dedh|deed)"
                r"(?:\s+(?:पट|pat))?\s+"
                r"(?:कर|ठेव|karo|kar|thev|theva)$", low):
        return _state_plan("set_speed", "1.5",
                           expect="speed 1.5x")
    if re.match(r"^(?:speed|veg|gati)\s+"
                r"(?:savkash|slow)\s+(?:" + _K18 +
                r"|thev|theva)$", low):
        return _state_plan("speed_down", expect="speed")
    if re.match(r"^(?:speed|veg|gati)\s+"
                r"(?:jalad|fast)\s+(?:" + _K18 +
                r"|thev|theva)$", low):
        return _state_plan("speed_up", expect="speed")
    # Quality qhd/8k rungs and best/varchi placements.
    _m18 = re.match(
        r"^(?:quality\s+)?(?P<r>qhd|8k)\s+(?:" + _K18 +
        r"|madhe\s+tak|var\s+tak|thev|theva)$", low)
    if _m18:
        return _state_plan(
            "quality_set",
            "1440p" if _m18.group("r") == "qhd"
            else "4320p", expect="quality")
    if re.match(r"^(?:video\s+quality|resolution|quality)"
                r"\s+(?:best|varchi|sarvat\s+changli)\s+"
                r"(?:" + _K18 + r"|thev|theva)$", low):
        return _state_plan("quality_set", "highest",
                           expect="quality")
    # Subtitles odia/assamese identity, band/chalu thev.
    _m18 = re.match(
        r"^(?:subtitles?|captions?)\s+"
        r"(?P<x>odia|assamese|oriya)\s+madhe\s+"
        r"(?:tak|thev|theva)$", low)
    if _m18:
        return _state_plan(
            "subtitles_language",
            "odia" if _m18.group("x") == "oriya"
            else _m18.group("x"), expect="subtitles")
    if re.match(r"^(?:subtitles?|captions?)\s+band\s+"
                r"karun\s+(?:thev|theva|tak|taka)$", low):
        return _state_plan("subtitles_off",
                           expect="subtitles_off")
    if re.match(r"^(?:subtitles?|captions?|upashirshake)"
                r"\s+chalu\s+karun\s+"
                r"(?:thev|theva|tak|taka)$", low):
        return _state_plan("subtitles_on",
                           expect="subtitles_on")
    # Queue tak-na and clear/remove thev tails.
    if re.match(r"^(?:he\s+)?queue\s+madhe\s+tak\s+na$",
                low):
        return _state_plan("queue_add", expect="queue")
    if re.match(r"^queue\s+(?:rikami|saaf|clear|khali)\s+"
                r"karun\s+(?:thev|theva|tak|taka)$", low):
        return _state_plan("queue_clear", expect="queue")
    if re.match(r"^queue\s+madhun\s+kadhun\s+"
                r"(?:thev|theva|tak|taka)$", low):
        return _state_plan("queue_remove", expect="queue")
    # Cast var karun-thev identity in either order.
    _m18 = re.match(
        r"^(?P<dev>[a-z0-9][a-z0-9 ]*?)\s+var\s+cast\s+"
        r"karun\s+(?:thev|theva|tak|taka)$", low) or \
        re.match(
            r"^cast\s+(?P<dev>[a-z0-9][a-z0-9 ]*?)\s+var\s+"
            r"karun\s+(?:thev|theva|tak|taka)$", low)
    if _m18:
        _dev18 = _m18.group("dev").strip()
        if _dev18 and " by " not in _dev18 and \
                len(_dev18.split()) <= 5:
            return _state_plan("cast_to", _dev18,
                               expect="casting")
    # PiP/fullscreen chalu and kadhun tails.
    if re.match(r"^(?:purna\s+screen|fullscreen)\s+chalu"
                r"(?:\s+" + _K18 + r"|\s+karun\s+"
                r"(?:thev|theva|tak|taka))$", low):
        return _state_plan("fullscreen_on",
                           expect="fullscreen")
    if re.match(r"^chhoti\s+(?:screen|window)\s+"
                r"(?:kadha|kadh|kadhun\s+(?:tak|taka))$",
                low):
        return _state_plan("pip_off", expect="pip")
    # Sleep don-taasane, lav order, timer-nantar, taas.
    _m18 = re.match(
        r"^(?P<n>" + _NUM + r")\s+taasane\s+band\s+"
        r"(?:" + _K18 + r")$", low) or re.match(
        r"^sleep\s+timer\s+(?P<n>" + _NUM + r")\s+taas\s+"
        r"(?:thev|theva|" + _L18 + r")$", low) or re.match(
        r"^(?P<n>" + _NUM + r")\s+taas\s+sleep\s+timer\s+"
        r"(?:thev|theva)$", low)
    if _m18:
        _mins18 = _num_value(_m18.group("n")) * 60
        if not 1 <= _mins18 <= 720:
            return None
        return _state_plan("sleep_timer", str(_mins18),
                           expect="sleep timer")
    _m18 = re.match(
        r"^sleep\s+timer\s+(?:lav|lagao)\s+"
        r"(?P<n>" + _NUM + r")\s+minutes?$", low) or \
        re.match(
            r"^timer\s+(?P<n>" + _NUM + r")\s+minutes?\s+"
            r"nantar\s+band\s+(?:" + _K18 + r")$", low) or \
        re.match(
            r"^sleep\s+timer\s+(?P<f>ardha|ardhi|pav|"
            r"paune|sava|deed|adich)\s+taas\s+"
            r"(?:thev|theva)$", low)
    if _m18:
        _mins18 = _frac18[_m18.group("f")] * 60 \
            if _m18.groupdict().get("f") else \
            _num_value(_m18.group("n"))
        if not 1 <= _mins18 <= 720:
            return None
        return _state_plan("sleep_timer", "%g" % _mins18,
                           expect="sleep timer")
    # Episode previous dabav, pudhcha/magcha lav, bhaag.
    _m18 = re.match(
        r"^(?:previous|pichla)\s+episode\s+"
        r"(?:dabava|dabav|dabao)$", low) or re.match(
        r"^episode\s+(?P<d>pudhcha|agla|next|magcha|"
        r"pichla|previous)\s+(?:" + _L18 + r")$", low) or \
        re.match(
            r"^(?P<d>agla|pudhcha|magcha|pichla)\s+भाग\s+"
            + _L18 + r"$", low)
    if _m18:
        _d18 = _m18.groupdict().get("d") or "previous"
        return _state_plan(
            "episode_next" if _d18 in (
                "pudhcha", "agla", "next")
            else "episode_previous", expect="episode")
    # Ad/segment skip karun/dabav and jahirat vagal.
    if re.match(r"^(?:ad|jahirat|jahiraat)\s+skip\s+"
                r"(?:karun\s+(?:thev|theva|tak|taka)|"
                r"dabava|dabav|dabao)$", low) or re.match(
            r"^(?:jahirat|जाहिरात)\s+(?:vagal|वगळ)$", low):
        return _state_plan("skip_ad", expect="ad")
    _m18 = re.match(
        r"^(?P<seg>sponsor|intro|recap|credits|outro)\s+"
        r"skip\s+karun\s+(?:thev|theva|tak|taka)$", low)
    if _m18:
        return _state_plan("skip_segment",
                           _m18.group("seg"),
                           expect="segment")
    # Named play: play-kar-na tail and ata (now) is a
    # time word, never part of the track identity.
    _m18 = re.match(
        r"^(?P<q>.+?\s+by\s+.+?)\s+play\s+"
        r"(?:karo|kar|kara)(?:\s+na)?$", raw,
        re.IGNORECASE) or re.match(
        r"^(?:ata|atta)\s+(?P<q>.+?\s+by\s+.+?)\s+" +
        _L18 + r"$", raw, re.IGNORECASE) or re.match(
        r"^(?P<q>.+?\s+by\s+.+?)\s+(?:ata|atta)\s+" +
        _L18 + r"$", raw, re.IGNORECASE) or re.match(
        r"^(?P<q>.+?\s+by\s+.+?)\s+" + _L18 +
        r"\s+(?:ata|atta)$", raw, re.IGNORECASE)
    if _m18:
        return _spotify_plan(
            _m18.group("q").strip(" \"'[]"))

    # Media round 17 (crazy331): suru/thamva transport
    # objects, dabava press tails, ek/tech gaana loop,
    # karun-thev tails, decimal-minute/taas/English seek,
    # suruvatipasun restart, takka/thoda/fraction volume,
    # deed/adich/pav speed and veg, fhd/2k/best/worst
    # quality, bangla/tamizh/angreji subtitle identity
    # canonicalised, queue thev/kadha/kara/pahile, cast
    # la/karun-tak identity, pip/mini kadha, fullscreen
    # karun/madhun tails, chhoti chalu, sleep taasane/
    # nantar/band-kara, episode dabav, ad kadha, sponsor
    # segment, vajava/sunvaun/aikva/lav named play,
    # bracketed identity and playlist add-karun-tak
    # twins.  Anchored only; bare repeat dabav (one or
    # all?), quality thodi changli (no rung) and cast
    # kar (no device) stay unplanned.
    def _vol17(action, text=""):
        return DesktopPlan(
            "volume", "system_control",
            [RoutineStep("volume", action, text=text,
                         expect="volume")],
            {"action": action, "value": text})

    _frac17 = {"pav": 0.25, "ardha": 0.5, "ardhi": 0.5,
               "aadha": 0.5, "aadhi": 0.5, "sava": 1.25,
               "savva": 1.25, "deed": 1.5, "dedh": 1.5,
               "deedh": 1.5, "adich": 2.5, "dhai": 2.5,
               "teen chaturthansh": 0.75}
    _frac17_re = "|".join(sorted(_frac17, key=len,
                                 reverse=True))
    if re.match(r"^(?:playback|sangeet|gaane|gaana|"
                r"gana|song|music|video|track)\s+"
                r"(?:suru|chalu)\s+"
                r"(?:kara|karo|kar|kar\s+do)$", low):
        return _state_plan("play", expect="playing")
    if re.match(r"^(?:playback|sangeet|gaane|gaana|"
                r"gana|song|music|video|track)\s+"
                r"(?:thamva|thambav|thamav|thambva)$",
                low):
        return _state_plan("pause", expect="paused")
    _m17 = re.match(
        r"^(?P<v>play|resume|pause|next|previous)\s+"
        r"(?:dabava|dabav|dabao)$", low) or re.match(
        r"^(?P<v>pudhcha|agla|magcha|pichla)\s+"
        r"(?:gaana|gana|song|track|video)\s+"
        r"(?:dabava|dabav|dabao)$", low)
    if _m17:
        _act17 = {"play": "play", "resume": "play",
                  "pause": "pause", "next": "next",
                  "pudhcha": "next", "agla": "next",
                  "previous": "previous",
                  "magcha": "previous",
                  "pichla": "previous"}[_m17.group("v")]
        return _state_plan(
            _act17,
            expect="paused" if _act17 == "pause"
            else "playing")
    if re.match(r"^shuffle\s+(?:chalu\s+)?"
                r"(?:dabava|dabav|dabao)$", low):
        return _state_plan("shuffle_on",
                           expect="shuffle on")
    if re.match(r"^shuffle\s+(?:band|off)\s+"
                r"(?:dabava|dabav|dabao)$", low):
        return _state_plan("shuffle_off",
                           expect="shuffle off")
    if re.match(r"^(?:repeat|loop)\s+ek\s+"
                r"(?:dabava|dabav|dabao)$", low) or \
            re.match(r"^(?:ek|tech|ekach)\s+"
                     r"(?:gaana|gana|song|track)\s+"
                     r"(?:loop|repeat)\s+"
                     r"(?:kara|karo|kar|kar\s+do)$", low):
        return _state_plan("loop_one",
                           expect="repeat one")
    if re.match(r"^(?:repeat|loop)\s+(?:band|off)\s+"
                r"(?:dabava|dabav|dabao)$", low):
        return _state_plan("loop_off", expect="repeat off")
    _m17 = re.match(
        r"^(?P<v>play|resume|pause|next|previous)\s+"
        r"karun\s+(?:thev|theva|tak|taka)$", low)
    if _m17:
        _act17 = {"resume": "play"}.get(
            _m17.group("v"), _m17.group("v"))
        return _state_plan(
            _act17,
            expect="paused" if _act17 == "pause"
            else "playing")
    # Seek: decimal amounts, taas amounts, English
    # seek-forward and restart-from-beginning roots.
    _m17 = re.match(
        r"^(?P<n>[0-9]+(?:\.[0-9]+)?)\s+"
        r"(?P<u>seconds?|secs?|minutes?|mins?|taas|"
        r"hours?)\s+(?P<d>pudhe|mage|maghe|aage|"
        r"peeche|forward|backward|back)$", low) or \
        re.match(
            r"^seek\s+(?P<n>[0-9]+(?:\.[0-9]+)?)\s+"
            r"(?P<u>seconds?|secs?|minutes?|mins?)\s+"
            r"(?P<d>forward|backward|back)$", low) or \
        re.match(
            r"^seek\s+(?P<d>forward|backward|back)\s+"
            r"(?P<n>[0-9]+(?:\.[0-9]+)?)\s+"
            r"(?P<u>seconds?|secs?|minutes?|mins?)$", low)
    if _m17:
        _mult17 = 3600 if _m17.group("u") in (
            "taas", "hour", "hours") else (
                60 if _m17.group("u").startswith("min")
                else 1)
        _secs17 = float(_m17.group("n")) * _mult17
        if not 1 <= _secs17 <= 7200:
            return None
        return _state_plan(
            "seek_forward" if _m17.group("d") in (
                "pudhe", "aage", "forward")
            else "seek_back",
            "%g" % _secs17, expect="position")
    _m17 = re.match(
        r"^(?P<f>" + _frac17_re + r"|" + _NUM + r")\s+"
        r"taas\s+(?P<d>pudhe|mage|maghe|aage|peeche)$",
        low)
    if _m17:
        _amt17 = _frac17.get(_m17.group("f"))
        if _amt17 is None:
            _amt17 = _num_value(_m17.group("f"))
        _secs17 = _amt17 * 3600
        if not 1 <= _secs17 <= 7200:
            return None
        return _state_plan(
            "seek_forward" if _m17.group("d") in (
                "pudhe", "aage") else "seek_back",
            "%g" % _secs17, expect="position")
    if re.match(r"^(?:suruvatipasun|suruvat\s+pasun|"
                r"beginning\s+pasun|start\s+pasun)\s+"
                r"(?:lav|chalav|chalao|lagao|bajao|"
                r"play\s+(?:kara|karo|kar))$", low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_back", text="3600",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart"})
    # Volume: takka singular, thoda tails, mute tails
    # and fraction-of-full levels.
    _m17 = re.match(
        r"^(?:awaaz|awaz|volume)\s+(?P<n>" + _NUM +
        r")\s+takka\s+(?P<d>vadva|vadhav|badhao|kami|"
        r"kam)(?:\s+(?:kara|karo|kar|kar\s+do))?$", low)
    if _m17:
        _n17 = _num_value(_m17.group("n"))
        if not 1 <= _n17 <= 100:
            return None
        return _vol17(
            "up" if _m17.group("d") in (
                "vadva", "vadhav", "badhao") else "down",
            str(_n17))
    if re.match(r"^(?:awaaz|awaz|volume)\s+"
                r"(?:jast|jasta|zyada|adhik)\s+"
                r"(?:kara|karo|kar)\s+thoda$", low) or \
            re.match(r"^(?:awaaz|awaz|volume)\s+"
                     r"(?:vadva|vadhav|badhao)\s+thoda$",
                     low):
        return _vol17("up", "10")
    if re.match(r"^(?:awaaz|awaz|volume)\s+"
                r"(?:ghatao|ghata|kami\s+(?:kara|karo|kar)|"
                r"kam\s+(?:kara|karo|kar))\s+thoda$", low):
        return _vol17("down", "10")
    if re.match(r"^mute\s+karun\s+(?:thev|theva|tak|"
                r"taka)$", low) or re.match(
            r"^(?:awaaz|awaz|volume)\s+band\s+karun\s+"
            r"(?:thev|theva|tak|taka)$", low):
        return _vol17("mute")
    if re.match(r"^unmute\s+karun\s+(?:thev|theva|tak|"
                r"taka)$", low):
        return _vol17("unmute")
    _m17 = re.match(
        r"^(?:awaaz|awaz|volume)\s+(?P<f>" + _frac17_re +
        r")\s+(?:kara|karo|kar|thev|theva)$", low)
    if _m17:
        _lvl17 = _frac17[_m17.group("f")] * 100
        if not 0 < _lvl17 <= 100:
            return None
        return _vol17("set", "%g" % _lvl17)
    # Speed: fraction words, thoda manner, veg root,
    # reset tails and the Devanagari gati shape.
    _m17 = re.match(
        r"^(?:speed|veg|gati)\s+(?P<f>" + _frac17_re +
        r")(?:\s+(?:pat|guna))?\s+"
        r"(?:kara|karo|kar|kar\s+do|thev|theva)$", low)
    if _m17:
        _rate17 = _frac17[_m17.group("f")]
        if not 0.25 <= _rate17 <= 4.0:
            return None
        return _state_plan("set_speed", "%g" % _rate17,
                           expect="speed %gx" % _rate17)
    if re.match(r"^गती\s+(?P<f>अर्धी|अर्धा|पाव|दीड|"
                r"अडीच)\s+(?:ठेव|कर)$", low):
        _rate17 = {"अर्धी": 0.5, "अर्धा": 0.5, "पाव": 0.25,
                   "दीड": 1.5, "अडीच": 2.5}[
                       re.match(r"^गती\s+(\S+)\s", low)
                       .group(1)]
        return _state_plan("set_speed", "%g" % _rate17,
                           expect="speed %gx" % _rate17)
    if re.match(r"^(?:speed|veg)\s+thoda\s+"
                r"(?:vadva|vadhav|badhao)$", low) or \
            re.match(r"^veg\s+(?:vadva|vadhav|badhao)$",
                     low):
        return _state_plan("speed_up", expect="speed")
    if re.match(r"^(?:speed|veg)\s+thoda\s+(?:kami|kam)"
                r"\s+(?:kara|karo|kar|kar\s+do)$", low) or \
            re.match(r"^veg\s+(?:kami|kam)\s+"
                     r"(?:kara|karo|kar|kar\s+do)$", low):
        return _state_plan("speed_down", expect="speed")
    if re.match(r"^(?:speed|veg)\s+"
                r"(?:normal|original|reset|samanya)\s+"
                r"(?:karun\s+(?:tak|taka|thev|theva)|"
                r"thev|theva|kara|karo|kar|kar\s+do)$",
                low):
        return _state_plan("set_speed", "1",
                           expect="speed 1x")
    # Quality: fhd/2k/hd rungs, best/worst/varchi
    # extremes and madhe/var tak placements.
    _m17 = re.match(
        r"^(?P<r>fhd|full\s+hd|2k|hd)\s+"
        r"(?:kara|karo|kar|kar\s+do|madhe\s+tak|"
        r"var\s+tak)$", low)
    if _m17:
        return _state_plan(
            "quality_set",
            {"fhd": "1080p", "full hd": "1080p",
             "2k": "1440p", "hd": "720p"}[
                 _m17.group("r")],
            expect="quality")
    if re.match(r"^quality\s+(?:best|varchi|"
                r"sarvat\s+changli|sarvat\s+varchi)\s+"
                r"(?:karun\s+(?:tak|taka|thev|theva)|"
                r"kara|karo|kar|kar\s+do|thev|theva)$",
                low):
        return _state_plan("quality_set", "highest",
                           expect="quality")
    if re.match(r"^quality\s+(?:worst|khalchi|"
                r"sarvat\s+khalchi)\s+"
                r"(?:karun\s+(?:tak|taka|thev|theva)|"
                r"kara|karo|kar|kar\s+do|thev|theva)$",
                low):
        return _state_plan("quality_set", "lowest",
                           expect="quality")
    _m17 = re.match(
        r"^quality\s+madhe\s+tak\s+(?P<n>144|240|360|"
        r"480|720|1080|1440|2160)(?:p)?$", low) or \
        re.match(
            r"^(?P<n>144|240|360|480|720|1080|1440|"
            r"2160)p?\s+(?:madhe|var)\s+tak$", low)
    if _m17:
        return _state_plan("quality_set",
                           _m17.group("n") + "p",
                           expect="quality")
    # Subtitles: alias identity canonicalises to the
    # language itself, kadha/lapva removes, madhe-tak
    # places.
    _lang17 = {"hindi": "hindi", "marathi": "marathi",
               "english": "english",
               "angrezi": "english",
               "angreji": "english", "tamil": "tamil",
               "tamizh": "tamil", "telugu": "telugu",
               "kannada": "kannada",
               "malayalam": "malayalam",
               "bengali": "bengali",
               "bangla": "bengali",
               "punjabi": "punjabi",
               "gujarati": "gujarati", "urdu": "urdu"}
    _lang17_re = "|".join(sorted(_lang17, key=len,
                                 reverse=True))
    _m17 = re.match(
        r"^(?P<x>" + _lang17_re + r")\s+"
        r"(?:subtitles?|captions?)\s+"
        r"(?:lav|lagao|chalu\s+(?:kara|karo|kar)|"
        r"kara|karo|kar)$", raw, re.IGNORECASE) or \
        re.match(
            r"^(?:subtitles?|captions?)\s+(?P<x>" +
            _lang17_re + r")\s+madhe\s+"
            r"(?:tak|thev|theva|kara|karo|kar)$",
            raw, re.IGNORECASE)
    if _m17:
        # A canonical language keeps its typed case
        # ("Hindi subtitles lagao"); an alias names
        # the canonical language ("bangla" -> bengali).
        _x17 = _m17.group("x")
        return _state_plan(
            "subtitles_language",
            _x17 if _x17.lower() == _lang17[
                _x17.lower()] else _lang17[_x17.lower()],
            expect="subtitles")
    if re.match(r"^(?:subtitles?|captions?)\s+"
                r"(?:kadha|kadh|lapva|lapav|"
                r"kadhun\s+(?:tak|taka))$", low):
        return _state_plan("subtitles_off",
                           expect="subtitles_off")
    # Queue: takun-thev/add-karun-thev adds, madhun
    # kadha removes, rikami/saaf/clear kara clears and
    # pahile/pahila is queue-next, never an item named
    # pahile.
    if re.match(r"^(?:he\s+)?queue\s+madhe\s+"
                r"(?:pahile|pahila|pahili)\s+tak$", low):
        return _state_plan("queue_next", expect="up next")
    if re.match(r"^queue\s+madhe\s+"
                r"(?:takun\s+(?:thev|theva)|"
                r"add\s+karun\s+(?:thev|theva|tak|taka))$",
                low):
        return _state_plan("queue_add", expect="queue")
    if re.match(r"^queue\s+madhun\s+"
                r"(?:kadha|kadh|kadhun\s+(?:tak|taka))$",
                low):
        return _state_plan("queue_remove", expect="queue")
    if re.match(r"^queue\s+(?:rikami|saaf|clear|khali)"
                r"\s+(?:kara|karo|kar|kar\s+do)$", low):
        return _state_plan("queue_clear", expect="queue")
    # Cast: la-marked and karun-tak device identity in
    # either order; the tail is never part of the
    # device, and kadha stops the cast.
    if re.match(r"^cast\s+(?:kadha|kadh|"
                r"kadhun\s+(?:tak|taka))$", low):
        return _state_plan("cast_stop", expect="casting")
    _m17 = re.match(
        r"^cast\s+(?:kara|karo|kar)\s+"
        r"(?P<dev>[a-z0-9][a-z0-9 ]*?)\s+la$", low) or \
        re.match(
            r"^(?P<dev>[a-z0-9][a-z0-9 ]*?)\s+la\s+cast\s+"
            r"(?:karun\s+(?:tak|taka|thev|theva)|"
            r"kara|karo|kar)$", low) or re.match(
            r"^cast\s+karun\s+(?:tak|taka)\s+"
            r"(?P<dev>[a-z0-9][a-z0-9 ]*?)\s+"
            r"(?:var|la|pe|par)$", low)
    if _m17:
        _dev17 = _m17.group("dev").strip()
        if _dev17 and _dev17 not in (
                "band", "chalu", "on", "off", "kara",
                "karo", "kar") and " by " not in _dev17 \
                and len(_dev17.split()) <= 5:
            return _state_plan("cast_to", _dev17,
                               expect="casting")
    # PiP/mini kadha, fullscreen karun/madhun tails
    # and chhoti screen/window chalu.
    if re.match(r"^pip\s+(?:kadha|kadh|"
                r"kadhun\s+(?:tak|taka))$", low):
        return _state_plan("pip_off", expect="pip")
    if re.match(r"^mini\s?player\s+(?:kadha|kadh|"
                r"kadhun\s+(?:tak|taka))$", low):
        return _state_plan("miniplayer_off",
                           expect="miniplayer")
    if re.match(r"^fullscreen\s+karun\s+"
                r"(?:tak|taka|thev|theva)$", low):
        return _state_plan("fullscreen_on",
                           expect="fullscreen")
    if re.match(r"^fullscreen\s+madhun\s+"
                r"(?:kadha|kadh|baher\s+(?:ye|kadha))$",
                low):
        return _state_plan("fullscreen_off",
                           expect="fullscreen")
    if re.match(r"^chhoti\s+(?:screen|window)\s+chalu\s+"
                r"(?:kara|karo|kar|kar\s+do)$", low) or \
            re.match(r"^pip\s+chalu\s+karun\s+"
                     r"(?:thev|theva|tak|taka)$", low):
        return _state_plan("pip_on", expect="pip")
    # Sleep: fraction-taasane and minute-nantar stop
    # shapes, band kara cancels the timer.
    _m17 = re.match(
        r"^(?P<f>" + _frac17_re + r")\s+taasane\s+band\s+"
        r"(?:kara|karo|kar|kar\s+do)$", low)
    if _m17:
        _mins17 = _frac17[_m17.group("f")] * 60
        if not 1 <= _mins17 <= 720:
            return None
        return _state_plan("sleep_timer", "%g" % _mins17,
                           expect="sleep timer")
    _m17 = re.match(
        r"^(?P<n>" + _NUM + r")\s+minutes?\s+nantar\s+"
        r"band\s+(?:kara|karo|kar|kar\s+do)$", low)
    if _m17:
        _n17 = _num_value(_m17.group("n"))
        if not 1 <= _n17 <= 720:
            return None
        return _state_plan("sleep_timer", str(_n17),
                           expect="sleep timer")
    if re.match(r"^sleep\s+timer\s+band\s+"
                r"(?:kara|karo|kar|kar\s+do)$", low):
        return _state_plan("sleep_timer_off",
                           expect="sleep timer")
    # Episode dabav, ad/jahirat kadha and the sponsor
    # segment skip.
    _m17 = re.match(
        r"^episode\s+(?P<d>pudhcha|agla|next|magcha|"
        r"pichla|previous)\s+(?:dabava|dabav|dabao)$",
        low)
    if _m17:
        return _state_plan(
            "episode_next" if _m17.group("d") in (
                "pudhcha", "agla", "next")
            else "episode_previous", expect="episode")
    if re.match(r"^(?:ad|jahirat|jahiraat)\s+"
                r"(?:kadha|kadh|kadhun\s+(?:tak|taka))$",
                low) or re.match(
            r"^skip\s+ad\s+(?:dabava|dabav|dabao)$", low):
        return _state_plan("skip_ad", expect="ad")
    _m17 = re.match(
        r"^(?P<seg>sponsor|intro|recap|credits|outro)\s+"
        r"(?:skip\s+(?:kara|karo|kar|kar\s+do)|"
        r"sodun\s+de)$", low)
    if _m17:
        return _state_plan("skip_segment",
                           _m17.group("seg"),
                           expect="segment")
    # Playlist add-karun-tak twins: the completive
    # tail is never part of either identity, in either
    # playlist-first or track-first order.
    _m17 = re.match(
        r"^(?P<pl>[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)"
        r"{0,2}(?:\s+[0-9]{1,2})?)\s+madhe\s+"
        r"(?P<q>.+?\s+by\s+.+?)\s+add\s+karun\s+"
        r"(?:tak|taka|thev|theva)$", raw)
    if _m17 and _m17.group("pl").lower() not in (
            "queue", "playlist", "watch later", "liked",
            "favourites", "favorites"):
        return _state_plan(
            "playlist_add",
            _m17.group("pl") + "|" +
            _m17.group("q").strip(" \"'"),
            expect="playlist")
    _m17 = re.match(
        r"^(?P<t>.+?)\s+by\s+"
        r"(?P<a>[A-Z][A-Za-z]+\s+[A-Z][A-Za-z]+)\s+"
        r"(?P<pl>[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)"
        r"{0,2}(?:\s+[0-9]{1,2})?)\s+madhe\s+"
        r"add\s+karun\s+(?:tak|taka|thev|theva)$", raw)
    if _m17 and _m17.group("pl").lower() not in (
            "queue", "playlist", "watch later", "liked",
            "favourites", "favorites"):
        return _state_plan(
            "playlist_add",
            _m17.group("pl") + "|" +
            _m17.group("t").strip(" \"'") + " by " +
            _m17.group("a"),
            expect="playlist")
    # Named play: vajava/sunvaun-tak/chalvaun-tak/
    # play-karun-tak suffixes, aikva/lav prefixes and
    # a bracketed identity whose brackets are quoting,
    # never search words.  A by-identity is required,
    # so bare transport words stay transport.
    _m17 = re.match(
        r"^\[(?P<q>.+?\s+by\s+.+?)\]\s+"
        r"(?:lav|chalav|chalao|lagao|bajao|vajav)$",
        raw, re.IGNORECASE) or re.match(
        r"^(?P<q>.+?\s+by\s+.+?)\s+"
        r"(?:vajava|sunvaun\s+(?:tak|taka)|"
        r"chalvaun\s+(?:tak|taka)|"
        r"play\s+karun\s+(?:tak|taka))$",
        raw, re.IGNORECASE) or re.match(
        r"^(?:aikva|lav|lagao)\s+(?P<q>.+?\s+by\s+.+)$",
        raw, re.IGNORECASE)
    if _m17:
        return _spotify_plan(
            _m17.group("q").strip(" \"'[]"))

    # Media round 16 (crazy313): playback/gaane/sangeet
    # transport, dabav next/previous, karun-tak tails,
    # takke volume, minute+second and pe-jao seek,
    # paune/sava-compound speed, resolution/extreme/4k
    # quality, angrezi identity, language-band subtitle
    # off, queue next-up/clear tails, cast <device> var,
    # PiP/mini/screen tails, sleep thev/sava-taasane/off
    # tails, oblique-ordinal episode, jahirat dabav,
    # segment sodun-de, lav-root prefixes/suffixes and
    # playlist add-kar twins.  Anchored only; repeat
    # dabav / loop lav (one or all?) and amount-less
    # forward/rewind stay unplanned.
    def _vol16(action, text=""):
        return DesktopPlan(
            "volume", "system_control",
            [RoutineStep("volume", action, text=text,
                         expect="volume")],
            {"action": action, "value": text})

    if re.match(r"^(?:playback\s+(?:rok\s+do|band\s+"
                r"(?:karo|kar|kar\s+do))|"
                r"(?:gaane|sangeet)\s+band\s+"
                r"(?:karo|kar|kar\s+do)|"
                r"(?:video|gaana|gana|song|track)\s+thambav|"
                r"pause\s+karun\s+tak)$", low):
        return _state_plan("pause", expect="paused")
    if re.match(r"^(?:sangeet\s+chalu\s+"
                r"(?:karo|kar|kar\s+do)|"
                r"play\s+karun\s+tak)$", low):
        return _state_plan("play", expect="playing")
    _m16 = re.match(
        r"^(?P<d>next|pudhcha|agla|previous|magcha|"
        r"pichla)\s+(?:dabav|dabao)$", low)
    if _m16:
        return _state_plan(
            "next" if _m16.group("d") in (
                "next", "pudhcha", "agla") else "previous",
            expect="playing")
    if re.match(r"^mute\s+karun\s+tak$", low):
        return _vol16("mute")
    if re.match(r"^(?:volume|awaaz|awaz)\s+full\s+"
                r"karun\s+tak$", low):
        return _vol16("set", "100")
    _m16 = re.match(
        r"^(?:awaaz|awaz|volume)\s+(?P<n>" + _NUM +
        r")\s+takke\s+(?P<d>vadva|vadhav|badhao|kami|"
        r"kam)(?:\s+(?:karo|kar|kar\s+do))?$", low)
    if _m16:
        _n16 = _num_value(_m16.group("n"))
        if not 1 <= _n16 <= 100:
            return None
        return _vol16(
            "up" if _m16.group("d") in (
                "vadva", "vadhav", "badhao") else "down",
            str(_n16))
    _m16 = re.match(
        r"^(?P<m>" + _NUM + r")\s+minutes?\s+"
        r"(?P<s>" + _NUM + r")\s+seconds?\s+"
        r"(?P<d>pudhe|mage|maghe|aage|peeche)(?:\s+"
        r"(?:jao|ja|ne|ghe|saraka|sarakav))?$", low)
    if _m16:
        _secs16 = _num_value(_m16.group("m")) * 60 + \
            _num_value(_m16.group("s"))
        if not 1 <= _secs16 <= 3600:
            return None
        return _state_plan(
            "seek_forward" if _m16.group("d") in (
                "pudhe", "aage") else "seek_back",
            str(_secs16), expect="position")
    _m16 = re.match(
        r"^(?P<m>[0-9]{1,3}):(?P<s>[0-5][0-9])\s+"
        r"(?:pe|par|var)\s+(?:jao|ja|ghe)$", low) or \
        re.match(
            r"^(?P<m>" + _NUM + r")\s+minutes?\s+"
            r"(?P<s>" + _NUM + r")\s+seconds?\s+"
            r"(?:pe|par|var)\s+(?:jao|ja|ghe)$", low)
    if _m16:
        _secs16 = _num_value(_m16.group("m")) * 60 + \
            _num_value(_m16.group("s"))
        if not 1 <= _secs16 <= 86400:
            return None
        return _state_plan("seek_to", str(_secs16),
                           expect="position")
    _m16 = re.match(
        r"^(?P<n>" + _NUM + r")\s+"
        r"(?P<u>सेकंद|सेकंड|seconds?|secs?|sec|मिनिट|"
        r"मिनट|minutes?|mins?)\s+"
        r"(?P<d>pudhe|mage|maghe|मागे|aage|peeche)"
        r"(?:\s+(?:jao|ja|ne|ghe))?$", low)
    if _m16 and ("सेकंद" in low or "मिनिट" in low
                 or "मागे" in low):
        _secs16 = _num_value(_m16.group("n")) * (
            60 if _m16.group("u") in ("मिनिट", "मिनट")
            or _m16.group("u").startswith("min") else 1)
        if not 1 <= _secs16 <= 3600:
            return None
        return _state_plan(
            "seek_forward" if _m16.group("d") in (
                "pudhe", "aage") else "seek_back",
            str(_secs16), expect="position")
    _m16 = re.match(
        r"^speed\s+(?P<f>paune|pauhne|sava|savva)\s+"
        r"(?P<n>" + _NUM + r")(?:\s+(?:pat|guna))?\s+"
        r"(?:karo|kar|kar\s+do)$", low)
    if _m16:
        _rate16 = _num_value(_m16.group("n")) + (
            -0.25 if _m16.group("f") in (
                "paune", "pauhne") else 0.25)
        if not 0.25 <= _rate16 <= 4.0:
            return None
        _rate16 = "%g" % _rate16
        return _state_plan("set_speed", _rate16,
                           expect=f"speed {_rate16}x")
    if re.match(r"^speed\s+(?:normal|samanya)\s+"
                r"(?:thev|theva|karo|kar|kar\s+do)$",
                low):
        return _state_plan("set_speed", "1",
                           expect="speed 1x")
    if re.match(r"^playback\s+speed\s+"
                r"(?:vadva|vadhav|badhao)$", low):
        return _state_plan("speed_up", expect="speed")
    if re.match(r"^playback\s+speed\s+(?:kami|kam)\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("speed_down", expect="speed")
    _m16 = re.match(
        r"^resolution\s+(?P<n>144|240|360|480|720|"
        r"1080|1440|2160)(?:p)?\s+(?:pe|par)\s+daal"
        r"(?:\s+do)?$", low)
    if _m16:
        return _state_plan("quality_set",
                           _m16.group("n") + "p",
                           expect="quality")
    if re.match(r"^quality\s+(?:ekdam\s+(?:kami|kam)|"
                r"khalchi)\s+"
                r"(?:karo|kar|kar\s+do|thev|theva)$",
                low):
        return _state_plan("quality_set", "lowest",
                           expect="quality")
    if re.match(r"^(?:quality\s+sarvat\s+varchi|"
                r"sarvat\s+changlya\s+quality\s+madhe\s+"
                r"(?:chalav|chalao|lagao))\s*"
                r"(?:thev|theva|karo|kar|kar\s+do)?$",
                low):
        return _state_plan("quality_set", "highest",
                           expect="quality")
    if re.match(r"^4k\s+(?:madhe\s+tak|karo|kar|"
                r"kar\s+do)$", low) or re.match(
            r"^quality\s+auto\s+karun\s+tak$", low):
        return _state_plan(
            "quality_set",
            "2160p" if low.startswith("4k") else "auto",
            expect="quality")
    _lang16 = (r"hindi|marathi|english|angrezi|angreji|"
               r"tamil|telugu|kannada|malayalam|bengali|"
               r"punjabi|gujarati|urdu")
    _m16 = re.match(
        r"^(?P<x>" + _lang16 + r")\s+"
        r"(?:subtitles?|captions?)\s+chalu\s+"
        r"(?:karo|kar|kar\s+do)$", low)
    if _m16:
        _x16 = {"angrezi": "english",
                "angreji": "english"}.get(
                    _m16.group("x"), _m16.group("x"))
        return _state_plan("subtitles_language", _x16,
                           expect="subtitles")
    if re.match(r"^(?:(?:" + _lang16 + r")\s+"
                r"(?:subtitles?|captions?)|"
                r"(?:subtitles?|captions?)\s+(?:"
                + _lang16 + r"))\s+band\s+"
                r"(?:karo|kar|kar\s+do)$", low) or \
            re.match(r"^(?:subtitles?|captions?)\s+off\s+"
                     r"karun\s+tak$", low) or re.match(
            r"^upashirshake\s+band\s+"
            r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("subtitles_off",
                           expect="subtitles_off")
    if re.match(r"^(?:subtitles?|captions?)\s+on\s+"
                r"karun\s+tak$", low) or re.match(
            r"^upashirshake\s+(?:dakhva|dakhav|dikhao|"
            r"lagao|chalu\s+(?:karo|kar|kar\s+do))$",
            low):
        return _state_plan("subtitles_on",
                           expect="subtitles_on")
    _m16 = re.match(
        r"^(?P<x>" + _lang16 + r")\s+upashirshake\s+"
        r"(?:lagao|dakhva|dakhav|dikhao)$", low)
    if _m16:
        _x16 = {"angrezi": "english",
                "angreji": "english"}.get(
                    _m16.group("x"), _m16.group("x"))
        return _state_plan("subtitles_language", _x16,
                           expect="subtitles")
    if re.match(r"^(?:queue\s+madhe\s+pudhe|next\s+up\s+"
                r"madhe|play\s+next\s+madhe)\s+tak$",
                low):
        return _state_plan("queue_next", expect="up next")
    if re.match(r"^(?:queue\s+chya\s+shevti\s+add|"
                r"he\s+queue\s+madhe\s+add\s+karun)\s+"
                r"(?:tak|karo|kar|kar\s+do)$", low):
        return _state_plan("queue_add", expect="queue")
    if re.match(r"^queue\s+(?:rikami\s+karun|saaf\s+"
                r"karun)\s+(?:tak|taka)$", low):
        return _state_plan("queue_clear", expect="queue")
    _m16 = re.match(
        r"^cast\s+(?P<dev>[a-z0-9][a-z0-9 ]*?)\s+"
        r"(?:var|pe|par)$", low)
    if _m16 and _m16.group("dev") not in (
            "band", "chalu", "on", "off") and not \
            _m16.group("dev").startswith(
                ("kar ", "karo ", "kar do ")):
        return _state_plan("cast_to", _m16.group("dev"),
                           expect="casting")
    if re.match(r"^(?:pip\s+chalu\s+karun\s+tak|"
                r"pip\s+madhe\s+takun\s+thev)$", low):
        return _state_plan("pip_on", expect="pip")
    if re.match(r"^mini\s+player\s+chalu\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("miniplayer_on",
                           expect="miniplayer")
    if re.match(r"^purna\s+screen\s+madhun\s+baher"
                r"(?:\s+(?:ye|kadh|kadha))?$", low):
        return _state_plan("fullscreen_off",
                           expect="fullscreen")
    if re.match(r"^chhoti\s+screen\s+band\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("pip_off", expect="pip")
    _m16 = re.match(
        r"^sleep\s+timer\s+(?P<n>" + _NUM +
        r")\s+minutes?\s+(?:thev|theva|lagao)$", low)
    if _m16:
        _n16 = _num_value(_m16.group("n"))
        if not 1 <= _n16 <= 720:
            return None
        return _state_plan("sleep_timer", str(_n16),
                           expect="sleep timer")
    _m16 = re.match(
        r"^(?P<f>sava|savva|paune|pauhne)\s+taasane\s+"
        r"band\s+(?:karo|kar|kar\s+do)$", low)
    if _m16:
        _mins16 = 75 if _m16.group("f") in (
            "sava", "savva") else 45
        return _state_plan("sleep_timer", str(_mins16),
                           expect="sleep timer")
    if re.match(r"^sleep\s+timer\s+(?:band\s+karun\s+"
                r"tak|kadhun\s+(?:tak|taka))$", low):
        return _state_plan("sleep_timer_off",
                           expect="sleep timer")
    _ord16 = {"pahila": 1, "pahilya": 1, "dusra": 2,
              "dusrya": 2, "tisra": 3, "tisrya": 3,
              "teesra": 3, "chautha": 4, "chauthe": 4,
              "chauthya": 4, "pachva": 5, "pachvya": 5,
              "sahava": 6, "sahavya": 6, "satva": 7,
              "satvya": 7, "athva": 8, "athvya": 8,
              "navva": 9, "navvya": 9, "dahava": 10,
              "dahavya": 10}
    _ord16_re = "|".join(sorted(_ord16, key=len,
                                reverse=True))
    _m16 = re.match(
        r"^(?P<s>" + _ord16_re + r")\s+season\s+cha\s+"
        r"(?P<e>" + _ord16_re + r")\s+episode\s+"
        r"(?:lagao|chalao|bajao)$", low)
    if _m16:
        return _state_plan(
            "episode_to",
            "S%02dE%02d" % (_ord16[_m16.group("s")],
                            _ord16[_m16.group("e")]),
            expect="episode")
    _m16 = re.match(
        r"^season\s+(?P<s>" + _NUM + r")\s+episode\s+"
        r"(?P<e>" + _NUM + r")\s+"
        r"(?:lagao|chalao|bajao)$", low)
    if _m16:
        _s16 = _num_value(_m16.group("s"))
        _e16 = _num_value(_m16.group("e"))
        if not (1 <= _s16 <= 99 and 1 <= _e16 <= 999):
            return None
        return _state_plan(
            "episode_to", "S%02dE%02d" % (_s16, _e16),
            expect="episode")
    if re.match(r"^(?:pudhcha|agla|next)\s+episode\s+"
                r"(?:dabav|dabao)$", low):
        return _state_plan("episode_next",
                           expect="episode")
    if re.match(r"^(?:jahirat\s+(?:dabav|dabao)|"
                r"ad\s+skip\s+(?:dabav|dabao)|"
                r"skip\s+ad\s+(?:dabav|dabao))$", low):
        return _state_plan("skip_ad", expect="ad")
    _m16 = re.match(
        r"^(?P<seg>intro|recap|credits)\s+sodun\s+de$",
        low)
    if _m16:
        return _state_plan("skip_segment",
                           _m16.group("seg"),
                           expect="segment")
    if re.match(r"^shuffle\s+(?:dabav|dabao)$", low):
        return _state_plan("shuffle_on",
                           expect="shuffle on")
    if re.match(r"^shuffle\s+band\s+(?:thev|theva)$",
                low):
        return _state_plan("shuffle_off",
                           expect="shuffle off")
    if re.match(r"^ekach\s+(?:gaana|gana|song|track)\s+"
                r"repeat\s+(?:karo|kar|kar\s+do)$", low):
        return _state_plan("loop_one",
                           expect="repeat one")
    # Same artist/playlist boundary as the madhe-tak
    # twin: artist is two capitalised words, playlist
    # is the capitalised tail before madhe.
    _m16 = re.match(
        r"^(?P<t>.+?)\s+by\s+"
        r"(?P<a>[A-Z][A-Za-z]+\s+[A-Z][A-Za-z]+)\s+"
        r"(?P<pl>[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)"
        r"{0,2}(?:\s+[0-9]{1,2})?)\s+madhe\s+"
        r"add\s+(?:karo|kar|kar\s+do)$", raw)
    if _m16 and _m16.group("pl").lower() not in (
            "queue", "playlist", "watch later", "liked",
            "favourites", "favorites"):
        return _state_plan(
            "playlist_add",
            _m16.group("pl") + "|" +
            _m16.group("t").strip(" \"'") + " by " +
            _m16.group("a"),
            expect="playlist")
    _m16 = re.match(
        r"^(?P<q>.+?\s+by\s+.+?)\s+"
        r"(?:vajvaun\s+tak|laga\s+thev|chalva|"
        r"vajav\s+na)$", raw, re.IGNORECASE) or re.match(
            r"^(?:sunao|chalao|vajav)\s+"
            r"(?P<q>.+?\s+by\s+.+)$", raw, re.IGNORECASE)
    if _m16:
        return _spotify_plan(
            _m16.group("q").strip(" \"'"))

    # Media round 15 (crazy296): thamav/dabav/pause-
    # madhe/playback/suru transport, sarakav seek and
    # nav/athra numbers, second/minute+second seek-to,
    # pauhne-don/savva/reset speed, sarvat-thev/pe-daal/
    # auto-thev/uhd quality, angrezi/madhe-thev/chalu-
    # band-thev/closed-captions subtitle, queue add
    # position/clear-karun-tak, chauthe-season/athrava
    # episode, PiP madhe-thev/chhoti-window, fullscreen
    # thev, sleep madhe-band, undislike/watch-later/
    # dubbed/premiere/resume thev shapes, vajavun-tak
    # and chalu/suru/sunva lav roots, shuffle thev.
    # Anchored only; cast-chalu (no device), quality
    # madhyam (no rung) and repeat/loop chalu (one or
    # all?) stay unplanned.
    if re.match(r"^(?:gaana|gana|song|track|video|"
                r"playback)\s+(?:thamav|thambav|thambva)$",
                low) or re.match(
            r"^pause\s+(?:dabav|dabao)$", low) or re.match(
            r"^(?:video|gaana|gana|song|track)\s+pause\s+"
            r"madhe\s+(?:tak|thev|theva)$", low):
        return _state_plan("pause", expect="paused")
    if re.match(r"^(?:play|resume)(?:\s+var)?\s+"
                r"(?:dabav|dabao)$", low) or re.match(
            r"^playback\s+chalu\s+(?:karo|kar|kar\s+do)$",
            low) or re.match(
            r"^(?:video|gaana|gana|song|track)\s+suru\s+"
            r"(?:karo|kara|kar|kar\s+do)$", low):
        return _state_plan("play", expect="playing")
    if re.match(r"^(?:gaana|gana|song|track)\s+restart\s+"
                r"(?:kara|karo|kar|kar\s+do)$", low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_back", text="3600",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart"})
    if re.match(r"^skip\s+to\s+next$", low) or re.match(
            r"^skip\s+(?:kar|karo|kar\s+do)\s+"
            r"(?:agla|pudhcha|next)(?:\s+(?:gaana|gana|"
            r"song|track|video))?$", low):
        return _state_plan("next", expect="playing")
    if re.match(r"^(?:pichla|magcha)\s+(?:gaana|gana|"
                r"song|track)\s+parat\s+"
                r"(?:lagao|chalao|bajao)$", low):
        return _state_plan("previous", expect="playing")
    _m15 = re.match(
        r"^(?P<n>" + _NUM + r"|nav|athra)\s+"
        r"(?P<u>seconds?|secs?|sec|minutes?|mins?)\s+"
        r"(?P<d>pudhe|mage|maghe|aage|peeche)(?:\s+"
        r"(?:saraka|sarakav|sarakva|ne|ghe))?$", low)
    if _m15 and (_m15.group("n") in ("nav", "athra")
                 or "sarak" in low):
        _n15 = {"nav": 9, "athra": 18}.get(
            _m15.group("n")) or _num_value(_m15.group("n"))
        _secs15 = _n15 * (60 if _m15.group(
            "u").startswith("min") else 1)
        if not 1 <= _secs15 <= 3600:
            return None
        return _state_plan(
            "seek_forward" if _m15.group("d") in (
                "pudhe", "aage") else "seek_back",
            str(_secs15), expect="position")
    _m15 = re.match(
        r"^(?P<n>" + _NUM + r")\s+seconds?\s+var\s+"
        r"(?:ja|ghe|lagao|chalao)$", low) or re.match(
        r"^suruvatipasun\s+(?P<n>" + _NUM + r")\s+"
        r"minutes?$", low)
    if _m15:
        _secs15 = _num_value(_m15.group("n")) * (
            60 if "suruvatipasun" in low else 1)
        if not 1 <= _secs15 <= 86400:
            return None
        return _state_plan("seek_to", str(_secs15),
                           expect="position")
    _m15 = re.match(
        r"^(?P<m>" + _NUM + r")\s+minutes?\s+"
        r"(?P<s>" + _NUM + r")\s+seconds?\s+var\s+"
        r"(?:ja|ghe|lagao|chalao)$", low)
    if _m15:
        _secs15 = _num_value(_m15.group("m")) * 60 + \
            _num_value(_m15.group("s"))
        if not 1 <= _secs15 <= 86400:
            return None
        return _state_plan("seek_to", str(_secs15),
                           expect="position")
    if re.match(r"^speed\s+(?:pauhne|paune)\s+"
                r"(?:don|do)\s+(?:pat|guna)\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("set_speed", "1.75",
                           expect="speed 1.75x")
    if re.match(r"^speed\s+savva\s+(?:karo|kar|"
                r"kar\s+do)$", low):
        return _state_plan("set_speed", "1.25",
                           expect="speed 1.25x")
    if re.match(r"^(?:speed\s+reset|original\s+speed)\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("set_speed", "1",
                           expect="speed 1x")
    if re.match(r"^(?:video|gaana|gana|song|track)\s+"
                r"fast\s+(?:karo|kar|kar\s+do)$", low) or \
            re.match(r"^(?:gati|veg)\s+(?:badhao|vadhav)$",
                     low):
        return _state_plan("speed_up", expect="speed")
    if re.match(r"^(?:video|gaana|gana|song|track)\s+"
                r"slow\s+(?:karo|kar|kar\s+do)$", low):
        return _state_plan("speed_down", expect="speed")
    if re.match(r"^(?:veg|gati)\s+(?:ardha|aadha)\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("set_speed", "0.5",
                           expect="speed 0.5x")
    if re.match(r"^(?:quality\s+sarvat\s+changli|"
                r"sarvat\s+changli\s+quality)\s+"
                r"(?:thev|theva|rakho)$", low):
        return _state_plan("quality_set", "highest",
                           expect="quality")
    if re.match(r"^(?:quality\s+sarvat\s+(?:kam|kami)|"
                r"sarvat\s+(?:kam|kami)\s+quality)\s+"
                r"(?:thev|theva|rakho|karo|kar|kar\s+do)$",
                low):
        return _state_plan("quality_set", "lowest",
                           expect="quality")
    _m15 = re.match(
        r"^quality\s+(?P<n>144|240|360|480|720|1080|"
        r"1440|2160)\s+(?:pe|par)\s+daal$", low)
    if _m15:
        return _state_plan("quality_set",
                           _m15.group("n") + "p",
                           expect="quality")
    if re.match(r"^quality\s+auto\s+(?:thev|theva)$",
                low):
        return _state_plan("quality_set", "auto",
                           expect="quality")
    if re.match(r"^uhd\s+(?:karo|kar|kar\s+do)$", low):
        return _state_plan("quality_set", "2160p",
                           expect="quality")
    _lang15 = (r"hindi|marathi|english|angrezi|angreji|"
               r"tamil|telugu|kannada|malayalam|bengali|"
               r"punjabi|gujarati|urdu")
    _m15 = re.match(
        r"^(?:subtitles?|captions?)\s+(?P<x>" + _lang15 +
        r")\s+madhe\s+(?:dikhao|dakhav|thev|theva)$",
        low) or re.match(
            r"^(?P<x>" + _lang15 + r")\s+"
            r"(?:subtitles?|captions?)\s+"
            r"(?:dikhao|dakhav|dakhva)$", low)
    if _m15:
        _x15 = {"angrezi": "english",
                "angreji": "english"}.get(
                    _m15.group("x"), _m15.group("x"))
        return _state_plan("subtitles_language", _x15,
                           expect="subtitles")
    if re.match(r"^(?:subtitles?|captions?)\s+chalu\s+"
                r"(?:thev|theva)$", low) or re.match(
            r"^closed\s+captions?\s+on\s+"
            r"(?:karo|kar|kar\s+do)$", low) or re.match(
            r"^(?:subtitles?|captions?)\s+"
            r"(?:dikhao|dakhav|dakhva)$", low):
        return _state_plan("subtitles_on",
                           expect="subtitles_on")
    if re.match(r"^(?:subtitles?|captions?)\s+band\s+"
                r"(?:thev|theva)$", low) or re.match(
            r"^closed\s+captions?\s+band\s+"
            r"(?:karo|kar|kar\s+do)$", low) or re.match(
            r"^(?:subtitles?|captions?)\s+lapav$", low):
        return _state_plan("subtitles_off",
                           expect="subtitles_off")
    if re.match(r"^queue\s+madhe\s+shevti\s+add\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("queue_add", expect="queue")
    if re.match(r"^queue\s+chya\s+suruvatila\s+add\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("queue_next", expect="up next")
    if re.match(r"^queue\s+clear\s+karun\s+tak$", low):
        return _state_plan("queue_clear", expect="queue")
    if re.match(r"^queue\s+madhun\s+kadhun\s+"
                r"(?:tak|taka)$", low):
        return _state_plan("queue_remove", expect="queue")
    _ord15 = {"pahila": 1, "dusra": 2, "teesra": 3,
              "tisra": 3, "chautha": 4, "chauthe": 4,
              "pachva": 5, "sahava": 6, "satva": 7,
              "athva": 8, "navva": 9, "dahava": 10,
              "akrava": 11, "barava": 12, "terava": 13,
              "chaudava": 14, "pandhrava": 15,
              "solava": 16, "satrava": 17,
              "athrava": 18, "ekonisava": 19,
              "visava": 20}
    _ord15_re = "|".join(sorted(_ord15, key=len,
                                reverse=True))
    _m15 = re.match(
        r"^(?P<s>" + _ord15_re + r")\s+season\s+cha\s+"
        r"(?P<e>" + _ord15_re + r")\s+episode\s+"
        r"(?:lagao|chalao|bajao)$", low)
    if _m15:
        return _state_plan(
            "episode_to",
            "S%02dE%02d" % (_ord15[_m15.group("s")],
                            _ord15[_m15.group("e")]),
            expect="episode")
    _m15 = re.match(
        r"^(?P<e>" + _ord15_re + r")\s+episode\s+"
        r"(?:lagao|chalao|bajao)$", low) or re.match(
            r"^episode\s+(?P<n>" + _NUM + r"|athra)\s+"
            r"(?:lagao|chalao|bajao)$", low)
    if _m15:
        _e15 = _ord15.get(_m15.groupdict().get("e") or "")
        if _e15 is None:
            _e15 = 18 if _m15.group("n") == "athra" else \
                _num_value(_m15.group("n"))
        if not 1 <= _e15 <= 999:
            return None
        return _state_plan("episode_to", "E%02d" % _e15,
                           expect="episode")
    _m15 = re.match(
        r"^episode\s+(?P<n>" + _NUM + r")\s+"
        r"(?:punha|parat|dubara)\s+"
        r"(?:lagao|chalao|bajao)$", low)
    if _m15:
        return _state_plan(
            "episode_to",
            "E%02d" % _num_value(_m15.group("n")),
            expect="episode")
    if re.match(r"^pip\s+madhe\s+(?:thev|theva)$", low) \
            or re.match(
                r"^(?:chhoti|choti|lahan)\s+window\s+"
                r"madhe\s+tak$", low):
        return _state_plan("pip_on", expect="pip")
    if re.match(r"^(?:fullscreen|full\s+screen)\s+"
                r"chalu\s+(?:thev|theva)$", low):
        return _state_plan("fullscreen_on",
                           expect="fullscreen")
    if re.match(r"^(?:fullscreen|full\s+screen)\s+"
                r"band\s+(?:thev|theva)$", low):
        return _state_plan("fullscreen_off",
                           expect="fullscreen")
    _m15 = re.match(
        r"^(?P<n>" + _NUM + r")\s+minutes?\s+madhe\s+"
        r"band\s+(?:karo|kar|kar\s+do)$", low)
    if _m15:
        _n15 = _num_value(_m15.group("n"))
        if not 1 <= _n15 <= 720:
            return None
        return _state_plan("sleep_timer", str(_n15),
                           expect="sleep timer")
    if re.match(r"^undislike\s+karun\s+tak$", low) or \
            re.match(r"^dislike\s+parat\s+"
                     r"(?:kadh|kadha)$", low):
        return _state_plan("undislike",
                           expect="not disliked")
    if re.match(r"^like\s+parat\s+kadhun\s+"
                r"(?:tak|taka)$", low):
        return _state_plan("unlike", expect="not liked")
    if re.match(r"^watch\s+later\s+madhe\s+save\s+"
                r"(?:karo|kar|kar\s+do)$", low) or \
            re.match(r"^watch\s+later\s+var\s+tak$",
                     low) or re.match(
                r"^nantar\s+(?:pahnyasathi|"
                r"baghnyasathi)\s+(?:thev|theva)$", low):
        return _state_plan("watch_later_add",
                           expect="watch later")
    _m15 = re.match(
        r"^audio\s+(?P<x>" + _lang15 + r")\s+dubbed\s+"
        r"(?:karo|kar|kar\s+do)$", low) or re.match(
            r"^dubbed\s+(?P<x>" + _lang15 + r")\s+madhe\s+"
            r"(?:thev|theva)$", low)
    if _m15:
        return _state_plan(
            "audio_track", _m15.group("x") + " dubbed",
            expect="audio track")
    if re.match(r"^premiere\s+sathi\s+"
                r"(?:athvan|aathvan)\s+(?:thev|theva)$",
                low) or re.match(
            r"^premiere\s+reminder\s+"
            r"(?:lagao|karo|kar|kar\s+do)$", low):
        return _state_plan("premiere_notify",
                           expect="premiere_notify")
    if re.match(r"^(?:sodlelya\s+thikanapasun|"
                r"jithe\s+thamblo\s+tithepasun)\s+chalu\s+"
                r"(?:karo|kar|kar\s+do)$", low) or \
            re.match(r"^resume\s+(?:karo|kar|kara|kar\s+do|"
                     r"kara\s+do)\s+"
                     r"jithe\s+sodla$", low):
        return _state_plan("resume_position",
                           expect="resume_position")
    if re.match(r"^shuffle\s+chalu\s+karun\s+tak$",
                low) or re.match(
            r"^shuffle\s+madhe\s+(?:thev|theva)$", low):
        return _state_plan("shuffle_on",
                           expect="shuffle on")
    if re.match(r"^loop\s+band\s+(?:thev|theva)$", low):
        return _state_plan("loop_off", expect="repeat off")
    if re.match(r"^(?:sarva|sagle|saare)\s+"
                r"(?:gaani|gaane|gani)\s+loop\s+"
                r"(?:karo|kar|kar\s+do)$", low):
        return _state_plan("loop_all", expect="repeat all")
    # Titled lav roots (crazy296): vajavun/bajavun/
    # chalavun-tak, chalu/suru-karo and sunva name the
    # same exact track; a parenthesised identity is
    # quoting, never title words.
    _m15 = re.match(
        r"^\(?(?P<q>.+?\s+by\s+.+?)\)?\s+"
        r"(?:(?:vajavun|bajavun|chalavun)\s+tak|"
        r"(?:chalu|suru)\s+(?:karo|kara|kar)|sunva)$",
        raw, re.IGNORECASE) or re.match(
            r"^\((?P<q>.+?\s+by\s+.+?)\)\s+"
            r"(?:lagao|chalao|bajao)$", raw, re.IGNORECASE)
    if _m15:
        return _spotify_plan(
            _m15.group("q").strip(" \"'()"))

    # Media round 14 (crazy279): hold/dabao/rok-ke/
    # pause-pe transport, seek ne/ghe tails and pav
    # minute, second-skip and hisse/shuru-se seek-to,
    # speed guna/sava-pat/barabar and jaldi-dheere/veg
    # manner, quality changli/resolution/pe-daal,
    # subtitle madhe-dikhao and karun/kadhun-tak tails,
    # queue shevti/suruvatila position, season-cha
    # episode, cast/PiP/fullscreen karun-tak and
    # chhoti/purna screen, sleep taasane/jhop-timer,
    # undislike/watch-later tails, dubbed madhe, bare
    # premiere athvan, resume-where-left, named playlist
    # plus named track both orders, shuffle/repeat/loop
    # karun-tak/thev/madhe.  Anchored only; ambiguous
    # quality rung, last-episode and unnamed playlist/
    # device stay unplanned.
    if re.match(r"^(?:hold\s+(?:kar|karo|kar\s+do)\s+"
                r"(?:video|gaana|gana|song|track)|"
                r"(?:video|gaana|gana|song|track)\s+hold\s+"
                r"(?:pe|par)\s+rakho|"
                r"(?:gaana|gana|song|track|video)\s+rok\s+ke\s+"
                r"rakho|pause\s+(?:pe|par)\s+daal\s+do|"
                r"(?:video|gaana|gana|song|track)\s+rok\s+do\s+"
                r"zara|(?:gaana|gana|song|track|video)\s+"
                r"thamba\s+zara|thoda\s+sa\s+ruko\s+na)$",
                low):
        return _state_plan("pause", expect="paused")
    if re.match(r"^(?:play|resume)(?:\s+button)?\s+"
                r"dabao$", low):
        return _state_plan("play", expect="playing")
    _m14 = re.match(
        r"^(?P<n>" + _NUM + r")\s+"
        r"(?P<u>सेकंद|सेकंड|seconds?|secs?|sec|मिनिट|"
        r"मिनट|minutes?|mins?)\s+"
        r"(?P<d>pudhe|mage|maghe|मागे|aage|peeche|"
        r"pichhe)(?:\s+(?:ne|ghe|le\s+jao|badhao))?$",
        low)
    if _m14:
        _secs14 = _num_value(_m14.group("n")) * (
            60 if _m14.group("u") in (
                "मिनिट", "मिनट") or _m14.group(
                    "u").startswith("min") else 1)
        if not 1 <= _secs14 <= 3600:
            return None
        return _state_plan(
            "seek_forward" if _m14.group("d") in (
                "pudhe", "aage") else "seek_back",
            str(_secs14), expect="position")
    _m14 = re.match(
        r"^pav\s+minute\s+(?P<d>pudhe|mage|maghe|aage|"
        r"peeche)$", low)
    if _m14:
        return _state_plan(
            "seek_forward" if _m14.group("d") in (
                "pudhe", "aage") else "seek_back",
            "15", expect="position")
    _m14 = re.match(
        r"^(?P<n>" + _NUM + r")\s+"
        r"(?P<u>seconds?|secs?|sec|minutes?|mins?)\s+"
        r"skip\s+(?:kar\s+do|karo|kar)$", low)
    if _m14:
        _secs14 = _num_value(_m14.group("n")) * (
            60 if _m14.group("u").startswith("min") else 1)
        if not 1 <= _secs14 <= 3600:
            return None
        return _state_plan("seek_forward", str(_secs14),
                           expect="position")
    _m14 = re.match(
        r"^(?P<n>" + _NUM + r")\s+minutes?\s+wale\s+"
        r"hisse\s+(?:pe|par)\s+jao$", low) or re.match(
        r"^(?:shuru|suruvat|shuruaat)\s+(?:se|pasun)\s+"
        r"(?P<n>" + _NUM + r")\s+minutes?\s+"
        r"(?:pe|par|var)\s+(?:jao|ja|ghe)$", low)
    if _m14:
        _secs14 = _num_value(_m14.group("n")) * 60
        if not 1 <= _secs14 <= 86400:
            return None
        return _state_plan("seek_to", str(_secs14),
                           expect="position")
    _m14 = re.match(
        r"^speed\s+(?P<x>dedh|deedh|sava|sawa|aadha|"
        r"ardha|teen|don|do|char|chaar)\s+"
        r"(?:guna|pat)\s+(?:kar\s+do|kar|karo)$", low)
    if _m14:
        _rate14 = {"dedh": "1.5", "deedh": "1.5",
                   "sava": "1.25", "sawa": "1.25",
                   "aadha": "0.5", "ardha": "0.5",
                   "teen": "3", "don": "2", "do": "2",
                   "char": "4", "chaar": "4"}[
                       _m14.group("x")]
        return _state_plan("set_speed", _rate14,
                           expect=f"speed {_rate14}x")
    _m14 = re.match(r"^(?P<r>[0-9]+\.[0-9]+)\s+var\s+"
                    r"(?:thev|theva|rakho)$", low)
    if _m14:
        if not 0.25 <= float(_m14.group("r")) <= 4.0:
            return None
        _r14 = "%g" % float(_m14.group("r"))
        return _state_plan("set_speed", _r14,
                           expect=f"speed {_r14}x")
    if re.match(r"^(?:speed\s+barabar|(?:gati|veg)\s+"
                r"samanya)\s+(?:kar\s+do|kar|karo)$", low):
        return _state_plan("set_speed", "1",
                           expect="speed 1x")
    if re.match(r"^(?:veg|gati|speed)\s+"
                r"(?:duppat|दुप्पट|dugni|दोगुनी)\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("set_speed", "2",
                           expect="speed 2x")
    if re.match(r"^(?:jhop|sleep)\s+timer\s+band\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("sleep_timer_off",
                           expect="sleep timer")
    if re.match(r"^(?:video|gaana|gana|song|track)\s+"
                r"(?:jaldi|tez)\s+(?:chalao|chalav)$",
                low) or re.match(
            r"^veg\s+(?:zyada|jast|badhao)"
            r"(?:\s+(?:kar|karo|kar\s+do))?$", low):
        return _state_plan("speed_up", expect="speed")
    if re.match(r"^(?:video|gaana|gana|song|track)\s+"
                r"(?:dheere|dhire|slow)\s+"
                r"(?:chalao|chalav)$", low) or re.match(
            r"^veg\s+(?:kam|kami|ghatao)"
            r"(?:\s+(?:kar|karo|kar\s+do))?$", low):
        return _state_plan("speed_down", expect="speed")
    if re.match(r"^(?:quality\s+ekdam\s+changli|"
                r"sarvat\s+changli\s+quality)\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("quality_set", "highest",
                           expect="quality")
    _m14 = re.match(
        r"^(?:resolution\s+(?P<n>144|240|360|480|720|"
        r"1080|1440|2160)\s+(?:kar\s+do|kar|karo)|"
        r"quality\s+(?P<m>144|240|360|480|720|1080|"
        r"1440|2160)\s+(?:pe|par)\s+daal\s+do)$", low)
    if _m14:
        return _state_plan(
            "quality_set",
            (_m14.group("n") or _m14.group("m")) + "p",
            expect="quality")
    _lang14 = (r"hindi|marathi|english|tamil|telugu|"
               r"kannada|malayalam|bengali|punjabi|"
               r"gujarati|urdu")
    _m14 = re.match(
        r"^(?:subtitles?|captions?)\s+(?P<x>" + _lang14 +
        r")\s+madhe\s+(?:dikhao|dakhav)$", low) or \
        re.match(
            r"^(?P<x>" + _lang14 + r")\s+"
            r"(?:subtitles?|captions?)\s+"
            r"(?:dikhao|dakhav)$", low)
    if _m14:
        return _state_plan(
            "subtitles_language", _m14.group("x"),
            expect="subtitles")
    if re.match(r"^(?:subtitles?|captions?)\s+band\s+"
                r"karun\s+tak$", low) or re.match(
            r"^(?:subtitles?|captions?)\s+kadhun\s+"
            r"(?:tak|taka)$", low):
        return _state_plan("subtitles_off",
                           expect="subtitles_off")
    if re.match(r"^(?:(?:he|ha|ye|yeh|this)\s+"
                r"(?:gaana|gana|song|track|video)\s+)?"
                r"queue\s+chya\s+shevti\s+tak$", low) or \
            re.match(r"^queue\s+madhe\s+shevti\s+tak$",
                     low):
        return _state_plan("queue_add", expect="queue")
    if re.match(r"^(?:(?:he|ha|ye|yeh|this)\s+"
                r"(?:gaana|gana|song|track|video)\s+)?"
                r"queue\s+chya\s+suruvatila\s+tak$", low) or \
            re.match(r"^queue\s+madhe\s+suruvatila\s+tak$",
                     low):
        return _state_plan("queue_next", expect="up next")
    _ord14 = {"pahila": 1, "dusra": 2, "teesra": 3,
              "tisra": 3, "chautha": 4, "pachva": 5,
              "sahava": 6, "satva": 7, "athva": 8,
              "navva": 9, "dahava": 10}
    _m14 = re.match(
        r"^season\s+(?P<s>" + _NUM + r")\s+cha\s+"
        r"(?P<e>" + "|".join(_ord14) + r")\s+episode\s+"
        r"(?:lagao|chalao|bajao)$", low)
    if _m14:
        return _state_plan(
            "episode_to",
            "S%02dE%02d" % (_num_value(_m14.group("s")),
                            _ord14[_m14.group("e")]),
            expect="episode")
    _m14 = re.match(
        r"^(?P<e>" + "|".join(_ord14) + r")\s+episode\s+"
        r"(?:punha|dubara|parat)\s+"
        r"(?:lagao|chalao|bajao)$", low)
    if _m14:
        return _state_plan(
            "episode_to", "E%02d" % _ord14[_m14.group("e")],
            expect="episode")
    if re.match(r"^(?:agla|pudhcha|next)\s+episode\s+"
                r"auto\s+(?:lagao|chalao|bajao)$", low):
        return _state_plan("episode_next", expect="episode")
    if re.match(r"^(?:cast|casting)\s+band\s+karun\s+"
                r"tak$", low):
        return _state_plan("cast_stop", expect="cast_stop")
    if re.match(r"^pip\s+band\s+karun\s+tak$", low):
        return _state_plan("pip_off", expect="pip")
    if re.match(r"^(?:chhoti|choti|lahan)\s+screen\s+"
                r"madhe\s+tak$", low):
        return _state_plan("pip_on", expect="pip")
    if re.match(r"^(?:purna|poori|puri|mothi)\s+screen\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("fullscreen_on",
                           expect="fullscreen")
    if re.match(r"^(?:full\s+screen|fullscreen)\s+"
                r"kadhun\s+(?:tak|taka)$", low):
        return _state_plan("fullscreen_off",
                           expect="fullscreen")
    _m14 = re.match(
        r"^(?P<x>ardha|aadha|dedh|deedh|ek)\s+taasane\s+"
        r"band\s+(?:kar\s+do|kar|karo)$", low) or \
        re.match(
            r"^jhop\s+timer\s+(?P<n>" + _NUM + r")\s+"
            r"minutes?$", low)
    if _m14:
        _gd14 = _m14.groupdict()
        _n14 = {"ardha": 30, "aadha": 30, "dedh": 90,
                "deedh": 90, "ek": 60}.get(
                    _gd14.get("x")) or _num_value(
                        _gd14.get("n") or "")
        if not 1 <= _n14 <= 720:
            return None
        return _state_plan("sleep_timer", str(_n14),
                           expect="sleep timer")
    if re.match(r"^dislike\s+(?:kadhun\s+(?:tak|taka)|"
                r"hata\s+do|hatao)$", low) or re.match(
            r"^(?:he|ha|ye|yeh|this)\s+"
            r"(?:gaana|gana|song|track|video)\s+"
            r"undislike\s+(?:kar\s+do|kar|karo)$", low):
        return _state_plan("undislike",
                           expect="not disliked")
    if re.match(r"^like\s+kadhun\s+(?:tak|taka)$", low):
        return _state_plan("unlike", expect="not liked")
    _m14 = re.match(
        r"^(?:he|ha|ye|yeh|this)\s+"
        r"(?:gaana|gana|song|track|video)\s+"
        r"(?P<x>like|dislike)\s+karun\s+tak$", low)
    if _m14:
        return _state_plan(_m14.group("x"),
                           expect=_m14.group("x") + "d")
    if re.match(r"^watch\s+later\s+madhun\s+kadhun\s+"
                r"(?:tak|taka)$", low):
        return _state_plan("watch_later_remove",
                           expect="watch later")
    if re.match(r"^watch\s+later\s+(?:me|mein)\s+daal\s+"
                r"do\s+(?:ye|yeh|he|this)\s+"
                r"(?:video|gaana|gana|song|track)$", low) or \
            re.match(r"^(?:baad\s+(?:me|mein)\s+dekhne\s+"
                     r"ke\s+liye|nantar\s+baghnyasathi)\s+"
                     r"save\s+(?:kar\s+do|kar|karo)$", low):
        return _state_plan("watch_later_add",
                           expect="watch later")
    _m14 = re.match(
        r"^(?P<x>" + _lang14 + r")\s+dubbed\s+madhe\s+"
        r"(?:chalao|chalav|lagao|bajao)$", low)
    if _m14:
        return _state_plan(
            "audio_track", _m14.group("x") + " dubbed",
            expect="audio track")
    if re.match(r"^premiere\s+chi\s+(?:athvan|aathvan)\s+"
                r"(?:lagao|kar\s+do|kar|karo)$", low):
        return _state_plan("premiere_notify",
                           expect="premiere_notify")
    if re.match(r"^(?:jithun\s+sodla\s+tithun\s+chalu\s+"
                r"(?:kar\s+do|kar|karo)|"
                r"jaha\s+chhoda\s+tha\s+wahi\s+se\s+"
                r"(?:chalao|lagao|bajao)|"
                r"wahi\s+se\s+resume\s+(?:kar\s+do|kara\s+do|"
                r"kar|kara|karo)\s+jaha\s+ruka\s+tha|"
                r"resume\s+(?:kar\s+do|kara\s+do|kar|kara|"
                r"karo)\s+jithun\s+thamblo\s+hoto)$", low):
        return _state_plan("resume_position",
                           expect="resume_position")
    _pl14 = (r"[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2}"
             r"(?:\s+[0-9]{1,2})?")
    # Track-first order is ambiguous where the artist
    # ends and the playlist begins; the artist identity
    # is its two capitalised words and the playlist is
    # the capitalised tail before madhe, never the
    # artist's last word plus the playlist.
    _m14 = re.match(
        r"^(?P<t>.+?)\s+by\s+"
        r"(?P<a>[A-Z][A-Za-z]+\s+[A-Z][A-Za-z]+)\s+"
        r"(?P<x>" + _pl14 + r")\s+madhe\s+tak$", raw)
    if _m14 and _m14.group("x").lower() not in (
            "queue", "playlist", "watch later", "liked",
            "favourites", "favorites"):
        return _state_plan(
            "playlist_add",
            _m14.group("x") + "|" +
            _m14.group("t").strip(" \"'") + " by " +
            _m14.group("a"),
            expect="playlist")
    _m14 = re.match(
        r"^(?P<x>" + _pl14 + r")\s+madhe\s+"
        r"(?P<q>.+?\s+by\s+.+?)\s+tak$", raw)
    if _m14 and _m14.group("x").lower() not in (
            "queue", "playlist", "watch later", "liked",
            "favourites", "favorites") and \
            " madhe " not in _m14.group("q").lower():
        return _state_plan(
            "playlist_add",
            _m14.group("x") + "|" +
            _m14.group("q").strip(" \"'"),
            expect="playlist")
    if re.match(r"^shuffle\s+band\s+karun\s+tak$", low):
        return _state_plan("shuffle_off",
                           expect="shuffle off")
    if re.match(r"^(?:repeat|loop)\s+band\s+karun\s+"
                r"tak$", low):
        return _state_plan("loop_off", expect="repeat off")
    if re.match(r"^(?:repeat|loop)\s+ekda\s+"
                r"(?:thev|theva|rakho)$", low):
        return _state_plan("loop_one", expect="repeat one")
    if re.match(r"^shuffle\s+chalu\s+(?:thev|theva|"
                r"rakho)$", low):
        return _state_plan("shuffle_on",
                           expect="shuffle on")
    if re.match(r"^(?:he|ha|ye|yeh|this)\s+"
                r"(?:gaana|gana|song|track|video)\s+loop\s+"
                r"madhe\s+tak$", low) or re.match(
            r"^(?:he|ha|ye|yeh|this)\s+"
            r"(?:gaana|gana|song|track|video)\s+parat\s+"
            r"parat\s+(?:lagao|chalao|bajao)$", low):
        return _state_plan("loop_one", expect="repeat one")

    # Media round 13 (crazy258): zara/thoda ruko-thamb,
    # parat-chalu resume, suruvat-pasun/start-se restart,
    # sodun-de skip (song next, jahirat skip_ad),
    # Devanagari seek units, dedh/sawa minute seek,
    # timestamp/minute-var seek-to, speed half/don-pat/
    # Devanagari duppat and veg/gati manner, sabse-achhi/
    # best quality and bare 720p/4k madhe-var, subtitles
    # lavun-de/upashirshake-lav, bol-band and Devanagari
    # bol/shabd lyrics, audio madhe/Devanagari language,
    # queue madhe-tak current item (never a pronoun fake
    # identity), named playlist madhe-add orders, liked/
    # favourite/like orders, watch-later madhe-add,
    # ordinal season+episode and barava, cast var-vajav,
    # casting band, PiP/miniplayer madhe-tak/band,
    # Devanagari sleep and dedh-taas, live/unplugged
    # suffix identity, download-prefix trailing kar and
    # title-artist cha identity.  Anchored only; unnamed
    # playlist/device and ambiguous repeat-on stay
    # unplanned.
    if re.match(r"^(?:zara|thoda|thode)\s+"
                r"(?:ruko|thamb|thamba)$", low) or \
            re.match(r"^(?:ruko|thamb)\s+(?:zara|रे|re)$",
                     low):
        return _state_plan("pause", expect="paused")
    if re.match(r"^(?:parat\s+chalu\s+(?:kar|karo|"
                r"kar\s+do)|chalu\s+(?:kar|karo)\s+"
                r"parat)$", low):
        return _state_plan("play", expect="playing")
    if re.match(r"^(?:suruvat|survaat|shuruaat|शुरुआत)\s+"
                r"(?:pasun|se)\s+(?:lagao|bajao|chalao|"
                r"chalav)$", low) or re.match(
            r"^start\s+(?:se|pasun)\s+(?:bajao|chalao|"
            r"chalav|lagao)$", low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_back", text="3600",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart"})
    if re.match(r"^(?:jahirat|jahiraat|ad)\s+sodun\s+de$",
                low) or re.match(
            # Canonicalisation romanises छोड़ दो to
            # "chhod do" but leaves विज्ञापन in script.
            r"^(?:विज्ञापन|vigyapan)\s+"
            r"(?:छोड़\s+(?:do|दो)|chhod\s+do)$", low):
        return _state_plan("skip_ad", expect="ad skipped")
    if re.match(r"^(?:ye|he|yeh|is|iss|this)\s+"
                r"(?:gaana|gana|song|track|video)\s+"
                r"(?:sodun\s+de|सोडून\s+de)$", low) or \
            re.match(r"^sodun\s+de\s+(?:he|ye|yeh)\s+"
                     r"(?:gaana|gana|song|track|video)$",
                     low) or re.match(
            r"^skip\s+(?:kar\s+do|karo|kar)\s+"
            r"(?:ye|he|yeh|this)\s+(?:wala|wali|gaana|"
            r"gana|song|track)?$", low) or re.match(
            r"^(?:he|ye|yeh|this)\s+skip\s+"
            r"(?:kar|karo|kar\s+do)$", low):
        return _state_plan("next", expect="playing")
    _m13 = re.match(
        r"^(?P<n>" + _NUM + r")\s+"
        r"(?P<u>सेकंद|सेकंड|seconds?|secs?|sec|मिनिट|"
        r"मिनट|minutes?|mins?)\s+"
        r"(?P<d>pudhe|mage|maghe|मागे|aage|peeche|"
        r"pichhe)$", low)
    if _m13:
        _secs13 = _num_value(_m13.group("n")) * (
            60 if _m13.group("u") in (
                "मिनिट", "मिनट") or _m13.group(
                    "u").startswith("min") else 1)
        if not 1 <= _secs13 <= 3600:
            return None
        return _state_plan(
            "seek_forward" if _m13.group("d") in (
                "pudhe", "aage") else "seek_back",
            str(_secs13), expect="position")
    _m13 = re.match(
        r"^(?P<x>dedh|deedh|sawa|sava|paune|aadha|"
        r"ardha)\s+minute\s+"
        r"(?P<d>pudhe|mage|maghe|aage|peeche)$", low)
    if _m13:
        _secs13 = {"dedh": 90, "deedh": 90, "sawa": 75,
                   "sava": 75, "paune": 45, "aadha": 30,
                   "ardha": 30}[_m13.group("x")]
        return _state_plan(
            "seek_forward" if _m13.group("d") in (
                "pudhe", "aage") else "seek_back",
            str(_secs13), expect="position")
    _m13 = re.match(
        r"^(?P<m>[0-9]{1,3}):(?P<s>[0-5][0-9])\s+var\s+"
        r"(?:ja|ghe|lagao|chalao)$", low)
    if _m13:
        _secs13 = int(_m13.group("m")) * 60 + \
            int(_m13.group("s"))
        if not 1 <= _secs13 <= 86400:
            return None
        return _state_plan("seek_to", str(_secs13),
                           expect="position")
    _m13 = re.match(
        r"^(?:video\s+|gaana\s+|gana\s+)?"
        r"(?P<n>" + _NUM + r")\s+minutes?\s+var\s+"
        r"(?:ja|ghe|lagao|chalao|chalav)$", low)
    if _m13:
        _secs13 = _num_value(_m13.group("n")) * 60
        if not 1 <= _secs13 <= 86400:
            return None
        return _state_plan("seek_to", str(_secs13),
                           expect="position")
    if re.match(r"^speed\s+half\s+(?:kar\s+do|kar|karo)$",
                low):
        return _state_plan("set_speed", "0.5",
                           expect="speed 0.5x")
    _m13 = re.match(
        r"^(?P<r>[0-9]+(?:\.[0-9]+)?)x\s+"
        r"(?:kar\s+do|kar|karo|var\s+(?:chalao|chalav|"
        r"thev|lagao))$", low)
    if _m13:
        _rate13 = float(_m13.group("r"))
        if not 0.25 <= _rate13 <= 4.0:
            return None
        _r13 = "%g" % _rate13
        return _state_plan("set_speed", _r13,
                           expect=f"speed {_r13}x")
    if re.match(r"^speed\s+(?:don\s+pat|duppat|dugni)\s+"
                r"(?:kar\s+do|kar|karo)$", low) or \
            re.match(r"^(?:वेग\s+दुप्पट|गति\s+दोगुनी)\s+"
                     r"(?:kar|karo|kar\s+do)$", low):
        return _state_plan("set_speed", "2",
                           expect="speed 2x")
    if re.match(r"^(?:वेग|गति)\s+(?:badhao|वाढव|बढ़ाओ)$",
                low) or re.match(
            r"^speed\s+thodi\s+tez\s+(?:kar|karo|"
            r"kar\s+do)$", low):
        return _state_plan("speed_up", expect="speed")
    if re.match(r"^(?:वेग|गति)\s+(?:ghatao|kam\s+karo|"
                r"कमी\s+(?:kar|karo))$", low) or re.match(
            r"^speed\s+thodi\s+slow\s+(?:kar|karo|"
            r"kar\s+do)$", low):
        return _state_plan("speed_down", expect="speed")
    if re.match(r"^(?:sabse\s+achhi|sabse\s+acchi|best|"
                r"highest)\s+quality\s+(?:kar\s+do|kar|"
                r"karo|lagao|lav)$", low):
        return _state_plan("quality_set", "highest",
                           expect="quality")
    if re.match(r"^(?:sabse\s+kam|lowest|data\s+saver)"
                r"(?:\s+quality)?\s+(?:kar\s+do|kar|karo|"
                r"lagao|lav)$", low):
        return _state_plan("quality_set", "lowest",
                           expect="quality")
    _m13 = re.match(
        r"^(?P<x>144p|240p|360p|480p|720p|1080p|"
        r"1440p|2160p|4k)\s+(?:madhe\s+|var\s+)?"
        r"(?:chalav|chalao|lagao|thev)$", low)
    if _m13:
        return _state_plan("quality_set", _m13.group("x"),
                           expect="quality")
    if re.match(r"^quality\s+auto\s+(?:pe|par|var)\s+"
                r"(?:rakho|thev|kar\s+do|karo)$", low):
        return _state_plan("quality_set", "auto",
                           expect="quality")
    if re.match(r"^(?:subtitles?|captions?)\s+"
                r"(?:lagao|lavun\s+de|takun\s+de)$", low) or \
            re.match(r"^(?:उपशीर्षके|सबटाइटल|subtitles?)\s+"
                     r"lagao$", low):
        return _state_plan("subtitles_on",
                           expect="subtitles_on")
    if re.match(r"^bol\s+band\s+(?:kar\s+do|kar|karo)$",
                low) or re.match(
            r"^(?:bol|शब्द)\s+लपव$", low):
        return _state_plan("lyrics_hide",
                           expect="lyrics hidden")
    if re.match(r"^गाण्याचे\s+bol\s+dakhva$", low):
        return _state_plan("lyrics_show", expect="lyrics")
    _m13 = re.match(
        r"^audio\s+(?P<x>hindi|marathi|english|tamil|"
        r"telugu|kannada|malayalam|bengali|punjabi|"
        r"gujarati|urdu)\s+madhe\s+(?:kar|karo|"
        r"kar\s+do)$", low) or re.match(
        r"^(?P<x>marathi|hindi|english)\s+ऑडिओ\s+lagao$",
        low)
    if _m13:
        return _state_plan("audio_track", _m13.group("x"),
                           expect="audio track")
    _m13 = re.match(
        r"^dubbed\s+(?P<x>hindi|marathi|english|tamil|"
        r"telugu|kannada|malayalam|bengali|punjabi|"
        r"gujarati|urdu)\s+audio\s+(?:kar\s+do|kar|"
        r"karo|lagao)$", low)
    if _m13:
        return _state_plan(
            "audio_track", _m13.group("x") + " dubbed",
            expect="audio track")
    if re.match(r"^queue\s+madhe\s+(?:tak|add\s+"
                r"(?:kar|karo|kar\s+do))$", low) or \
            re.match(r"^queue\s+madhe\s+(?:he|ha|ye|yeh|"
                     r"is|iss|this)(?:\s+(?:gaana|gana|"
                     r"song|track|video))?\s+tak$", low) or \
            re.match(r"^(?:he|ha|ye|yeh|is|iss|this)\s+"
                     r"(?:gaana\s+|gana\s+|song\s+|video\s+)?"
                     r"queue\s+madhe\s+tak$", low):
        return _state_plan("queue_add", expect="queue")
    if re.match(r"^queue\s+madhe\s+(?:pudhcha|agla|"
                r"next)\s+tak$", low):
        return _state_plan("queue_next", expect="up next")
    if re.match(r"^रांग\s+रिकामी\s+(?:kar|karo|"
                r"kar\s+do)$", low):
        return _state_plan("queue_clear", expect="queue")
    _pl13 = (r"[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2}")
    _m13 = re.match(
        r"^(?P<x>" + _pl13 + r")\s+madhe\s+add\s+"
        r"(?:kar|karo|kar\s+do)\s+(?:he|ha|ye|yeh|this)"
        r"\s+(?:gaana|gana|song|track|video)$", raw) or \
        re.match(
            r"^(?:he|ha|ye|yeh|this)\s+(?:gaana|gana|"
            r"song|track|video)\s+(?P<x>" + _pl13 + r")\s+"
            r"madhe\s+tak$", raw) or re.match(
            r"^(?P<x>" + _pl13 + r")\s+me\s+add\s+"
            r"(?:kar\s+do|karo|kar)\s+(?:ye|yeh|he|this)"
            r"\s+(?:gaana|gana|song|track|video)$", raw)
    if _m13 and _m13.group("x").lower() not in (
            "queue", "playlist", "watch later", "liked",
            "favourites", "favorites"):
        return _state_plan(
            "playlist_add", _m13.group("x") + "|",
            expect="playlist")
    if re.match(r"^(?:liked\s+songs|liked)\s+madhe\s+"
                r"tak\s+(?:he|ha|ye|"
                r"yeh|this)\s+(?:gaana|gana|song|track|"
                r"video)$", low) or re.match(
            r"^(?:he|ha|ye|yeh|this)\s+(?:gaana|gana|"
            r"song|track|video)\s+(?:favourite|favorite|"
            r"like)\s+(?:kar|karo|kar\s+do)$", low):
        return _state_plan("like", expect="liked")
    if re.match(r"^watch\s+later\s+madhe\s+add\s+"
                r"(?:kar|karo|kar\s+do)$", low):
        return _state_plan("watch_later_add",
                           expect="watch later")
    _ord13 = {"pahila": 1, "dusra": 2, "teesra": 3,
              "tisra": 3, "chautha": 4, "choutha": 4,
              "pachva": 5, "sahava": 6, "satva": 7,
              "athva": 8, "navva": 9, "dahava": 10,
              "akrava": 11, "barava": 12,
              "पहिला": 1, "दुसरा": 2, "तिसरा": 3,
              "चौथा": 4, "पाचवा": 5, "सहावा": 6,
              "सातवा": 7, "आठवा": 8, "नववा": 9,
              "दहावा": 10, "अकरावा": 11, "बारावा": 12}
    _ord13_re = "|".join(sorted(_ord13, key=len,
                                reverse=True))
    _m13 = re.match(
        r"^(?P<s>" + _ord13_re + r")\s+(?:season|सीझन)\s+"
        r"(?P<e>" + _ord13_re + r")\s+episode\s+"
        r"(?:lagao|chalao|lav|karo)$", low)
    if _m13:
        return _state_plan(
            "episode_to",
            "S%02dE%02d" % (_ord13[_m13.group("s")],
                            _ord13[_m13.group("e")]),
            expect="episode")
    _m13 = re.match(
        r"^(?P<e>akrava|barava|अकरावा|बारावा)\s+episode\s+"
        r"(?:lagao|chalao|lav|karo)$", low)
    if _m13:
        return _state_plan(
            "episode_to", "E%02d" % _ord13[_m13.group("e")],
            expect="episode")
    _dev13 = (r"(?:[A-Z][A-Za-z]+\s+){0,2}"
              r"(?:TV|Speaker|Soundbar|Chromecast|Echo|"
              r"HomePod)")
    _m13 = re.match(
        r"^(?P<dev>" + _dev13 + r")\s+var\s+"
        r"(?:vajav|vajva)$", raw)
    if _m13 and _m13.group("dev").lower() not in (
            "tv", "the tv", "speaker"):
        return _state_plan("cast_to", _m13.group("dev"),
                           expect="casting")
    if re.match(r"^casting\s+band\s+(?:kar\s+do|kar|"
                r"karo)$", low):
        return _state_plan("cast_stop", expect="cast_stop")
    if re.match(r"^pip\s+madhe\s+(?:tak|chalav|chalao)$",
                low):
        return _state_plan("pip_on", expect="pip")
    if re.match(r"^mini\s+player\s+band\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("miniplayer_off",
                           expect="miniplayer")
    if re.match(r"^mini\s+player\s+madhe\s+tak$", low):
        return _state_plan("miniplayer_on",
                           expect="miniplayer")
    if re.match(r"^मोठी\s+screen\s+(?:kar|karo|"
                r"kar\s+do)$", low):
        return _state_plan("fullscreen_on",
                           expect="fullscreen")
    _m13 = re.match(
        r"^(?P<n>" + _NUM + r")\s+minute\s+"
        r"(?:स्लीप\s+टायमर|sleep\s+timer)$", low) or \
        re.match(r"^(?P<n>" + _NUM + r")\s+minitaanni\s+"
                 r"band\s+(?:kar|karo|kar\s+do)$", low)
    if _m13:
        _n13 = _num_value(_m13.group("n"))
        if not 1 <= _n13 <= 720:
            return None
        return _state_plan("sleep_timer", str(_n13),
                           expect="sleep timer")
    if re.match(r"^(?:dedh|deedh)\s+taas\s+sleep\s+"
                r"timer(?:\s+(?:lagao|lav))?$", low):
        return _state_plan("sleep_timer", "90",
                           expect="sleep timer")
    if re.match(r"^(?:aadha|ardha)\s+ghanta\s+sleep\s+"
                r"timer(?:\s+(?:lagao|lav))?$", low):
        return _state_plan("sleep_timer", "30",
                           expect="sleep timer")
    _ver13 = (r"slowed|sped\s+up|karaoke|instrumental|"
              r"cover|live|acoustic|remix|unplugged")
    _m13 = re.match(
        r"^play\s+(?P<t>.+?)\s+(?P<v>" + _ver13 + r")\s+"
        r"by\s+(?P<a>.+)$", raw, re.IGNORECASE) or \
        re.match(
            r"^(?P<t>.+?)\s+by\s+(?P<a>.+?)\s+"
            r"(?P<v>" + _ver13 + r")\s+"
            r"(?:lagao|bajao|chalao|vajav)$", raw,
            re.IGNORECASE)
    if _m13 and " by " not in _m13.group("t").lower():
        return _spotify_plan(
            f"{_m13.group('t').strip()} "
            f"{_m13.group('v').lower()} version by "
            f"{_m13.group('a').strip()}")
    _m13 = re.match(
        r"^download\s+(?P<q>.+?\s+by\s+.+?)\s+"
        r"(?:kar\s+do|karo|kar)$", raw, re.IGNORECASE)
    if _m13:
        return _state_plan(
            "download", _m13.group("q").strip(" \"'"),
            expect="downloaded")
    _m13 = re.match(
        r"^(?P<t>[A-Z][A-Za-z]+\s+[A-Z][A-Za-z]+)\s+"
        r"(?P<a>[A-Z][A-Za-z]+\s+[A-Z][A-Za-z]+)\s+cha\s+"
        r"(?:lagao|bajao|chalao|vajav)$", raw)
    if _m13:
        return _spotify_plan(
            f"{_m13.group('t')} by {_m13.group('a')}")

    # Media round 12 (crazy240): bare rok-do/thamb,
    # chalu-thev/vajvat-raha, he-gaana skip, word-number
    # seek, jahirat skip, speed dedh/sawa/bare-decimal,
    # quality extremes, subtitles kadhun-tak, queue
    # madhe-add, Favourites/liked madhe tak, shuffle/
    # repeat kadhun-tak, ekach/sarva loop, season-only
    # and cardinal episodes, named cast var-tak,
    # current-item download, word-number sleep, like/
    # watch-later kadhun-tak, fullscreen madhe/baher,
    # artist-chi-gaani, album and slowed/possessive
    # identity.  Anchored only; unnamed playlist/device
    # and ambiguous repeat-on stay unplanned.
    if re.match(r"^(?:rok\s+do|thamb|thamba|थांबा|"
                r"thambav|thambva)$", low):
        return _state_plan("pause", expect="paused")
    if re.match(r"^(?:chalu\s+thev|chalu\s+theva|"
                r"vajvat\s+raha|वाजवत\s+raha|"
                r"bajaate\s+raho|bajate\s+raho)$", low):
        return _state_plan("play", expect="playing")
    if re.match(r"^(?:he|ha|ye|yeh|is|iss|this)\s+"
                r"(?:gaana|gana|song|track|video)\s+skip\s+"
                r"(?:kar|karo|kar\s+do)$", low):
        return _state_plan("next", expect="playing")
    if re.match(r"^(?:mage|magcha|magchi|peeche|pichhe)\s+"
                r"(?:wala|wali)?\s*(?:gaana|gana|song|"
                r"track|video)\s+(?:lav|lagao|chalao|"
                r"bajao)$", low):
        return _state_plan("previous", expect="playing")
    _m12 = re.match(
        r"^(?P<n>" + _NUM + r")\s+"
        r"(?P<u>seconds?|secs?|sec|minute|minutes|min|"
        r"mins)\s+(?P<d>pudhe|mage|maghe|aage|peeche|"
        r"pichhe)(?:\s+(?:ghe|ja|karo|kar\s+do|kar|"
        r"badhao|le\s+jao))?$", low) or re.match(
        r"^(?:aadha|ardha|aadhi|ardhi)\s+minute\s+"
        r"(?P<d>pudhe|mage|maghe|aage|peeche)$", low)
    if _m12:
        _gd12 = _m12.groupdict()
        if _gd12.get("n") is None:
            _secs12 = 30
        else:
            _secs12 = _num_value(_gd12["n"]) * (
                60 if _gd12["u"].startswith("min") else 1)
        if not 1 <= _secs12 <= 3600:
            return None
        return _state_plan(
            "seek_forward" if _m12.group("d") in (
                "pudhe", "aage") else "seek_back",
            str(_secs12), expect="position")
    if re.match(r"^(?:jahirat|jahiraat|ad)\s+skip\s+"
                r"(?:kar|karo|kar\s+do)$", low) or \
            re.match(r"^skip\s+(?:the\s+)?ad$", low):
        return _state_plan("skip_ad", expect="ad skipped")
    _speed12 = {"dedh": "1.5", "deedh": "1.5",
                "sawa": "1.25", "sava": "1.25",
                "paune": "0.75"}
    _m12 = re.match(
        r"^speed\s+(?P<x>dedh|deedh|sawa|sava|paune)\s+"
        r"(?:kar\s+do|kar|karo)$", low)
    if _m12:
        _r12 = _speed12[_m12.group("x")]
        return _state_plan("set_speed", _r12,
                           expect=f"speed {_r12}x")
    _m12 = re.match(
        r"^(?:speed\s+(?P<r>[0-9]+(?:\.[0-9]+)?)"
        r"(?:x)?\s+(?:kar\s+do|kar|karo)|"
        r"(?P<r2>[0-9]+(?:\.[0-9]+)?)x\s+var\s+"
        r"(?:thev|theva|lagao))$", low)
    if _m12:
        _rate12 = float(_m12.group("r") or _m12.group("r2"))
        if not 0.25 <= _rate12 <= 4.0:
            return None
        _r12 = "%g" % _rate12
        return _state_plan("set_speed", _r12,
                           expect=f"speed {_r12}x")
    if re.match(r"^slow\s+motion\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("set_speed", "0.5",
                           expect="speed 0.5x")
    if re.match(r"^speed\s+normal\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("set_speed", "1",
                           expect="speed 1x")
    _m12 = re.match(
        r"^quality\s+(?P<x>highest|lowest|auto|max|"
        r"maximum|min|minimum)\s+"
        r"(?:kar\s+do|kar|karo)$", low) or re.match(
        r"^(?P<x>auto|highest|lowest)\s+quality\s+"
        r"(?:kar\s+do|kar|karo)$", low)
    if _m12:
        _x12 = {"max": "highest", "maximum": "highest",
                "min": "lowest",
                "minimum": "lowest"}.get(
                    _m12.group("x"), _m12.group("x"))
        return _state_plan("quality_set", _x12,
                           expect="quality")
    _m12 = re.match(
        r"^(?P<x>144|240|360|480|720|1080|1440|2160)"
        r"p?\s+var\s+(?:thev|theva|lagao|chalav|"
        r"chalao)$", low) or re.match(
        r"^(?P<x>144p|240p|360p|480p|720p|1080p|"
        r"1440p|2160p)\s+(?:kar\s+do|kar|karo)$", low)
    if _m12:
        _x12 = _m12.group("x")
        return _state_plan(
            "quality_set",
            _x12 if _x12.endswith("p") else _x12 + "p",
            expect="quality")
    if re.match(r"^(?:hd|full\s+hd)\s+(?:madhe\s+)?"
                r"(?:chalav|chalao|kar\s+do|kar|karo)$",
                low):
        return _state_plan(
            "quality_set",
            "1080p" if low.startswith("full") else "720p",
            expect="quality")
    if re.match(r"^(?:subtitles?|captions?|cc)\s+"
                r"(?:kadhun\s+tak|kadh|hata\s+do|hatao)$",
                low):
        return _state_plan("subtitles_off",
                           expect="subtitles_off")
    _m12 = re.match(
        r"^(?P<x>[A-Za-z]+)\s+(?:subtitles?|captions?)\s+"
        r"(?:chalu\s+(?:kar|karo|kar\s+do)|lav|lagao)$",
        raw) or re.match(
        r"^(?P<x>marathi|hindi|english)\s+उपशीर्षके\s+"
        r"(?:lagao|lav)$", low)
    if _m12 and _m12.group("x").lower() not in (
            "on", "off", "band", "chalu", "the"):
        return _state_plan("subtitles_language",
                           _m12.group("x"),
                           expect="subtitles")
    if re.match(r"^bol\s+(?:chhupa\s+do|chhupao|lapav)$",
                low) or re.match(
                    r"^गाण्याचे\s+शब्द\s+लपव$", low):
        return _state_plan("lyrics_hide",
                           expect="lyrics hidden")
    if re.match(r"^(?:original|mool)\s+audio\s+"
                r"(?:thev|theva|lav|lagao)$", low):
        return _state_plan("audio_track", "original",
                           expect="audio track")
    if re.match(r"^queue\s+madhe\s+add\s+"
                r"(?:kar|karo|kar\s+do)$", low) or \
            re.match(r"^add\s+(?:he|ha|ye|yeh|is|iss|"
                     r"this)(?:\s+(?:gaana|gana|song|"
                     r"track|video))?\s+to\s+(?:the\s+)?"
                     r"queue$", low) or re.match(
                r"^(?:he|ha|ye|yeh|is|iss|this)\s+"
                r"(?:gaana|gana|song|track|video)\s+queue\s+"
                r"madhe\s+add\s+(?:kar|karo|kar\s+do)$",
                low):
        return _state_plan("queue_add", expect="queue")
    _m12 = re.match(
        r"^(?P<x>[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)"
        r"\s+madhe\s+tak\s+(?:he|ha|ye|yeh|is|iss|this)"
        r"\s+(?:gaana|gana|song|track|video)$", raw)
    if _m12 and _m12.group("x").lower() not in (
            "queue", "playlist", "watch later"):
        return _state_plan(
            "playlist_add", _m12.group("x") + "|",
            expect="playlist")
    if re.match(r"^(?:liked\s+songs|liked|favourites|"
                r"favorites)\s+madhe\s+tak$", low):
        return _state_plan("like", expect="liked")
    if re.match(r"^shuffle\s+(?:kadhun\s+tak|kadh|"
                r"hata\s+do|hatao)$", low):
        return _state_plan("shuffle_off",
                           expect="shuffle off")
    if re.match(r"^(?:repeat|loop)\s+(?:kadhun\s+tak|"
                r"kadh|hata\s+do|hatao)$", low):
        return _state_plan("loop_off", expect="repeat off")
    if re.match(r"^(?:ekach|ek\s+hi|he|ha|ye|yeh|is|"
                r"iss|this)\s+(?:gaana|gana|song|track)"
                r"\s+loop\s+(?:kar\s+do|kar|karo)$", low):
        return _state_plan("loop_one", expect="repeat one")
    if re.match(r"^(?:sarva|sagle|sagla|saare|all)\s+"
                r"(?:gaani|gaane|gane|songs|tracks)?\s*"
                r"repeat\s+(?:kar\s+do|kar|karo)$", low):
        return _state_plan("loop_all", expect="repeat all")
    if re.match(r"^queue\s+(?:kay\s+ahe\s+)?"
                r"(?:dakhav|dakhva|dikhao)$", low) or \
            re.match(r"^queue\s+kay\s+ahe$", low):
        return _state_plan("queue_show", expect="queue")
    _ord12 = {"pahila": 1, "dusra": 2, "teesra": 3,
              "tisra": 3, "choutha": 4, "pachva": 5,
              "sahava": 6, "satva": 7, "athva": 8,
              "navva": 9, "dahava": 10, "दहावा": 10,
              "पहिला": 1, "दुसरा": 2, "तिसरा": 3,
              "चौथा": 4, "पाचवा": 5, "सहावा": 6,
              "सातवा": 7, "आठवा": 8, "नववा": 9}
    _ord12_re = "|".join(sorted(_ord12, key=len,
                                reverse=True))
    _m12 = re.match(
        r"^(?:season\s+(?P<s>[0-9]{1,2})|"
        r"(?P<s2>" + _ord12_re + r")\s+season)\s+"
        r"(?:chalao|lagao|lav|karo)$", low)
    if _m12:
        _s12 = int(_m12.group("s")) if _m12.group("s") \
            else _ord12[_m12.group("s2")]
        if _s12 < 1:
            return None
        return _state_plan(
            "episode_to", "S%02dE01" % _s12,
            expect="episode")
    _m12 = re.match(
        r"^episode\s+(?P<e>" + _NUM + r")\s+"
        r"(?:chalao|lagao|lav|karo)$", low) or re.match(
        r"^(?P<e>" + _ord12_re + r")\s+episode\s+"
        r"(?:chalao|lagao|lav|karo)$", low)
    if _m12:
        _e12 = _ord12.get(_m12.group("e")) or \
            _num_value(_m12.group("e"))
        if _e12 < 1:
            return None
        return _state_plan("episode_to", "E%02d" % _e12,
                           expect="episode")
    _dev12 = (r"(?:[A-Z][A-Za-z]+\s+){0,2}"
              r"(?:TV|Speaker|Soundbar|Chromecast|Echo|"
              r"HomePod)")
    _m12 = re.match(
        r"^(?P<dev>" + _dev12 + r")\s+var\s+"
        r"(?:tak|chalav|chalao|lav|lagao)$", raw) or \
        re.match(
            r"^cast\s+(?:kar\s+do\s+|karo\s+|kar\s+)?"
            r"(?P<dev>" + _dev12 + r")\s+var$", raw) or \
        re.match(
            r"^(?:he|ha|ye|yeh|is|iss|this)\s+"
            r"(?:gaana|gana|song|track|video|episode)\s+"
            r"(?P<dev>" + _dev12 + r")\s+var\s+"
            r"(?:chalav|chalao|lav|lagao|tak)$", raw)
    if _m12 and _m12.group("dev").lower() not in (
            "tv", "the tv", "speaker"):
        return _state_plan("cast_to", _m12.group("dev"),
                           expect="casting")
    if re.match(r"^cast\s+(?:kadhun\s+tak|kadh|"
                r"hata\s+do|hatao)$", low):
        return _state_plan("cast_stop", expect="cast_stop")
    if re.match(r"^(?:he|ha|ye|yeh|is|iss|this)\s+"
                r"(?:gaana|gana|song|track|video|episode)"
                r"\s+download\s+(?:kar\s+do|kar|karo)$",
                low) or re.match(
                    r"^offline\s+save\s+"
                    r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("download",
                           expect="downloaded")
    _m12 = re.match(
        r"^(?P<n>" + _NUM + r")\s+"
        r"(?:minute|minutes|min|mins)\s+sleep\s+timer"
        r"(?:\s+(?:lav|lagao))?$", low) or re.match(
        r"^sleep\s+timer\s+(?P<n>" + _NUM + r")\s+"
        r"(?:minute|minutes|min|mins)"
        r"(?:\s+(?:lav|lagao))?$", low) or re.match(
        r"^(?P<n>[0-9]+)\s+(?:minute|minutes|min|mins)"
        r"\s+sleep\s+timer\s+(?:lav|lagao)$", low)
    if _m12:
        _n12 = _num_value(_m12.group("n"))
        if not 1 <= _n12 <= 720:
            return None
        return _state_plan("sleep_timer", str(_n12),
                           expect="sleep timer")
    _m12 = re.match(
        r"^(?:sleep\s+timer\s+)?(?P<n>ardha|aadha|ek|"
        r"don|teen|char|paach|saha|[0-9]+)\s+"
        r"(?:taas|tas|hours?)(?:\s+sleep\s+timer)?"
        r"(?:\s+(?:lav|lagao))?$", low)
    if _m12 and "sleep" in low:
        _n12 = 30 if _m12.group("n") in (
            "ardha", "aadha") else \
            {"don": 2}.get(_m12.group("n"),
                           _num_value(_m12.group("n"))) * 60
        if not 1 <= _n12 <= 720:
            return None
        return _state_plan("sleep_timer", str(_n12),
                           expect="sleep timer")
    if re.match(r"^(?:झोप\s+टायमर|sleep\s+timer)\s+"
                r"band\s+(?:kar|karo|kar\s+do)$", low):
        return _state_plan("sleep_timer_off",
                           expect="sleep timer off")
    if re.match(r"^like\s+(?:kadhun\s+tak|kadh|"
                r"hata\s+do|hatao)$", low) or re.match(
                    r"^unlike\s+(?:kar\s+do|kar|karo)$",
                    low):
        return _state_plan("unlike", expect="not liked")
    if re.match(r"^watch\s+later\s+(?:kadhun\s+tak|"
                r"madhun\s+kadh|se\s+hata\s+do)$", low):
        return _state_plan("watch_later_remove",
                           expect="watch later")
    if re.match(r"^full\s*screen\s+(?:madhe\s+tak|"
                r"kar\s+do|kar|karo)$", low):
        return _state_plan("fullscreen_on",
                           expect="fullscreen")
    if re.match(r"^full\s*screen\s+(?:madhun\s+)?"
                r"(?:baher\s+ye|baher\s+kadh|band\s+"
                r"(?:kar|karo))$", low):
        return _state_plan("fullscreen_off",
                           expect="fullscreen")
    _m12 = re.match(
        r"^(?P<a>[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2})"
        r"\s+(?:chi|che|ke|ki)\s+"
        r"(?:gaani|gaane|gane|songs)\s+"
        r"(?:lav|lagao|chalao|bajao|vajav)$", raw)
    if _m12:
        return _spotify_plan(
            "songs by " + _m12.group("a").strip(" \"'"))
    _m12 = re.match(
        r"^play\s+(?:the\s+)?(?P<t>.+?)\s+album$", raw,
        re.IGNORECASE)
    if _m12 and " by " not in _m12.group("t").lower():
        return _spotify_plan(
            _m12.group("t").strip(" \"'") + " album")
    _ver12 = (r"slowed|sped\s+up|karaoke|instrumental|"
              r"cover|live|acoustic|remix")
    _m12 = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+"
        r"(?P<v>" + _ver12 + r")$", raw,
        re.IGNORECASE) or re.match(
        r"^play\s+(?P<v>" + _ver12 + r")\s+"
        r"(?P<q>.+?\s+by\s+.+)$", raw, re.IGNORECASE)
    if _m12:
        _t12, _a12 = _split_track(
            _m12.group("q").strip(" \"'"))
        return _spotify_plan(
            f"{_t12} {_m12.group('v').lower()} version "
            f"by {_a12}")
    _m12 = re.match(
        r"^(?P<a>[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,2})"
        r"\s+(?:cha|chi|che)\s+"
        r"(?P<t>[A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)+)"
        r"\s+(?:lav|lagao|chalao|bajao|vajav)$", raw)
    if _m12:
        return _spotify_plan(
            f"{_m12.group('t')} by {_m12.group('a')}")

    # Media round 11 (crazy223): ruk-ja/thambav transport,
    # punha restart, peeche/agla baja-do, spaced and
    # word-number episodes, queue saaf/next identity,
    # speed dugni/aadhi/normal-first, bare quality,
    # upashirshake/lyrics-dakhva/audio-language, cast
    # var-chalav, sleep kadhun-tak/taasane, minute seek,
    # shuruaat restart, watch-later madhe-tak, mini-player
    # / PiP, featuring/remix-of/aikav identity.  Anchored
    # only; bare title/like and unnamed identity unplanned.
    if re.match(r"^(?:thoda\s+)?ruk\s+(?:ja|jao)$", low) \
            or re.match(r"^roko$", low) or re.match(
                r"^band\s+(?:kar|karo)\s+(?:gaana|gana|"
                r"song|music|video|track)$", low):
        return _state_plan("pause", expect="paused")
    if re.match(r"^(?:gaana|gana|song|music|track|video|"
                r"episode)\s+punha\s+chalu\s+"
                r"(?:kar|karo)$", low) or re.match(
                    r"^chaloo\s+(?:kar|karo)$", low):
        return _state_plan("play", expect="playing")
    if re.match(r"^punha\s+(?:lav|lagao|chalao|bajao)$",
                low) or re.match(
                    r"^(?:suruvatila\s+ja|shuruaat\s+se\s+"
                    r"(?:chalao|lagao|bajao)|suruvat\s+se\s+"
                    r"(?:chalao|lagao))$", low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_back", text="3600",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart"})
    if re.match(r"^(?:peeche|pichhe)\s+(?:wala|wali)\s+"
                r"(?:gaana|gana|song|track|video)\s+"
                r"(?:bajao|chalao|lagao|lav)$", low):
        return _state_plan("previous", expect="playing")
    if re.match(r"^(?:agla|agli|agle)\s+"
                r"(?:gaana|gana|song|track|video)\s+"
                r"(?:bajao|chalao|lagao|lav)$", low):
        return _state_plan("next", expect="playing")
    _ord11 = {"one": 1, "two": 2, "three": 3, "four": 4,
              "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10, "pahila": 1,
              "dusra": 2, "teesra": 3, "tisra": 3,
              "choutha": 4, "pachva": 5, "sahava": 6,
              "satva": 7, "athva": 8, "navva": 9,
              "dahava": 10, "पाचवा": 5, "पहिला": 1,
              "दुसरा": 2, "तिसरा": 3, "चौथा": 4,
              "सहावा": 6, "सातवा": 7, "आठवा": 8}
    _ord11_re = "|".join(sorted(_ord11, key=len,
                                reverse=True))
    _m11 = re.match(
        r"^s(?P<s>[0-9]{1,2})\s*e(?P<e>[0-9]{1,3})\s+"
        r"(?:chalao|lagao|lav|karo)$", low) or re.match(
        r"^season\s+(?P<s>[0-9]{1,2}|" + _ord11_re + r")"
        r"\s+episode\s+(?P<e>[0-9]{1,3}|" + _ord11_re +
        r")\s+(?:chalao|lagao|lav|karo)$", low) or \
        re.match(
            r"^(?P<s>" + _ord11_re + r")\s+season\s+"
            r"(?P<e>" + _ord11_re + r")\s+episode\s+"
            r"(?:chalao|lagao|lav|karo)$", low)
    if _m11:
        _s11 = _m11.group("s")
        _e11 = _m11.group("e")
        _s11 = int(_s11) if _s11.isdigit() else _ord11[_s11]
        _e11 = int(_e11) if _e11.isdigit() else _ord11[_e11]
        if _s11 < 1 or _e11 < 1:
            return None
        return _state_plan(
            "episode_to", "S%02dE%02d" % (_s11, _e11),
            expect="episode")
    _m11 = re.match(
        r"^(?:episode|ep)\s+(?P<e>[0-9]{1,3})\s+"
        r"(?:chalao|lagao|lav|karo)$", low) or re.match(
            r"^(?P<e>" + _ord11_re + r")\s+episode\s+"
            r"(?:chalao|lagao|lav|karo)$", low)
    if _m11:
        _e11 = _m11.group("e")
        _e11 = int(_e11) if _e11.isdigit() else _ord11[_e11]
        if _e11 < 1:
            return None
        return _state_plan(
            "episode_to", "E%02d" % _e11, expect="episode")
    if re.match(r"^queue\s+(?:saaf|rikami|rikama|empty|"
                r"clear)\s+(?:kar\s+do|kar|karo)$", low) \
            or re.match(r"^queue\s+empty\s+karo$", low):
        return _state_plan("queue_clear", expect="queue")
    _m11 = re.match(
        r"^play\s+next\s+(?!in\s+(?:the\s+)?queue\b)"
        r"(?P<q>.+?\s+by\s+.+)$", raw,
        re.IGNORECASE) or re.match(
            r"^(?P<q>.+?\s+by\s+.+?)\s+pudhe\s+"
            r"(?:lav|lagao)$", raw, re.IGNORECASE) or \
        re.match(
            r"^queue\s+(?:madhe|me|mein)\s+pudhe\s+tak\s+"
            r"(?P<q>.+?\s+by\s+.+)$", raw, re.IGNORECASE)
    if _m11:
        return _state_plan(
            "queue_next", _m11.group("q").strip(" \"'"),
            expect="up next")
    if re.match(r"^queue\s+se\s+(?:hata\s+do|hatao|"
                r"nikalo)$", low):
        return _state_plan("queue_remove", expect="queue")
    if re.match(r"^speed\s+(?:dugni|dugna|double)\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("set_speed", "2",
                           expect="speed 2x")
    if re.match(r"^speed\s+(?:aadhi|aadha|ardhi)\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("set_speed", "0.5",
                           expect="speed 0.5x")
    if re.match(r"^normal\s+speed\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("set_speed", "1",
                           expect="speed 1x")
    _m11 = re.match(
        r"^quality\s+(?P<x>144|240|360|480|720|1080|"
        r"1440|2160)\s+(?:kar\s+do|kar|karo|lagao)$",
        low) or re.match(
            r"^(?P<x>144p|240p|360p|480p|720p|1080p|"
            r"1440p|2160p|4k)\s+var\s+(?:thev|theva|"
            r"lagao)$", low)
    if _m11:
        _x11 = _m11.group("x")
        return _state_plan(
            "quality_set",
            _x11 if _x11.endswith(("p", "k")) else _x11 + "p",
            expect="quality")
    if re.match(r"^(?:उपशीर्षके|उपशीर्षक)\s+chalu\s+"
                r"(?:kar|karo)$", low):
        return _state_plan("subtitles_on",
                           expect="subtitles_on")
    if re.match(r"^(?:उपशीर्षके|उपशीर्षक)\s+band\s+"
                r"(?:kar|karo)$", low):
        return _state_plan("subtitles_off",
                           expect="subtitles_off")
    if re.match(r"^lyrics\s+(?:dakhva|dakhava|dikhao|"
                r"dikha\s+do)$", low) or re.match(
                    r"^bol\s+(?:dikhao|dakhva)$", low) or \
            re.match(r"^गाण्याचे\s+शब्द\s+dakhva$", low):
        return _state_plan("lyrics_show", expect="lyrics")
    _m11 = re.match(
        r"^(?:audio|dubbing)\s+(?P<x>[A-Za-z]+)\s+"
        r"(?:kar\s+do|kar|karo)$", raw)
    if _m11 and _m11.group("x").lower() not in (
            "on", "off", "band", "chalu", "track"):
        return _state_plan("audio_track",
                           _m11.group("x").lower(),
                           expect="audio track")
    _m11 = re.match(
        r"^(?P<dev>(?:[A-Z][A-Za-z]+\s+){0,2}"
        r"(?:TV|Speaker|Soundbar|Chromecast|Echo|"
        r"HomePod))\s+var\s+(?:chalao|chalav|lav|"
        r"lagao)$", raw)
    if _m11 and _m11.group("dev").lower() not in (
            "tv", "the tv"):
        return _state_plan("cast_to", _m11.group("dev"),
                           expect="casting")
    if re.match(r"^sleep\s+timer\s+(?:kadhun\s+tak|"
                r"kadhun|hata\s+do|hatao)$", low):
        return _state_plan("sleep_timer_off",
                           expect="sleep timer off")
    _m11 = re.match(
        r"^(?P<n>[0-9]+)\s+taasane\s+(?:band|stop)\s+"
        r"(?:kar|karo|kar\s+do)$", low)
    if _m11:
        if not 1 <= int(_m11.group("n")) <= 12:
            return None
        return _state_plan(
            "sleep_timer", str(int(_m11.group("n")) * 60),
            expect="sleep timer")
    _m11 = re.match(
        r"^(?P<n>[0-9]+)\s+(?:minute|minutes|min|mins)\s+"
        r"(?P<d>pudhe|mage|maghe)$", low) or re.match(
            r"^aadha\s+minute\s+(?P<d>pudhe|mage|maghe)$",
            low)
    if _m11:
        _secs11 = 30 if _m11.groupdict().get("n") is None \
            else int(_m11.group("n")) * 60
        if not 1 <= _secs11 <= 3600:
            return None
        return _state_plan(
            "seek_forward" if _m11.group("d") == "pudhe"
            else "seek_back", str(_secs11),
            expect="position")
    if re.match(r"^watch\s+later\s+(?:madhe\s+tak|"
                r"(?:me|mein)\s+(?:daal\s+do|daalo|"
                r"add\s+(?:kar\s+do|karo)))$", low):
        return _state_plan("watch_later_add",
                           expect="watch later")
    if re.match(r"^mini\s*player\s+"
                r"(?:kar\s+do|kar|karo|on\s+karo)$", low):
        return _state_plan("miniplayer_on",
                           expect="miniplayer")
    if re.match(r"^picture\s+in\s+picture\s+"
                r"(?:kar\s+do|kar|karo|on\s+karo)$", low):
        return _state_plan("pip_on", expect="pip")
    if re.match(r"^(?:he|ha|ye|yeh|is|iss)\s+"
                r"(?:gaana|gana|song|track)\s+like\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return _state_plan("like", expect="liked")
    _m11 = re.match(
        r"^play\s+(?P<q>.+?)\s+(?:featuring|feat\.?|"
        r"ft\.?)\s+(?P<a>.+)$", raw, re.IGNORECASE)
    if _m11:
        return _spotify_plan(
            "%s featuring %s" % (
                _m11.group("q").strip(" \"'"),
                _m11.group("a").strip(" \"'")))
    _m11 = re.match(
        r"^play\s+the\s+(?P<v>remix|cover|acoustic|live|"
        r"slowed|instrumental)\s+of\s+"
        r"(?P<q>.+?\s+by\s+.+)$", raw, re.IGNORECASE)
    if _m11:
        _t11, _a11 = _split_track(
            _m11.group("q").strip(" \"'"))
        return _spotify_plan(
            f"{_t11} {_m11.group('v')} version by {_a11}")
    _m11 = re.match(
        r"^(?P<q>.+?\s+by\s+.+?)\s+(?:aikav|aikva|"
        r"sunao|suna\s+do)$", raw, re.IGNORECASE)
    if _m11:
        return _spotify_plan(_m11.group("q").strip(" \"'"))

    # Media round 10 (crazy204): Devanagari subtitle/
    # shuffle states, queue-me daal, named download,
    # lyrics chhupa, quality-ko/pe, speed tez/dheere,
    # repeat ek-hi/saare, dubbed-audio language, Hindi
    # episode ordinals, sleep baad/ghanta/Devanagari,
    # song-called/version-of/instead-of identity, cast
    # pe/par and wahi-gaana replay.  Anchored only; a
    # bare title or unnamed identity stays unplanned.
    # Devanagari subtitle/shuffle nouns canonicalise to
    # subtitles/shuffle in the parser (crazy204), so the
    # roman chalu/band shapes below own those commands.
    if re.match(r"^pause\s+(?:karo|kar\s+do)$", low):
        return _state_plan("pause", expect="paused")
    _m10 = re.match(
        r"^queue\s+(?:me|mein)\s+(?P<q>.+?)\s+"
        r"(?:daal\s+do|daalo|add\s+kar\s+do)$",
        raw, re.IGNORECASE) or re.match(
        r"^(?P<q>.+?)(?:\s+ko)?\s+queue\s+(?:me|mein)\s+"
        r"(?:daal\s+do|daalo|add\s+kar\s+do)$",
        raw, re.IGNORECASE)
    if _m10:
        _q10 = _m10.group("q").strip(" \"'")
        if re.fullmatch(
                r"(?:ye|yeh|he|ha|is|iss|this|the)\s+"
                r"(?:gaana|gana|song|track|music|video|"
                r"episode)", _q10, re.IGNORECASE):
            return _state_plan("queue_add", expect="queue")
        if " by " in _q10.lower():
            return _state_plan("queue_add", _q10,
                               expect="queue")
        return None
    _m10 = re.match(
        r"^download\s+(?P<q>.+?\s+by\s+.+)$",
        raw, re.IGNORECASE) or re.match(
        r"^(?P<q>.+?\s+by\s+.+?)\s+download\s+"
        r"(?:karo|kar\s+do|kar)$", raw, re.IGNORECASE)
    if _m10 and not _m10.group("q").strip().lower() \
            .endswith("offline"):
        # "… offline download karo" / "download … for
        # offline" keep their round-8 identity without
        # the offline word in the item name.
        return _state_plan(
            "download", _m10.group("q").strip(" \"'"),
            expect="downloaded")
    if re.match(r"^lyrics\s+(?:chhupa\s+do|chhupao|"
                r"chhupa\s+karo)$", low):
        return _state_plan("lyrics_hide",
                           expect="lyrics hidden")
    _m10 = re.match(
        r"^quality\s+(?:ko\s+)?"
        r"(?P<x>144p|240p|360p|480p|720p|1080p|1440p|"
        r"2160p|4k)(?:\s+(?:pe|par))?\s+"
        r"(?:kar\s+do|karo|lagao)$", low)
    if _m10:
        return _state_plan("quality_set", _m10.group("x"),
                           expect="quality")
    if re.match(r"^(?:playback\s+)?speed\s+tez\s+"
                r"(?:kar\s+do|karo|kar)$", low):
        return _state_plan("speed_up", expect="speed")
    if re.match(r"^(?:playback\s+)?speed\s+"
                r"(?:dheere|dhire|slow)\s+"
                r"(?:kar\s+do|karo|kar)$", low):
        return _state_plan("speed_down", expect="speed")
    if re.match(r"^(?:ek\s+hi\s+gaana\s+repeat|"
                r"repeat\s+ek\s+hi\s+gaana|"
                r"ek\s+gaana\s+repeat)\s+"
                r"(?:kar\s+do|karo|kar)$", low):
        return _state_plan("loop_one", expect="repeat one")
    if re.match(r"^(?:saare\s+gaane\s+repeat|"
                r"repeat\s+saare(?:\s+gaane)?)\s+"
                r"(?:kar\s+do|karo|kar)$", low):
        return _state_plan("loop_all", expect="repeat all")
    _m10 = re.match(
        r"^dubbed\s+audio\s+(?P<x>[A-Za-z]+)\s+"
        r"(?:kar\s+do|karo|kar)$", raw) or re.match(
        r"^audio\s+dubbed\s+(?P<x>[A-Za-z]+)\s+"
        r"(?:me|mein)\s+(?:kar\s+do|karo|kar)$", raw) or \
        re.match(
            r"^dubbed\s+(?P<x>[A-Za-z]+)\s+(?:me|mein)\s+"
            r"(?:kar\s+do|karo|kar)$", raw)
    if _m10:
        return _state_plan("audio_track", _m10.group("x"),
                           expect="audio track")
    if re.match(r"^(?:subtitles?|captions?)\s+angrezi\s+"
                r"(?:me|mein|madhe)\s+"
                r"(?:kar\s+do|karo|lagao)$", low):
        return _state_plan("subtitles_language", "English",
                           expect="subtitles")
    _ord10 = {"pehla": 1, "pehli": 1, "pehle": 1,
              "dusra": 2, "dusri": 2, "dusre": 2,
              "teesra": 3, "teesri": 3, "tisra": 3,
              "chautha": 4, "chauthi": 4,
              "paanchva": 5, "panchva": 5,
              "chhatha": 6, "saatva": 7, "aathva": 8,
              "nauva": 9, "dasva": 10}
    _ord10_re = "|".join(sorted(_ord10, key=len,
                                reverse=True))
    _m10 = re.match(
        r"^season\s+(?P<s>[0-9]{1,2})\s+ka\s+"
        rf"(?P<e>{_ord10_re})\s+episode\s+"
        r"(?:chalao|lagao|lav|karo)$", low) or re.match(
        rf"^(?P<s>{_ord10_re})\s+season\s+ka\s+"
        rf"(?P<e>{_ord10_re})\s+episode\s+"
        r"(?:chalao|lagao|lav|karo)$", low) or re.match(
        rf"^season\s+(?P<s>{_ord10_re})\s+episode\s+"
        rf"(?P<e>{_ord10_re})\s+"
        r"(?:chalao|lagao|lav|karo)$", low)
    if _m10:
        _s10 = _m10.group("s")
        _s10 = int(_s10) if _s10.isdigit() else _ord10[_s10]
        return _state_plan(
            "episode_to",
            "S%02dE%02d" % (_s10, _ord10[_m10.group("e")]),
            expect="episode")
    _m10 = re.match(
        rf"^(?P<e>{_ord10_re})\s+episode\s+"
        r"(?:chalao|lagao|lav|karo)$", low)
    if _m10:
        return _state_plan(
            "episode_to", "E%02d" % _ord10[_m10.group("e")],
            expect="episode")
    _m10 = re.match(
        r"^(?P<n>[0-9]+)\s+(?:min|mins|minutes?)\s+baad\s+"
        r"(?:(?:gaana|song|music|video)\s+)?"
        r"(?:band|stop)\s+(?:kar\s+do|karo|kar)$", low)
    if _m10:
        if not 1 <= int(_m10.group("n")) <= 720:
            return None
        return _state_plan("sleep_timer", _m10.group("n"),
                           expect="sleep timer")
    if re.match(r"^aadha\s+ghanta\s+baad\s+"
                r"(?:band|stop)\s+(?:kar\s+do|karo|kar)$",
                low):
        return _state_plan("sleep_timer", "30",
                           expect="sleep timer")
    _m10 = re.match(
        r"^(?P<n>ek|do|teen|char|paanch)\s+"
        r"(?:ghante|ghanta|ghanton)\s+baad\s+"
        r"(?:band|stop)\s+(?:kar\s+do|karo|kar)$", low)
    if _m10:
        _hrs10 = {"ek": 1, "do": 2, "teen": 3, "char": 4,
                  "paanch": 5}[_m10.group("n")]
        return _state_plan("sleep_timer", str(_hrs10 * 60),
                           expect="sleep timer")
    # Word-number / canonicalised Devanagari sleep:
    # "tees minute baad band kar do" (तीस मिनिट बाद…)
    # and "30 minitaanni band karo" (30 मिनिटांनी…) are
    # the same sleep timer as their digit spellings.
    _word10 = {"das": 10, "bees": 20,
               "tees": 30, "chaalees": 40, "pachaas": 50,
               "saath": 60}
    _m10 = re.match(
        r"^(?P<n>" + "|".join(_word10) + r")\s+"
        r"(?:min|mins|minutes?)\s+baad\s+"
        r"(?:band|stop)\s+(?:kar\s+do|karo|kar)$", low) or \
        re.match(
            r"^(?P<n>[0-9]+)\s+"
            r"(?:minitaanni|minitant|minitaat)\s+"
            r"(?:(?:gaana|song|video)\s+)?"
            r"(?:band|stop)\s+(?:kar\s+do|karo|kar)$", low)
    if _m10:
        _n10 = _word10.get(_m10.group("n")) or int(
            _m10.group("n"))
        if not 1 <= _n10 <= 720:
            return None
        return _state_plan("sleep_timer", str(_n10),
                           expect="sleep timer")
    _m10 = re.match(
        r"^play\s+the\s+song\s+(?:called\s+)?"
        r"(?P<q>.+?\s+by\s+.+)$", raw, re.IGNORECASE) or \
        re.match(
            r"^gaana\s+(?P<q>.+?\s+by\s+.+?)\s+"
            r"(?:baja\s+do|bajao|chalao|lagao)$",
            raw, re.IGNORECASE)
    if _m10:
        return _spotify_plan(_m10.group("q").strip(" \"'"))
    _m10 = re.match(
        r"^(?P<q>[A-Z][A-Za-z0-9'&-]*(?:\s+[A-Z]"
        r"[A-Za-z0-9'&-]*)*)\s+wala\s+gaana\s+"
        r"(?:baja\s+do|bajao|chalao|lagao)$", raw)
    if _m10:
        return _spotify_plan(_m10.group("q").strip(" \"'"))
    _m10 = re.match(
        r"^play\s+the\s+(?P<v>acoustic|live|slowed|"
        r"remix|sped\s+up|instrumental)\s+version\s+of\s+"
        r"(?P<q>.+?\s+by\s+.+)$", raw, re.IGNORECASE)
    if _m10:
        _title10, _artist10 = _split_track(
            _m10.group("q").strip(" \"'"))
        return _spotify_plan(
            f"{_title10} {_m10.group('v')} version "
            f"by {_artist10}")
    _m10 = re.match(
        r"^play\s+(?P<q>.+?\s+by\s+.+?)\s+instead\s+of\s+"
        r".+?\s+by\s+.+$", raw, re.IGNORECASE)
    if _m10:
        return _spotify_plan(_m10.group("q").strip(" \"'"))
    _m10 = re.match(
        r"^(?P<q>.+?\s+by\s+.+?)(?:\s+ko)?\s+"
        r"(?P<dev>(?:[A-Z][A-Za-z]+\s+){1,2}"
        r"(?:Speaker|TV|Soundbar|Chromecast|Echo|"
        r"HomePod|Headphones))\s+(?:pe|par)\s+"
        r"(?:chalao|bajao|lagao)$", raw)
    if _m10:
        _plan10 = _spotify_plan(
            _m10.group("q").strip(" \"'"))
        return DesktopPlan(
            _plan10.routine, _plan10.toggle,
            list(_plan10.steps) + [_media_step(
                "cast_to", text=_m10.group("dev"),
                expect="casting")],
            {**_plan10.args, "cast_to": _m10.group("dev")})
    if re.match(r"^(?:wahi|yehi|yeh\s+hi)\s+"
                r"(?:gaana|gana|song|track)\s+"
                r"(?:phir(?:\s+se)?|dobara|dubara)\s+"
                r"(?:baja\s+do|bajao|chalao|lagao)$", low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_back", text="3600",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart"})

    # Media round 9 (crazy186): Marathi thambav, queue/
    # playlist/library madhe tak, shuffle lav, lyrics
    # lapav, captions chalu (a state, never a language),
    # subtitle X lav, sleep nantar/taas/kadh, speed ardhi,
    # seek pudhe/mage, named pause/episode-next, Hindi
    # ordinals, play-on-device var chalav, cast band on a
    # named device and premiere athvan.  Anchored only;
    # an unnamed device/playlist/other stays unplanned.
    _this9 = r"(?:he|ha|ye|yeh|is|iss|this|the)"
    _obj9 = r"(?:gaana|gana|song|track|music|video|episode)"
    if re.match(rf"^{_obj9}\s+(?:thambav|thambva)$", low):
        return _state_plan("pause", expect="paused")
    _m9 = re.match(
        r"^queue\s+madhe\s+(?P<q>.+?)\s+tak$",
        raw, re.IGNORECASE) or re.match(
        r"^(?P<q>.+?)\s+queue\s+madhe\s+tak$",
        raw, re.IGNORECASE)
    if _m9:
        _q9 = _m9.group("q").strip(" \"'")
        if re.fullmatch(rf"{_this9}\s+{_obj9}", _q9,
                        re.IGNORECASE):
            return _state_plan("queue_add", expect="queue")
        return _state_plan("queue_add", _q9,
                           expect="queue")
    _m9 = re.match(
        rf"^{_this9}\s+{_obj9}\s+(?P<x>.+?)\s+playlist\s+"
        r"madhe\s+tak$", raw, re.IGNORECASE) or re.match(
        rf"^(?P<x>.+?)\s+playlist\s+madhe\s+{_this9}\s+"
        rf"{_obj9}\s+tak$", raw, re.IGNORECASE)
    if _m9:
        return _state_plan(
            "playlist_add",
            _m9.group("x").strip(" \"'") + "|",
            expect="playlist")
    if re.match(rf"^{_this9}\s+{_obj9}\s+save\s+"
                r"(?:kar|karo|kar\s+do)$", low) or re.match(
            rf"^library\s+madhe\s+{_this9}\s+{_obj9}\s+tak$",
            low):
        return _state_plan("save_library",
                           expect="library")
    _m9 = re.match(
        rf"^(like|dislike)\s+(?:kadh|kadha)\s+{_this9}\s+"
        rf"{_obj9}$", low)
    if _m9:
        _act9 = "unlike" if _m9.group(1) == "like" \
            else "undislike"
        return _state_plan(_act9, expect=_act9 + "d")
    if re.match(r"^shuffle\s+(?:lav|lagao)$", low):
        return _state_plan("shuffle_on",
                           expect="shuffle on")
    if re.match(r"^lyrics\s+(?:lapav|lapva|band\s+"
                r"(?:kar|karo))$", low):
        return _state_plan("lyrics_hide",
                           expect="lyrics hidden")
    if re.match(r"^(?:subtitles?|captions?)\s+chalu\s+"
                r"(?:kar|karo|kar\s+do)$", low):
        return _state_plan("subtitles_on",
                           expect="subtitles_on")
    _m9 = re.match(
        r"^(?:subtitles?|captions?)\s+(?P<x>[A-Za-z]+)\s+"
        r"(?:lav|lagao)$", raw)
    if _m9 and _m9.group("x").lower() not in (
            "on", "off", "band", "chalu"):
        return _state_plan("subtitles_language",
                           _m9.group("x"),
                           expect="subtitles")
    _m9 = re.match(
        r"^(?P<n>[0-9]+)\s+(?:min|mins|minutes?)\s+nantar\s+"
        rf"(?:{_obj9}\s+)?(?:band|stop)\s+"
        r"(?:kar|karo|kar\s+do)$", low)
    if _m9:
        if not 1 <= int(_m9.group("n")) <= 720:
            return None
        return _state_plan("sleep_timer", _m9.group("n"),
                           expect="sleep timer")
    _taas9 = {"ek": 1, "don": 2, "teen": 3, "char": 4,
              "paach": 5, "saha": 6}
    _m9 = re.match(
        r"^(?P<n>ek|don|teen|char|paach|saha|[0-9]+)\s+"
        r"(?:taas|tas|hours?)\s+(?:madhe|nantar)\s+"
        rf"(?:{_obj9}\s+)?(?:band|stop)\s+"
        r"(?:kar|karo|kar\s+do)$", low)
    if _m9:
        _hrs9 = _taas9.get(_m9.group("n")) or int(
            _m9.group("n"))
        if not 1 <= _hrs9 <= 12:
            return None
        return _state_plan("sleep_timer", str(_hrs9 * 60),
                           expect="sleep timer")
    if re.match(r"^sleep\s+timer\s+(?:kadh|kadha)$", low):
        return _state_plan("sleep_timer_off",
                           expect="sleep timer off")
    if re.match(r"^speed\s+(?:ardhi|ardha|aadhi)\s+"
                r"(?:kar|karo)$", low):
        return _state_plan("set_speed", "0.5",
                           expect="speed 0.5x")
    _m9 = re.match(
        r"^(?P<n>[0-9]+)\s+(?P<u>seconds?|secs?|minutes?|"
        r"mins?)\s+(?P<d>pudhe|mage|maghe)\s+"
        r"(?:ja|ghe|kar|karo)$", low) or re.match(
        r"^(?P<d>pudhe|mage|maghe)\s+(?P<n>[0-9]+)\s+"
        r"(?P<u>seconds?|secs?|minutes?|mins?)\s+"
        r"(?:ja|ghe|kar|karo)$", low)
    if _m9:
        _secs9 = int(_m9.group("n")) * (
            60 if _m9.group("u").startswith("min") else 1)
        if not 1 <= _secs9 <= 3600:
            return None
        return _state_plan(
            "seek_forward" if _m9.group("d") == "pudhe"
            else "seek_back", str(_secs9),
            expect="position")
    _m9 = re.match(
        r"^(?P<q>[A-Z][A-Za-z0-9'&-]*(?:\s+[A-Z]"
        r"[A-Za-z0-9'&-]*)*)\s+pause\s+(?:kar|karo)$",
        raw) or re.match(
        r"^pause\s+(?P<q>[A-Z][A-Za-z0-9'&-]*(?:\s+[A-Z]"
        r"[A-Za-z0-9'&-]*)*)$", raw)
    if _m9 and _m9.group("q").lower() not in (
            "the", "this", "it"):
        return _state_plan(
            "pause", _m9.group("q").strip(" \"'"),
            expect="paused")
    _m9 = re.match(
        r"^(?P<q>.+?)\s+cha\s+(?:pudhcha|agla|next)\s+"
        r"episode\s+(?:lav|lagao|chalao)$",
        raw, re.IGNORECASE)
    if _m9:
        return _state_plan(
            "episode_next", _m9.group("q").strip(" \"'"),
            expect="episode")
    _ord9 = {"ek": 1, "don": 2, "do": 2, "teen": 3,
             "char": 4, "chaar": 4, "paach": 5,
             "paanch": 5, "saha": 6, "chhe": 6,
             "saat": 7, "aath": 8, "nau": 9, "dah": 10,
             "das": 10}
    _m9 = re.match(
        r"^season\s+(?P<s>" + "|".join(_ord9) + r")\s+"
        r"episode\s+(?P<e>" + "|".join(_ord9) + r")\s+"
        r"(?:lav|lagao|chalao|karo)$", low)
    if _m9:
        return _state_plan(
            "episode_to",
            "S%02dE%02d" % (_ord9[_m9.group("s")],
                            _ord9[_m9.group("e")]),
            expect="episode")
    _m9 = re.match(
        r"^(?P<body>.+\s+by\s+.+)\s+var\s+"
        r"(?:chalav|chalao|lav|lagao)$", raw)
    if _m9:
        # Artist and device are both capitalised phrases;
        # the device is the trailing room/device phrase
        # (two words, three for Living/Dining Room), so
        # the artist never loses its last word to it.
        _words9 = _m9.group("body").split()
        _dev_words9 = 0
        if len(_words9) >= 5 and _words9[-1] in (
                "TV", "Speaker", "Soundbar",
                "Chromecast", "Echo", "HomePod"):
            _dev_words9 = 3 if len(_words9) >= 6 and \
                _words9[-3] in ("Living", "Dining",
                                "Drawing", "Guest",
                                "Master") else 2
        if _dev_words9:
            _dev9 = " ".join(_words9[-_dev_words9:])
            _q9 = " ".join(_words9[:-_dev_words9])
            if " by " in _q9:
                _plan9 = _spotify_plan(_q9.strip(" \"'"))
                return DesktopPlan(
                    _plan9.routine, _plan9.toggle,
                    list(_plan9.steps) + [_media_step(
                        "cast_to", text=_dev9,
                        expect="casting")],
                    {**_plan9.args, "cast_to": _dev9})
    _m9 = re.match(
        r"^(?P<dev>.+?)\s+var\s+cast\s+band\s+"
        r"(?:kar|karo|kar\s+do)$", raw, re.IGNORECASE)
    if _m9:
        if _m9.group("dev").strip().lower() in (
                "tv", "the tv"):
            return None  # which TV? needs choice
        return _state_plan("cast_stop",
                           expect="casting stopped")
    _m9 = re.match(
        r"^(?P<q>.+?)\s+premiere\s+chi\s+athvan\s+"
        r"(?:kar|karo|lav|lagao)$", raw, re.IGNORECASE) or \
        re.match(
            r"^premiere\s+chi\s+athvan\s+(?:kar|karo|lav|"
            r"lagao)\s+(?P<q>.+)$", raw, re.IGNORECASE)
    if _m9:
        return _state_plan(
            "premiere_notify",
            _m9.group("q").strip(" \"'"),
            expect="premiere_notify")

    # Media round 8 (crazy168): Marathi/Hinglish replay,
    # cast/airplay, named offline download, lyrics/subtitle
    # language, madhe sleep timer, repeat ekda/sagla, queue
    # madhun/rikama/next-in-queue, Marathi ordinals, bare
    # resume/like/dislike and stream verb.  Anchored only;
    # conditional/reported/past/unnamed-other stay inert.
    if re.match(r"^(?:parat|survatipasun)\s+"
                r"(?:chalao|lagao|bajao)$", low) or re.match(
            r"^(?:gaana|gana|song|music|track|video)\s+"
            r"(?:parat\s+(?:chalao|lagao|bajao)|"
            r"survatipasun\s+(?:chalao|lagao)|"
            r"restart\s+(?:kar|karo|kar\s+do))$", low) or \
            re.match(r"^restart\s+(?:kar|karo)\s+"
                     r"(?:video|gaana|song|track|episode)$",
                     low):
        return DesktopPlan(
            "media_control", "system_control",
            [_media_step("seek_back", text="3600",
                         expect="position"),
             _media_step("play", expect="playing")],
            {"action": "restart"})
    # Bare "resume karo" is JARVIS resume, never media
    # play; a named song/media object keeps transport.
    if re.match(r"^(?:ye|yeh|he|ha|is|iss)\s+"
                r"(?:gaana|gana|song|track|video)\s+"
                r"(?:lagao|chalao|bajao)$", low):
        return _state_plan("play", expect="playing")
    _m8 = re.match(r"^stream\s+(?P<q>.+?\s+by\s+.+)$",
                   raw, re.IGNORECASE)
    if _m8:
        return _spotify_plan(_m8.group("q").strip(" \"'"))
    _m8 = re.match(r"^airplay\s+to\s+(?P<x>.+)$", raw,
                   re.IGNORECASE) or re.match(
        r"^(?P<x>.+?)\s+var\s+cast\s+(?:kar|karo|kar\s+do)$",
        raw, re.IGNORECASE)
    if _m8:
        _name = _m8.group("x").strip(" \"'")
        if _name.lower() not in ("tv", "the tv"):
            return _state_plan("cast_to", _name,
                               expect="casting")
        return None  # which TV? needs choice
    _m8 = re.match(
        r"^download\s+(?P<q>.+?\s+by\s+.+?)\s+for\s+"
        r"offline(?:\s+listening)?$", raw, re.IGNORECASE) or \
        re.match(r"^(?P<q>.+?\s+by\s+.+?)\s+offline\s+"
                 r"download\s+(?:karo|kar\s+do|kar)$", raw,
                 re.IGNORECASE)
    if _m8:
        return _state_plan(
            "download", _m8.group("q").strip(" \"'"),
            expect="downloaded")
    if re.match(r"^download\s+(?:this|the)\s+"
                r"(?:song|track|gaana|podcast|episode)\s+"
                r"for\s+offline(?:\s+listening)?$", low):
        return _state_plan("download", expect="downloaded")
    _m8 = re.match(
        r"^lyrics\s+(?P<x>[A-Za-z]+(?:\s+[A-Za-z]+)?)\s+"
        r"(?:me|mein|madhe)\s+(?:dikhao|dikha\s+do)$",
        raw) or re.match(
        r"^(?:show|open)\s+(?:the\s+)?lyrics\s+in\s+"
        r"(?P<x>[A-Za-z]+(?:\s+[A-Za-z]+)?)$", raw)
    if _m8:
        return _state_plan(
            "lyrics_show",
            " ".join(_m8.group("x").split()),
            expect="lyrics")
    _m8 = re.match(
        r"^(?:subtitles?|captions?)\s+"
        r"(?P<x>[A-Za-z]+(?:\s+[A-Za-z]+)?)\s+"
        r"(?:me|mein|madhe)\s+(?:karo|kar\s+do|lagao)$",
        raw) or re.match(
        r"^(?P<x>[A-Za-z]+)\s+(?:subtitles?|captions?)\s+"
        r"madhe\s+(?:lav|lagao)$", raw) or re.match(
        r"^(?:subtitles?|captions?)\s+"
        r"(?P<x>[A-Za-z]+)\s+madhe\s+(?:lav|lagao)$", raw)
    if _m8 and _m8.group("x").lower() not in (
            "on", "off", "band"):
        return _state_plan(
            "subtitles_language",
            " ".join(_m8.group("x").split()),
            expect="subtitles")
    _m8 = re.match(
        r"^(?P<n>[0-9]+)\s+(?:min|mins|minutes?)\s+madhe\s+"
        r"(?:(?:gaana|song|music|video)\s+)?"
        r"(?:band|stop)\s+(?:kar|karo|kar\s+do)$", low)
    if _m8:
        if not 1 <= int(_m8.group("n")) <= 720:
            return None
        return _state_plan("sleep_timer", _m8.group("n"),
                           expect="sleep timer")
    if re.match(r"^repeat\s+ekda(?:\s+karo)?$", low):
        return _state_plan("loop_one", expect="repeat one")
    if re.match(r"^repeat\s+(?:sagla|sagle|sagla\s+kahi)"
                r"(?:\s+karo)?$", low):
        return _state_plan("loop_all", expect="repeat all")
    _m8 = re.match(
        r"^queue\s+madhun\s+(?P<q>.+?)\s+"
        r"(?:kadh|kadha|hatao|nikalo)$", raw, re.IGNORECASE)
    if _m8:
        return _state_plan(
            "queue_remove", _m8.group("q").strip(" \"'"),
            expect="queue")
    if re.match(r"^queue\s+rikama\s+(?:kar|karo)$", low):
        return _state_plan("queue_clear", expect="queue")
    _m8 = re.match(
        r"^play\s+next\s+in\s+(?:the\s+)?queue\s+"
        r"(?P<q>.+)$", raw, re.IGNORECASE)
    if _m8:
        return _state_plan(
            "queue_next", _m8.group("q").strip(" \"'"),
            expect="up next")
    _ord8 = {"pahila": 1, "pahili": 1, "dusra": 2,
             "dusri": 2, "tisra": 3, "tisri": 3,
             "choutha": 4, "chouthi": 4, "pachva": 5,
             "pachvi": 5, "sahava": 6, "satva": 7,
             "athva": 8, "navva": 9, "dahava": 10}
    _m8 = re.match(
        r"^(?P<s>" + "|".join(_ord8) + r")\s+season\s+"
        r"(?P<e>" + "|".join(_ord8) + r")\s+episode\s+"
        r"(?:lav|lagao|chalao|karo)$", low)
    if _m8:
        return _state_plan(
            "episode_to",
            "S%02dE%02d" % (_ord8[_m8.group("s")],
                            _ord8[_m8.group("e")]),
            expect="episode")
    if re.match(r"^speed\s+duppat\s+(?:kar|karo)$", low):
        return _state_plan("set_speed", "2",
                           expect="speed 2x")
    # Bare "like karo" stays ambiguous (crazy82 pin);
    # the current item must be named.
    if re.match(r"^(?:like|dislike)\s+(?:kar|karo|kar\s+do)"
                r"\s+(?:he|ha|ye|yeh|is|iss)\s+"
                r"(?:gaana|gana|song|track)$", low):
        _act = low.split()[0]
        return _state_plan(_act, expect=_act + "d")

    # Media round 7 (crazy148): undislike / named dislike,
    # bare watch-later, quality-first, dubbed audio,
    # episode-only and SxxExx-show shapes, part identity,
    # queue move up/down, named premiere/resume, named
    # playlist-add, explicit-song and Devanagari/Marathi
    # title play.  Anchored only; an unnamed identity
    # stays unplanned rather than guessing.
    if re.match(r"^(?:undislike\s+(?:this|the)\s+"
                r"(?:song|track|gaana|video)|remove\s+"
                r"dislike\s+from\s+(?:this|the)\s+"
                r"(?:song|track|gaana))$", low):
        return _state_plan("undislike",
                           expect="not disliked")
    _m7 = re.match(
        r"^dislike\s+(?P<q>.+?\s+by\s+.+)$", raw,
        re.IGNORECASE)
    if _m7:
        return _state_plan(
            "dislike", _m7.group("q").strip(" \"'"),
            expect="disliked")
    if re.match(r"^add\s+(?:this\s+|it\s+)?to\s+"
                r"watch\s+later$", low):
        return _state_plan("watch_later_add",
                           expect="watch later")
    if re.match(r"^remove\s+(?:this\s+|it\s+)?from\s+"
                r"watch\s+later$", low):
        return _state_plan("watch_later_remove",
                           expect="watch later")
    _m7 = re.match(
        r"^(?P<x>144p|240p|360p|480p|720p|1080p|1440p|"
        r"2160p|4k)\s+quality\s+(?:lagao|karo|kar\s+do)$",
        low)
    if _m7:
        return _state_plan("quality_set", _m7.group("x"),
                           expect="quality")
    _m7 = re.match(
        r"^(?:set\s+)?audio\s+(?:track\s+)?(?:to\s+)"
        r"(?P<x>[A-Za-z]+(?:\s+[A-Za-z]+)?)$", raw)
    if _m7 and _m7.group("x").lower() not in (
            "on", "off", "up", "down"):
        return _state_plan(
            "audio_track",
            " ".join(_m7.group("x").split()),
            expect="audio track")
    _m7 = re.match(
        r"^(?:play\s+)?episode\s+(?P<e>[0-9]{1,3})\s+of\s+"
        r"(?P<show>.+)$", raw, re.IGNORECASE) or re.match(
        r"^(?:play\s+)?(?P<show>.+?)\s+episode\s+"
        r"(?P<e>[0-9]{1,3})(?:\s+(?:chalao|lagao|karo))?$",
        raw, re.IGNORECASE)
    if _m7 and int(_m7.group("e")) >= 1:
        _show = _m7.group("show").strip(" \"'")
        # A season named in the show slot is the
        # season+episode shape below, never episode-only
        # with a show called "season 2" (crazy108/130).
        if _show.lower() not in ("season", "the", "this") \
                and not re.search(
                    r"\bseason\s*[0-9]+\b", _show,
                    re.IGNORECASE) \
                and not _show.lower().startswith(
                    ("go to ", "play ")):
            return _state_plan(
                "episode_to",
                "E%02d|%s" % (int(_m7.group("e")), _show),
                expect="episode")
    _m7 = re.match(
        r"^play\s+s(?P<s>[0-9]{1,2})e(?P<e>[0-9]{1,3})\s+"
        r"(?P<show>.+)$", raw, re.IGNORECASE) or re.match(
        r"^(?P<show>.+?)\s+s(?P<s>[0-9]{1,2})e(?P<e>[0-9]{1,3})"
        r"\s+(?:chalao|lagao|karo)$", raw, re.IGNORECASE)
    if _m7:
        return _state_plan(
            "episode_to",
            "S%02dE%02d|%s" % (
                int(_m7.group("s")), int(_m7.group("e")),
                _m7.group("show").strip(" \"'")),
            expect="episode")
    _m7 = re.match(
        r"^play\s+part\s+(?P<n>[0-9]{1,2})\s+of\s+"
        r"(?P<q>.+)$", raw, re.IGNORECASE)
    if _m7 and int(_m7.group("n")) >= 1:
        return _spotify_plan(
            "%s part %s" % (
                _m7.group("q").strip(" \"'"),
                _m7.group("n")))
    _m7 = re.match(
        r"^move\s+(?P<q>.+?)\s+(?P<d>up|down)\s+in\s+"
        r"(?:the\s+)?queue$", raw, re.IGNORECASE)
    if _m7:
        return _state_plan(
            "queue_move_" + _m7.group("d").lower(),
            _m7.group("q").strip(" \"'"),
            expect="queue order")
    _m7 = re.match(
        r"^queue\s+se\s+(?P<q>.+?)\s+(?:hatao|nikalo)$",
        raw, re.IGNORECASE)
    if _m7 and not re.fullmatch(
            r"(?:this|the|ye|yeh|is|iss)\s+"
            r"(?:gaana|gana|song|track|music|video|episode)",
            _m7.group("q").strip(), re.IGNORECASE):
        return _state_plan(
            "queue_remove", _m7.group("q").strip(" \"'"),
            expect="queue")
    _m7 = re.match(
        r"^add\s+(?P<q>.+?\s+by\s+.+?)\s+to\s+"
        r"(?:the\s+)?playlist\s+(?P<x>.+)$", raw,
        re.IGNORECASE)
    if _m7:
        return _state_plan(
            "playlist_add",
            _m7.group("x").strip(" \"'") + "|"
            + _m7.group("q").strip(" \"'"),
            expect="playlist")
    _m7 = re.match(
        r"^notify\s+me\s+when\s+(?P<q>.+?)\s+premieres?$",
        raw, re.IGNORECASE) or re.match(
        r"^set\s+(?:a\s+)?reminder\s+for\s+(?P<q>.+?)\s+"
        r"premiere$", raw, re.IGNORECASE) or re.match(
        r"^premiere\s+reminder\s+lagao\s+(?P<q>.+?)\s+"
        r"ke\s+liye$", raw, re.IGNORECASE) or re.match(
        r"^(?P<q>.+?)\s+premiere\s+reminder\s+lagao$",
        raw, re.IGNORECASE)
    if _m7:
        return _state_plan(
            "premiere_notify",
            _m7.group("q").strip(" \"'"),
            expect="premiere_notify")
    _m7 = re.match(
        r"^(?:resume|continue)\s+(?P<q>.+?)\s+where\s+i\s+"
        r"left\s+off$", raw, re.IGNORECASE) or re.match(
        r"^continue\s+watching\s+(?P<q>.+)$", raw,
        re.IGNORECASE)
    if _m7:
        return _state_plan(
            "resume_position",
            _m7.group("q").strip(" \"'"),
            expect="resume_position")
    _m7 = re.match(
        r"^(?P<q>.+?)\s+(?:gaana|gana)\s+"
        r"(?:chalao|bajao|lagao)$", raw, re.IGNORECASE)
    if _m7 and _m7.group("q").strip().lower() not in (
            "agla", "pichla", "next", "previous", "ye",
            "yeh", "is", "iss", "the", "this",
            "pehle wala", "pehli wali", "agla wala",
            "agli wali", "baad wala", "baad wali",
            "pichla wala", "pichli wali", "pichle wale") and not \
            re.search(
                r"^(?:spotify|music|youtube)\s+"
                r"(?:par|pe|mein|me|on|in)\b"
                r"|\b(?:agla|pichla|next|previous)$",
                _m7.group("q").strip().lower()):
        return _spotify_plan(_m7.group("q").strip(" \"'"))
    _m7 = re.match(
        r"^(?P<q>.+?)\s+(?:chalao|bajao|lagao|vajav)$",
        raw, re.IGNORECASE)
    if _m7:
        _q7 = _m7.group("q").strip(" \"'")
        # Marathi vajav names playing a song; a bare title
        # + chalao/lagao (any script) stays ambiguous with
        # an app/recording and unplanned here (crazy108).
        if low.endswith(" vajav") and \
                _q7.lower() not in (
                    "spotify", "youtube", "gaana", "gana",
                    "song", "music", "video"):
            return _spotify_plan(_q7)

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
    if re.match(r"^(?:play\s+)?(?:next|agla|pudhcha)\s+episode"
                r"(?:\s+(?:chalao|lagao|karo))?$", low):
        return _state_plan("episode_next", expect="episode")
    if re.match(r"^(?:play\s+)?(?:previous|prev|pichla|magcha)\s+"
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
             r"(?:karo|kar|kara|kar\s+do|kara\s+do)?$",
             "resume_position"),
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
        _name = re.sub(r"^(?:called|named)\s+", "", _name,
                       flags=re.IGNORECASE).strip(" \"'")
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
        or re.match(rf"^(?:playback\s+)?speed\s+{_rate}\s+"
                    rf"(?:kar|karo|kar\s+do)$", low)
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
            r"^(?:mute\s+(?:hatao|hata\s+do|kadh|kadha|"
            r"band\s+karo|"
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
    # Tak-set and mute removal (crazy258): "awaz 40 tak
    # kar do" / "volume 40 tak rakho" set that level,
    # "mute kadhun tak" / "unmute kar do awaz" unmute.
    _tak13 = re.match(
        r"^(?:volume|awaaz|awaz)\s+(?P<n>" + _NUM + r")\s+"
        r"tak\s+(?:kar\s+do|kar|karo|rakho|thev|badhao|"
        r"badao)$", low)
    if _tak13:
        _n13 = _num_value(_tak13.group("n"))
        if not 0 <= _n13 <= 100:
            return None
        return plan("set", str(_n13))
    if re.match(r"^mute\s+(?:kadhun\s+tak|kadh|hata\s+do|"
                r"hatao)$", low) or re.match(
            r"^unmute\s+(?:kar\s+do|karo|kar)\s+"
            r"(?:volume|awaaz|awaz|sound)$", low):
        return plan("unmute")
    # Mute-first order and full/half/ekdum levels
    # (crazy240): "mute kar do awaz", "awaz purna kar",
    # "volume ardha kar do", "volume ekdum kam kar do".
    if re.match(r"^mute\s+(?:kar\s+do\s+|karo\s+|kar\s+)?"
                r"(?:volume|awaaz|awaz|sound)$", low):
        return plan("mute")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:purna|pura|poora|full)\s+"
                r"(?:kar\s+do|kar|karo|thev|theva)$", low):
        return plan("set", "100")
    if re.match(r"^(?:volume|awaaz|awaz)\s+ekdum\s+"
                r"(?:kam|kum|dhire|dheere)\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return plan("down", "10")
    # Half / a-little variants: "volume aadha kar do" is set
    # 50, "awaaz thodi kam karo" is a small step down.
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:aadha|aadhi|ardha|ardhi|half)"
                r"(?:\s+kar\s+do|\s+karo|\s+kar|"
                r"\s+rakho|\s+thev|\s+theva)?$", low) or re.match(
            r"^(?:aadha|aadhi|ardha|ardhi)\s+"
            r"(?:volume|awaaz|awaz)"
            r"(?:\s+kar\s+do|\s+karo|\s+kar)?$", low):
        return plan("set", "50")
    _little = re.match(
        r"^(?:volume|awaaz|awaz)\s+"
        r"(?:thodi|thoda|zara|thora|ekdam|khup|bahut|slightly|"
        r"a\s+little)\s+"
        r"(?P<d>kam|kum|dhire|dheere|ghatao|badhao|badao|"
        r"tez|vadva|vadhav|zyada|jast)"
        r"(?:\s+karo|\s+kara|\s+kar\s+do|\s+kar)?$", low) or re.match(
        r"^(?:thodi|thoda|zara)\s+(?:volume|awaaz|awaz)\s+"
        r"(?P<d>kam|kum|badhao|badao)"
        r"(?:\s+karo|\s+kara|\s+kar\s+do)?$", low)
    if _little:
        return plan("down" if _little.group("d") in (
            "kam", "kum", "dhire", "dheere", "ghatao")
            else "up", "10")
    # Trailing thoda (crazy296): Devanagari "awaaz
    # badhao thoda" / "awaaz kam kar thoda" is the same
    # small step with the amount word last.
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:badhao|badao|vadhav)\s+thoda$", low):
        return plan("up", "10")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:kam|kum)\s+(?:kar|karo)\s+thoda$",
                low):
        return plan("down", "10")
    # Loud/soft paraphrases (crazy223): "awaaz jor se kar
    # do" steps up, "awaaz halki kar do" steps down.
    if re.match(r"^(?:volume|awaaz|awaz|sound)\s+"
                r"(?:jor\s+se|tez|uncha|unchi)\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return plan("up", "10")
    if re.match(r"^(?:volume|awaaz|awaz|sound)\s+"
                r"(?:halki|halka|dhimi|dhima|slow)\s+"
                r"(?:kar\s+do|kar|karo)$", low):
        return plan("down", "10")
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
                r"\s+dabav|\s+dabao|\s+badhao)?$", low) or re.match(
            r"^(?:volume|awaaz|awaz|sound)\s+mute"
            r"(?:\s+karo|\s+kara|\s+kar\s+do)?$", low):
        return plan("mute")
    if re.match(r"^(?:unmute)(?:\s+the)?(?:\s+volume|\s+sound|"
                r"\s+audio|\s+music|\s+pc|\s+laptop)?"
                r"(?:\s+karo|\s+kara|\s+kar do|\s+le jao|"
                r"\s+dabav|\s+dabao|\s+badhao)?$", low) or re.match(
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
                r"(?:vadha|vadhav|vadhva|vadva)$", low):
        return plan("up", "10")
    # Marathi takke is percent: "awaz 50 takke kar" is
    # set 50, never a search or a relative step.
    _takke = re.match(
        rf"^(?:volume|awaaz|awaz)\s+(?P<n>{_NUM})\s+takke"
        r"(?:\s+(?:kar|karo|kara|kar\s+do|thev|theva|"
        r"rakho))?$",
        low) or re.match(
        # Word level with par/var rakho, full and shunya
        # (crazy215): "volume pachas par rakho" / "awaz
        # shunya theva" / "awaz full kara".
        rf"^(?:volume|awaaz|awaz)\s+(?P<n>{_NUM}|full)"
        r"(?:\s+(?:par|var|pe))?"
        r"(?:\s+(?:kar|karo|kar\s+do|kara|thev|theva|"
        r"rakho))$", low)
    if _takke:
        _tv = 100 if _takke.group("n") == "full" else \
            _num_value(_takke.group("n"))
        return plan("set", str(_tv)) if _tv <= 100 else None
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
                r"(?:karo|kara|kar\s+do|kar|करो|कर)$", low):
        return plan("up", "10")
    # Halu is softly = volume down (crazy235).
    if re.match(r"^(?:volume|awaaz|awaz)\s+halu\s+"
                r"(?:kara|karo|kar\s+do|kar)$", low):
        return plan("down", "10")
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
        rf"(?:%|percent)?\s+(?:set karo|set kara|set kar do|"
        rf"karo|kara|kar do|rakho|theva)$", low)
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
                r"(?:full|max|maximum|poora|pura|poori|puri)"
                r"(?:\s+(?:kar\s+do|karo|rakho))?$", low):
        return plan("set", "100")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:zero|0|min|minimum|lowest|sabse\s+kam)"
                r"(?:\s+(?:kar\s+do|karo|rakho))?$",
                low):
        return plan("set", "0")
    if re.match(r"^(?:volume|awaaz|awaz)\s+"
                r"(?:(?:pura|poora|poori|puri|bilkul|full)\s+)?"
                r"(?:band|mute)(?:\s+(?:kar\s+do|karo|"
                r"thev|theva))?$", low):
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
def _ordinal_option(option: str) -> bool:
    """Ordinal/quantifier option scope (crazy142): "the
    second option", "any option", "dusra option", "pehla"
    name a position or a free choice, not an exact label."""
    return bool(re.fullmatch(
        r"(?:the\s+)?(?:first|second|third|fourth|fifth|"
        r"last|next|previous|any|some|koi\s+bhi|dusra|dusri|"
        r"pehla|pehli|teesra|akhri|aakhri|agla|pichla)"
        r"(?:\s+(?:option|one|wala|wali))?",
        " ".join(str(option or "").lower().split())))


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
                 r"verification code|authenticator|cvv2?|cvc2?|"
                 r"mpin|tpin|totp|pin|aadha+r|"
                 r"pan\s+(?:number|card)|card\s+number|"
                 r"passport\s+number|"
                 r"(?:bank\s+)?account\s+number|ifsc|"
                 r"security\s+(?:question|answer)|"
                 r"maiden\s+name|api\s+key|private\s+key|"
                 r"seed\s+phrase|(?:recovery|backup)\s+code|"
                 # Round8 secret identities (crazy242).
                 r"uan|gstin|gst\s+number|blood\s+group|"
                 r"recovery\s+phrase|refresh\s+token|"
                 r"employee\s+id|"
                 # Round9 sensitive identities (crazy260).
                 r"salary|annual\s+income|micr\s+code|"
                 r"esic\s+number|pf\s+number|"
                 r"provident\s+fund|credit\s+score|"
                 r"bank\s+balance|caste|religion|height|"
                 r"weight|disability|ration\s+card)\b"
                 r"|पासवर्ड|ओटीपी|गुप्तशब्द|गुप्त\s*शब्द|आधार"
                 r"|पॅन\s*कार्ड|पासपोर्ट|बँक\s*खाते|"
                 r"खाते\s*क्रमांक|मतदार\s*ओळखपत्र"
                 r"|(?<!\S)पिन(?!\S)",
                 low) and not re.search(
            r"\b(?:pin\s*code|pincode|postal\s+pin)\b", low):
        return None
    # Uploaded-file removal (crazy206) is a form-surface
    # action, never a disk delete or a generic click.
    if re.search(r"\buploaded\b", low):
        return None

    # Compound form + submit (crazy142): both clauses exact,
    # submit last and confirm-required; the submit tail is
    # never part of a field value/option/filename.
    _compound = (
        re.match(r"^(?P<main>.+?)\s+and\s+submit"
                 r"(?:\s+the\s+form)?$", raw, re.IGNORECASE)
        or re.match(r"^(?P<main>.+?)\s+karke\s+"
                    r"(?:form\s+)?submit\s+karo$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<main>.+?)\s+aur\s+submit\s+karo$",
                    raw, re.IGNORECASE)
        # Marathi compound (crazy206): "<fill> ani form
        # jama kara" is fill then submit, never one value.
        or re.match(r"^(?P<main>.+?)\s+ani\s+(?:form\s+)?"
                    r"(?:jama|sadar|submit)\s+(?:kara|karo)$",
                    raw, re.IGNORECASE)
        # Round7 tails (crazy225): ani pathva, ani submit
        # kara, then-submit are the same compound.
        or re.match(r"^(?P<main>.+?)\s+ani\s+(?:form\s+)?"
                    r"(?:pathva|pathav)$", raw, re.IGNORECASE)
        or re.match(r"^(?P<main>.+?)(?:,\s+then|\s+then)\s+"
                    r"submit(?:\s+the\s+form)?$",
                    raw, re.IGNORECASE))
    if _compound:
        main = _compound.group("main").strip()
        inner = _match_form(main, main.lower()) or _match_form(
            main + " karo", (main + " karo").lower())
        if inner is not None and inner.steps and not any(
                s.expect == "form:submitted"
                for s in inner.steps):
            return plan(
                list(inner.steps) + [RoutineStep(
                    "click", "Submit", expect="form:submitted",
                    exact=True)],
                "form_and_submit", "", confirm=True)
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
                   r"\d{1,2}(?:st|nd|rd|th)?\s+[^\s\d]+\s+\d{4}|"
                   r"[^\s\d]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})")
    _date = (
        re.match(rf"^(?:select|choose|pick|set)\s+"
                 rf"(?P<d>{_date_words})"
                 rf"(?:\s+in\s+the\s+date\s*picker|\s+date)?$", low)
        or re.match(rf"^(?:set\s+)?(?:the\s+)?date\s+"
                    rf"(?:to\s+|ko\s+)?(?P<d>{_date_words})"
                    rf"(?:\s+set\s+karo)?$", low)
        or re.match(rf"^date\s+ko\s+(?P<d>{_date_words})\s+"
                    rf"set\s+karo$", low)
        or re.match(rf"^(?P<d>{_date_words})\s+ko\s+date\s+"
                    rf"set\s+karo$", low)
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
                    rf"bhar\s+do|set\s+karo)$", low)
        or re.match(rf"^(?:date|tarikh|tareekh)\s+"
                    rf"(?:madhe|me|mein)\s+(?P<d>{_date_words})"
                    rf"\s+(?:nivda|chuno|select\s+karo)$",
                    low))
    _birth = re.match(
        rf"^(?:birth\s+date|date\s+of\s+birth|janm\s+tarikh|"
        rf"janm\s+tareekh)\s+(?:select\s+karo\s+)?"
        rf"(?P<d>{_date_words})"
        rf"(?:\s+(?:daal\s+do|bhar\s+do|select\s+karo))?$", low)
    if _birth:
        iso, why = parse_form_date(_birth.group("d"))
        if why != "ok":
            return None
        # Named field identity kept (crazy142): a birth date
        # typed into a generic/start date field is wrong.
        return plan([RoutineStep(
            "type", "birth date", text=iso,
            expect=f"form:date={iso}")], "set_date", iso)
    if _date:
        iso, why = parse_form_date(_date.group("d"))
        if why != "ok":
            return None
        return plan([RoutineStep(
            "type", "date", text=iso, expect=f"form:date={iso}")],
            "set_date", iso)
    _time = re.match(
        r"^(?:set\s+)?(?:the\s+)?time\s+(?:to\s+|par\s+)?"
        r"(?P<t>(?:shaam|subah|शाम|सुबह|सकाळ)\s+"
        r"\d{1,2}:\d{2}|\d{1,2}(?::\d{2})?\s*(?:am|pm))"
        r"(?:\s+(?:karo|kar\s+do|set\s+karo))?$", low) or \
        re.match(r"^time\s+(?P<t>(?:shaam|subah|शाम|सुबह|सकाळ)"
                 r"\s+\d{1,2}:\d{2}|\d{1,2}:\d{2}\s*(?:am|pm)?|"
                 r"\d{1,2}\s*(?:am|pm))"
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
        re.match(rf"^(?:set\s+)?(?:the\s+)?slider\s+(?:to\s+|par\s+)?"
                 rf"(?P<n>{_NUM})\s*(?:%|percent)?"
                 r"(?:\s+(?:karo|kar\s+do))?$", low)
        or re.match(rf"^slider\s+(?P<n>{_NUM})\s*(?:%|percent)?"
                    r"\s+(?:par\s+|pe\s+)?(?:karo|kar\s+do|rakho)$",
                    low)
        or re.match(rf"^slider\s+ko\s+(?P<n>{_NUM})\s*"
                    r"(?:%|percent)?\s+(?:karo|kar\s+do)$", low)
        or re.match(rf"^(?P<name>[a-z][a-z ]*?)\s+slider\s+"
                    rf"(?P<n>{_NUM})\s*(?:%|percent)?\s+"
                    r"(?:par\s+|pe\s+)?(?:karo|kar\s+do|rakho)$",
                    low))
    if _slider:
        n = _num_value(_slider.group("n"))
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
                    r"from\s+(?:the\s+)?"
                    r"(?:(?P<f>[a-z][a-z ]*?)\s+)?"
                    r"dropdown$", raw, re.IGNORECASE)
        or re.match(r"^(?:select|choose|pick)\s+(?P<o>.+?)\s+"
                    # "in gender dropdown" names the same
                    # field as "in the gender dropdown"
                    # (crazy281).
                    r"in\s+(?:the\s+)?(?P<f>[a-z][a-z ]*?)\s+"
                    r"dropdown$", raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+dropdown\s+"
                    r"(?:me|mein|madhe|madhun|se)\s+(?P<o>.+?)\s+"
                    r"(?:select\s+karo|chuno|nivda)$",
                    raw, re.IGNORECASE)
        # Dropdown-madhun / list / options identity
        # (crazy260): "city dropdown madhun Pune select
        # kara" made the option "dropdown madhun Pune".
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+"
                    r"(?:dropdown|list)\s+"
                    r"(?:madhun|madhe|me|mein|se)\s+"
                    r"(?P<o>.+?)\s+"
                    r"(?:select\s+(?:karo|kara)|chuno|nivda)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<o>.+?)\s+select\s+"
                    r"(?:karo|kara)\s+(?P<f>[a-z][a-z ]*?)\s+"
                    r"(?:dropdown|list)\s+"
                    r"(?:madhun|madhe|se)$",
                    raw, re.IGNORECASE)
        or re.match(r"^dropdown\s+(?:madhun|madhe|se)\s+"
                    r"(?P<o>.+?)\s+(?:nivda|chuno)\s+"
                    r"(?P<f>[a-z][a-z ]*?)\s+sathi$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?:select|choose|pick)\s+(?P<o>.+?)\s+"
                    r"from\s+(?:the\s+)?"
                    r"(?P<f>[a-z][a-z ]*?)\s+"
                    r"(?:list|options)$", raw, re.IGNORECASE)
        # Named field + exact option (crazy188): "gender
        # madhe Female nivda" / "choose Female for gender"
        # named the field and option exactly.
        or re.match(r"^(?P<f>gender|city|state|country|"
                    r"language|category|type)\s+"
                    r"(?:me|mein|madhe|madhye)\s+(?P<o>.+?)\s+"
                    r"(?:select\s+(?:karo|kara)|chuno|nivda)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?:choose|select|pick)\s+(?P<o>.+?)\s+"
                    r"for\s+(?:the\s+)?"
                    r"(?P<f>gender|city|state|country|language|"
                    r"category|type)$", raw, re.IGNORECASE)
        # Option-first / field-first (crazy206): "male nivda
        # gender madhe", "gender male select karo".
        or re.match(r"^(?P<o>.+?)\s+(?:nivda|chuno)\s+"
                    r"(?P<f>gender|city|state|country|"
                    r"language|category|type)\s+"
                    r"(?:madhe|me|mein)$", raw, re.IGNORECASE)
        or re.match(r"^(?P<f>gender|city|state|country|"
                    r"language|category|type)\s+(?P<o>.+?)\s+"
                    r"(?:select\s+(?:karo|kara)|chuno|nivda)$",
                    raw, re.IGNORECASE)
        # Choose-in-field without "dropdown" (crazy225):
        # "choose female in gender" names field + option.
        or re.match(r"^(?:choose|select|pick)\s+(?P<o>.+?)\s+"
                    r"in\s+(?:the\s+)?"
                    r"(?P<f>gender|city|state|country|"
                    r"language|category|type)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<f>gender|city|state|country|"
                    r"language|category|type)\s+"
                    r"(?:मध्ये|madhe)\s+"
                    r"(?P<o>.+?)\s+(?:निवडा|nivda)$",
                    raw, re.IGNORECASE))
    if _option:
        option = " ".join(_option.group("o").split())
        field = (_option.groupdict().get("f") or "").strip()
        if "radio" not in option.lower().split():
            if not option or len(option) > 80 or \
                    option.lower() in (
                        "chuno", "nivda", "select") \
                    or _ordinal_option(option):
                # Ordinal/any scope names no exact option
                # (crazy142): clarify, never literalise.
                return None
            steps = []
            if field:
                steps.append(
                    RoutineStep("click", field, exact=True))
            steps.append(RoutineStep(
                "click", option,
                expect=f"form:option={option}", exact=True))
            return plan(steps, "select_option", option)
        # Radio-shaped option falls through to _radio.

    # Compound opposite checkboxes (crazy206): two exact
    # steps with opposite states, never one field named
    # after the whole clause.
    _opp = (
        re.match(r"^(?:check|tick)\s+(?:the\s+)?"
                 r"(?P<a>[a-z][a-z ]*?)\s+but\s+uncheck\s+"
                 r"(?:the\s+)?(?P<b>[a-z][a-z ]*?)$",
                 raw, re.IGNORECASE)
        or re.match(r"^uncheck\s+(?:the\s+)?"
                    r"(?P<a>[a-z][a-z ]*?)\s+and\s+"
                    r"(?:check|tick)\s+(?:the\s+)?"
                    r"(?P<b>[a-z][a-z ]*?)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<a>[a-z][a-z ]*?)\s+tick\s+kara"
                    r"\s+ani\s+(?P<b>[a-z][a-z ]*?)\s+"
                    r"tick\s+kadha$", raw, re.IGNORECASE))
    if _opp:
        _a = " ".join(_opp.group("a").split()).lower()
        _b = " ".join(_opp.group("b").split()).lower()
        _a_on = not low.startswith("uncheck")
        return plan([
            RoutineStep(
                "click", _a,
                expect=f"form:checkbox:{_a}="
                       f"{'on' if _a_on else 'off'}"),
            RoutineStep(
                "click", _b,
                expect=f"form:checkbox:{_b}="
                       f"{'off' if _a_on else 'on'}")],
            "set_checkbox", f"{_a},{_b}")
    # --- checkbox / radio --------------------------------------------
    _check = (
        re.match(r"^(?P<f>[a-z][a-z ]*?)\s+wala\s+checkbox\s+"
                 r"(?P<v>tick|check|uncheck)\s+(?:karo|kara)$",
                 raw, re.IGNORECASE)
        or re.match(r"^(?P<v>check|uncheck|tick)\s+(?:the\s+)?"
                    r"(?P<f>[a-z][a-z ]*?)\s+checkbox(?:es)?$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+checkbox\s+"
                    r"(?P<v>tick|check|uncheck)\s+"
                    r"(?:karo|kara|kar\s+do)$",
                    raw, re.IGNORECASE)
        # var/par tick, varun/se tick kadha/hatao, box
        # shape, verb-first with trailing field (crazy188).
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+checkbox\s+"
                    r"(?:var|par)\s+(?P<v>tick)\s+"
                    r"(?:karo|kara)$", raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+checkbox\s+"
                    r"(?:varun|se)\s+tick\s+"
                    r"(?P<v>kadha|hatao)$", raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+(?:par|var)\s+"
                    r"(?P<v>tick)\s+(?:karo|kara)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+se\s+tick\s+"
                    r"(?P<v>hatao|kadha)$", raw, re.IGNORECASE)
        or re.match(r"^(?P<v>check|uncheck|tick)\s+(?:the\s+)?"
                    r"(?P<f>[a-z][a-z ]*?)\s+box$",
                    raw, re.IGNORECASE)
        or re.match(r"^checkbox\s+(?P<v>uncheck|check|tick)\s+"
                    r"(?:karo|kara)\s+(?P<f>[a-z][a-z ]*?)$",
                    raw, re.IGNORECASE)
        # Tick/untick shapes (crazy225): "<field> tick kara",
        # "<field> var tick kadha", "terms checkbox untick
        # kara", bare "check/uncheck <field>".
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+"
                    r"(?:var\s+|par\s+)?tick\s+"
                    r"(?P<v>kadha|hatao)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?!(?:checkbox|box)\s+)"
                    r"(?P<f>[a-z][a-z ]*?)\s+"
                    r"(?P<v>tick|untick|check|uncheck)\s+"
                    r"(?:karo|kara)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+checkbox\s+"
                    r"(?P<v>untick)\s+(?:karo|kara)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<v>check|uncheck|tick|untick)\s+"
                    r"(?:the\s+)?(?P<f>[a-z][a-z ]*?)$",
                    raw, re.IGNORECASE)
        # Hindi tick-lagao / ko-tick (crazy260): the
        # postposition is not part of the field identity.
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+"
                    r"(?:par\s+)?(?P<v>tick)\s+lagao$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+ko\s+"
                    r"(?P<v>tick|check|uncheck)\s+"
                    r"(?:karo|kara)$", raw, re.IGNORECASE))
    if _check:
        field = " ".join(_check.group("f").split()).lower()
        if field.endswith(" ko"):
            # Hindi postposition (crazy260) is not identity.
            field = field[:-len(" ko")].strip()
        on = _check.group("v").lower() not in (
            "uncheck", "untick", "kadha", "hatao")
        if field.endswith(" checkbox"):
            field = field[: -len(" checkbox")].strip()
        if field.startswith("i agree"):
            return None   # consent acceptance, human lane
        if any(w in field.split() for w in (
                "captcha", "arkose", "geetest",
                "funcaptcha", "robot")) or \
                ("accept" in field.split() and any(
                    w in field.split() for w in (
                        "terms", "conditions", "cookies",
                        "privacy"))) or \
                ("agree" in field.split() and any(
                    w in field.split() for w in (
                        "terms", "privacy"))) or \
                "two factor" in field or \
                "press and hold" in field:
            # Captcha-family and accept/agree/two-factor
            # ticks (crazy315) are the human lane, never a
            # routine checkbox; a bare terms checkbox stays
            # planned and consequential-gated downstream.
            return None
        if field.split()[0] in ("enable", "grant") or \
                any(w in field.split() for w in (
                "share", "allow",
                "permission", "permissions")):
            # Consent acceptance (crazy225) stays the human
            # lane, never a routine tick.
            return None
        if field.split()[0] in (
                "my", "mail", "email", "inbox", "price",
                "prices", "spelling", "grammar", "oven",
                "weather", "news", "if", "for", "flight",
                "flights", "status", "balance") or any(
                w in field.split() for w in
                ("if", "for", "in", "on")):
            # Bare "check X" for mail/price/spelling is a
            # read, not a checkbox named X (crazy225).
            return None
        if field in ("the", "a", "", "all", "sab", "saare",
                     "sare", "both", "dono", "every", "each"):
            # Quantifier scope names no exact checkbox
            # (crazy142): "sab checkbox" is not a field
            # named sab.
            return None
        # A consequential tail is not a checkbox
        # (crazy242): "check newsletter and send email /
        # pay now / delete account" made the tail a second
        # checkbox; the compound is inert, never half-done.
        if field in ("delete account", "pay now",
                     "send email"):
            return None
        # Two named checkboxes are two exact steps, never
        # one field named "terms aur newsletter".
        parts = re.split(r"\s+(?:aur|and)\s+", field)
        if len(parts) == 2 and parts[1].split()[0] in (
                "send", "pay", "delete", "submit",
                "accept", "agree"):
            return None
        if len(parts) == 2 and all(
                p and p not in ("all", "sab", "both")
                for p in parts):
            return plan([
                RoutineStep(
                    "click", p,
                    expect=f"form:checkbox:{p}="
                           f"{'on' if on else 'off'}")
                for p in parts],
                "set_checkbox",
                ",".join(parts))
        if len(parts) > 1:
            return None
        return plan([RoutineStep(
            "click", field,
            expect=f"form:checkbox:{field}="
                   f"{'on' if on else 'off'}")],
            "set_checkbox", f"{field}={'on' if on else 'off'}")
    if re.match(r"^checkbox\s+(?P<v>tick|check|uncheck)\s+"
                r"(?:karo|kara)$", low):
        # The single unnamed checkbox; ambiguity in the
        # inventory refuses at resolve time, never guesses.
        on = "uncheck" not in low
        return plan([RoutineStep(
            "click", "checkbox",
            expect=f"form:checkbox:={'on' if on else 'off'}")],
            "set_checkbox", "on" if on else "off")
    _radio = (
        # Field-named radio first (crazy298): generic
        # select-<o>-radio would swallow the field name.
        re.match(r"^(?:select|choose|pick)\s+(?P<o>.+?)"
                 r"\s+in\s+(?:the\s+)?"
                 r"(?P<f>[a-z][a-z ]*?)\s+radio"
                 r"(?:\s+button)?$",
                 raw, re.IGNORECASE)
        or re.match(r"^(?P<f>[a-z][a-z ]*?)\s+radio\s+"
                    r"(?:madhe|me|mein)\s+(?P<o>.+?)\s+"
                    r"(?:nivda|chuno|"
                    r"select\s+(?:karo|kara))$",
                    raw, re.IGNORECASE)
        # Radio-in-field identity (crazy260): "gender
        # madhe male radio nivda" is a radio, never an
        # option literally named "male radio".
        or re.match(r"^(?:gender|city|state|country|"
                 r"language|category|type)\s+"
                 r"(?:madhe|me|mein)\s+(?P<o>.+?)\s+"
                 r"radio(?:\s+button)?\s+"
                 r"(?:nivda|chuno|select\s+(?:karo|kara))$",
                 raw, re.IGNORECASE)
        or re.match(r"^(?P<o>.+?)\s+radio(?:\s+button)?\s+"
                    r"(?:nivda|chuno)\s+"
                    r"(?:gender|city|state|country|"
                    r"language|category|type)\s+"
                    r"(?:madhe|me|mein)$",
                    raw, re.IGNORECASE)
        or re.match(r"^radio\s+(?:me|mein|madhe)\s+(?P<o>.+?)\s+"
                 r"(?:select\s+(?:karo|kara)|chuno|nivda)$",
                 raw, re.IGNORECASE)
        or re.match(r"^(?:select|choose)\s+(?:the\s+)?(?P<o>.+?)"
                    r"\s+radio(?:\s+button)?$", raw, re.IGNORECASE)
        or re.match(r"^(?P<o>.+?)\s+radio\s+"
                    r"(?:select\s+(?:karo|kara)|chuno|nivda)$",
                    raw, re.IGNORECASE))
    if _radio:
        option = " ".join(_radio.group("o").split())
        if not option or len(option) > 80 or \
                _ordinal_option(option):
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
        or re.match(rf"^quantity\s+(?P<n>{_NUM})\s+"
                    r"(?:pieces?|pcs|items?)\s+"
                    r"(?:karo|kar\s+do|rakho)$", low)
        or re.match(rf"^(?P<n>{_NUM})\s+quantity\s+"
                    r"(?:karo|kar\s+do|rakho)$", low)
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
                    r"(?:karo|kara|kar\s+do)$", raw, re.IGNORECASE)
        # Named-field upload / attach (crazy188): the field
        # identity rides the step target for the gate.
        or re.match(r"^upload\s+(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"to\s+(?:the\s+)?(?P<t>[a-z][a-z ]*?)\s+"
                    r"field$", raw, re.IGNORECASE)
        or re.match(r"^(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"(?P<t>[a-z][a-z ]*?)\s+field\s+"
                    r"(?:madhe|me|mein)\s+upload\s+"
                    r"(?:karo|kara|kar\s+do)$",
                    raw, re.IGNORECASE)
        or re.match(r"^attach\s+(?P<f>\S+\.[a-z0-9]{1,8})$",
                    raw, re.IGNORECASE)
        # Named destination without "field" (crazy206):
        # "attach X to documents", "documents madhe X
        # upload kara" keep the field identity.
        or re.match(r"^(?:attach|upload)\s+"
                    r"(?P<f>\S+\.[a-z0-9]{1,8})\s+to\s+"
                    r"(?:the\s+)?(?P<t>[a-z][a-z ]*?)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<t>[a-z][a-z ]*?)\s+"
                    r"(?:madhe|me|mein)\s+"
                    r"(?P<f>\S+\.[a-z0-9]{1,8})\s+upload\s+"
                    r"(?:karo|kara|kar\s+do)$",
                    raw, re.IGNORECASE)
        # Named-field upload with taka (crazy225):
        # "documents madhe resume.pdf taka" is an upload,
        # never a text field holding the filename.
        or re.match(r"^(?P<t>[a-z][a-z ]*?)\s+"
                    r"(?:madhe|me|mein)\s+"
                    r"(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"(?:taka|tak)$",
                    raw, re.IGNORECASE)
        # Attach-kara / in-field upload (crazy242) keeps
        # the named field identity like upload-to.
        or re.match(r"^(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"attach\s+(?:karo|kara)$",
                    raw, re.IGNORECASE)
        or re.match(r"^(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"(?P<t>[a-z][a-z ]*?)\s+"
                    r"(?:madhe|me|mein)\s+attach\s+"
                    r"(?:karo|kara)$", raw, re.IGNORECASE)
        or re.match(r"^upload\s+(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"in\s+(?:the\s+)?(?P<t>[a-z][a-z ]*?)"
                    r"(?:\s+field)?$", raw, re.IGNORECASE)
        # Hindi/Marathi put-into-field upload verbs
        # (crazy260): lagao/dalo/jodo/joda name the same
        # named-field upload as taka.
        or re.match(r"^(?P<t>[a-z][a-z ]*?)\s+"
                    r"(?:madhe|me|mein)\s+"
                    r"(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"(?:lagao|dalo|jodo|joda)$",
                    raw, re.IGNORECASE)
        # Devanagari named-field upload (crazy260).
        or re.match(r"^(?P<t>\S+?)(?:मध्ये|मधे)\s+"
                    r"(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"(?:अपलोड\s+करा|जोडा)$", raw)
        or re.match(r"^(?P<t>\S+)\s+(?:मध्ये|मधे)\s+"
                    r"(?P<f>\S+\.[a-z0-9]{1,8})\s+"
                    r"(?:अपलोड\s+करा|जोडा)$", raw))
    if _upload:
        name = _upload.group("f")
        base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if base.startswith(".") or base in (
                "id_rsa", "id_ed25519") or any(
                token in base for token in (
                    "credential", "secret", ".env", "password")):
            return None   # secret-shaped file: human lane
        _target = " ".join(
            (_upload.groupdict().get("t") or "file").split()
            ).lower()
        if _target.endswith("ा") and any(
                "\u0900" <= c <= "\u097f" for c in _target):
            # Attached मध्ये oblique stem (crazy260):
            # दस्तऐवजांमध्ये names the दस्तऐवज field.
            _target = _target[:-1]
        return plan([RoutineStep(
            "type", _target, text=name,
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

    # --- draft / multi-page (crazy170): draft is not submit,
    # Next is validation-bound at the gate, Back is not.
    if re.match(r"^(?:save\s+(?:kar\s+)?draft|"
                r"draft\s+save\s+(?:karo|kara|kar|kar\s+do)|"
                r"(?:form\s+)?draft\s+save\s+kar|"
                r"draft\s+madhe\s+save\s+(?:kar|karo|kara)|"
                r"save\s+as\s+draft(?:\s+(?:karo|kara))?|"
                # masuda/jatan/save-progress (crazy188) are
                # the same draft lane, never a submit.
                r"masuda\s+save\s+(?:karo|kara|kar)|"
                r"draft\s+(?:jatan\s+(?:kara|karo)|"
                r"save\s+karun\s+theva|bacha\s+lo)|"
                r"form\s+save\s+karun\s+theva\s+draft\s+madhe|"
                r"save\s+(?:my\s+)?progress|"
                r"save\s+and\s+continue\s+later|"
                r"मसुदा\s+जतन\s+करा|masuda\s+jatan\s+kara)$",
                low):
        return plan([RoutineStep(
            "click", "Save draft", expect="form:draft=saved",
            exact=True)], "save_draft")
    _page = re.match(
        r"^(?:click\s+(next|back)\s+on\s+the\s+form|"
        r"form\s+(?:me|mein|madhe|madhye)\s+"
        r"(next|back|previous)\s+"
        r"(?:click\s+karo|dabao|dabava|kara|karo)|"
        r"form\s+ke\s+(next|previous|back)\s+page\s+par\s+jao|"
        r"go\s+(back)\s+in\s+the\s+form|"
        # pudhe/mage, pudcha/magcha, agla/pichla (crazy188).
        r"form\s+(pudhe|mage)\s+ja|"
        r"(pudcha|magcha)\s+page\s+ughda\s+form\s+madhe|"
        r"form\s+cha\s+(pudcha|magcha)\s+page|"
        r"(next)\s+page\s+var\s+ja\s+form\s+madhe|"
        r"(agla|pichla)\s+page\s+kholo\s+form\s+me|"
        r"form\s+ka\s+(agla|pichla)\s+page|"
        r"go\s+to\s+the\s+(next)\s+step\s+of\s+the\s+form|"
        r"continue\s+to\s+(next)\s+section)$", low)
    if _page:
        _dir = next(g for g in _page.groups() if g)
        _dir = "back" if _dir in (
            "back", "previous", "mage", "magcha",
            "pichla") else "next"
        return plan([RoutineStep(
            "click", "Next" if _dir == "next" else "Back",
            expect=f"form:page={_dir}", exact=True)],
            "form_page", _dir)

    # --- submit (consequential: confirm + exact read-back) -----------
    if re.match(r"^(?:form\s+submit\s+(?:karo|kara|kar)|"
                r"submit\s+(?:the\s+)?form|"
                r"form\s+submit\s+kar\s+do|submit\s+karo|"
                r"submit\s+kar\s+do|"
                # _clean canonicalises करा->kara.
                r"फॉर्म\s+सबमिट\s+(?:करा|कर|kara|karo|kar)|"
                # jama/sadar/bhej/application (crazy188):
                # same consequential submit, confirm lane.
                r"form\s+(?:jama|sadar)\s+(?:kara|karo|kar)|"
                r"form\s+bhej\s+do|arzi\s+submit\s+karo|"
                # Canonicalised Devanagari: अर्ज सबमिट करा
                # arrives as "araj submit kara".
                r"(?:araj|application)\s+submit\s+"
                r"(?:kara|karo|kar)|"
                r"form\s+bhar\s+ke\s+submit\s+karo|"
                r"(?:submit|send)\s+(?:the\s+)?application|"
                r"अर्ज\s+सबमिट\s+(?:करा|कर|kara|karo)|"
                r"फॉर्म\s+जमा\s+(?:करा|कर|kara|karo)|"
                # pathva/pathav send-the-form (crazy206),
                # verb-first and final-submit shapes.
                r"(?:form|araj|application)\s+"
                r"(?:pathva|pathav|pathavo)|"
                r"(?:फॉर्म|अर्ज)\s+पाठवा|"
                r"submit\s+kar\s+form|"
                r"final\s+submit\s+kara\s+form|"
                # Karun-taka / sadar shapes (crazy225).
                r"form\s+(?:submit|jama|sadar)\s+karun\s+taka|"
                r"(?:araj|application)\s+(?:sadar|submit)\s+(?:kara|karo|kar)|"
                r"अर्ज\s+सादर\s+(?:करा|कर|kara|karo|kar))$",
                low):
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
    # Round4 exact pages (crazy163).
    "touchpad": "ms-settings:devices-touchpad",
    "pen": "ms-settings:pen",
    "focus": "ms-settings:quiethours",
    "focus assist": "ms-settings:quiethours",
    "do not disturb": "ms-settings:notifications",
    "date and time": "ms-settings:dateandtime",
    "date time": "ms-settings:dateandtime",
    "speech": "ms-settings:speech",
    "xbox game bar": "ms-settings:gaming-gamebar",
    "game bar": "ms-settings:gaming-gamebar",
    "remote desktop": "ms-settings:remotedesktop",
    "proxy": "ms-settings:network-proxy",
    "vpn": "ms-settings:network-vpn",
    "ethernet": "ms-settings:network-ethernet",
    "dial-up": "ms-settings:network-dialup",
    "dial up": "ms-settings:network-dialup",
    "ease of access": "ms-settings:easeofaccess",
    "magnifier": "ms-settings:easeofaccess-magnifier",
    "color filters": "ms-settings:easeofaccess-colorfilter",
    "color filter": "ms-settings:easeofaccess-colorfilter",
    "high contrast": "ms-settings:easeofaccess-highcontrast",
    "contrast themes": "ms-settings:easeofaccess-highcontrast",
    "narrator": "ms-settings:easeofaccess-narrator",
    "startup apps": "ms-settings:startupapps",
    "optional features": "ms-settings:optionalfeatures",
    "offline maps": "ms-settings:maps",
    "family": "ms-settings:family-group",
    "your info": "ms-settings:yourinfo",
    "sign-in": "ms-settings:signinoptions",
    "sign in": "ms-settings:signinoptions",
    "work access": "ms-settings:workplace",
    "other users": "ms-settings:otherusers",
    "sync": "ms-settings:sync",
    "multitasking": "ms-settings:multitasking",
    "projecting": "ms-settings:project",
    "project to this pc": "ms-settings:project",
    "shared experiences": "ms-settings:crossdevice",
    "phone": "ms-settings:mobile-devices",
    "mobile devices": "ms-settings:mobile-devices",
    "tablet": "ms-settings:tabletmode",
    "night light": "ms-settings:nightlight",
    "nightlight": "ms-settings:nightlight",
    "airplane mode": "ms-settings:network-airplanemode",
    "airplane": "ms-settings:network-airplanemode",
    "colors": "ms-settings:personalization-colors",
    "color": "ms-settings:personalization-colors",
    "background": "ms-settings:personalization-background",
    "wallpaper": "ms-settings:personalization-background",
    "data usage": "ms-settings:datausage",
    "cellular": "ms-settings:network-cellular",
    "usb": "ms-settings:usb",
    "autoplay": "ms-settings:autoplay",
    "typing": "ms-settings:typing",
    "devices": "ms-settings:bluetooth",
    "battery saver": "ms-settings:batterysaver",
    "captions": "ms-settings:easeofaccess-closedcaptioning",
    "eye control": "ms-settings:easeofaccess-eyecontrol",
    "voice access": "ms-settings:easeofaccess-voiceaccess",
    "text size": "ms-settings:easeofaccess-display",
    "mouse pointer": "ms-settings:easeofaccess-mousepointer",
    # Round5 exact pages (crazy179).
    "power and sleep": "ms-settings:powersleep",
    "power & sleep": "ms-settings:powersleep",
    "sleep": "ms-settings:powersleep",
    "privacy and security": "ms-settings:privacy",
    "privacy & security": "ms-settings:privacy",
    "apps and features": "ms-settings:appsfeatures",
    "printers and scanners": "ms-settings:printers",
    "default app": "ms-settings:defaultapps",
    "default browser": "ms-settings:defaultapps",
    "app permissions": "ms-settings:privacy",
    "permissions": "ms-settings:privacy",
    "permission": "ms-settings:privacy",
    "camera permissions": "ms-settings:privacy-webcam",
    "microphone permissions": "ms-settings:privacy-microphone",
    "mic permissions": "ms-settings:privacy-microphone",
    "location permissions": "ms-settings:privacy-location",
    "background apps": "ms-settings:privacy-backgroundapps",
    "app diagnostics": "ms-settings:privacy-appdiagnostics",
    "diagnostics": "ms-settings:privacy-feedback",
    "diagnostics and feedback": "ms-settings:privacy-feedback",
    "feedback": "ms-settings:privacy-feedback",
    "windows security": "ms-settings:windowsdefender",
    "security": "ms-settings:windowsdefender",
    "defender": "ms-settings:windowsdefender",
    "windows defender": "ms-settings:windowsdefender",
    "firewall": "ms-settings:windowsdefender",
    "device encryption": "ms-settings:deviceencryption",
    "find my device": "ms-settings:findmydevice",
    "for developers": "ms-settings:developers",
    "developer": "ms-settings:developers",
    "windows insider": "ms-settings:windowsinsider",
    "delivery optimization": "ms-settings:delivery-optimization",
    "advanced display": "ms-settings:display-advanced",
    "volume mixer": "ms-settings:apps-volume",
    "audio": "ms-settings:sound",
    "speaker": "ms-settings:sound",
    "network status": "ms-settings:network-status",
    "known networks": "ms-settings:network-wifi",
    "bluetooth devices": "ms-settings:bluetooth",
    # Round6 exact pages (crazy197): category pairs split
    # into fake multi-opens and permission subpages had no
    # landing; each name is one exact page.
    "wireless": "ms-settings:network-wifi",
    "internet": "ms-settings:network",
    "network and internet": "ms-settings:network",
    "bluetooth and devices": "ms-settings:bluetooth",
    "display and brightness": "ms-settings:display",
    "brightness": "ms-settings:display",
    "sound and volume": "ms-settings:sound",
    "output device": "ms-settings:sound",
    "input device": "ms-settings:sound",
    "notifications and actions": "ms-settings:notifications",
    "privacy dashboard": "ms-settings:privacy",
    "contacts permissions": "ms-settings:privacy-contacts",
    "calendar permissions": "ms-settings:privacy-calendar",
    "email permissions": "ms-settings:privacy-email",
    "messaging permissions": "ms-settings:privacy-messaging",
    "phone call permissions": "ms-settings:privacy-phonecalls",
    "phone calls permissions": "ms-settings:privacy-phonecalls",
    "documents permissions": "ms-settings:privacy-documents",
    "pictures permissions": "ms-settings:privacy-pictures",
    "videos permissions": "ms-settings:privacy-videos",
    "file system permissions":
        "ms-settings:privacy-broadfilesystemaccess",
    "voice activation": "ms-settings:privacy-voiceactivation",
    "account info": "ms-settings:privacy-accountinfo",
    "activity history": "ms-settings:privacy-activityhistory",
    "default email": "ms-settings:defaultapps",
    "default pdf": "ms-settings:defaultapps",
    "default music": "ms-settings:defaultapps",
    "default video": "ms-settings:defaultapps",
    "startup programs": "ms-settings:startupapps",
    "startup impact": "ms-settings:startupapps",
    "power mode": "ms-settings:powersleep",
    "battery usage": "ms-settings:batterysaver",
    "sleep timeout": "ms-settings:powersleep",
    "screen timeout": "ms-settings:powersleep",
    "lid close": "ms-settings:powersleep",
    "power button": "ms-settings:powersleep",
    "awaaz": "ms-settings:sound",
    # Round7 exact pages (crazy215): category pairs
    # split into fake multi-opens and subpages had
    # no landing; each name is one exact page.
    "time and language": "ms-settings:dateandtime",
    "language and region": "ms-settings:regionlanguage",
    "region and language": "ms-settings:regionlanguage",
    "update and security": "ms-settings:windowsupdate",
    "email and accounts": "ms-settings:emailandaccounts",
    "family and other users": "ms-settings:otherusers",
    "game mode": "ms-settings:gaming-gamemode",
    "captures": "ms-settings:gaming-gamedvr",
    "xbox networking": "ms-settings:gaming-xboxnetworking",
    "graphics": "ms-settings:display-advancedgraphics",
    "display scale": "ms-settings:display",
    "scaling": "ms-settings:display",
    "resolution": "ms-settings:display",
    "refresh rate": "ms-settings:display-advanced",
    "multiple displays": "ms-settings:display",
    "monitor": "ms-settings:display",
    "mouse speed": "ms-settings:mousetouchpad",
    "pointer speed": "ms-settings:mousetouchpad",
    "touchpad gestures": "ms-settings:devices-touchpad",
    "autocorrect": "ms-settings:typing",
    "spellcheck": "ms-settings:typing",
    "energy saver": "ms-settings:batterysaver",
    "energy recommendations": "ms-settings:batterysaver",
    "hibernate": "ms-settings:powersleep",
    "clipboard history": "ms-settings:clipboard",
    "clipboard sync": "ms-settings:clipboard",
    "dictation": "ms-settings:speech",
    "voice typing": "ms-settings:speech",
    "country or region": "ms-settings:regionlanguage",
    "date format": "ms-settings:regionlanguage",
    "time format": "ms-settings:regionlanguage",
    "video playback": "ms-settings:videoplayback",
    "general privacy": "ms-settings:privacy-general",
    "privacy general": "ms-settings:privacy-general",
    "radios permissions": "ms-settings:privacy-radios",
    "other devices permissions": "ms-settings:privacy-otherdevices",
    "automatic file downloads":
        "ms-settings:privacy-automaticfiledownloads",
    "tasks permissions": "ms-settings:privacy-tasks",
    "eye tracker": "ms-settings:privacy-eyetracker",
    "speech privacy": "ms-settings:privacy-speech",
    "inking": "ms-settings:privacy-speechtyping",
    "typing personalization": "ms-settings:privacy-speechtyping",
    "mono audio": "ms-settings:easeofaccess-audio",
    "hearing devices": "ms-settings:easeofaccess-hearing",
    "visual effects": "ms-settings:easeofaccess-visualeffects",
    "animation effects": "ms-settings:easeofaccess-visualeffects",
    "transparency effects": "ms-settings:easeofaccess-visualeffects",
    "text cursor": "ms-settings:easeofaccess-textcursor",
    "sticky keys": "ms-settings:easeofaccess-keyboard",
    "filter keys": "ms-settings:easeofaccess-keyboard",
    "toggle keys": "ms-settings:easeofaccess-keyboard",
    "on screen keyboard": "ms-settings:easeofaccess-keyboard",
    "live captions": "ms-settings:easeofaccess-closedcaptioning",
    "accent color": "ms-settings:personalization-colors",
    "search permissions": "ms-settings:search-permissions",
    "searching windows": "ms-settings:search",
    "start menu": "ms-settings:personalization-start",
    "network adapter": "ms-settings:network-advancedsettings",
    "adapter options": "ms-settings:network-advancedsettings",
    "advanced network": "ms-settings:network-advancedsettings",
    "dns": "ms-settings:network",
    "ip": "ms-settings:network",
    "manage known networks": "ms-settings:network-wifi",
    "camera devices": "ms-settings:camera",
    "pen and windows ink": "ms-settings:pen",
    "file history": "ms-settings:backup",
    "windows backup": "ms-settings:backup",
    "recovery options": "ms-settings:recovery",
    "troubleshooters": "ms-settings:troubleshoot",
    "app volume": "ms-settings:apps-volume",
    "per app volume": "ms-settings:apps-volume",
    "sound devices": "ms-settings:sound",
    "microphone privacy": "ms-settings:privacy-microphone",
    "camera privacy": "ms-settings:privacy-webcam",
    "location history": "ms-settings:privacy-location",
    "advertising id": "ms-settings:privacy-general",
    "dynamic lock": "ms-settings:signinoptions-dynamiclock",
    "cleanup recommendations": "ms-settings:storagesense",
    "temporary files": "ms-settings:storagesense",
    "storage sense": "ms-settings:storagesense",
    "dark mode": "ms-settings:personalization-colors",
    "screen": "ms-settings:display",
    "theme": "ms-settings:themes",
    "bhasha": "ms-settings:regionlanguage",
    "vel": "ms-settings:dateandtime",
    "tarikh": "ms-settings:dateandtime",
    # Round8 exact pages (crazy235): sign-in/hello/
    # biometric, projecting/multitasking, hdr, hotspot/
    # cellular/sharing, accessibility, privacy-general
    # subpages, wi-fi/flight/clock/timezone spellings,
    # default-app associations, gaming captures and
    # account/storage identities had no landing or
    # split into fake multi-opens; one exact page each.
    "about this pc": "ms-settings:about",
    "check for updates": "ms-settings:windowsupdate",
    "windows hello": "ms-settings:signinoptions",
    "password": "ms-settings:signinoptions",
    "pin": "ms-settings:signinoptions",
    "fingerprint": "ms-settings:signinoptions",
    "face recognition": "ms-settings:signinoptions",
    "projecting to this pc": "ms-settings:project",
    "snap windows": "ms-settings:multitasking",
    "alt tab": "ms-settings:multitasking",
    "task view": "ms-settings:multitasking",
    "hdr": "ms-settings:display",
    "auto hdr": "ms-settings:display-advancedgraphics",
    "variable refresh rate": "ms-settings:display-advanced",
    "lid": "ms-settings:powersleep",
    "mobile hotspot": "ms-settings:network-mobilehotspot",
    "sim": "ms-settings:network-cellular",
    "nearby sharing": "ms-settings:crossdevice",
    "phone link": "ms-settings:mobile-devices",
    "your phone": "ms-settings:mobile-devices",
    "casting": "ms-settings:project",
    "wireless display": "ms-settings:project",
    "touch": "ms-settings:devices-touchpad",
    "inking workspace": "ms-settings:pen",
    "contrast": "ms-settings:easeofaccess-highcontrast",
    "closed captions": "ms-settings:easeofaccess-closedcaptioning",
    "subtitles": "ms-settings:easeofaccess-closedcaptioning",
    "spatial sound": "ms-settings:sound",
    "sound output": "ms-settings:sound",
    "sound input": "ms-settings:sound",
    "webcam": "ms-settings:privacy-webcam",
    "quiet hours": "ms-settings:quiethours",
    "emoji": "ms-settings:typing",
    "suggestions": "ms-settings:privacy-general",
    "recommendations": "ms-settings:privacy-general",
    "advertising": "ms-settings:privacy-general",
    "app launch tracking": "ms-settings:privacy-general",
    "music library": "ms-settings:privacy-musiclibrary",
    "downloads permissions": "ms-settings:privacy-downloadsfolder",
    "bluetooth permissions": "ms-settings:privacy-radios",
    "wi fi": "ms-settings:network-wifi",
    "flight mode": "ms-settings:network-airplanemode",
    "clock": "ms-settings:dateandtime",
    "timezone": "ms-settings:dateandtime",
    "time zone": "ms-settings:dateandtime",
    "regional format": "ms-settings:regionlanguage",
    "speech language": "ms-settings:speech",
    "keyboard layout": "ms-settings:regionlanguage",
    "input method": "ms-settings:regionlanguage",
    "file associations": "ms-settings:defaultapps",
    "protocol": "ms-settings:defaultapps",
    "autoplay devices": "ms-settings:autoplay",
    "scanners": "ms-settings:printers",
    "trackpad": "ms-settings:devices-touchpad",
    "scroll": "ms-settings:mousetouchpad",
    "cursor": "ms-settings:easeofaccess-mousepointer",
    "pointer": "ms-settings:easeofaccess-mousepointer",
    "game dvr": "ms-settings:gaming-gamedvr",
    "game captures": "ms-settings:gaming-gamedvr",
    "gaming features": "ms-settings:gaming-gamebar",
    "virus protection": "ms-settings:windowsdefender",
    "guest account": "ms-settings:otherusers",
    "work account": "ms-settings:workplace",
    "school account": "ms-settings:workplace",
    "microsoft account": "ms-settings:emailandaccounts",
    "local account": "ms-settings:yourinfo",
    "disk": "ms-settings:storagesense",
    "drive": "ms-settings:storagesense",
    "programs": "ms-settings:appsfeatures",
    "system": "ms-settings:about",
    # Round9 exact pages (crazy251): update/security/
    # sign-in/accessibility/language/sound/storage/sharing/
    # account/gaming/personalization/power subpages had no
    # landing or split into fake multi-opens (disks and
    # volumes); one exact page each.
    "add remove programs": "ms-settings:appsfeatures",
    "windows features": "ms-settings:optionalfeatures",
    "turn windows features": "ms-settings:optionalfeatures",
    "system info": "ms-settings:about",
    "system information": "ms-settings:about",
    "device specifications": "ms-settings:about",
    "windows specifications": "ms-settings:about",
    "rename pc": "ms-settings:about",
    "device name": "ms-settings:about",
    "product key": "ms-settings:activation",
    "activation status": "ms-settings:activation",
    "update history": "ms-settings:windowsupdate",
    "windows update history": "ms-settings:windowsupdate",
    "optional updates": "ms-settings:windowsupdate",
    "driver updates": "ms-settings:windowsupdate",
    "advanced update": "ms-settings:windowsupdate",
    "pause updates": "ms-settings:windowsupdate",
    "network reset": "ms-settings:network-status",
    "reset pc": "ms-settings:recovery",
    "fresh start": "ms-settings:recovery",
    "advanced startup": "ms-settings:recovery",
    "startup repair": "ms-settings:recovery",
    "ransomware protection": "ms-settings:windowsdefender",
    "controlled folder access": "ms-settings:windowsdefender",
    "smartscreen": "ms-settings:windowsdefender",
    "app browser control": "ms-settings:windowsdefender",
    "exploit protection": "ms-settings:windowsdefender",
    "core isolation": "ms-settings:windowsdefender",
    "memory integrity": "ms-settings:windowsdefender",
    "tamper protection": "ms-settings:windowsdefender",
    "real time protection": "ms-settings:windowsdefender",
    "cloud protection": "ms-settings:windowsdefender",
    "scan": "ms-settings:windowsdefender",
    "quarantine": "ms-settings:windowsdefender",
    "protection history": "ms-settings:windowsdefender",
    "account protection": "ms-settings:windowsdefender",
    "security key": "ms-settings:signinoptions",
    "picture password": "ms-settings:signinoptions",
    "windows hello pin": "ms-settings:signinoptions",
    "lock screen apps": "ms-settings:personalization-lock",
    "screensaver": "ms-settings:themes",
    "screen saver": "ms-settings:themes",
    "desktop icons": "ms-settings:themes",
    "mouse buttons": "ms-settings:mousetouchpad",
    "double click": "ms-settings:mousetouchpad",
    "wheel": "ms-settings:mousetouchpad",
    "touchpad sensitivity": "ms-settings:devices-touchpad",
    "gestures": "ms-settings:devices-touchpad",
    "pen shortcuts": "ms-settings:pen",
    "handwriting": "ms-settings:pen",
    "speech recognition": "ms-settings:speech",
    "text suggestions": "ms-settings:typing",
    "multilingual text": "ms-settings:typing",
    "language pack": "ms-settings:regionlanguage",
    "preferred languages": "ms-settings:regionlanguage",
    "display language": "ms-settings:regionlanguage",
    "windows display language": "ms-settings:regionlanguage",
    "currency": "ms-settings:regionlanguage",
    "number format": "ms-settings:regionlanguage",
    "first day of week": "ms-settings:regionlanguage",
    "additional clocks": "ms-settings:dateandtime",
    "internet time": "ms-settings:dateandtime",
    "daylight saving": "ms-settings:dateandtime",
    "auto time zone": "ms-settings:dateandtime",
    "set time automatically": "ms-settings:dateandtime",
    "microphone array": "ms-settings:sound",
    "headphones": "ms-settings:sound",
    "earbuds": "ms-settings:sound",
    "bluetooth audio": "ms-settings:sound",
    "sound enhancements": "ms-settings:sound",
    "audio enhancements": "ms-settings:sound",
    "loudness": "ms-settings:sound",
    "bass boost": "ms-settings:sound",
    "microphone boost": "ms-settings:sound",
    "app execution aliases": "ms-settings:appsfeatures",
    "archive apps": "ms-settings:appsfeatures",
    "app sizes": "ms-settings:appsfeatures",
    "storage usage": "ms-settings:storagesense",
    "disks volumes": "ms-settings:storagesense",
    "disks and volumes": "ms-settings:storagesense",
    "removable storage": "ms-settings:usb",
    "usb drives": "ms-settings:usb",
    "autoplay removable": "ms-settings:autoplay",
    "default storage": "ms-settings:storagesense",
    "save locations": "ms-settings:storagesense",
    "where new content": "ms-settings:storagesense",
    "offline files": "ms-settings:sync",
    "sync center": "ms-settings:sync",
    "work folders": "ms-settings:sync",
    "shared folders": "ms-settings:network-status",
    "network sharing": "ms-settings:network-status",
    "file sharing": "ms-settings:network-status",
    "printer sharing": "ms-settings:network-status",
    "public folder": "ms-settings:network-status",
    "media streaming": "ms-settings:network-status",
    "remote assistance": "ms-settings:remotedesktop",
    "remote": "ms-settings:remotedesktop",
    "user accounts": "ms-settings:otherusers",
    "family safety": "ms-settings:family-group",
    "parental controls": "ms-settings:family-group",
    "child account": "ms-settings:family-group",
    "kiosk": "ms-settings:otherusers",
    "assigned access": "ms-settings:otherusers",
    "tablet mode": "ms-settings:tabletmode",
    "rotation": "ms-settings:display",
    "orientation": "ms-settings:display",
    "landscape": "ms-settings:display",
    "portrait": "ms-settings:display",
    "night light schedule": "ms-settings:nightlight",
    "color calibration": "ms-settings:display",
    "display calibration": "ms-settings:display",
    "clear type": "ms-settings:fonts",
    "font smoothing": "ms-settings:fonts",
    "hdr video": "ms-settings:videoplayback",
    "dolby vision": "ms-settings:videoplayback",
    "dolby atmos": "ms-settings:sound",
    "spatial audio": "ms-settings:sound",
    "windows sonic": "ms-settings:sound",
    "headphone virtualization": "ms-settings:sound",
    "gpu": "ms-settings:display-advancedgraphics",
    "graphics performance": "ms-settings:display-advancedgraphics",
    "hardware accelerated gpu": "ms-settings:display-advancedgraphics",
    "variable refresh": "ms-settings:display-advanced",
    "xbox": "ms-settings:gaming-gamebar",
    "game bar shortcuts": "ms-settings:gaming-gamebar",
    "captures folder": "ms-settings:gaming-gamedvr",
    "recordings": "ms-settings:gaming-gamedvr",
    "background recording": "ms-settings:gaming-gamedvr",
    "mouse keys": "ms-settings:easeofaccess-mouse",
    "high contrast themes": "ms-settings:easeofaccess-highcontrast",
    "color blindness": "ms-settings:easeofaccess-colorfilter",
    "magnifier zoom": "ms-settings:easeofaccess-magnifier",
    "focus sessions": "ms-settings:quiethours",
    "focus timer": "ms-settings:quiethours",
    "widgets": "ms-settings:taskbar",
    "weather": "ms-settings:taskbar",
    "news": "ms-settings:taskbar",
    "copilot": "ms-settings:privacy",
    "recall": "ms-settings:privacy",
    "windows studio effects": "ms-settings:camera",
    "studio effects": "ms-settings:camera",
    "eye contact": "ms-settings:camera",
    "background blur": "ms-settings:camera",
    "auto framing": "ms-settings:camera",
    "voice focus": "ms-settings:camera",
    "caption style": "ms-settings:easeofaccess-closedcaptioning",
    "subtitles style": "ms-settings:easeofaccess-closedcaptioning",
    "hearing aid": "ms-settings:easeofaccess-hearing",
    "mono": "ms-settings:easeofaccess-audio",
    "visual alerts": "ms-settings:easeofaccess-visualeffects",
    "snap layouts": "ms-settings:multitasking",
    "snap assist": "ms-settings:multitasking",
    "snap groups": "ms-settings:multitasking",
    "window snapping": "ms-settings:multitasking",
    "title bar shake": "ms-settings:multitasking",
    "aero shake": "ms-settings:multitasking",
    "virtual desktops": "ms-settings:multitasking",
    "timeline": "ms-settings:multitasking",
    "taskbar behaviors": "ms-settings:taskbar",
    "system tray": "ms-settings:taskbar",
    "overflow": "ms-settings:taskbar",
    "notification area": "ms-settings:taskbar",
    "quick": "ms-settings:notifications",
    "action center": "ms-settings:notifications",
    "start folders": "ms-settings:personalization-start",
    "recent apps": "ms-settings:personalization-start",
    "most used apps": "ms-settings:personalization-start",
    "search history": "ms-settings:search-permissions",
    "cloud search": "ms-settings:search-permissions",
    "safe search": "ms-settings:search-permissions",
    "search highlights": "ms-settings:search",
    "windows search": "ms-settings:search",
    "indexing": "ms-settings:search",
    "recycle bin": "ms-settings:storagesense",
    "desktop background": "ms-settings:personalization-background",
    "slideshow": "ms-settings:personalization-background",
    "spotlight": "ms-settings:personalization-lock",
    "windows spotlight": "ms-settings:personalization-lock",
    "accent": "ms-settings:personalization-colors",
    "transparency": "ms-settings:personalization-colors",
    "animations": "ms-settings:easeofaccess-visualeffects",
    "battery health": "ms-settings:batterysaver",
    "charging": "ms-settings:batterysaver",
    "optimized charging": "ms-settings:batterysaver",
    "smart charging": "ms-settings:batterysaver",
    "power plan": "ms-settings:powersleep",
    "power plans": "ms-settings:powersleep",
    "balanced power": "ms-settings:powersleep",
    "high performance": "ms-settings:powersleep",
    "fast startup": "ms-settings:powersleep",
    "hybrid sleep": "ms-settings:powersleep",
    "hibernation": "ms-settings:powersleep",
    "wake timers": "ms-settings:powersleep",
    # Round10 exact pages (crazy269): update/store/
    # sign-in/taskbar/start/mode/mouse/touchpad/typing/
    # audio/display/battery/storage/device/network/
    # cellular/location/privacy/speech/accessibility/
    # optional-feature/developer/insider/troubleshoot/
    # account/sync/family/language/time/search/presence/
    # brightness/usb/default/maps/cross-device/project/
    # clipboard/voice/caption/hello/personalization/
    # notification/power/sharing/remote/defender subpages
    # had no landing; one exact page each.
    "installed updates": "ms-settings:windowsupdate",
    "feature update": "ms-settings:windowsupdate",
    "quality update": "ms-settings:windowsupdate",
    "microsoft store": "ms-settings:appsfeatures",
    "store apps": "ms-settings:appsfeatures",
    "app updates": "ms-settings:appsfeatures",
    "signin options": "ms-settings:signinoptions",
    "require sign in": "ms-settings:signinoptions",
    "priority notifications": "ms-settings:notifications",
    "automatic rules": "ms-settings:quiethours",
    "taskbar corner icons": "ms-settings:taskbar",
    "taskbar corner overflow": "ms-settings:taskbar",
    "pen menu": "ms-settings:pen",
    "touch keyboard": "ms-settings:typing",
    "virtual touchpad": "ms-settings:devices-touchpad",
    "start layout": "ms-settings:personalization-start",
    "pinned apps": "ms-settings:personalization-start",
    "recommended section": "ms-settings:personalization-start",
    "choose your mode": "ms-settings:personalization-colors",
    "app mode": "ms-settings:personalization-colors",
    "windows mode": "ms-settings:personalization-colors",
    "background picture": "ms-settings:personalization-background",
    "lock screen status": "ms-settings:personalization-lock",
    "lock screen picture": "ms-settings:personalization-lock",
    "mouse primary button": "ms-settings:mousetouchpad",
    "scroll lines": "ms-settings:mousetouchpad",
    "inactive windows scroll": "ms-settings:mousetouchpad",
    "touchpad taps": "ms-settings:devices-touchpad",
    "three finger gestures": "ms-settings:devices-touchpad",
    "four finger gestures": "ms-settings:devices-touchpad",
    "typing insights": "ms-settings:typing",
    "hardware keyboard": "ms-settings:typing",
    "onscreen keyboard": "ms-settings:easeofaccess-keyboard",
    "pen feedback": "ms-settings:pen",
    "audio output": "ms-settings:sound",
    "audio input": "ms-settings:sound",
    "microphone volume": "ms-settings:sound",
    "speaker volume": "ms-settings:sound",
    "stereo mix": "ms-settings:sound",
    "line in": "ms-settings:sound",
    "night light strength": "ms-settings:nightlight",
    "color profile": "ms-settings:display",
    "icc profile": "ms-settings:display",
    "hdr display": "ms-settings:display",
    "auto color management": "ms-settings:display",
    "battery saver threshold": "ms-settings:batterysaver",
    "power usage": "ms-settings:batterysaver",
    "energy usage": "ms-settings:batterysaver",
    "storage spaces": "ms-settings:storagesense",
    "disk cleanup": "ms-settings:storagesense",
    "backup options": "ms-settings:backup",
    "restore files": "ms-settings:backup",
    "system restore point": "ms-settings:recovery",
    "connected devices": "ms-settings:bluetooth",
    "add device": "ms-settings:bluetooth",
    "add printer": "ms-settings:printers",
    "printer properties": "ms-settings:printers",
    "bluetooth discoverable": "ms-settings:bluetooth",
    "random hardware addresses": "ms-settings:network-wifi",
    "metered connection": "ms-settings:datausage",
    "data limit": "ms-settings:datausage",
    "proxy setup script": "ms-settings:network-proxy",
    "automatic proxy": "ms-settings:network-proxy",
    "network profile": "ms-settings:network-status",
    "public network": "ms-settings:network-status",
    "private network": "ms-settings:network-status",
    "cellular data": "ms-settings:network-cellular",
    "esim": "ms-settings:network-cellular",
    "sim pin": "ms-settings:network-cellular",
    "location default": "ms-settings:privacy-location",
    "geofencing": "ms-settings:privacy-location",
    "feedback frequency": "ms-settings:privacy-feedback",
    "tailored experiences": "ms-settings:privacy-general",
    "speech voices": "ms-settings:speech",
    "text to speech": "ms-settings:speech",
    "magnifier lens": "ms-settings:easeofaccess-magnifier",
    "keyboard accessibility": "ms-settings:easeofaccess-keyboard",
    "mouse accessibility": "ms-settings:easeofaccess-mouse",
    "windows sandbox": "ms-settings:optionalfeatures",
    "hyper v": "ms-settings:optionalfeatures",
    "virtual machine platform": "ms-settings:optionalfeatures",
    "wsl": "ms-settings:optionalfeatures",
    "windows subsystem linux": "ms-settings:optionalfeatures",
    "containers": "ms-settings:optionalfeatures",
    "developer mode": "ms-settings:developers",
    "insider preview builds": "ms-settings:windowsinsider",
    "delivery optimization advanced": "ms-settings:delivery-optimization",
    "troubleshoot network": "ms-settings:troubleshoot",
    "troubleshoot audio": "ms-settings:troubleshoot",
    "activation troubleshoot": "ms-settings:activation",
    "account picture": "ms-settings:yourinfo",
    "calendar accounts": "ms-settings:emailandaccounts",
    "contacts accounts": "ms-settings:emailandaccounts",
    "sync your": "ms-settings:sync",
    "family members": "ms-settings:family-group",
    "other people": "ms-settings:otherusers",
    "passwordless": "ms-settings:signinoptions",
    "language options": "ms-settings:regionlanguage",
    "speech pack": "ms-settings:speech",
    "measurement system": "ms-settings:regionlanguage",
    "calendar format": "ms-settings:regionlanguage",
    "week starts": "ms-settings:regionlanguage",
    "time sync": "ms-settings:dateandtime",
    "sync clock": "ms-settings:dateandtime",
    "time server": "ms-settings:dateandtime",
    "enhanced search": "ms-settings:search",
    "classic search": "ms-settings:search",
    "find my files": "ms-settings:search",
    "presence sensing": "ms-settings:privacy",
    "wake on approach": "ms-settings:privacy",
    "lock on leave": "ms-settings:privacy",
    "adaptive brightness": "ms-settings:display",
    "content adaptive brightness": "ms-settings:display",
    "usb notifications": "ms-settings:usb",
    "autoplay defaults": "ms-settings:autoplay",
    "default apps by file type": "ms-settings:defaultapps",
    "offline maps download": "ms-settings:maps",
    "maps updates": "ms-settings:maps",
    "cross device copy paste": "ms-settings:crossdevice",
    "resume apps": "ms-settings:crossdevice",
    "miracast": "ms-settings:project",
    "cast": "ms-settings:project",
    "suggested actions": "ms-settings:clipboard",
    "voice access commands": "ms-settings:easeofaccess-voiceaccess",
    "live captions language": "ms-settings:easeofaccess-closedcaptioning",
    "windows hello face": "ms-settings:signinoptions",
    "hello fingerprint": "ms-settings:signinoptions",
    "fido key": "ms-settings:signinoptions",
    "screensaver timeout": "ms-settings:themes",
    "desktop icon": "ms-settings:themes",
    "taskbar search box": "ms-settings:taskbar",
    "taskbar alignment": "ms-settings:taskbar",
    "taskbar badges": "ms-settings:taskbar",
    "start recommended": "ms-settings:personalization-start",
    "widgets board": "ms-settings:taskbar",
    "notification banners": "ms-settings:notifications",
    "notification sounds": "ms-settings:notifications",
    "app notifications": "ms-settings:notifications",
    "energy saver threshold": "ms-settings:batterysaver",
    "display sleep": "ms-settings:powersleep",
    "pc sleep": "ms-settings:powersleep",
    "network discovery": "ms-settings:network-status",
    "remote desktop users": "ms-settings:remotedesktop",
    "smart app control": "ms-settings:windowsdefender",
    "reputation based protection": "ms-settings:windowsdefender",
    "potentially unwanted apps": "ms-settings:windowsdefender",
    "attack surface reduction": "ms-settings:windowsdefender",
    "defender offline scan": "ms-settings:windowsdefender",
    "full scan": "ms-settings:windowsdefender",
    "quick scan": "ms-settings:windowsdefender",
    "custom scan": "ms-settings:windowsdefender",
    "firewall inbound": "ms-settings:windowsdefender",
    "firewall outbound": "ms-settings:windowsdefender",
    "domain firewall": "ms-settings:windowsdefender",
    "private firewall": "ms-settings:windowsdefender",
    "public firewall": "ms-settings:windowsdefender",
    "protection updates": "ms-settings:windowsdefender",
    "vulnerable driver blocklist": "ms-settings:windowsdefender",
    "kernel stack protection": "ms-settings:windowsdefender",
    "lsa protection": "ms-settings:windowsdefender",
    # Round11 exact pages (crazy304): update/device/
    # terminal/lock/theme/pointer/touchpad/pen/voice/
    # audio/display/battery/storage/device/network/
    # cellular/camera/privacy/accessibility/optional/
    # insider/troubleshoot/account/language/search/
    # presence/sign-in/taskbar/notification/desktop/
    # gpu/emoji/location/dnd subpages had no landing;
    # one exact page each (dnd is notifications,
    # distinct from the quiethours focus page).
    "windows update pause": "ms-settings:windowsupdate",
    "update restart": "ms-settings:windowsupdate",
    "restart options": "ms-settings:windowsupdate",
    "active hours": "ms-settings:windowsupdate",
    "update notifications": "ms-settings:windowsupdate",
    "metered updates": "ms-settings:windowsupdate",
    "delivery optimization download": "ms-settings:delivery-optimization",
    "device installation": "ms-settings:bluetooth",
    "driver installation": "ms-settings:windowsupdate",
    "app execution": "ms-settings:appsfeatures",
    "app aliases": "ms-settings:appsfeatures",
    "default terminal": "ms-settings:developers",
    "terminal": "ms-settings:developers",
    "console": "ms-settings:developers",
    "startup delay": "ms-settings:startupapps",
    "lock screen widgets": "ms-settings:personalization-lock",
    "lock screen notifications": "ms-settings:personalization-lock",
    "desktop wallpaper": "ms-settings:personalization-background",
    "theme colors": "ms-settings:personalization-colors",
    "dark theme": "ms-settings:personalization-colors",
    "light theme": "ms-settings:personalization-colors",
    "mouse pointer size": "ms-settings:easeofaccess-mousepointer",
    "pointer trails": "ms-settings:mousetouchpad",
    "mouse precision": "ms-settings:mousetouchpad",
    "touchpad scrolling": "ms-settings:devices-touchpad",
    "touchpad pinch": "ms-settings:devices-touchpad",
    "pen button": "ms-settings:pen",
    "pen pressure": "ms-settings:pen",
    "ink": "ms-settings:pen",
    "handwriting panel": "ms-settings:pen",
    "voice input": "ms-settings:speech",
    "speaker properties": "ms-settings:sound",
    "headphone properties": "ms-settings:sound",
    "equalizer": "ms-settings:sound",
    "display orientation": "ms-settings:display",
    "display rotation": "ms-settings:display",
    "brightness schedule": "ms-settings:display",
    "battery percentage": "ms-settings:batterysaver",
    "battery icon": "ms-settings:batterysaver",
    "storage cleanup": "ms-settings:storagesense",
    "temporary files cleanup": "ms-settings:storagesense",
    "bluetooth pairing": "ms-settings:bluetooth",
    "paired devices": "ms-settings:bluetooth",
    "printer queue": "ms-settings:printers",
    "scanner": "ms-settings:printers",
    "fax": "ms-settings:printers",
    "wifi properties": "ms-settings:network-wifi",
    "ethernet properties": "ms-settings:network-ethernet",
    "ipv4": "ms-settings:network",
    "ipv6": "ms-settings:network",
    "hotspot band": "ms-settings:network-mobilehotspot",
    "vpn connection": "ms-settings:network-vpn",
    "cellular roaming": "ms-settings:network-cellular",
    "data roaming": "ms-settings:network-cellular",
    "camera roll": "ms-settings:camera",
    "diagnostic data": "ms-settings:privacy-feedback",
    "inking typing": "ms-settings:privacy-speechtyping",
    "narrator voice": "ms-settings:easeofaccess-narrator",
    "narrator speed": "ms-settings:easeofaccess-narrator",
    "captions style": "ms-settings:easeofaccess-closedcaptioning",
    "text cursor indicator": "ms-settings:easeofaccess-textcursor",
    "sandbox": "ms-settings:optionalfeatures",
    "hypervisor": "ms-settings:optionalfeatures",
    "virtualization": "ms-settings:optionalfeatures",
    "insider": "ms-settings:windowsinsider",
    "preview builds": "ms-settings:windowsinsider",
    "recommended troubleshooters": "ms-settings:troubleshoot",
    "activation key": "ms-settings:activation",
    "account sync": "ms-settings:sync",
    "input language": "ms-settings:regionlanguage",
    "search indexing": "ms-settings:search",
    "presence": "ms-settings:privacy",
    "fingerprint sign in": "ms-settings:signinoptions",
    "face sign in": "ms-settings:signinoptions",
    "pin sign in": "ms-settings:signinoptions",
    "taskbar icons": "ms-settings:taskbar",
    "notification center": "ms-settings:notifications",
    "news widgets": "ms-settings:taskbar",
    "weather widget": "ms-settings:taskbar",
    "virtual desktop": "ms-settings:multitasking",
    "gpu scheduling": "ms-settings:display-advancedgraphics",
    "emoji panel": "ms-settings:typing",
    "location tracking": "ms-settings:privacy-location",
    "dnd": "ms-settings:notifications",
    "device": "ms-settings:bluetooth",
    "otherusers": "ms-settings:otherusers",
    "account": "ms-settings:emailandaccounts",
    # Round12 exact pages (crazy322): update/ai/recall/
    # network/cast/color/sound/battery/storage/default/
    # keyboard/cursor/pointer/touchpad/pen/accessibility/
    # dnd-automatic/taskbar/start/lock/passkey/privacy/
    # diagnostics/maps/phone/project/remote/gaming/
    # developer/insider/activation/troubleshoot/
    # recovery/backup/about/copilot/camera/hdr/gpu/
    # audio-device/cursor/pointer/click/handwriting/
    # voice/eye/desktop/wallpaper/theme/battery/power/
    # lan/bridge/ip/mac/hotspot/vpn/proxy/shutter/bing/
    # sudo/long-paths/portal/console/capture/xbox
    # subpages had no landing; one exact page each
    # (dnd-automatic is notifications, distinct from
    # quiet hours, the reminder feature not present).
    "about windows edition": "ms-settings:about",
    "account recovery": "ms-settings:emailandaccounts",
    "activation digital license": "ms-settings:activation",
    "advanced color": "ms-settings:display",
    "ai components": "ms-settings:appsfeatures",
    "app volume mixer": "ms-settings:apps-volume",
    "audio device": "ms-settings:sound",
    "backup onedrive": "ms-settings:backup",
    "banner notifications": "ms-settings:notifications",
    "battery saver automatic": "ms-settings:batterysaver",
    "battery usage by app": "ms-settings:batterysaver",
    "bing search": "ms-settings:search",
    "bit depth": "ms-settings:sound",
    "bluetooth file transfer": "ms-settings:bluetooth",
    "camera privacy shutter": "ms-settings:privacy-webcam",
    "captions font": "ms-settings:easeofaccess-closedcaptioning",
    "capture audio": "ms-settings:gaming-gamedvr",
    "charging limit": "ms-settings:batterysaver",
    "click lock": "ms-settings:mousetouchpad",
    "color filter intensity": "ms-settings:easeofaccess-colorfilter",
    "color management": "ms-settings:display",
    "communication device": "ms-settings:sound",
    "copilot key": "ms-settings:typing",
    "creative filters": "ms-settings:camera",
    "cursor blink": "ms-settings:easeofaccess-textcursor",
    "cursor indicator color": "ms-settings:easeofaccess-textcursor",
    "default mail app": "ms-settings:defaultapps",
    "default maps app": "ms-settings:defaultapps",
    "default music player": "ms-settings:defaultapps",
    "default photo viewer": "ms-settings:defaultapps",
    "default playback device": "ms-settings:sound",
    "default recording device": "ms-settings:sound",
    "default video player": "ms-settings:defaultapps",
    "desktop icons size": "ms-settings:themes",
    "developer device portal": "ms-settings:developers",
    "developer long paths": "ms-settings:developers",
    "developer sudo": "ms-settings:developers",
    "device portal": "ms-settings:developers",
    "diagnostics viewer": "ms-settings:privacy-feedback",
    "disk properties": "ms-settings:storagesense",
    "dnd automatic": "ms-settings:notifications",
    "dns over https": "ms-settings:network",
    "do not disturb automatic": "ms-settings:notifications",
    "eye control calibration": "ms-settings:easeofaccess-eyecontrol",
    "feature experience pack": "ms-settings:windowsupdate",
    "feedback hub": "ms-settings:privacy-feedback",
    "filter keys shortcut": "ms-settings:easeofaccess-keyboard",
    "game bar widget": "ms-settings:gaming-gamebar",
    "gaming capture audio": "ms-settings:gaming-gamedvr",
    "gpu preference": "ms-settings:display-advancedgraphics",
    "graphics preference": "ms-settings:display-advancedgraphics",
    "handwriting recognition": "ms-settings:pen",
    "hdr calibration": "ms-settings:display",
    "high contrast shortcut": "ms-settings:easeofaccess-highcontrast",
    "hotspot share": "ms-settings:network-mobilehotspot",
    "insider channel": "ms-settings:windowsinsider",
    "installed apps size": "ms-settings:appsfeatures",
    "ip forwarding": "ms-settings:network-advancedsettings",
    "key repeat delay": "ms-settings:typing",
    "keyboard repeat": "ms-settings:typing",
    "legacy console": "ms-settings:developers",
    "live captions microphone": "ms-settings:easeofaccess-closedcaptioning",
    "lock screen slideshow": "ms-settings:personalization-lock",
    "lock screen timeout": "ms-settings:personalization-lock",
    "long paths": "ms-settings:developers",
    "magic packet": "ms-settings:network-ethernet",
    "magnifier follow": "ms-settings:easeofaccess-magnifier",
    "maps download region": "ms-settings:maps",
    "mobile device photos": "ms-settings:mobile-devices",
    "mouse pointer color": "ms-settings:easeofaccess-mousepointer",
    "mouse wheel": "ms-settings:mousetouchpad",
    "narrator shortcut": "ms-settings:easeofaccess-narrator",
    "network bridge": "ms-settings:network-advancedsettings",
    "notification history": "ms-settings:notifications",
    "notification priority apps": "ms-settings:notifications",
    "passkey": "ms-settings:signinoptions",
    "password expiry": "ms-settings:signinoptions",
    "pen eraser": "ms-settings:pen",
    "pen tilt": "ms-settings:pen",
    "phone link notifications": "ms-settings:mobile-devices",
    "pointer shadow": "ms-settings:mousetouchpad",
    "portrait light": "ms-settings:camera",
    "power plan balanced": "ms-settings:powersleep",
    "preview build channel": "ms-settings:windowsinsider",
    "privacy documents": "ms-settings:privacy-documents",
    "privacy downloads folder": "ms-settings:privacy-downloadsfolder",
    "privacy pictures library": "ms-settings:privacy-pictures",
    "private dns": "ms-settings:network",
    "product key change": "ms-settings:activation",
    "projecting permissions": "ms-settings:project",
    "proxy bypass": "ms-settings:network-proxy",
    "quick share": "ms-settings:crossdevice",
    "random mac": "ms-settings:network-wifi",
    "recall snapshots": "ms-settings:privacy",
    "recovery go back": "ms-settings:recovery",
    "recovery uninstall update": "ms-settings:recovery",
    "remote desktop port": "ms-settings:remotedesktop",
    "reset this pc options": "ms-settings:recovery",
    "sample rate": "ms-settings:sound",
    "sound mixer": "ms-settings:apps-volume",
    "start all apps": "ms-settings:personalization-start",
    "static ip": "ms-settings:network",
    "sticky keys shortcut": "ms-settings:easeofaccess-keyboard",
    "storage devices": "ms-settings:storagesense",
    "sudo": "ms-settings:developers",
    "taskbar auto hide": "ms-settings:taskbar",
    "taskbar clock": "ms-settings:taskbar",
    "taskbar combine buttons": "ms-settings:taskbar",
    "taskbar search icon": "ms-settings:taskbar",
    "taskbar seconds": "ms-settings:taskbar",
    "text cursor thickness": "ms-settings:easeofaccess-textcursor",
    "theme schedule": "ms-settings:personalization-colors",
    "touchpad palm rejection": "ms-settings:devices-touchpad",
    "troubleshoot bluetooth": "ms-settings:troubleshoot",
    "troubleshoot camera": "ms-settings:troubleshoot",
    "troubleshoot keyboard": "ms-settings:troubleshoot",
    "troubleshoot microphone": "ms-settings:troubleshoot",
    "troubleshoot printer": "ms-settings:troubleshoot",
    "troubleshoot windows update": "ms-settings:troubleshoot",
    "update download": "ms-settings:windowsupdate",
    "update install": "ms-settings:windowsupdate",
    "voice access shortcut": "ms-settings:easeofaccess-voiceaccess",
    "vpn kill switch": "ms-settings:network-vpn",
    "wake on lan": "ms-settings:network-ethernet",
    "wallpaper slideshow": "ms-settings:personalization-background",
    "wifi direct": "ms-settings:bluetooth",
    "windows backup app": "ms-settings:backup",
    "wireless display adapter": "ms-settings:project",
    "xbox networking fix": "ms-settings:gaming-xboxnetworking",
    # Round13 exact pages (crazy340): network/dialup/
    # dnd-submode/sounds/calendar/time/hello/encryption/
    # audio/typing/printer/privacy/workplace/developer/
    # project/cross-device/maps/accounts/cellular/
    # display/cursor/finger/accessibility/snap/gaming/
    # defaults/badges/sensing/security/update/delivery/
    # restart/preview/about/energy/cleanup/volume/proxy
    # subpages had no landing; one exact page each
    # (priority/alarms-only is notifications, distinct
    # from quiet hours, the absent reminder feature).
    "about pc": "ms-settings:about",
    "active hours": "ms-settings:windowsupdate",
    "advanced options": "ms-settings:windowsupdate",
    "alarms only": "ms-settings:notifications",
    "alt tab": "ms-settings:multitasking",
    "apn": "ms-settings:network-cellular",
    "app defaults": "ms-settings:defaultapps",
    "app execution aliases": "ms-settings:appsfeatures",
    "audio accessibility": "ms-settings:easeofaccess-audio",
    "automatic time": "ms-settings:dateandtime",
    "calendar sync": "ms-settings:privacy-calendar",
    "captures folder": "ms-settings:gaming-gamedvr",
    "cleanup": "ms-settings:storagesense",
    "cleanup schedule": "ms-settings:storagesense",
    "control center": "ms-settings:notifications",
    "cross device": "ms-settings:crossdevice",
    "cursor size": "ms-settings:easeofaccess-mousepointer",
    "data saver": "ms-settings:datausage",
    "default browser chrome": "ms-settings:defaultapps",
    "default printer": "ms-settings:printers",
    "delivery": "ms-settings:delivery-optimization",
    "delivery optimization": "ms-settings:delivery-optimization",
    "developers": "ms-settings:developers",
    "developers mode": "ms-settings:developers",
    "device performance": "ms-settings:windowsdefender",
    "device security": "ms-settings:windowsdefender",
    "dialup": "ms-settings:network-dialup",
    "display advanced": "ms-settings:display-advanced",
    "downloads cleanup": "ms-settings:storagesense",
    "echo cancellation": "ms-settings:sound",
    "email account": "ms-settings:emailandaccounts",
    "email accounts": "ms-settings:emailandaccounts",
    "encryption": "ms-settings:deviceencryption",
    "energy": "ms-settings:powersleep",
    "face": "ms-settings:signinoptions",
    "facial recognition": "ms-settings:signinoptions",
    "family options": "ms-settings:family-group",
    "firewall network": "ms-settings:windowsdefender",
    "four finger": "ms-settings:devices-touchpad",
    "four finger gesture": "ms-settings:devices-touchpad",
    "gaming keyboard": "ms-settings:gaming-gamebar",
    "hearing": "ms-settings:easeofaccess-hearing",
    "hearing aid": "ms-settings:easeofaccess-hearing",
    "hello": "ms-settings:signinoptions",
    "iris": "ms-settings:signinoptions",
    "iris unlock": "ms-settings:signinoptions",
    "known networks": "ms-settings:network-wifi",
    "light mode": "ms-settings:personalization-colors",
    "location privacy": "ms-settings:privacy-location",
    "loudness equalization": "ms-settings:sound",
    "maps": "ms-settings:maps",
    "maps offline": "ms-settings:maps",
    "mic boost": "ms-settings:sound",
    "mic privacy": "ms-settings:privacy-microphone",
    "mouse gaming": "ms-settings:mousetouchpad",
    "multitasking snap": "ms-settings:multitasking",
    "network name": "ms-settings:network-status",
    "network reset": "ms-settings:network-status",
    "noise suppression": "ms-settings:sound",
    "notification badges": "ms-settings:notifications",
    "notification center": "ms-settings:notifications",
    "notification sounds": "ms-settings:notifications",
    "pc nav": "ms-settings:about",
    "preview": "ms-settings:windowsinsider",
    "priority only": "ms-settings:notifications",
    "project": "ms-settings:project",
    "proxy server": "ms-settings:network-proxy",
    "recycle bin": "ms-settings:storagesense",
    "rename pc": "ms-settings:about",
    "restart": "ms-settings:windowsupdate",
    "roaming": "ms-settings:network-cellular",
    "sensing": "ms-settings:privacy",
    "snap": "ms-settings:multitasking",
    "swipe keyboard": "ms-settings:typing",
    "system sounds": "ms-settings:sound",
    "system volume": "ms-settings:sound",
    "temporary files": "ms-settings:storagesense",
    "three finger": "ms-settings:devices-touchpad",
    "three finger gesture": "ms-settings:devices-touchpad",
    "typing suggestions": "ms-settings:typing",
    "usb selective suspend": "ms-settings:usb",
    "virtual desktops": "ms-settings:multitasking",
    "virus threat": "ms-settings:windowsdefender",
    "wifi sense": "ms-settings:network-wifi",
    "work school": "ms-settings:workplace",
    "workplace": "ms-settings:workplace",
    "workplace account": "ms-settings:workplace",
    "volume": "ms-settings:sound",
    # Round14 exact pages (crazy358): network/display/
    # accessibility/audio/privacy/security/system/
    # accounts/language/dnd-submode/gaming/start
    # concepts had no landing; one exact page each,
    # and the same concept table drives state reads
    # and gated unsupported changes generally.
    "accessibility display": "ms-settings:easeofaccess-display",
    "account info access": "ms-settings:privacy-accountinfo",
    "account type": "ms-settings:yourinfo",
    "adaptive charging": "ms-settings:batterysaver",
    "admin account": "ms-settings:otherusers",
    "alarms and clock": "ms-settings:dateandtime",
    "alarms mode": "ms-settings:notifications",
    "antivirus": "ms-settings:windowsdefender",
    "app and browser control": "ms-settings:windowsdefender",
    "app archive": "ms-settings:appsfeatures",
    "app screen time": "ms-settings:batterysaver",
    "aspect ratio": "ms-settings:display",
    "audio codec": "ms-settings:sound",
    "audio devices": "ms-settings:sound",
    "automatic dnd": "ms-settings:notifications",
    "automatic sample submission": "ms-settings:windowsdefender",
    "automatic timezone": "ms-settings:dateandtime",
    "backup last": "ms-settings:backup",
    "battery cycle": "ms-settings:batterysaver",
    "battery cycle count": "ms-settings:batterysaver",
    "battery level": "ms-settings:batterysaver",
    "battery takke": "ms-settings:batterysaver",
    "battery temperature": "ms-settings:batterysaver",
    "bluetooth codec": "ms-settings:bluetooth",
    "bluetooth version": "ms-settings:bluetooth",
    "boot time": "ms-settings:about",
    "brightness and color": "ms-settings:display",
    "brightness level": "ms-settings:display",
    "brightness slider": "ms-settings:display",
    "broad file system access": "ms-settings:privacy-broadfilesystemaccess",
    "build number": "ms-settings:about",
    "calendar access": "ms-settings:privacy-calendar",
    "camera access": "ms-settings:privacy-webcam",
    "camera device": "ms-settings:camera",
    "camera permission": "ms-settings:privacy-webcam",
    "cellular signal": "ms-settings:network-cellular",
    "clock settings": "ms-settings:dateandtime",
    "color blindness filter": "ms-settings:easeofaccess-colorfilter",
    "color depth": "ms-settings:display-advanced",
    "computer name": "ms-settings:about",
    "console settings": "ms-settings:developers",
    "contacts access": "ms-settings:privacy-contacts",
    "cooling policy": "ms-settings:powersleep",
    "copilot button": "ms-settings:taskbar",
    "corner overflow": "ms-settings:taskbar",
    "cpu": "ms-settings:about",
    "cpu temperature": "ms-settings:about",
    "cpu usage": "ms-settings:about",
    "currency format": "ms-settings:regionlanguage",
    "cursor blink rate": "ms-settings:easeofaccess-textcursor",
    "cursor thickness": "ms-settings:easeofaccess-textcursor",
    "default graphics": "ms-settings:display-advancedgraphics",
    "default mic": "ms-settings:sound",
    "default pdf app": "ms-settings:defaultapps",
    "default save location": "ms-settings:storagesense",
    "default speaker": "ms-settings:sound",
    "defender version": "ms-settings:windowsdefender",
    "device pairing": "ms-settings:bluetooth",
    "device performance and health": "ms-settings:windowsdefender",
    "diagnostics feedback": "ms-settings:privacy-feedback",
    "dictation language": "ms-settings:speech",
    "digital license": "ms-settings:activation",
    "disk bharla": "ms-settings:storagesense",
    "disk space": "ms-settings:storagesense",
    "disk type": "ms-settings:storagesense",
    "display hz": "ms-settings:display-advanced",
    "display resolution": "ms-settings:display",
    "display scaling": "ms-settings:display",
    "dns server": "ms-settings:network",
    "double click speed": "ms-settings:mousetouchpad",
    "download speed": "ms-settings:network-status",
    "drive health": "ms-settings:storagesense",
    "email access": "ms-settings:privacy-email",
    "end task": "ms-settings:taskbar",
    "enhance pointer precision": "ms-settings:mousetouchpad",
    "environment variables": "ms-settings:about",
    "ethernet link": "ms-settings:network-ethernet",
    "external monitor": "ms-settings:display",
    "eye tracker access": "ms-settings:privacy-eyetracker",
    "fan speed": "ms-settings:about",
    "firewall and network protection": "ms-settings:windowsdefender",
    "firewall profile": "ms-settings:windowsdefender",
    "firmware settings": "ms-settings:recovery",
    "flash screen": "ms-settings:easeofaccess-audio",
    "focus session": "ms-settings:quiethours",
    "folder options": "ms-settings:storagesense",
    "font size": "ms-settings:fonts",
    "four finger swipe": "ms-settings:devices-touchpad",
    "free space": "ms-settings:storagesense",
    "game recordings": "ms-settings:gaming-gamedvr",
    "gaming mode": "ms-settings:gaming-gamemode",
    "gateway": "ms-settings:network-status",
    "gpu temperature": "ms-settings:display-advancedgraphics",
    "gpu usage": "ms-settings:display-advancedgraphics",
    "hello pin": "ms-settings:signinoptions",
    "hidden files": "ms-settings:storagesense",
    "hotspot devices": "ms-settings:network-mobilehotspot",
    "important notifications only": "ms-settings:notifications",
    "inactive scrolling": "ms-settings:mousetouchpad",
    "indexing options": "ms-settings:search",
    "inking and typing": "ms-settings:privacy-speechtyping",
    "insider build": "ms-settings:windowsinsider",
    "installed ram": "ms-settings:about",
    "ip address": "ms-settings:network-status",
    "ipv6 address": "ms-settings:network",
    "keyboard repeat rate": "ms-settings:typing",
    "landscape mode": "ms-settings:display",
    "last boot": "ms-settings:about",
    "last scan": "ms-settings:windowsdefender",
    "legacy components": "ms-settings:optionalfeatures",
    "link phone": "ms-settings:mobile-devices",
    "location access": "ms-settings:privacy-location",
    "location permission": "ms-settings:privacy-location",
    "mac address": "ms-settings:network-wifi",
    "make text bigger": "ms-settings:easeofaccess-display",
    "maximum processor state": "ms-settings:powersleep",
    "media features": "ms-settings:optionalfeatures",
    "messaging access": "ms-settings:privacy-messaging",
    "mic permission": "ms-settings:privacy-microphone",
    "microphone access": "ms-settings:privacy-microphone",
    "microphone properties": "ms-settings:sound",
    "microphone setup": "ms-settings:sound",
    "minimum processor state": "ms-settings:powersleep",
    "monitor size": "ms-settings:display",
    "network usage": "ms-settings:datausage",
    "news widget": "ms-settings:taskbar",
    "notification access": "ms-settings:notifications",
    "notification duration": "ms-settings:easeofaccess-visualeffects",
    "notification grouping": "ms-settings:notifications",
    "onedrive sync status": "ms-settings:backup",
    "other devices access": "ms-settings:privacy-otherdevices",
    "overflow icons": "ms-settings:taskbar",
    "page file": "ms-settings:about",
    "page file size": "ms-settings:about",
    "pair device": "ms-settings:bluetooth",
    "password protected sharing": "ms-settings:network-advancedsettings",
    "pci express power": "ms-settings:powersleep",
    "per app graphics": "ms-settings:display-advancedgraphics",
    "performance options": "ms-settings:about",
    "phone calls access": "ms-settings:privacy-phonecalls",
    "pinch zoom": "ms-settings:devices-touchpad",
    "ping": "ms-settings:network-status",
    "playback device": "ms-settings:sound",
    "pointer size": "ms-settings:easeofaccess-mousepointer",
    "portrait mode": "ms-settings:display",
    "power and battery": "ms-settings:powersleep",
    "printer ready": "ms-settings:printers",
    "priority mode": "ms-settings:notifications",
    "priority notifications only": "ms-settings:notifications",
    "privacy camera": "ms-settings:privacy-webcam",
    "processor": "ms-settings:about",
    "processor power": "ms-settings:powersleep",
    "processor security": "ms-settings:windowsdefender",
    "profile picture": "ms-settings:yourinfo",
    "projector": "ms-settings:project",
    "proxy address": "ms-settings:network-proxy",
    "proxy port": "ms-settings:network-proxy",
    "quick assist": "ms-settings:remotedesktop",
    "radios access": "ms-settings:privacy-radios",
    "ram usage": "ms-settings:about",
    "ram vapara": "ms-settings:about",
    "recently added apps": "ms-settings:personalization-start",
    "recommended apps": "ms-settings:personalization-start",
    "record game clips": "ms-settings:gaming-gamedvr",
    "recording device": "ms-settings:sound",
    "refresh hz": "ms-settings:display-advanced",
    "region format": "ms-settings:regionlanguage",
    "repeat callers": "ms-settings:notifications",
    "reputation protection": "ms-settings:windowsdefender",
    "restore point": "ms-settings:recovery",
    "restore points": "ms-settings:recovery",
    "scaling factor": "ms-settings:display",
    "scanner ready": "ms-settings:printers",
    "screen and sleep": "ms-settings:powersleep",
    "screen brightness": "ms-settings:display",
    "screen on time": "ms-settings:batterysaver",
    "screen resolution": "ms-settings:display",
    "screen size": "ms-settings:display",
    "scroll bars": "ms-settings:easeofaccess-visualeffects",
    "second display": "ms-settings:display",
    "secure boot": "ms-settings:windowsdefender",
    "show file extensions": "ms-settings:storagesense",
    "sleep button action": "ms-settings:powersleep",
    "smart status": "ms-settings:storagesense",
    "speaker setup": "ms-settings:sound",
    "starred contacts only": "ms-settings:notifications",
    "startup settings": "ms-settings:recovery",
    "startup sound": "ms-settings:sound",
    "storage rikama": "ms-settings:storagesense",
    "storage space": "ms-settings:storagesense",
    "sync settings": "ms-settings:sync",
    "system protection": "ms-settings:recovery",
    "system restore": "ms-settings:recovery",
    "system uptime": "ms-settings:about",
    "tasks access": "ms-settings:privacy-tasks",
    "text scaling": "ms-settings:easeofaccess-display",
    "three finger tap": "ms-settings:devices-touchpad",
    "time zone settings": "ms-settings:dateandtime",
    "toast notifications": "ms-settings:notifications",
    "touch keyboard button": "ms-settings:taskbar",
    "tpm": "ms-settings:windowsdefender",
    "tpm version": "ms-settings:windowsdefender",
    "uefi firmware": "ms-settings:recovery",
    "uninstall updates": "ms-settings:windowsupdate",
    "update check": "ms-settings:windowsupdate",
    "upload speed": "ms-settings:network-status",
    "usable ram": "ms-settings:about",
    "usb devices": "ms-settings:usb",
    "user account": "ms-settings:yourinfo",
    "virtual memory": "ms-settings:about",
    "virtual surround": "ms-settings:sound",
    "virus and threat protection": "ms-settings:windowsdefender",
    "volume level": "ms-settings:sound",
    "volume takke": "ms-settings:sound",
    "vpn ip": "ms-settings:network-vpn",
    "vpn server": "ms-settings:network-vpn",
    "wifi band": "ms-settings:network-wifi",
    "wifi channel": "ms-settings:network-wifi",
    "wifi generation": "ms-settings:network-wifi",
    "cloud delivered protection": "ms-settings:windowsdefender",
    "lid close action": "ms-settings:powersleep",
    "power button action": "ms-settings:powersleep",
    "wifi level": "ms-settings:network-wifi",
    "title bar": "ms-settings:personalization-colors",
    "mouse battery": "ms-settings:bluetooth",
    "keyboard battery": "ms-settings:bluetooth",
    "ssd": "ms-settings:storagesense",
    "hdd": "ms-settings:storagesense",
    "multiple monitors": "ms-settings:display",
    "news and interests": "ms-settings:taskbar",
    "hearing aids": "ms-settings:easeofaccess-hearing",
    "inactive window scrolling": "ms-settings:mousetouchpad",
    "documents library": "ms-settings:storagesense",
    "videos library": "ms-settings:storagesense",
    "new content save": "ms-settings:storagesense",
    "turn windows features on or off": "ms-settings:optionalfeatures",
    "windows subsystem for linux": "ms-settings:developers",
    "taskbar end task": "ms-settings:taskbar",
    "file explorer settings": "ms-settings:storagesense",
    "show hidden files": "ms-settings:storagesense",
    "file extensions": "ms-settings:storagesense",
    "default terminal app": "ms-settings:defaultapps",
    "windows terminal settings": "ms-settings:defaultapps",
    "powershell settings": "ms-settings:defaultapps",
    "command prompt settings": "ms-settings:defaultapps",
    "clipboard sync across devices": "ms-settings:clipboard",
    "alarms only mode": "ms-settings:notifications",
    "priority only mode": "ms-settings:notifications",
    "focus assist rules": "ms-settings:quiethours",
    "microphone recording gaming": "ms-settings:gaming-gamebar",
    "mouse settings gaming": "ms-settings:mousetouchpad",
    "keyboard settings gaming": "ms-settings:typing",
    "hardware gpu scheduling": "ms-settings:display-advancedgraphics",
    "privacy microphone": "ms-settings:privacy-microphone",
    "privacy location": "ms-settings:privacy-location",
    "privacy contacts": "ms-settings:privacy-contacts",
    "privacy calendar": "ms-settings:privacy-calendar",
    "privacy email": "ms-settings:privacy-email",
    "privacy messaging": "ms-settings:privacy-messaging",
    "privacy phone calls": "ms-settings:privacy-phonecalls",
    "privacy tasks": "ms-settings:privacy-tasks",
    "privacy videos": "ms-settings:privacy-videos",
    "privacy music": "ms-settings:privacy-musiclibrary",
    "privacy file system": "ms-settings:privacy-broadfilesystemaccess",
    "privacy background apps": "ms-settings:privacy-backgroundapps",
    "privacy app diagnostics": "ms-settings:privacy-appdiagnostics",
    "privacy automatic downloads": "ms-settings:privacy-automaticfiledownloads",
    "privacy activity history": "ms-settings:privacy-activityhistory",
    "privacy account info": "ms-settings:privacy-accountinfo",
    "privacy voice activation": "ms-settings:privacy-voiceactivation",
    "privacy eye tracker": "ms-settings:privacy-eyetracker",
    "privacy other devices": "ms-settings:privacy-otherdevices",
    "privacy radios": "ms-settings:privacy-radios",
    "privacy speech": "ms-settings:privacy-speech",
    "privacy inking": "ms-settings:privacy-speechtyping",
    "privacy feedback": "ms-settings:privacy-feedback",
    "inking privacy": "ms-settings:privacy-speechtyping",
    "battery recommendations": "ms-settings:batterysaver",
    "sleep button": "ms-settings:powersleep",
    "usb selective suspend settings": "ms-settings:usb",
    "automatic battery saver": "ms-settings:batterysaver",
    "display brightness settings": "ms-settings:display",
    "animation settings": "ms-settings:easeofaccess-visualeffects",
    "audio devices settings": "ms-settings:sound",
    "add bluetooth device": "ms-settings:bluetooth",
    "device pairing settings": "ms-settings:bluetooth",
    "mobile device settings": "ms-settings:mobile-devices",
    "title bar settings": "ms-settings:personalization-colors",
    "narrator commands": "ms-settings:easeofaccess-narrator",
    "magnifier commands": "ms-settings:easeofaccess-magnifier",
    "accessibility shortcuts": "ms-settings:easeofaccess",
    "keyboard shortcuts accessibility": "ms-settings:easeofaccess-keyboard",
    "flash notifications": "ms-settings:easeofaccess-audio",
    "captions color": "ms-settings:easeofaccess-closedcaptioning",
    "voice typing language": "ms-settings:speech",
    "dictation microphone": "ms-settings:speech",
    "tts voices": "ms-settings:speech",
    "default voice": "ms-settings:speech",
    "magnifier follow keyboard": "ms-settings:easeofaccess-magnifier",
    "magnifier follow text cursor": "ms-settings:easeofaccess-magnifier",
    "voice access microphone": "ms-settings:easeofaccess-voiceaccess",
    "voice access commands list": "ms-settings:easeofaccess-voiceaccess",
    "wifi protocol": "ms-settings:network-wifi",
    "wifi signal": "ms-settings:network-wifi",
    "windows edition": "ms-settings:about",
    "windows ink workspace": "ms-settings:pen",
    "windows license": "ms-settings:activation",
    "windows startup sound": "ms-settings:sound",
    "windows version": "ms-settings:about",
    "workgroup": "ms-settings:about",
}

# Precomputed once (run49-fix-c): _match_settings_page runs
# at the top of every desktop match, and rebuilding the
# sorted 1295-name alternation (~20KB) plus five f-string
# patterns around it -- then hashing each ~20KB string for
# the compiled-pattern cache -- cost ~0.1ms on every
# command, settings-shaped or not.  The patterns below are
# byte-identical to the ones the function built inline;
# only when they are built changed.
_SETTINGS_PAGES_ALT = "|".join(
    sorted(_SETTINGS_PAGES, key=len, reverse=True))
_SETTINGS_OPEN = (
    r"(?:kholo|khola|khol\s+do|ughda|ughad|"
    r"open\s+karo|open\s+kara|open|dakhva|dikhao|"
    r"dikha\s+do|dakhav|"
    r"ughadun\s+(?:dakhva|dakhav|dikhao)|"
    r"ughdun\s+(?:dakhva|dakhav|dikhao)|"
    r"dakhavun\s+(?:dya|do|de)|"
    # Round10 frames (crazy269).
    r"dakhavshil\s+ka|"
    # Round11 frames (crazy304): dakhavna show
    # verb is the same page-open.
    r"dakhavna|"
    # Round12 frames (crazy322).
    r"(?:ughadshil|kholshil)\s+ka|"
    r"open\s+karun\s+(?:dakhva|dakhav|dikhao)|"
    r"kholke\s+(?:dikhao|dakhva|dakhav)|"
    r"khol\s+(?:dakhva|dakhav|dikhao))"
    # Round11 softener tail (crazy304): kholo
    # zara/jara lands the same exact page.
    r"(?:\s+(?:na|zara|jara))?")
# Every pattern in this tuple contains the literal
# "setting", so a command without it cannot match any of
# them and the 1295-alternative scans are skipped whole.
_SETTINGS_PAGE_RES = tuple(re.compile(p) for p in (
    rf"^settings\s+(?:kholo|khol\s+do|ughda|ughad|"
    rf"open\s+karo)\s+"
    rf"(?P<p>{_SETTINGS_PAGES_ALT})\s+(?:wali|wala|page)$",
    # Round7 frames (crazy215): ki-setting singular,
    # dakhva/dikhao show verbs, jara/mala prefixes and
    # the settings-madhe-ja go-to frame land the page.
    rf"^(?:please\s+|jara\s+|zara\s+|mala\s+|"
    rf"mujhe\s+|krupaya\s+|kripya\s+)?"
    rf"(?P<p>{_SETTINGS_PAGES_ALT})\s+"
    rf"(?:chi\s+|che\s+|cha\s+|chya\s+|ki\s+|ke\s+|ka\s+|"
    rf"wali\s+|wala\s+)?"
    rf"(?:settings?\s+{_SETTINGS_OPEN}|"
    rf"settings\s+(?:pahije|pahijet)|"
    rf"settings\s+madhe\s+jayche\s+ahe|"
    rf"settings\s+ughdayche\s+ahet)$",
    rf"^(?P<p>{_SETTINGS_PAGES_ALT})\s+settings\s+"
    # Round10 go-to (crazy269).
    rf"(?:(?:madhe|paryant)\s+gheun\s+(?:ja|jao)|"
    # Round11 go-to (crazy304): par-le-jao,
    # me-le-chalo and madhe-gheun-chal land it.
    rf"(?:par|pe)\s+le\s+(?:jao|ja|chalo)|"
    rf"(?:me|mein|madhe)\s+le\s+(?:chalo|jao)|"
    rf"madhe\s+gheun\s+chal|"
    # Round12 go-to (crazy322): var/kade gheun ja.
    rf"(?:var|kade)\s+gheun\s+(?:ja|jao)|"
    rf"(?:madhe|me|mein|var|par|pe|la|kade)\s+"
    rf"(?:ja|jao|jaa))$",
    rf"^settings\s+(?:mein|me|madhe|in)\s+"
    rf"(?P<p>{_SETTINGS_PAGES_ALT})\s+{_SETTINGS_OPEN}$",
    rf"^(?:open|show)\s+(?:the\s+)?"
    rf"(?P<p>{_SETTINGS_PAGES_ALT})\s+"
    rf"settings(?:\s+page)?$",
))
# Bare page nouns need no "settings" word; these two run
# on every command exactly as before.
_SETTINGS_BARE_RES = tuple(re.compile(p) for p in (
    # Bare page noun: "wifi ughda" / "display kholo"
    # is that Settings page, never a fake app named
    # wifi/display (crazy76). Only unambiguous nouns:
    # bare "notifications" is the Win+N panel and
    # bare "camera" is the Camera app, so those need
    # the word "settings" to land on a page.
    r"^(?P<p>wifi|wi-fi|bluetooth|display|sound|"
    r"privacy|network|installed\s+apps|lock\s+screen|"
    r"themes|taskbar|backup|recovery|activation|"
    r"printer|printers|mouse|keyboard|touchpad|"
    r"default\s+apps|startup\s+apps|app\s+permissions|"
    r"windows\s+security|power\s+and\s+sleep|"
    r"privacy\s+and\s+security|apps\s+and\s+features|"
    r"printers\s+and\s+scanners|"
    # Round6 category pairs (crazy197) likewise.
    r"network\s+and\s+internet|"
    r"bluetooth\s+and\s+devices|"
    r"display\s+and\s+brightness|"
    r"sound\s+and\s+volume|"
    r"notifications\s+and\s+actions|"
    r"startup\s+programs|power\s+mode|"
    # Round7 category pairs (crazy215) likewise.
    r"time\s+and\s+language|"
    r"language\s+and\s+region|"
    r"region\s+and\s+language|"
    r"update\s+and\s+security|"
    r"email\s+and\s+accounts|"
    r"family\s+and\s+other\s+users|"
    r"pen\s+and\s+windows\s+ink|"
    rf"troubleshoot|accounts|storage|battery)\s+"
    rf"{_SETTINGS_OPEN}$",
    r"^(?:open|show)\s+(?:the\s+)?"
    r"(?P<p>wifi|wi-fi|bluetooth|display|sound|"
    r"privacy|network|installed\s+apps|lock\s+screen|"
    r"themes|taskbar|backup|recovery)$",
))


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
    # "setting" gate: the five page-name patterns all
    # contain that literal, so without it only the bare
    # noun patterns can match (run49-fix-c; patterns are
    # precompiled above, verdicts unchanged).
    m = None
    if "setting" in low:
        for _pat in _SETTINGS_PAGE_RES:
            m = _pat.match(low)
            if m:
                break
    if not m:
        for _pat in _SETTINGS_BARE_RES:
            m = _pat.match(low)
            if m:
                break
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
                r"(?:karo|kara|kar\s+do|karun\s+taka)$", low) \
            or re.match(
            r"^lock\s+(?:screen\s+)?"
            r"(?:karo|kara|kar\s+do|karun\s+taka)$",
            low) or re.match(
            r"^lock\s+screen\s+(?:kara|karo|karun\s+taka)$",
            low):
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
            or re.match(
                r"^desktop\s+(?:dikhao|dakhva|dakhav|"
                r"show\s+karo|var\s+ja)$", low):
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
                   # Round11 snap spellings (crazy304):
                   # ujvikade and Hindi baayein/daayein.
                   "baayein": "left", "daayein": "right",
                   "right": "right", "ujvikade": "right",
                   "ujavikade": "right", "ujavi": "right",
                   "ujvya": "right", "ujavya": "right"}
    _vert_words = {"top": "top", "upar": "top", "var": "top",
                   "bottom": "bottom", "khali": "bottom",
                   "niche": "bottom", "neeche": "bottom",
                   # Round9 bajula/kopyat forms (crazy251).
                   "varchya": "top", "khalchya": "bottom"}
    _snap_allowed = (
        {"snap", "window", "khidki", "the", "this", "to",
         "ko", "side", "karo", "kara", "kar", "do", "aadhi",
         "aadha", "ardhi", "ardha", "screen", "la",
         "bajula", "baju", "taka", "kopyat",
         # Round7 keep-verbs (crazy215).
         "theva", "thev", "rakho",
         # Round13 snap (crazy340): chipkav stick verb.
         "chipkav"}
        | set(_side_words) | set(_vert_words))
    if "snap" in _tokens or "aadhi" in _tokens \
            or "aadha" in _tokens or "ardhi" in _tokens \
            or "ardha" in _tokens or (
                # Bare side/vert keep-shape (crazy215):
                # "window davikade theva" / "khidki davikade
                # theva" / "window var theva" is the chord.
                ("window" in _tokens or "khidki" in _tokens)
                and set(_tokens) <= _snap_allowed
                and any(t in _side_words or t in _vert_words
                        for t in _tokens)):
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
                     or "khidki" in _tokens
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
        if verts == {"top"} and not sides \
                and set(_tokens) <= _snap_allowed:
            # Snap-to-top is the maximise chord (crazy163).
            return _window_plan("snap_top", ["win+up"])
        if verts == {"bottom"} and not sides \
                and "chipkav" in _tokens \
                and set(_tokens) <= _snap_allowed:
            # Round13 snap (crazy340): khali chipkav is
            # the minimise chord, same as khali taka.
            return _window_plan("snap_bottom", ["win+down"])
    if re.fullmatch(
            r"(?:hi\s+)?(?:window|khidki)\s+(?:close|band)\s+"
            r"(?:karo|kara|kar\s+do|kar)|"
            r"current\s+window\s+close"
            r"(?:\s+(?:karo|kara|kar\s+do))?",
            low):
        # Foreground-window close, same Alt+F4 as the EN
        # "close window" shape (crazy163); hi/khidki/current
        # identity is the same foreground window (crazy215).
        return _window_plan("close", ["alt+f4"])
    _lahan215 = re.fullmatch(
        r"(?:window|khidki)\s+"
        r"(lahan|lahani|mothi|motha|chhoti)\s+"
        r"(?:kara|karo|kar)|"
        # Round13 snap (crazy340): window lapva hides
        # (minimises) the foreground window.
        r"(?:window|khidki)\s+(lapva)", low)
    if _lahan215:
        # Lahan/mothi is minimise/maximise (crazy215).
        _min215 = (_lahan215.group(1) or _lahan215.group(2)) \
            in ("lahan", "lahani", "chhoti", "lapva")
        return _window_plan(
            "minimize" if _min215 else "maximize",
            ["win+down" if _min215 else "win+up"])
    if re.fullmatch(
            r"(?:window|khidki)\s+(?:minimize|minimise)\s+"
            r"karun\s+(?:taka|tak|de)", low):
        return _window_plan("minimize", ["win+down"])
    _half215 = re.fullmatch(
        r"move\s+(?:the\s+|this\s+)?window\s+to\s+"
        r"(?:the\s+)?(left|right)(?:\s+half)?", low)
    if _half215:
        return _window_plan(
            f"snap_{_half215.group(1)}",
            [f"win+{_half215.group(1)}"])
    if re.fullmatch(
            r"(?:move\s+(?:this\s+|the\s+)?window\s+to\s+"
            r"(?:the\s+)?(?:second|next|other)\s+"
            r"(?:monitor|screen|display)|"
            r"window\s+(?:ko\s+)?(?:dusri|dusrya|dusre|next|"
            r"second|other)\s+"
            r"(?:screen|monitor)\s+(?:pe|par|var)\s+"
            r"(?:bhejo|pathav|bhej\s+do|pathva|taka|tak|"
            r"theva|thev))", low):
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
            r"(?:kholo|dikhao|dakhva|ughda|ughad|"
            r"open\s+karo))", low):
        # Task View is Win+Tab, never an app to launch.
        return _window_plan("task_view", ["win+tab"])
    if re.fullmatch(
            r"(?:alt\s*tab\s+(?:karo|kara|kar\s+do|kar)|"
            r"window\s+switch\s+(?:kara|karo|kar)|"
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
    # Round9 desktop chords (crazy251): virtual-desktop
    # next/new/previous, minimise-all, window-khali-taka
    # and clipboard-paste are fixed OS chords.
    _desk251 = re.fullmatch(
        r"(?:dusra|pudhcha|agla)\s+desktop\s+"
        r"(?:ughda|ughad|kholo|dakhva|dikhao)|"
        r"(?:nava|navin)\s+desktop\s+(?:banva|banao|banav)|"
        # Round12 desktop chords (crazy322):
        # task-view-madhe, saglya-khidkya dakhva, sagla
        # desktop, sab/sarva windows lahan, monitor
        # left/right/davya/ujvya pathva, copy/ithe paste.
        r"task\s+view\s+madhe\s+ja|"
        r"saglya\s+khidkya\s+dakhva|"
        r"sagla\s+desktop\s+dakhva|"
        r"sab\s+windows\s+chhoti\s+(?:karo|kara|kar)|"
        r"sarva\s+(?:window|windows)\s+lahan\s+"
        r"(?:kara|karo|kar)|"
        r"(?:window|khidki)\s+(?:left|right|davya|ujvya)\s+"
        r"monitor\s+var\s+pathva|"
        r"copy\s+kelele\s+paste\s+(?:kara|karo|kar)|"
        r"ithe\s+paste\s+(?:kara|karo|kar)|"
        r"clipboard\s+madhun\s+ithe\s+paste\s+"
        r"(?:kara|karo|kar)|"
        r"(?:magcha|pichla)\s+desktop\s+"
        r"(?:dakhva|dikhao|ughda)|"
        r"saglya\s+khidkya\s+(?:lahan\s+(?:kara|karo|kar)|"
        r"lapva)|"
        r"sarva\s+khidkya\s+lahan\s+(?:kara|karo|kar)|"
        r"(?:window|khidki)\s+khali\s+taka|"
        r"(?:window|khidki)\s+"
        r"(?:khalchya|varchya)\s+bajula\s+"
        r"(?:theva|thev|kara|karo)|"
        # Round10 snap (crazy269): ardhyat halves, Hindi
        # baayein/daayein/neeche, window-badla, monitor
        # pathva and clipboard-madhun paste.
        r"(?:window|khidki)\s+"
        r"(?:davya|ujvya|varchya|khalchya)\s+ardhyat\s+"
        r"(?:theva|thev|kara|karo|kar)|"
        r"(?:window|khidki)\s+"
        r"(?:baayein|daayein)\s+taraf\s+rakho|"
        r"(?:window|khidki)\s+neeche\s+rakho|"
        r"khidki\s+baayein\s+(?:karo|kara|kar)|"
        r"(?:window|khidki)\s+badla|"
        r"(?:window|khidki)\s+"
        r"(?:pudhchya|magchya|agla|pichla)\s+monitor\s+"
        r"var\s+pathva|"
        r"clipboard\s+(?:madhun\s+)?paste\s+"
        r"(?:kara|karo|kar)|"
        # Round11 desktop chords (crazy304): saglya-
        # windows lapva/khali is minimise-all and
        # show-desktop is Win+D, never a fake app.
        r"saglya\s+windows\s+(?:lapva|khali\s+"
        r"(?:kara|karo|kar))|"
        r"show\s+desktop\s+(?:kara|karo|kar)|"
        r"(?:window|khidki)\s+(?:daayein|baayein|upar)\s+"
        r"rakho|"
        # Round13 desktop chords (crazy340): saglya
        # window minimise is minimise-all.
        r"saglya\s+window\s+minimize\s+(?:kara|karo|kar)",
        low)
    if _desk251:
        _key251 = (
            "win+tab" if "khidkya dakhva" in low
            or low.startswith("task view")
            else "win+d" if low.startswith("sagla desktop")
            else "win+shift+left"
            if "left monitor" in low or "davya monitor" in low
            else "win+shift+right"
            if "right monitor" in low
            or "ujvya monitor" in low
            else "ctrl+v" if low.startswith(
                ("copy kelele paste", "ithe paste"))
            else "win+m" if low.startswith("sab windows")
            else "win+ctrl+d" if low.startswith(
                ("nava", "navin"))
            else "win+ctrl+left"
            if low.startswith(("magcha", "pichla"))
            else "win+m" if low.startswith(
                ("saglya", "sarva"))
            else "alt+tab" if low.endswith("badla")
            else "win+shift+right"
            if "pudhchya monitor" in low
            or "agla monitor" in low
            else "win+shift+left"
            if "magchya monitor" in low
            or "pichla monitor" in low
            else "win+d" if low.startswith("show desktop")
            else "win+m" if low.startswith("saglya windows")
            else "win+left" if "davya ardhyat" in low
            or "baayein" in low
            else "win+right" if "ujvya ardhyat" in low
            or "daayein" in low
            else "win+up" if "varchya" in low
            or " upar " in low
            else "win+down" if "khali" in low
            or "khalchya" in low or "neeche" in low
            else "ctrl+v" if low.startswith("clipboard")
            else "win+ctrl+right")
        return _window_plan("desktop_control", [_key251])
    # Clipboard history / notification panel are OS chords,
    # not apps to launch by those names.
    if re.fullmatch(
            r"copy\s+history\s+"
            r"(?:dakhva|dikhao|dakhav|kholo|ughda)", low):
        return DesktopPlan(
            "clipboard_history", "system_control",
            [RoutineStep("key", "win+v")], {})
    if re.fullmatch(
            r"(?:open\s+)?clipboard"
            r"(?:\s+(?:cha|ka|ki))?\s*"
            r"(?:history|itihas|itihaas)?"
            r"(?:\s+(?:kholo|khol\s+do|dikhao|dikha\s+do|"
            r"dakhva|dakhav|"
            r"open\s+karo|open\s+kar|ughda|ughad|show\s+karo))?",
            low) and (re.search(
                r"\b(?:history|itihas|itihaas)\b", low)
                or re.search(
                    r"\b(?:kholo|dikhao|dakhva|ughda|open)\b",
                    low)):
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
