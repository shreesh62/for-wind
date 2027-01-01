"""Profile memory: one SQLite file the user owns and can inspect.

Episodic events (what happened), semantic facts (what is true, with
source and date), preferences (how the user likes things). Full-text
search via FTS5; Devanagari text is normalised (NFC, zero-width
joiners stripped) and search falls back to substring matching, so
Hindi/Marathi memories are findable even where FTS tokenisation of
combining marks is imperfect.

Everything here is visible, editable and deletable from the panel
Memory screen: if it is not in this file, JARVIS does not know it.
No secrets ever enter memory (credential broker owns those).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from friday.re_gate import GatedRe as _GatedRe

# Shared compiled-pattern cache + long-text gates (see
# friday/re_gate.py), same as parser/desktop/secrets:
# plain re.* thrashes the stdlib 512-entry cache across
# the panel command lanes' combined pattern inventory,
# and recall re-checks every candidate row per command
# (run49-fix-c).
re = _GatedRe(re)  # type: ignore[assignment]

KINDS = ("event", "fact", "preference")
from friday.secrets_text import contains_secret as _contains_secret
from friday.secrets_text import redact as _redact_text
from friday.secrets_text import redact_obj as _redact_obj
from friday.verdict import is_finite_number as _is_finite_number

_SINGULAR = ("exam","favourite","favorite","colour","color","food",
  "name","helmet","bike","mood","blood group","sister","brother",
  "mother","father","college","school","city","birthday","phone",
  "sheher","rang","khana","janamdin","pata","naam","budget",
  "village","gaon","hometown",
  "address","gaana","film","identity")
_SUBJECT_MY = re.compile(
    r"(?:my|mera|meri|मेरा|मेरी)\s+(.+?)\s+(?:is|hai|है)\b")
_SUBJECT_IS = re.compile(r"(?:the\s+)?(.+?)\s+is\s+(?:now\s+)?(?:on\s+)?")
# One attribute across languages is one subject (crazy105):
# "my city is Pune" then "mera sheher Mumbai hai" accumulated
# both values because the subject keys differed ("city" vs
# "sheher Mumbai" -- the Hinglish copula-final shape put the
# value inside the key).  Canonicalise attribute tokens and
# take only the attribute from copula-final shapes.
_SUBJECT_SYNONYMS = {
    "sheher": "city", "shahar": "city", "rang": "colour",
    "color": "colour", "khana": "food", "khaana": "food",
    "gaana": "song", "gana": "song", "film": "movie",
    "naam": "name", "naav": "name", "janamdin": "birthday",
    "pata": "address", "vishay": "subjects",
    "subject": "subjects", "shaunk": "hobbies",
    "hobby": "hobbies", "behen": "sister", "bahin": "sister",
    "bhai": "brother", "bhau": "brother", "maa": "mother",
    "aai": "mother", "mom": "mother", "papa": "father",
    "dad": "father", "dost": "friend", "mitra": "friend",
    "pariksha": "exam", "kitaab": "book", "kitab": "book",
    "gaon": "village", "gaav": "village",
    "hometown": "village"}
_SUBJECT_VARIANTS = {}
for _variant, _canon in _SUBJECT_SYNONYMS.items():
    _SUBJECT_VARIANTS.setdefault(_canon, set()).add(_variant)
_SINGULAR_ATTRS = {
    "exam", "colour", "food", "name", "helmet", "bike",
    "mood", "sister", "brother", "mother", "father",
    "college", "school", "city", "birthday", "phone",
    "village",
    "budget", "address", "song", "movie", "book"}
_TOKEN_RE = re.compile(r"[^\s,.;:!?]+")
_CORRECTED_RE = re.compile(r"\b(now|not|ab|nahi|instead)\b")
_WS_RE = re.compile(r"\s+")
_REMEMBER_RE = re.compile(r"(?i)remember(?: that)? (.+)")
_MY_IS_RE = re.compile(r"(?i)my ([a-z ]{2,30}) is (.+)")


MAX_EVENT_CHARS = 20000
MAX_FACT_CHARS = 2000
MAX_PREFERENCE_VALUE_CHARS = 5000
_SECRET_KEYS = {"password", "passwd", "pwd", "passcode", "pin",
                "otp", "cvv", "secret", "api_key", "aadhaar",
                "aadhar", "pan", "ifsc", "upi", "token", "auth",
                "cookie", "session", "bearer"}


def _clean(value, max_chars: int) -> str:
    """Bounded encodable text; lone surrogates (which crash
    SQLite UTF-8 encoding mid-write) are replaced."""
    if not isinstance(value, str):
        return ""
    return value.encode("utf-8", "replace").decode(
        "utf-8")[:max_chars]


def _require(value, name: str, max_chars: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    if len(value) > max_chars:
        raise ValueError(f"{name} too long ({max_chars} char limit)")
    return _clean(value, max_chars)


def _optional_ts(value) -> float:
    if value is None:
        return time.time()
    if isinstance(value, bool) or \
            not isinstance(value, (int, float)) or \
            not _is_finite_number(value) or not (
            946684800 <= float(value) <= 4102444800):
        raise ValueError("ts must be a plausible finite timestamp")
    return float(value)


def _clamp_limit(value, default: int, maximum: int) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer")
    return max(0, min(value, maximum))


def _row_text(value) -> str:
    return value if isinstance(value, str) else ""


# _safe_row_text strip classes, compiled once instead of
# through the stdlib cache per candidate row.
_ROW_FLATTEN_RE = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u00a0\u1680"
    r"\u2000-\u200a\u2028\u2029\u202f\u205f"
    r"\u3000]")
_ROW_INVISIBLE_RE = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u17b4"
    r"\u17b5\u180e\u200b-\u200f\u202a-\u202e"
    r"\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff"
    r"\uffa0\ufff9-\ufffc"
    r"\U000e0000-\U000e007f"
    r"\U000e0100-\U000e01ef]")
_ROW_NONPRINTABLE_RE = re.compile(r"[^\x20-\x7e]")


# Bounded hash-keyed memo for _safe_row_text (run50-fix-a):
# recall lists every fact (twice: fact + preference lanes)
# on every memory question, and each row paid the full
# secret-redaction battery although its text is unchanged
# between commands -- 442 redact calls per recall at 201
# facts.  The transform is a pure function of (text, cap),
# so a hash of the input keys the redacted output; the raw
# row text itself is never retained as a key, a forgotten
# row simply stops being looked up, and the cache clears
# whole at the bound instead of growing with the store.
_SAFE_ROW_CACHE: Dict[tuple, str] = {}
_SAFE_ROW_CACHE_LOCK = threading.Lock()
_SAFE_ROW_CACHE_MAX = 8192


def _safe_row_text(value, cap: int = 5000) -> str:
    """Legacy/corrupt rows on the way out: bounded and
    secret-redacted, whatever was stored before the guards.

    Control/ANSI bytes in a corrupt row (crazy248) are
    stripped on the way out: a stored escape sequence
    must never reach recall, export or a terminal.
    Bidi-override/isolate and zero-width format characters
    (crazy266) are stripped the same way: they can spoof
    the displayed fact without changing its visible text,
    and a row of only invisible characters is blank.
    Word-joiner/arabic-letter-mark/soft-hyphen/combining-
    grapheme-joiner/Mongolian-vowel-separator invisibles
    (crazy287) join them; format characters are removed
    outright, not spaced, so a word split by one
    ("Pu<wj>ne") reads whole again.  Tag/variation-
    selector/interlinear-annotation/hangul-and-khmer
    filler/object-replacement invisibles (crazy337) join
    them, and embedded tab/newline in a corrupt row is
    flattened so recall never replays row structure.
    Unicode space/line/paragraph separators and C1
    controls (crazy355) flatten the same way: a row
    split by one never replays as structure either."""
    if not isinstance(value, str):
        return ""
    # Memo hit: same (text, cap) -> same redacted output.
    # Only short rows memoise; a long corrupt blob is rare
    # and hashing it costs as much as scanning it.
    _cache_key = None
    if len(value) <= 2000 and isinstance(cap, int) \
            and not isinstance(cap, bool):
        import hashlib
        _cache_key = (cap, hashlib.sha256(
            value.encode("utf-8", "surrogatepass")
        ).digest())
        with _SAFE_ROW_CACHE_LOCK:
            _hit = _SAFE_ROW_CACHE.get(_cache_key)
        if _hit is not None:
            return _hit
    try:
        bounded = value[:20000]
        if bounded.isascii() and not \
                _ROW_NONPRINTABLE_RE.search(bounded):
            # Both strip classes are non-printable /
            # non-ASCII only, so on printable ASCII they
            # are exact no-ops; recall pays them per
            # candidate row per command (run49-fix-c).
            # The secret redaction below still runs.
            cleaned = bounded
        else:
            cleaned = _ROW_FLATTEN_RE.sub(" ", bounded)
            cleaned = _ROW_INVISIBLE_RE.sub("", cleaned)
        # Owner-facing memory read: credentials/PII still
        # mask, but a code word the user asked JARVIS to
        # remember is recallable by its owner (log/prompt/
        # export lanes use the default and mask it).
        result = _redact_text(
            cleaned, keep_code_word_values=True)[:cap]
    except Exception:
        return "[redacted]"
    if _cache_key is not None:
        with _SAFE_ROW_CACHE_LOCK:
            if len(_SAFE_ROW_CACHE) >= _SAFE_ROW_CACHE_MAX:
                _SAFE_ROW_CACHE.clear()
            _SAFE_ROW_CACHE[_cache_key] = result
    return result


def _safe_row_id(value, cap: int = 256) -> str:
    """Internal identifier on the way out: verbatim, bounded.

    An id is a round-trip handle (list -> get/update/delete),
    not user text: running it through the secret redactor
    masked an all-digit uuid fact id as a card number, so
    delete-by-listed-id silently matched no row while the
    caller reported the fact retracted (suite7 flake).
    Text/source/value keep full secret redaction; only the
    handle is verbatim.  Non-strings and over-cap corrupt
    ids cannot round-trip through get/delete (same cap),
    so they surface as "" and fail honestly there."""
    if not isinstance(value, str) or len(value) > cap:
        return ""
    return value


def _row_plausible(ts, confidence=None) -> bool:
    """False for a corrupt row's implausible metadata.

    Writes clamp confidence to [0, 1] and bound ts, so a
    row outside those bounds (crazy248: far-future or
    negative ts, confidence 1e9/-3) was never written by
    this store and is quarantined from recall beside its
    healthy neighbours.  Legacy small/NULL ts and NULL
    confidence stay recallable."""
    if ts is not None:
        if isinstance(ts, bool) or not isinstance(
                ts, (int, float)) or \
                not _is_finite_number(ts) or \
                float(ts) < 0 or float(ts) > 4102444800:
            return False
    if confidence is not None:
        if isinstance(confidence, bool) or not isinstance(
                confidence, (int, float)) or \
                not _is_finite_number(confidence) or \
                not (0.0 <= float(confidence) <= 1.0):
            return False
    return True


def _meta_plausible(*values) -> bool:
    """False for corrupt non-text metadata (crazy337):
    a blob source/norm was never written by this store,
    so the row is quarantined from recall beside its
    healthy neighbours, like implausible ts/confidence.
    NULL metadata stays recallable (legacy rows).
    Empty/blank id/source/norm (crazy355) was never
    written either: writes always mint an id and a
    source, so a blank one is quarantined the same way."""
    return all(v is None or (isinstance(v, str)
                             and v.strip())
               for v in values)


def _safe_ts(value):
    if isinstance(value, bool) or not isinstance(
            value, (int, float)) or not _is_finite_number(value):
        return None
    return float(value)


def _canon_subject(tokens):
    return " ".join(_SUBJECT_SYNONYMS.get(t, t) for t in tokens)


def _subject_key(text):
    low = normalise(text).lower()
    # Identity predicate: "main vegetarian (nahi) hun" /
    # "i am (not) vegetarian" is one singular predicate, so
    # a change of mind replaces, never accumulates both.
    m = re.match(r"^(?:main|mein)\s+(.+?)\s+(?:nahi\s+)?"
                 r"(?:hun|hoon)$", low) or re.match(
        r"^i\s+am\s+(?:not\s+)?(?:an?\s+)?(.+)$", low)
    if m and len(m.group(1).split()) <= 3:
        return "identity " + _canon_subject(
            m.group(1).strip(" .?").split())
    m = re.match(
        r"^(?:my|mera|meri|mere|maza|mazi|majha|majhi|"
        r"मेरा|मेरी|माझा|माझी)\s+(.+)$", low)
    if m:
        toks = m.group(1).strip(" .?").split()
        if "is" in toks:
            attr = toks[:toks.index("is")]
            if attr and len(attr) <= 4:
                return _canon_subject(attr)
        elif toks and toks[-1] in ("hai", "hain", "ahe",
                                   "ahet", "है", "आहे"):
            body = toks[:-1]
            if len(body) >= 2:
                first = _SUBJECT_SYNONYMS.get(body[0], body[0])
                second = _SUBJECT_SYNONYMS.get(body[1], body[1])
                if first in _SINGULAR_ATTRS:
                    return first
                if first in ("favourite", "favorite",
                             "pasandeeda", "pasandida"):
                    return f"favourite {second}"
                if second in _SINGULAR_ATTRS:
                    return _canon_subject(body[:2])
        m2 = _SUBJECT_MY.match(low)
        if m2:
            return _canon_subject(m2.group(1).strip().split())
    m = _SUBJECT_IS.match(low)
    if m and len(m.group(1).split()) <= 4:
        return _canon_subject(m.group(1).strip().split())
    return ""


_FAVOURITE_WORDS = ("favourite", "favorite", "pasandeeda",
                    "pasandida", "pasandeda")
_FAVOURITE_DROP = {"my", "mera", "meri", "mere", "मेरा", "मेरी",
                   # Marathi possessives are self, not an owner
                   # (crazy46: "maza favourite rang" filtered
                   # out of its own recall).
                   "maza", "mazi", "maze", "majha", "majhi",
                   "majhe", "माझा", "माझी", "माझे",
                   # Third-person self ("User favourite...", as
                   # consolidation/imports phrase it) is the same
                   # owner as "my favourite...".
                   "user", "users", "user's", "user’s",
                   "i", "me", "main", "self",
                   "ka", "ki", "ke", "the", "a", "an", "s",
                   # Intensifiers are not owners: "mera sabse
                   # pasandeeda rang" is still my favourite.
                   "sabse", "sab", "most", "very", "bahut",
                   "bohut", "zyada", "jyada"}
_COPULA_WORDS = {"is", "are", "hai", "hain", "ahe", "ahet",
                 "है", "हैं", "h"}


_FAVOURITE_SYNONYM_GROUPS = (
    {"khana", "khaana", "food"},
    {"rang", "colour", "color"},
    {"gaana", "gana", "song"},
    {"film", "movie"},
    {"kitaab", "kitab", "book"},
    {"khel", "game", "sport"},
    {"sheher", "shahar", "city"},
    {"vishay", "subject", "subjects"},
    {"gaon", "gaav", "village", "hometown"})
_FAVOURITE_SYNONYMS = {
    w: sorted(g)[0]
    for g in _FAVOURITE_SYNONYM_GROUPS for w in g}


def _favourite_key(text):
    """(owner, attribute, value) for a singular preference
    statement, else None.

    "favourite colour neela", "mera favourite khana biryani
    hai" and "my favourite song is X Y" all name one value for
    one attribute of one owner, so a later statement replaces
    the earlier one.  The owner keeps other people's
    favourites separate ("sister ka favourite khana" never
    replaces "mera favourite khana"); questions/negations are
    not statements and never supersede."""
    tokens = _TOKEN_RE.findall(normalise(text).lower())
    while tokens and tokens[-1] in _COPULA_WORDS:
        tokens.pop()
    for i, tok in enumerate(tokens):
        if tok not in _FAVOURITE_WORDS:
            continue
        if i + 2 >= len(tokens):
            return None
        attribute = tokens[i + 1]
        value = tokens[i + 2:]
        while value and value[0] in _COPULA_WORDS | {":", "="}:
            value = value[1:]
        while value and value[-1] in _COPULA_WORDS:
            value = value[:-1]
        owner = tuple(t for t in tokens[:i]
                      if t not in _FAVOURITE_DROP and t not in (
                    "kya", "what", "hai", "is", "batao",
                    "tell", "please"))
        attribute = _FAVOURITE_SYNONYMS.get(attribute,
                                            attribute)
        if not value or attribute in _COPULA_WORDS or \
                attribute in ("kya", "what", "kaun", "which") or \
                set(tokens) & {"kya", "what", "nahi", "nahin",
                               "not", "नहीं"}:
            return None
        return owner, attribute, tuple(value)
    return None


def normalise(text: str) -> str:
    """NFC + strip zero-width joiner/non-joiner + collapse space.

    Devanagari conjuncts are often typed with ZWJ/ZWNJ variants of
    the same word; normalising both stored text and queries makes
    them match.
    """
    text = unicodedata.normalize(
        "NFKC", _clean(text, 100000) if isinstance(text, str)
        else "")
    text = text.replace("‍", "").replace("‌", "")
    return " ".join(text.split())


_RELATION_WORDS = {
    "dost": "friend", "mitra": "friend", "maitrin": "friend",
    "friend": "friend", "दोस्त": "friend", "मित्र": "friend",
    "मैत्रीण": "friend",
    "bhai": "brother", "bhau": "brother", "brother": "brother",
    "भाई": "brother", "भाऊ": "brother",
    "behen": "sister", "bahin": "sister", "sister": "sister",
    "बहन": "sister", "बहीण": "sister",
    "papa": "father", "baba": "father", "father": "father",
    "पापा": "father", "बाबा": "father", "वडील": "father",
    "maa": "mother", "aai": "mother", "mummy": "mother",
    "mother": "mother", "माँ": "mother", "आई": "mother",
    "मम्मी": "mother",
    "beta": "son", "mulga": "son", "son": "son",
    "beti": "daughter", "mulgi": "daughter",
    "daughter": "daughter",
    "pati": "husband", "navra": "husband",
    "husband": "husband",
    "patni": "wife", "bayko": "wife", "wife": "wife",
}
_RELATION_POSSESSIVES = (
    "mera|meri|mere|majha|majhi|majhe|maza|mazi|maze|my|"
    "मेरा|मेरी|मेरे|माझा|माझी|माझे")
_RELATION_COPULAS = r"(?:hai|hain|ahe|ahet|is|है|हैं|आहे|आहेत)"


# Hash-keyed memo (run50-fix-a): recall re-judges every
# stored fact's relation shape on every memory question,
# and normalise() over unchanged fact text was ~2.5ms of
# a recall command at 201 facts.  Pure function of text;
# hash keys retain no raw fact, bound clears whole.
_RELATION_KEY_CACHE: Dict[bytes, Any] = {}
_RELATION_KEY_CACHE_LOCK = threading.Lock()


def _relation_identity_key(text: str):
    if isinstance(text, str) and len(text) <= 2000:
        import hashlib
        key = hashlib.sha256(
            text.encode("utf-8", "surrogatepass")).digest()
        with _RELATION_KEY_CACHE_LOCK:
            if key in _RELATION_KEY_CACHE:
                return _RELATION_KEY_CACHE[key]
        result = _relation_identity_key_compute(text)
        with _RELATION_KEY_CACHE_LOCK:
            if len(_RELATION_KEY_CACHE) >= 8192:
                _RELATION_KEY_CACHE.clear()
            _RELATION_KEY_CACHE[key] = result
        return result
    return _relation_identity_key_compute(text)


def _relation_identity_key_compute(text: str):
    """(person, canonical relation) for a relation-identity
    fact ("Rahul mera dost hai", "Rahul is my friend",
    "राहुल माझा मित्र आहे"), else None.

    One person carries one current relation to the owner:
    a newer statement for the same person supersedes the
    older relation instead of both being recalled.  Chains
    ("Rahul mera dost ka bhai hai"), negations and questions
    are not identity statements and never supersede."""
    low = normalise(text).lower().strip(" .?")
    if not low or re.search(
            r"\b(?:nahi|nahin|not|kya|kaun|kon|who)\b|"
            r"नाही|नहीं|कौन|कोण", low):
        return None
    match = re.match(
        r"^(.+?)\s+(?:" + _RELATION_POSSESSIVES + r")\s+"
        r"(\S+)\s+" + _RELATION_COPULAS + r"$", low) or re.match(
        r"^(.+?)\s+is\s+my\s+(\S+)$", low)
    if not match:
        return None
    person = " ".join(match.group(1).split())
    relation = _RELATION_WORDS.get(match.group(2))
    if not relation or not person or len(person.split()) > 3:
        return None
    if person in ("mera", "meri", "mere", "my", "main", "i",
                  "maza", "mazi", "majha", "majhi",
                  "मेरा", "मेरी", "माझा", "माझी"):
        return None
    return person, relation


class ProfileMemory:
    def __init__(self, profile_dir: Path) -> None:
        from friday.atomic_io import ensure_state_dir
        self.state_dir_recovered = ensure_state_dir(
            Path(profile_dir))
        self.dir = Path(profile_dir) / "memory"
        self.state_dir_recovered += ensure_state_dir(
            self.dir)
        self.path = self.dir / "memory.db"
        self._lock = threading.RLock()
        self._consolidate_lock = threading.Lock()
        self.quarantined = None
        self.last_error = ""
        # Repeat-search cache: {(query, limit): (version,
        # results)} where version is (total_changes,
        # data_version) -- any write through this connection
        # bumps the first, any committed write from another
        # connection bumps the second, so a hit is exactly
        # the result a fresh search would return.  Common-
        # term FTS rank over thousands of matches is the
        # cost this avoids on panel/recall repeats.
        self._search_cache: dict = {}
        self._conn = self._open()
        for target, mode in ((self.dir, 0o700),
                             (self.path, 0o600)):
            try:
                if str(target) != ":memory:":
                    os.chmod(target, mode)
            except OSError:
                pass
    def _open(self):
        from friday.sqlite_guard import open_resilient

        def init(conn):
            conn.row_factory = sqlite3.Row
            self._schema(conn)

        conn, self.quarantined, self.path = open_resilient(
            self.path, init)
        return conn

    def close(self) -> None:
        """Release the DB handle (Windows rename/overwrite and
        clean restart need it; POSIX would not notice)."""
        from friday.sqlite_guard import close_store
        with self._lock:
            close_store(self)

    def _connect(self):
        conn = sqlite3.connect(str(self.path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    @contextlib.contextmanager
    def _txn(self):
        """Roll back on failure so a crashed write cannot leave
        partial updates for the next unrelated commit to
        persist."""
        try:
            yield
        except BaseException:
            try:
                self._conn.rollback()
            except Exception:  # noqa: BLE001
                pass
            raise

    @staticmethod
    def _schema(conn) -> None:
        conn.execute("PRAGMA secure_delete=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            # WAL + NORMAL: commits survive an app crash;
            # only OS crash/power loss may drop the last
            # transaction (never corruption).  FULL fsynced
            # every write (~10ms) on the command path.
            conn.execute("PRAGMA synchronous=NORMAL")
        except Exception:  # noqa: BLE001 - :memory:/ro fs
            pass
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY, ts REAL, kind TEXT, text TEXT,
                source TEXT, meta TEXT, consolidated INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS facts (
                id TEXT PRIMARY KEY, ts REAL, text TEXT, source TEXT,
                confidence REAL DEFAULT 1.0, norm TEXT UNIQUE);
            CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY, value TEXT, ts REAL, source TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                kind, ref_id, text, tokenize='unicode61');
            """)
        # Additive migration BEFORE indexes: a legacy table
        # missing norm/confidence/consolidated used to open
        # fine and then crash on first write (or, where init
        # touched the column, get quarantined as corrupt).
        def _ensure(table, columns):
            have = {r[1] for r in conn.execute(
                f"PRAGMA table_info({table})")}
            for col, decl in columns.items():
                if col not in have:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        _ensure("events", {"ts": "REAL", "kind": "TEXT",
                           "text": "TEXT", "source": "TEXT",
                           "meta": "TEXT",
                           "consolidated": "INTEGER DEFAULT 0"})
        _ensure("facts", {"ts": "REAL", "text": "TEXT",
                          "source": "TEXT",
                          "confidence": "REAL DEFAULT 1.0",
                          "norm": "TEXT"})
        _ensure("preferences", {"value": "TEXT", "ts": "REAL",
                                "source": "TEXT"})
        # Backfill norm for legacy facts so dedupe/supersession
        # prefilter see them; ignore unique collisions.
        for fid, text in conn.execute(
                "SELECT id,text FROM facts WHERE norm IS NULL "
                "OR norm='' LIMIT 10000").fetchall():
            try:
                conn.execute(
                    "UPDATE facts SET norm=? WHERE id=?",
                    (normalise(_row_text(text)).lower(), fid))
            except sqlite3.IntegrityError:
                pass
        # Wrong-shaped FTS is a derived index: rebuild it.
        fts_cols = [r[1] for r in conn.execute(
            "PRAGMA table_info(memory_fts)")]
        if fts_cols != ["kind", "ref_id", "text"]:
            conn.execute("DROP TABLE IF EXISTS memory_fts")
            conn.execute(
                "CREATE VIRTUAL TABLE memory_fts USING fts5("
                "kind, ref_id, text, tokenize='unicode61')")
            fts_cols = ["kind", "ref_id", "text"]
        # Legacy store with rows but an empty index: backfill
        # once so FTS recall works, not only substring fallback.
        try:
            fts_count = conn.execute(
                "SELECT count(*) FROM memory_fts").fetchone()[0]
        except sqlite3.Error:
            fts_count = -1
        if fts_count == 0:
            conn.execute(
                "INSERT INTO memory_fts(kind, ref_id, text) "
                "SELECT 'event', id, coalesce(text,'') FROM events")
            conn.execute(
                "INSERT INTO memory_fts(kind, ref_id, text) "
                "SELECT 'fact', id, coalesce(text,'') FROM facts")
            conn.execute(
                "INSERT INTO memory_fts(kind, ref_id, text) "
                "SELECT 'preference', key, "
                "coalesce(key,'') || ' ' || coalesce(value,'') "
                "FROM preferences")
        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_facts_ts ON facts(ts);
            CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
            CREATE INDEX IF NOT EXISTS idx_events_consolidated
                ON events(consolidated, ts);
            CREATE INDEX IF NOT EXISTS idx_preferences_ts
                ON preferences(ts);
            -- List/recall order by CAST(ts AS REAL) so corrupt
            -- text timestamps sort as numbers, never crowd
            -- out real rows; plain ts indexes cannot serve
            -- that ordering, expression indexes can.
            CREATE INDEX IF NOT EXISTS idx_facts_cast_ts
                ON facts(CAST(ts AS REAL) DESC);
            CREATE INDEX IF NOT EXISTS idx_events_cast_ts
                ON events(CAST(ts AS REAL) DESC);
            CREATE INDEX IF NOT EXISTS idx_preferences_cast_ts
                ON preferences(CAST(ts AS REAL) DESC);
            """)
        # Favourite supersession candidates: norm LIKE
        # '%favourite%' cannot use a btree, so every favourite
        # add_fact scanned all facts.  A partial index over
        # exactly the candidate predicate (norm missing, or
        # containing a favourite word) holds only those rows;
        # the add_fact query repeats the predicate literally
        # so the planner can prove it.  If _FAVOURITE_WORDS
        # ever changes, the stale predicate simply stops
        # matching the query and the planner falls back to a
        # scan -- correct, just slower (bump the index name
        # to rebuild it).
        _fav_pred = " OR ".join(
            ["norm IS NULL", "norm=''"]
            + [f"norm LIKE '%{word}%'" for word in
               _FAVOURITE_WORDS])
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_facts_fav_hint_v1 "
            f"ON facts(id) WHERE {_fav_pred}")
        conn.execute("SELECT count(*) FROM facts").fetchone()
        conn.commit()

    # -- writes -----------------------------------------------------------
    def _index(self, kind: str, ref_id: str, text: str, *,
               replace: bool = True) -> None:
        # A brand-new ref cannot have an FTS row; the DELETE is a
        # scan of the FTS table paid on every add_event/add_fact.
        if replace:
            self._conn.execute(
                "DELETE FROM memory_fts WHERE kind=? AND ref_id=?",
                (kind, ref_id))
        self._conn.execute(
            "INSERT INTO memory_fts(kind, ref_id, text) VALUES(?,?,?)",
            (kind, ref_id, normalise(text)))

    def add_event(self, text: str, *, kind: str = "task",
                  source: str = "jarvis",
                  meta: Optional[Dict[str, Any]] = None,
                  ts: Optional[float] = None) -> str:
        if not isinstance(text, str):
            raise ValueError("event text must be a string")
        if len(text) > MAX_EVENT_CHARS:
            raise ValueError(
                f"event too long ({MAX_EVENT_CHARS} char limit)")
        text = _clean(text, MAX_EVENT_CHARS)
        if not text.strip():
            raise ValueError("event text must not be empty")
        kind = _require(kind, "event kind", 100) or "task"
        source = _require(source, "source", 200) or "jarvis"
        if _contains_secret(kind):
            kind = "task"
        if _contains_secret(source):
            source = "jarvis"
        if meta is not None and not isinstance(meta, dict):
            raise ValueError("event meta must be a dict")
        try:
            bounded_meta = {
                str(k)[:128]: (v[:10000] if isinstance(v, str)
                                else v)
                for k, v in list((meta or {}).items())[:128]}
            meta_json = json.dumps(_redact_obj(bounded_meta))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "event meta must be JSON-serialisable") from exc
        if len(meta_json) > 20000:
            raise ValueError("event meta too large (20000 char limit)")
        when = _optional_ts(ts)
        if _contains_secret(text) or _contains_secret(
                f"{kind} {source}"):
            text = "[redacted secret-bearing event]"
        with self._lock, self._txn():
            for _attempt in range(5):
                ref = uuid.uuid4().hex[:16]
                try:
                    self._conn.execute(
                        "INSERT INTO events VALUES(?,?,?,?,?,?,0)",
                        (ref, when, kind, text, source, meta_json))
                    break
                except sqlite3.IntegrityError:
                    continue  # id collision: retry, never crash
            else:
                raise RuntimeError("could not allocate event id")
            self._index("event", ref, text, replace=False)
            self._conn.commit()
        return ref

    def add_fact(self, text: str, *, source: str = "user",
                 confidence: float = 1.0,
                 ts: Optional[float] = None) -> Optional[str]:
        """Add a fact; exact-normalised duplicates are ignored."""
        if not isinstance(text, str):
            raise ValueError("fact text must be a string")
        source = _require(source, "source", 200) or "user"
        if isinstance(confidence, bool) or \
                not isinstance(confidence, (int, float)) or \
                not _is_finite_number(confidence):
            # Missing/corrupt confidence is unknown, not 1.0.
            confidence = 0.0
        confidence = max(0.0, min(1.0, float(confidence)))
        when = _optional_ts(ts)
        text = _clean(text, MAX_FACT_CHARS + 1)
        if _contains_secret(text) or _contains_secret(source):
            raise ValueError("secret values are never stored in "
                             "memory; use the credential broker")
        if len(text) > MAX_FACT_CHARS:
            raise ValueError("fact too long (2000 char limit); "
                             "split it into smaller facts")
        norm = normalise(text).lower()
        if not norm:
            return None
        ref = uuid.uuid4().hex[:16]
        with self._lock, self._txn():
            # Explicit dedupe: a legacy facts table may lack the
            # UNIQUE(norm) constraint, and INSERT OR IGNORE
            # alone also swallowed id collisions as "duplicate".
            if self._conn.execute(
                    "SELECT 1 FROM facts WHERE norm=?",
                    (norm,)).fetchone():
                return None
            for _attempt in range(5):
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO facts VALUES(?,?,?,?,?,?)",
                    (ref, when, text, source, confidence, norm))
                if cur.rowcount:
                    break
                if self._conn.execute(
                        "SELECT 1 FROM facts WHERE norm=?",
                        (norm,)).fetchone():
                    return None
                ref = uuid.uuid4().hex[:16]  # id collision
            else:
                raise RuntimeError("could not allocate fact id")
            # Supersession: a corrected/singular fact replaces the
            # older value instead of both being recalled (A-H6).
            # Singular favourite restatement without a copula
            # ("favourite colour neela" -> "favourite colour
            # hara") replaces the older value for the same
            # owner+attribute; a different owner's favourite
            # is a different fact and stays.
            # One candidate scan for both rules, prefiltered in
            # SQL: a row can only supersede if its normalised
            # text contains the subject key, or a favourite
            # word. ``norm`` is normalise(text).lower() by
            # construction (add_fact/update); rows without one
            # are always candidates. The Python key checks
            # below remain the exact decision.
            key = _subject_key(text)
            corrected = bool(_CORRECTED_RE.search(norm))
            subject_rule = bool(
                key and (corrected
                         or any(k in key for k in _SINGULAR)))
            fav = _favourite_key(text)
            # Relation identity is single-valued per person
            # at the store itself, in the same transaction as
            # the insert: "Rahul mera bhai hai" after "Rahul
            # mera dost hai" replaces it whichever lane stored
            # it, even if a caller's pre-delete was missed or
            # the two writes share one clock tick (win4: both
            # relations were recalled on Windows).
            relation = _relation_identity_key(text)
            if subject_rule or fav or relation:
                def _like(needle):
                    esc = needle.replace("\\", "\\\\").replace(
                        "%", "\\%").replace("_", "\\_")
                    return f"%{esc}%"
                # Candidate fetch split by rule so the
                # favourite lane can use its partial index
                # (literal predicate, see _schema) instead of
                # scanning every fact.  The Python key checks
                # below remain the exact decision for every
                # candidate; the per-rule LIMIT 1000 cap only
                # differs from the old single-query cap when
                # >1000 candidates exist, where the old subset
                # was scan-order arbitrary anyway.
                rows_by_id: dict = {}
                if fav:
                    _fav_pred = " OR ".join(
                        ["norm IS NULL", "norm=''"]
                        + [f"norm LIKE '%{word}%'"
                           for word in _FAVOURITE_WORDS])
                    for row in self._conn.execute(
                            "SELECT id,text FROM facts "
                            "WHERE id!=? AND ("
                            + _fav_pred + ") LIMIT 1000",
                            (ref,)).fetchall():
                        rows_by_id[row["id"]] = row
                # A subject key carrying the favourite token
                # ("favourite colour") can only come from a
                # row whose norm contains a favourite word
                # (or no norm): every _subject_key path to
                # that key reads the token from the text, and
                # norm is normalise(text).lower().  Those
                # rows are already fetched above, so the
                # subject LIKE scan is redundant then.  Any
                # other subject/relation rule still scans.
                subject_scan = subject_rule and not (
                    fav and "favourite" in key.split())
                if subject_scan or relation:
                    clauses = ["norm IS NULL", "norm=''"]
                    params: list = []
                    if subject_scan:
                        clauses.append(
                            "norm LIKE ? ESCAPE '\\'")
                        params.append(_like(key))
                        # Cross-language rows carry the
                        # variant spelling, not the canonical
                        # key ("mera sheher..." for "city").
                        for _tok in key.split():
                            for _var in _SUBJECT_VARIANTS.get(
                                    _tok, ()):
                                clauses.append(
                                    "norm LIKE ? ESCAPE '\\'")
                                params.append(_like(_var))
                    if relation:
                        clauses.append(
                            "norm LIKE ? ESCAPE '\\'")
                        params.append(
                            _like(relation[0].split()[0]))
                    for row in self._conn.execute(
                            "SELECT id,text FROM facts "
                            "WHERE id!=? AND ("
                            + " OR ".join(clauses)
                            + ") LIMIT 1000",
                            (ref, *params)).fetchall():
                        rows_by_id.setdefault(row["id"], row)
                rows = list(rows_by_id.values())
                for row in rows:
                    drop = False
                    if subject_rule and \
                            _subject_key(_row_text(row["text"])) == key:
                        drop = True
                    elif fav:
                        old = _favourite_key(_row_text(row["text"]))
                        drop = bool(old and old[:2] == fav[:2]
                                    and old[2] != fav[2])
                    if not drop and relation:
                        old_rel = _relation_identity_key(
                            _row_text(row["text"]))
                        # Same person, any prior relation (or
                        # the same relation restated in other
                        # words): the newest statement is the
                        # current one.  A different person's
                        # relation is untouched.
                        drop = bool(old_rel
                                    and old_rel[0] == relation[0])
                    if drop:
                        self._conn.execute(
                            "DELETE FROM facts WHERE id=?",
                            (row["id"],))
                        self._conn.execute(
                            "DELETE FROM memory_fts WHERE "
                            "kind='fact' AND ref_id=?",
                            (row["id"],))
            self._index("fact", ref, text, replace=False)
            self._conn.commit()
        return ref

    def set_preference(self, key: str, value: str, *,
                       source: str = "user") -> None:
        key = _require(key, "preference key", 200).strip()
        if not key:
            raise ValueError("preference key must not be empty")
        if not isinstance(value, str):
            raise ValueError("preference value must be a string")
        if len(value) > MAX_PREFERENCE_VALUE_CHARS:
            raise ValueError(
                "preference value too long "
                f"({MAX_PREFERENCE_VALUE_CHARS} char limit)")
        value = _clean(value, MAX_PREFERENCE_VALUE_CHARS)
        source = _require(source, "source", 200) or "user"
        # Tokenised key check: wifi_password_hint / my_otp_code
        # carry the same secret as the exact key names.
        # Leet/obfuscated spellings (p@ssword) are the same key.
        _leet = key.translate(str.maketrans(
            {"@": "a", "$": "s"}))
        _spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", _leet)
        _key_tokens = {tok for tok in
                       re.split(
                           r"[^a-z0-9]+", _spaced.lower()) if tok}
        _joined = "".join(sorted(_key_tokens))
        _compact = re.sub(r"[^a-z0-9]", "", _spaced.lower())
        if _key_tokens & _SECRET_KEYS or key.lower() in _SECRET_KEYS \
                or _compact in {"apikey", "authtoken", "accesstoken",
                                "refreshtoken", "privatekey",
                                "clientsecret", "bearer", "sessionid",
                                "password123"} \
                or any(w in _compact for w in
                       ("password", "passwd", "apikey", "authtoken",
                        "privatekey", "clientsecret")) \
                or any(re.fullmatch(r"(secret|cvv|otp|pin|token|auth|cookie|session)\d+", tok)
                       for tok in _key_tokens) \
                or _contains_secret(f"{key} {value} {source}"):
            raise ValueError("secret values are never stored in memory")
        with self._lock, self._txn():
            self._conn.execute(
                "INSERT INTO preferences VALUES(?,?,?,?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
                " ts=excluded.ts, source=excluded.source",
                (key, value, time.time(), source))
            self._index("preference", key, f"{key} {value}")
            self._conn.commit()

    def get_preference(self, key: str,
                       default: Optional[str] = None) -> Optional[str]:
        if not isinstance(key, str) or len(key) > 200:
            return default
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM preferences WHERE key=?",
                (key,)).fetchone()
        if not row or not isinstance(row["value"], str):
            return default
        return _safe_row_text(
            row["value"], MAX_PREFERENCE_VALUE_CHARS)

    # -- reads ------------------------------------------------------------
    def search(self, query: str, *, limit: int = 20) -> List[dict]:
        # Same-connection reads must hold the write lock, or a
        # concurrent add_fact's uncommitted supersession is
        # visible mid-flight (and sqlite cursors interleave).
        with self._lock:
            cache = getattr(self, "_search_cache", None)
            key = None
            version = None
            if cache is not None and isinstance(query, str) \
                    and isinstance(limit, int) \
                    and not isinstance(limit, bool):
                try:
                    version = (
                        self._conn.total_changes,
                        self._conn.execute(
                            "PRAGMA data_version"
                        ).fetchone()[0])
                    key = (query, limit)
                    hit = cache.get(key)
                except Exception:  # noqa: BLE001 - cache only
                    hit = None
                    key = None
                if hit is not None and hit[0] == version:
                    return [dict(row) for row in hit[1]]
            results = self._search(query, limit=limit)
            if key is not None and version is not None:
                # Version re-read after the search: a write
                # that landed during it (another connection;
                # ours holds the lock) must not be cached
                # under the pre-write version.
                try:
                    now_version = (
                        self._conn.total_changes,
                        self._conn.execute(
                            "PRAGMA data_version"
                        ).fetchone()[0])
                except Exception:  # noqa: BLE001 - cache only
                    now_version = None
                if now_version == version:
                    if len(cache) >= 64:
                        cache.pop(next(iter(cache)), None)
                    cache[key] = (
                        version,
                        [dict(row) for row in results])
            return results

    def _search(self, query: str, *, limit: int = 20) -> List[dict]:
        if query is None:
            query = ""
        if not isinstance(query, str):
            raise ValueError("search query must be a string")
        query = _clean(query, 2000)
        limit = _clamp_limit(limit, 20, 500)
        if limit == 0:
            return []
        q = normalise(query)
        if not q:
            return []
        results: Dict[tuple, dict] = {}
        # FTS5 first: quoted terms, OR semantics for recall.
        terms = list(dict.fromkeys(
            t for t in _WS_RE.split(q) if t))[:32]
        match = " OR ".join('"' + t.replace('"', "") + '"'
                             for t in terms)
        try:
            rows = self._conn.execute(
                "SELECT kind, ref_id, text FROM memory_fts"
                " WHERE memory_fts MATCH ? ORDER BY rank LIMIT ?",
                (match, limit * 2)).fetchall()
        except sqlite3.Error:
            rows = []
        # Batch text/source lookup: two queries per FTS row
        # (N+1) dominated search latency at limit>=20.
        detail = self._batch_detail(rows)
        for row in rows:
            if row["kind"] not in KINDS:
                continue
            found = detail.get((row["kind"], row["ref_id"]))
            if found is None:
                # Orphan FTS row (deleted/legacy): the index
                # copy must not resurrect forgotten memory.
                continue
            text, source, ts = found[:3]
            if not isinstance(text, str) or not text:
                continue
            if not _meta_plausible(
                    source, row["ref_id"],
                    found[4] if len(found) > 4 else None):
                continue
            if not _row_plausible(
                    ts, found[3] if len(found) > 3 else None):
                continue
            # Redaction is deferred to the returned slice
            # below (crazy72): every candidate paid three
            # secret scans (id/text/source) although at most
            # ``limit`` rows ever leave.  Raw candidates stay
            # inside this call, bounded at the redactor's own
            # input cap.
            results[(row["kind"], row["ref_id"])] = {
                "kind": row["kind"],
                "id": row["ref_id"],
                "text": text[:20000],
                # Real stored timestamp: search consumers
                # (memory routes, tier views) previously saw
                # no ts and reported epoch 0 for every hit.
                "ts": _safe_ts(ts),
                "source": source,
            }
        # Substring fallback: catches Devanagari combining-mark and
        # partial-word cases FTS tokenisation misses.
        if len(results) < limit:
            like = "%" + q.replace("\\", "\\\\").replace(
                "%", "\\%").replace("_", "\\_") + "%"
            for kind, table, idcol in (("event", "events", "id"),
                                       ("fact", "facts", "id")):
                _conf = ", confidence, norm" \
                    if kind == "fact" else ", meta"
                for row in self._conn.execute(
                        f"SELECT {idcol} AS ref, text, source, ts{_conf} FROM {table}"
                        " WHERE text LIKE ? ESCAPE '\\' "
                        "ORDER BY CAST(ts AS REAL) DESC LIMIT ?",
                        (like, limit)).fetchall():
                    if not isinstance(row["text"], str):
                        continue
                    if not _meta_plausible(
                            row["source"], row["ref"],
                            row["norm"]
                            if kind == "fact"
                            else row["meta"]):
                        continue
                    if not _row_plausible(
                            row["ts"],
                            row["confidence"]
                            if kind == "fact" else None):
                        continue
                    results.setdefault(
                        (kind, row["ref"]),
                        {"kind": kind,
                         "id": row["ref"],
                         "text": row["text"][:20000],
                         "ts": _safe_ts(row["ts"]),
                         "source": row["source"]})
            for row in self._conn.execute(
                    "SELECT key, value, source, ts FROM preferences"
                    " WHERE key LIKE ? ESCAPE '\\' OR value LIKE ? "
                    "ESCAPE '\\' ORDER BY CAST(ts AS REAL) DESC "
                    "LIMIT ?",
                    (like, like, limit)).fetchall():
                if not isinstance(row["value"], str):
                    continue
                if not _row_plausible(row["ts"]):
                    continue
                results.setdefault(
                    ("preference", row["key"]),
                    {"kind": "preference",
                     "id": row["key"],
                     "text": f"{row['key']}: {row['value']}"[:20000],
                     "ts": _safe_ts(row["ts"]),
                     "source": row["source"]})
        q_tokens = [t.lower() for t in terms if len(t) > 1]
        q_low = q.lower()
        # Lowercase each candidate once; scoring, the full-match
        # pass and the favourite filter all reuse it.
        low_of = {id(item): item["text"].lower()
                  for item in results.values()}
        def _score(item):
            text_low = low_of[id(item)]
            covered = sum(1 for t in q_tokens if t in text_low)
            exact = 2 if q_low in text_low else 0
            # Numeric tokens (fact 1999) are discriminative: weight.
            numeric = sum(3 for t in q_tokens if t.isdigit()
                          and t in text_low)
            return -(exact + numeric + covered)
        ranked = sorted(results.values(), key=_score)
        if len(q_tokens) >= 2:
            full = [r for r in ranked
                    if all(t in low_of[id(r)] for t in q_tokens
                           if t not in ("my","mera","meri","the","is",
                                        "what","when","who","hai"))]
            # Full-name / multi-token precision when a full match
            # exists; otherwise keep ranked partial recall.
            if full:
                full_ids = {id(r) for r in full}
                ranked = full + [r for r in ranked
                                 if id(r) not in full_ids]
                ranked = full if len(full) < len(ranked) and \
                    any(t[0].isupper() for t in terms) else ranked
        # Favourite-attribute relevance: "mera favourite khana"
        # asks about food, so favourite-colour facts sharing
        # only the modifier are not partial recall, they are
        # the wrong attribute.  The attribute token (or its
        # Hinglish/English synonym) must be in the item.
        _attr = ""
        for _i, _t in enumerate(q_tokens):
            if _t in _FAVOURITE_WORDS and _i + 1 < len(q_tokens):
                _attr = q_tokens[_i + 1]
                break
        if _attr and _attr not in ("kya", "what", "kaun",
                                   "which", "hai", "is"):
            _want = next(
                (set(g) for g in _FAVOURITE_SYNONYM_GROUPS
                 if _attr in g), {_attr})
            _owner = tuple(
                t for t in q_tokens[:q_tokens.index(
                    next(t for t in q_tokens
                         if t in _FAVOURITE_WORDS))]
                if t not in _FAVOURITE_DROP and t not in (
                    "kya", "what", "hai", "is", "batao",
                    "tell", "please"))
            def _fav_ok(r):
                if not (_want & set(_TOKEN_RE.findall(
                        low_of[id(r)]))):
                    return False
                _item_fav = _favourite_key(r["text"])
                return not _item_fav or _item_fav[0] == _owner
            ranked = [r for r in ranked if _fav_ok(r)]
        ranked = self._newest_relation_only(ranked)
        # Only rows that leave are secret-redacted/bounded,
        # exactly as every candidate was before deferral.
        return [{
            "kind": item["kind"],
            "id": _safe_row_id(item["id"], 256),
            "text": _safe_row_text(item["text"]),
            "ts": item["ts"],
            "source": _safe_row_text(item["source"], 256),
        } for item in ranked[:limit]]

    def _batch_detail(self, rows) -> Dict[tuple, tuple]:
        """(kind, ref) -> (text, source, ts) for FTS rows, one query
        per kind instead of two per row. Missing rows are absent
        (caller falls back to the FTS text, source "")."""
        by_kind: Dict[str, list] = {}
        for row in rows:
            by_kind.setdefault(row["kind"], []).append(row["ref_id"])
        detail: Dict[tuple, tuple] = {}
        for kind, refs in by_kind.items():
            if kind not in KINDS:
                continue
            unique = list(dict.fromkeys(refs))
            for start in range(0, len(unique), 500):
                chunk = unique[start:start + 500]
                marks = ",".join("?" * len(chunk))
                if kind == "preference":
                    found = self._conn.execute(
                        "SELECT key, value, source, ts FROM preferences"
                        f" WHERE key IN ({marks})", chunk).fetchall()
                    for r in found:
                        detail[(kind, r["key"])] = (
                            f"{_row_text(r['key'])}: "
                            f"{_row_text(r['value'])}",
                            _row_text(r["source"]), r["ts"],
                            None)
                else:
                    table = "events" if kind == "event" else "facts"
                    _conf = ", confidence, norm" \
                        if kind == "fact" else ", meta"
                    found = self._conn.execute(
                        f"SELECT id, text, source, ts{_conf} "
                        f"FROM {table}"
                        f" WHERE id IN ({marks})", chunk).fetchall()
                    for r in found:
                        detail[(kind, r["id"])] = (
                            r["text"], r["source"], r["ts"],
                            r["confidence"]
                            if kind == "fact" else None,
                            r["norm"]
                            if kind == "fact" else r["meta"])
        return detail


    def _newest_relation_only(self, items):
        """Drop superseded relation-identity facts from a
        recall list, keeping the newest statement per person.

        add_fact now supersedes in-transaction, but a store
        written before that (or by a lane that bypassed it)
        can still hold both "Rahul mera dost hai" and the
        correcting "Rahul mera bhai hai"; recall must answer
        with the correction only.  Newest is insertion order
        (rowid), not ts: two writes inside one Windows clock
        tick share a timestamp."""
        # Relation key computed once per item (run50-fix-a):
        # it normalises the whole fact text, and the three
        # passes below each recomputed it for every row of
        # every recall list.
        keys = [_relation_identity_key(item.get("text") or "")
                if isinstance(item, dict)
                and item.get("kind") == "fact" else None
                for item in items]
        fact_ids = [item.get("id")
                    for item, key in zip(items, keys)
                    if key and isinstance(item.get("id"), str)]
        if len(fact_ids) < 2:
            return items
        rowids = {}
        unique = list(dict.fromkeys(fact_ids))
        for start in range(0, len(unique), 500):
            chunk = unique[start:start + 500]
            marks = ",".join("?" * len(chunk))
            for row in self._conn.execute(
                    "SELECT id, rowid FROM facts "
                    f"WHERE id IN ({marks})", chunk):
                rowids[row["id"]] = row["rowid"]
        newest = {}
        for item, key in zip(items, keys):
            if not key:
                continue
            order = rowids.get(item.get("id"))
            if isinstance(order, int) and (
                    key[0] not in newest
                    or order > newest[key[0]]):
                newest[key[0]] = order
        if not newest:
            return items
        kept = []
        for item, key in zip(items, keys):
            if key and key[0] in newest and \
                    rowids.get(item.get("id")) != \
                    newest[key[0]]:
                continue
            kept.append(item)
        return kept

    def list_items(self, kind: str = "fact", *,
                   limit: int = 100) -> List[dict]:
        if kind not in KINDS:
            raise ValueError("unknown memory kind")
        limit = _clamp_limit(limit, 100, 1000)
        with self._lock:
            if kind == "preference":
                rows = self._conn.execute(
                    "SELECT key, value, ts, source FROM preferences"
                    " ORDER BY CAST(ts AS REAL) DESC LIMIT ?",
                    (limit,)).fetchall()
                return [{"kind": kind,
                         "id": _safe_row_id(r["key"], 256),
                         "text": _safe_row_text(
                             f"{_row_text(r['key'])}: "
                             f"{_row_text(r['value'])}",
                             MAX_PREFERENCE_VALUE_CHARS),
                         "ts": _safe_ts(r["ts"]),
                         "source": _safe_row_text(r["source"], 256)}
                        for r in rows
                        if _row_plausible(r["ts"])]
            table = "events" if kind == "event" else "facts"
            _conf = ", confidence, norm" \
                if kind == "fact" else ", meta"
            rows = self._conn.execute(
                f"SELECT id, ts, text, source{_conf} "
                f"FROM {table}"
                " ORDER BY CAST(ts AS REAL) DESC LIMIT ?",
                (limit,)).fetchall()
            # Corrupt blank rows are quarantined from every
            # list/export (crazy152) and oversized legacy
            # rows leave bounded at the fact cap, never as
            # a multi-KB blob in recall.
            # Safe text computed once per row: the list
            # comprehension form redacted every candidate
            # twice (filter + item), and recall lists up
            # to 1000 rows per command (run49-fix-c).
            items = []
            for r in rows:
                if not isinstance(r["text"], str):
                    continue
                safe_text = _safe_row_text(
                    r["text"], MAX_FACT_CHARS)
                if not safe_text.strip() \
                        or not _meta_plausible(
                            r["id"], r["source"],
                            r["norm"] if kind == "fact"
                            else r["meta"]) \
                        or not _row_plausible(
                            r["ts"],
                            r["confidence"]
                            if kind == "fact" else None):
                    continue
                items.append({
                    "kind": kind,
                    "id": _safe_row_id(r["id"], 256),
                    "text": safe_text,
                    "ts": _safe_ts(r["ts"]),
                    "source": _safe_row_text(
                        r["source"], 256)})
            if kind == "fact":
                items = self._newest_relation_only(items)
            return items

    def counts(self) -> Dict[str, int]:
        with self._lock:
            return {kind: self._conn.execute(
                f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for kind, table in (("event", "events"),
                                    ("fact", "facts"),
                                    ("preference", "preferences"))}

    def get_item(self, kind: str, ref: str) -> Optional[dict]:
        """One item by (kind, ref), same shape/plausibility
        rules as list_items; None when absent or corrupt.
        Edit/delete lanes need the exact old text (list_items
        caps at 1000, so scanning it can miss the row whose
        mirrored brain copy must be forgotten)."""
        if kind not in KINDS:
            raise ValueError("unknown memory kind")
        if not isinstance(ref, str) or not ref or len(ref) > 256:
            return None
        with self._lock:
            if kind == "preference":
                row = self._conn.execute(
                    "SELECT key, value, ts, source FROM preferences"
                    " WHERE key=?", (ref,)).fetchone()
                if row is None or not _row_plausible(row["ts"]):
                    return None
                return {"kind": kind,
                        "id": _safe_row_id(row["key"], 256),
                        "text": _safe_row_text(
                            f"{_row_text(row['key'])}: "
                            f"{_row_text(row['value'])}",
                            MAX_PREFERENCE_VALUE_CHARS),
                        "ts": _safe_ts(row["ts"]),
                        "source": _safe_row_text(row["source"], 256)}
            table = "events" if kind == "event" else "facts"
            _conf = ", confidence, norm" \
                if kind == "fact" else ", meta"
            row = self._conn.execute(
                f"SELECT id, ts, text, source{_conf} FROM {table}"
                " WHERE id=?", (ref,)).fetchone()
            if row is None or not isinstance(row["text"], str):
                return None
            safe_text = _safe_row_text(
                row["text"], MAX_FACT_CHARS)
            if not safe_text.strip() \
                    or not _meta_plausible(
                        row["id"], row["source"],
                        row["norm"] if kind == "fact"
                        else row["meta"]) \
                    or not _row_plausible(
                        row["ts"],
                        row["confidence"]
                        if kind == "fact" else None):
                return None
            return {"kind": kind,
                    "id": _safe_row_id(row["id"], 256),
                    "text": safe_text,
                    "ts": _safe_ts(row["ts"]),
                    "source": _safe_row_text(row["source"], 256)}

    # -- edit / delete (Memory screen) ------------------------------------
    def update(self, kind: str, ref: str, text: str) -> bool:
        if not isinstance(ref, str) or not ref or len(ref) > 256:
            return False
        if kind not in KINDS:
            raise ValueError("unknown memory kind")
        if not isinstance(text, str):
            raise ValueError("memory text must be a string")
        cap = {"fact": MAX_FACT_CHARS, "event": MAX_EVENT_CHARS,
               "preference": MAX_PREFERENCE_VALUE_CHARS}[kind]
        if len(text) > cap:
            raise ValueError(
                f"memory text too long ({cap} char limit)")
        text = _clean(text, cap)
        if not normalise(text):
            raise ValueError("memory text must not be empty")
        if _contains_secret(text):
            raise ValueError("secret values are never stored in memory")
        with self._lock, self._txn():
            if kind == "preference":
                exists = self._conn.execute(
                    "SELECT 1 FROM preferences WHERE key=?",
                    (ref,)).fetchone()
                if not exists:
                    return False
                self.set_preference(ref, text, source="user-edit")
                self._conn.execute(
                    "INSERT INTO memory_fts(memory_fts) "
                    "VALUES('optimize')")
                self._conn.commit()
                return True
            table = "events" if kind == "event" else "facts"
            if kind == "fact":
                try:
                    cur = self._conn.execute(
                        "UPDATE facts SET text=?, norm=? WHERE id=?",
                        (text, normalise(text).lower(), ref))
                except sqlite3.IntegrityError:
                    self._conn.rollback()
                    raise ValueError(
                        "another fact already has that text")
            else:
                cur = self._conn.execute(
                    f"UPDATE {table} SET text=? WHERE id=?",
                    (text, ref))
            if cur.rowcount == 0:
                self._conn.rollback()
                return False
            self._index(kind, ref, text)
            self._conn.execute(
                "INSERT INTO memory_fts(memory_fts) "
                "VALUES('optimize')")
            self._conn.commit()
            return True

    def delete(self, kind: str, ref: str) -> bool:
        """Delete and actually erase: secure_delete zeroes the
        freed pages, VACUUM rewrites the file, and the WAL is
        truncated, so the deleted text does not linger in the
        DB/WAL bytes. A vacuum failure is recorded in
        ``last_error`` instead of silently claiming erasure."""
        if kind not in KINDS:
            raise ValueError("unknown memory kind")
        if not isinstance(ref, str) or not ref or len(ref) > 256:
            return False
        with self._lock, self._txn():
            table = {"event": "events", "fact": "facts",
                     "preference": "preferences"}[kind]
            idcol = "key" if kind == "preference" else "id"
            cur = self._conn.execute(
                f"DELETE FROM {table} WHERE {idcol}=?", (ref,))
            fts = self._conn.execute(
                "DELETE FROM memory_fts WHERE kind=? AND ref_id=?",
                (kind, ref))
            self._conn.commit()
            # An orphan FTS row is index cleanup, not a
            # deleted memory: reporting True would fabricate it.
            deleted = cur.rowcount > 0
            if fts.rowcount > 0 and not deleted:
                self._conn.execute(
                    "INSERT INTO memory_fts(memory_fts) "
                    "VALUES('optimize')")
                self._conn.commit()
            if deleted:
                try:
                    # FTS5 shadow segments keep deleted terms
                    # until merged; optimize purges them.
                    self._conn.execute(
                        "INSERT INTO memory_fts(memory_fts) "
                        "VALUES('optimize')")
                    self._conn.commit()
                    self._conn.execute("VACUUM")
                    self._conn.execute(
                        "PRAGMA wal_checkpoint(TRUNCATE)")
                    self.last_error = ""
                except sqlite3.Error as exc:
                    from friday.exc_note import exc_note
                    self.last_error = (
                        f"delete vacuum failed: {exc_note(exc)}")
            return deleted

    # -- nightly consolidation ---------------------------------------------
    def consolidate(self, llm: Optional[Callable[[str], str]] = None,
                    *, batch: int = 50) -> Dict[str, int]:
        """One batched pass over unconsolidated events -> facts/prefs.

        With an LLM callable: one call for the whole batch (nightly
        cost ~1-5 calls/day), lines 'FACT: ...' / 'PREF: key=value'.
        Without: deterministic heuristics ('remember that ...',
        'my X is Y'). Either way events are marked consolidated so
        nothing is processed twice.

        Serialised in-process so two consolidates cannot process
        the same events twice; secret-bearing legacy event text
        is redacted before it can reach an LLM prompt; the
        prompt is char-bounded and only included events are
        marked; a poison line skips instead of wedging every
        future consolidation."""
        batch = _clamp_limit(batch, 50, 500)
        if batch == 0:
            return {"events": 0, "facts": 0, "preferences": 0}
        with self._consolidate_lock:
            return self._consolidate(llm, batch=batch)

    def _consolidate(self, llm, *, batch: int) -> Dict[str, int]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, text FROM events WHERE consolidated=0"
                " ORDER BY CAST(ts AS REAL) LIMIT ?",
                (batch,)).fetchall()
        if not rows:
            return {"events": 0, "facts": 0, "preferences": 0}
        facts = prefs = skipped = 0
        processed = []
        if llm is not None:
            lines, used = [], 0
            for r in rows:
                text = _row_text(r["text"])
                if _contains_secret(text):
                    text = "[redacted secret-bearing event]"
                # Whole event (bounded at write time): a
                # 2000-char prefix would consolidate-mark a
                # tail fact the model never saw.
                line = f"- {text}"
                if lines and used + len(line) > 50000:
                    break
                lines.append(line)
                used += len(line)
                processed.append(r)
            prompt = (
                "Extract durable facts and preferences from these "
                "events. Reply only with lines 'FACT: <fact>' or "
                "'PREF: <key>=<value>'. Nothing else.\n"
                + "\n".join(lines))
            reply = llm(prompt)
            if not isinstance(reply, str):
                reply = ""
            if len(reply) > 200_000:
                return {"events": 0, "facts": 0,
                        "preferences": 0,
                        "status": "llm_reply_too_large_retry_later",
                        "truncated": True}
            parsed_lines = list(dict.fromkeys(
                ln.strip() for ln in reply.splitlines()
                if ln.strip().upper().startswith(
                    ("FACT:", "PREF:"))))
            if len(parsed_lines) > 500:
                # Storing the first 500 and marking events
                # consolidated would silently lose the rest.
                return {"events": 0, "facts": 0,
                        "preferences": 0,
                        "status": "llm_reply_truncated_retry_later",
                        "truncated": True}
            if not parsed_lines:
                # Empty/garbage model reply: do not mark events
                # consolidated, or memories are silently lost.
                return {"events": 0, "facts": 0, "preferences": 0,
                        "status": "llm_empty_retry_later"}
            seen_pref_keys = set()
            for line in parsed_lines:
                line = line.strip()
                try:
                    if line.upper().startswith("FACT:"):
                        if self.add_fact(line[5:].strip(),
                                         source="consolidation"):
                            facts += 1
                    elif line.upper().startswith("PREF:") \
                            and "=" in line:
                        key, value = line[5:].split("=", 1)
                        if key.strip().lower() in seen_pref_keys:
                            continue  # duplicate evidence
                        seen_pref_keys.add(key.strip().lower())
                        self.set_preference(
                            key.strip(), value.strip(),
                            source="consolidation")
                        prefs += 1
                except ValueError:
                    skipped += 1  # secret/oversized: never store
        else:
            processed = list(rows)
            for row in rows:
                text = _row_text(row["text"]).strip()
                try:
                    m = _REMEMBER_RE.match(text)
                    if m and self.add_fact(
                            m.group(1).rstrip("."),
                            source="consolidation"):
                        facts += 1
                        continue
                    m = _MY_IS_RE.match(text)
                    if m:
                        self.set_preference(
                            m.group(1).strip().replace(" ", "_"),
                            m.group(2).rstrip("."),
                            source="consolidation")
                        prefs += 1
                except ValueError:
                    skipped += 1  # poison event cannot wedge us
        with self._lock, self._txn():
            # Only mark rows whose text is unchanged since the
            # snapshot: an edit during the LLM call must be
            # consolidated in its new form, not skipped.
            for r in processed:
                self._conn.execute(
                    "UPDATE events SET consolidated=1 WHERE id=? "
                    "AND text IS ?",
                    (r["id"], r["text"]))
            self._conn.commit()
        result = {"events": len(processed), "facts": facts,
                  "preferences": prefs}
        if skipped:
            result["skipped"] = skipped
        return result
