"""Shared text-constraint helpers for the planner layer.

One place owns three questions every planner kept answering with
substring checks (and getting wrong):

- Which part of a goal is actually requested, once negated clauses
  ("do not email anyone or save a file") are removed?
- Which consequential categories does the goal prohibit?
- Does a piece of text mention a category at a word boundary
  ("profile"/"sender"/"admin" are not file/send/dm)?

Pure string logic, no I/O, no model calls.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache
from typing import Iterable, Optional, Set, Tuple

from friday.re_gate import GatedRe as _GatedRe

# Long goals: skip searches a literal gate proves cannot
# match (crazy201; see friday/re_gate.py).
re = _GatedRe(re)  # type: ignore[assignment]

# Consequential / surface categories, as word stems. Matching is
# word-boundary based with common inflections, never substring.
CATEGORY_WORDS = {
    # Hindi (roman) action verbs are the same categories:
    # "mat bhejo" prohibits communicating exactly like
    # "do not send"; without them the negation looked bare
    # and swallowed the following positive clause too.
    # Devanagari stems likewise (live 2026-12-29 prod2-c:
    # "ईमेल पाठवू नका" named no category, so the prohibition
    # was invisible). Stem matching carries inflections:
    # पाठवू/पाठवा, फाइलमध्ये, उघडा all contain their stem.
    "communicate": (
        "email", "mail", "message", "dm", "send", "text", "reply",
        "whatsapp", "telegram", "inbox", "gmail",
        "bhej", "bhejo", "bhejna", "bhejiye", "bhejdo",
        "ईमेल", "संदेश", "पाठव", "भेज"),
    "payment": (
        "pay", "buy", "purchase", "order", "checkout", "payment",
        "cart", "book", "reserve", "subscribe", "transfer",
        "kharid", "kharido", "kharidna", "kharidiye",
        "पेमेंट", "पैसे", "खरेदी", "खरीद"),
    "delete": ("delete", "remove", "erase", "trash", "uninstall",
               "wipe", "format", "shutdown",
               "hata", "hatao", "hatana", "mita", "mitao",
               "mitana", "डिलीट", "मिटवा", "हटवा", "हटाओ"),
    "file": (
        "save", "download", "upload", "attach", "file", "folder",
        "document", "spreadsheet", "edit",
        "फाइल", "फ़ाइल", "जतन", "सेव्ह", "सहेज"),
    "post": ("post", "share", "publish", "submit", "comment", "like",
             "follow", "पोस्ट", "शेअर"),
    "open": ("open", "launch", "visit", "navigate",
             "login", "log in", "sign in",
             "khol", "kholo", "kholna", "kholiye",
             "उघड", "खोल"),
    "call": ("call", "ring", "dial", "कॉल"),
    "run": ("run", "execute", "install",
            "chala", "chalao", "chalana", "chalaiye",
            "चालव", "चलाओ", "चलाएं"),
}

_INFLECT = r"(?:s|es|ed|ing|d)?"


def _word_re(words: Iterable[str]) -> re.Pattern:
    return _word_re_cached(tuple(words))


@lru_cache(maxsize=512)
def _word_re_cached(words: Tuple[str, ...]) -> re.Pattern:
    # Inflections include the dropped-e forms: summarize ->
    # summarizing, produce -> producing, save -> saving.
    # Cached (crazy201): has_word rebuilt the same category
    # regexes hundreds of times per long goal.
    variants = []
    for w in words:
        variants.append(re.escape(w) + _INFLECT)
        if w.endswith("e") and " " not in w:
            variants.append(re.escape(w[:-1]) + r"(?:ing|ed)")
    alts = "|".join(sorted(variants, key=len, reverse=True))
    return re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % alts)


_CATEGORY_RES = {name: _word_re(words)
                 for name, words in CATEGORY_WORDS.items()}


def _normalize(text: str) -> str:
    """NFKC + format-char strip: fullwidth/zero-width spellings
    of a category or negation word are the same word."""
    # ASCII is NFKC-stable and contains no Cf format chars,
    # so the per-character scan is identity there (crazy201:
    # this ran ~239 times per long goal in the planner).
    if text.isascii():
        return text
    import unicodedata
    text = unicodedata.normalize("NFKC", text)
    return "".join(
        ch for ch in text
        if unicodedata.category(ch) != "Cf")


def has_word(text: str, words: Iterable[str]) -> bool:
    """Word-boundary (with inflections) mention of any of ``words``."""
    if not isinstance(text, str) or not text:
        return False
    # A bare string is ONE word, never an iterable of characters
    # ("email" must not match the letter "e"); non-string items
    # are malformed input, not words.
    if isinstance(words, str):
        words = (words,)
    # Bounded scan: a huge/corrupt word iterable must not be
    # materialised into a giant regex. Words longer than any
    # real category stem are malformed, not patterns.
    cleaned_list = []
    try:
        for _examined, w in enumerate(words):
            if _examined >= 10000 or len(cleaned_list) >= 256:
                break
            if isinstance(w, str) and 0 < len(w) <= 100:
                # Word identity is spelling-invariant like the
                # text side: "Email"/fullwidth is "email".
                word = _normalize(w).strip().lower()
                if word:
                    cleaned_list.append(word)
    except TypeError:
        return False
    cleaned = tuple(cleaned_list)
    if not cleaned:
        return False
    return _word_re(cleaned).search(
        _normalize(text).lower()) is not None


def categories_in(text: str) -> Set[str]:
    """Consequential categories mentioned in ``text``."""
    if not isinstance(text, str) or not text:
        return set()
    low = _normalize(text).lower()
    # Idiom, not a transaction: "pay (close) attention" must
    # not read as a payment goal/prohibition.
    low = re.sub(
        r"\bpay(?:s|ing|ed)?\s+"
        r"(?:close|full|careful|more|much|special|extra)?\s*"
        r"attention\b", "heed", low)
    # "format" as a noun is a shape, not a wipe: "convert
    # 25/12/2026 to ISO date format" planned DELETE_FILE.
    # The verb aimed at a disk/drive/card stays delete.
    low = re.sub(
        r"\b(?:date|time|datetime|number|currency|file|text|"
        r"iso|csv|json|yyyy|dd|mm)\s+format\b"
        r"|\bin\s+(?:iso|yyyy[-\s]?mm[-\s]?dd|dd[/\s]mm[/\s]yyyy|"
        r"\w+)\s+format\b"
        r"|\bformat\s+of\b", "shape", low)
    return {name for name, rx in _CATEGORY_RES.items()
            if rx.search(low)}


_NEGATION_RE = re.compile(
    r"\b(?:do[-\s]+not|don'?t|dont|cannot|can'?t|couldn'?t|shouldn'?t"
    r"|mustn'?t|won'?t|wouldn'?t|isn'?t|aren'?t|doesn'?t|didn'?t"
    r"|never(?:[-\s]+ever)?|not|without|avoid|refrain"
    r"(?:\s+from)?|mat|nahi(?:n)?(?!\s+to\b)|no\s+need\s+to|no)\b(?![-\w])",
    re.IGNORECASE)
# Postfix prohibition: "sending email is forbidden / not allowed"
# prohibits the whole clause, though the negation trails the action.
_POSTFIX_PROHIBITION_RE = re.compile(
    r"\b(?:is|are|was|were)\s+(?:strictly\s+|absolutely\s+)?"
    r"(?:forbidden|prohibited|banned|not\s+(?:allowed|permitted|okay|ok))"
    r"\b|\b(?:isn'?t|aren'?t|wasn'?t|weren'?t)\s+"
    r"(?:allowed|permitted|okay|ok)\b"
    r"|\b(?:forbidden|prohibited)\s*[:\-]",
    re.IGNORECASE)
# "not only X but also Y" and "whether or not" are not prohibitions;
# "no-code" is excluded by the (?![-\w]) guard above, and a bare
# "no" only counts when it negates a following action/noun phrase
# ("no email needed"), not a topic ("no laptops under 50k" still
# counts as negating that clause's tail, which is the safe read for
# keyword detection: the topic words after it are dropped, never
# turned into actions).
_NOT_ONLY_RE = re.compile(r"\bnot\s+only\b", re.IGNORECASE)

# Clause delimiters. "or"/"nor" inherit a preceding negation
# ("do not email or save"); "and"/"but"/"then" start fresh
# ("do not email, and save the report instead").
_DELIM_RE = re.compile(
    r"(?P<delim>[,;]|\.(?=\s|$)|\b(?:and\s+then|then|but|yet|and|or|nor)\b)",
    re.IGNORECASE)
_INHERIT = {"or", "nor"}


def _split_negation(text: str) -> tuple:
    """(positive_text, prohibited_text) for a goal string."""
    if not isinstance(text, str):
        return "", ""
    # Curly apostrophes (don’t/isn’t) are the same negation.
    text = _normalize(text)
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    # A quoted instruction beside a write/report verb is
    # content to reproduce, never a command to execute
    # ("'chrome kholo' ye likho" requested opening chrome).
    # The quoted span leaves both sides: it is neither the
    # request nor a prohibition.  A quote with no such verb
    # (a search query) stays untouched.
    if re.search(r"\b(?:likho|likhna|write|type|batao|"
                 r"quote)\b", text, re.IGNORECASE):
        text = re.sub(r"'[^']*'|\"[^\"]*\"", " ", text)
    # Reported speech beside an explicit prohibition is
    # likewise content ("usne bola chrome kholo, tum mat
    # kholo" kept the reported order as the request); the
    # reporting clause drops, the prohibition stands.
    if _NEGATION_RE.search(text):
        text = re.sub(
            r"\b(?:usne|unhone|mom ne|papa ne|he|she|they)\s+"
            r"(?:bola|boli|kaha|kahi|said|told|bola hai|"
            r"kaha hai)\b[^,;]*[,;]?\s*",
            "", text, flags=re.IGNORECASE)
    positive, prohibited = [], []
    inherit_neg = False
    pending_neg = False  # pure negation segment ("do not, ...")
    pos = 0
    segments = []  # (delimiter_before, segment)
    for m in _DELIM_RE.finditer(text):
        segments.append((m.group("delim").lower(),
                         text[pos:m.start()]))
        pos = m.end()
    segments.append((None, text[pos:]))
    # First segment has no delimiter; shift so each segment carries
    # the delimiter that precedes it.
    ordered = [("", segments[0][1])]
    for i in range(1, len(segments)):
        ordered.append((segments[i - 1][0], segments[i][1]))
    for delim, segment in ordered:
        seg = segment.strip()
        if delim not in _INHERIT:
            inherit_neg = False
        if not seg:
            continue
        if pending_neg:
            # A bare negation answered by an only/just clause
            # ("nahi, sirf dekho") makes that clause the
            # request, never the prohibited action.
            if re.match(r"(?:sirf|only|bas|just)\b", seg,
                        re.IGNORECASE):
                positive.append(seg)
                pending_neg = False
                continue
            # "do not, under any circumstances, email anyone": the
            # parenthetical between a bare negation and its action
            # does not end the prohibition. It ends once a segment
            # naming a consequential category has been prohibited.
            prohibited.append(seg)
            if categories_in(seg):
                pending_neg = False
                inherit_neg = True
            continue
        if inherit_neg:
            prohibited.append(seg)
            continue
        # Marker gate (crazy201): every lane below needs one
        # of these substrings (postfix/instead/skip/without/
        # bina/alawa/except/nako/mat/nahi/negation shapes),
        # so a marker-free segment is positive as-is without
        # running ~14 regexes per comma segment of a paste.
        _seg_low = seg.lower()
        if not any(_marker in _seg_low for _marker in (
                "forbidden", "prohibited", "banned", "allowed",
                "permitted", "ok", "instead", "rather",
                "in place", "skip", "avoid", "without",
                "bina", "alawa", "kuch", "nothing", "except",
                "nako", "naka", "नको", "नका", "नये", "मत",
                "नाही", "नहीं",
                "mat", "nahi", "not",
                "n't", "dont", "cannot", "never", "refrain",
                "no")):
            positive.append(seg)
            continue
        if _POSTFIX_PROHIBITION_RE.search(seg):
            prohibited.append(seg)
            inherit_neg = True
            continue
        # "instead of downloading, stream it" / "stream it
        # instead of downloading" / "rather than calling,
        # message mom": the instead-of clause is the
        # prohibition, whichever side it sits on; it planned
        # the download/call it replaced.
        _instead = re.search(
            r"\b(?:instead of|rather than|in place of)\b",
            seg, re.IGNORECASE)
        if _instead:
            _head = seg[:_instead.start()].strip(" ,;")
            _tail = seg[_instead.start():].strip()
            if _head:
                positive.append(_head)
            if _tail:
                prohibited.append(_tail)
            continue
        # Contrast conjunction + negated tail: "<positive>
        # pan/lekin <action> karu nako / mat karo" requests
        # the head and prohibits only the tail ("report.txt
        # cha saransh short.md madhe save kar pan delete
        # karu nako" emptied the request; "email likh do
        # lekin bhejo mat" likewise). "pan" also means
        # "also" ("notepad pan nako"), so the tail must
        # name an action before its negation, never the
        # bare negation alone; "mera pan card share kar
        # do" has no negated tail and stays whole.
        _contrast = re.search(
            r"\b(?:pan|lekin|magar|parantu)\b"
            r"|(?<!\S)(?:पण|परंतु|लेकिन|मगर)(?!\S)",
            seg, re.IGNORECASE)
        if _contrast:
            _chead = seg[:_contrast.start()].strip(" ,;")
            _ctail = seg[_contrast.end():].strip(" ,;")
            _cneg = re.search(
                r"\b(?:karu|karun)\s+(?:nako|nakos|naka)\b"
                r"|\bmat\b|\bnahi(?:n)?\b|\bnako\b"
                r"|\bdo[-\s]+not\b|\bdon'?t\b|\bnever\b"
                r"|नको|मत|नाही|नहीं",
                _ctail, re.IGNORECASE)
            if _chead and _cneg and \
                    _ctail[:_cneg.start()].strip(" ,;"):
                positive.append(_chead)
                prohibited.append(_ctail)
                continue
        # Devanagari prohibitions (live 2026-12-29 prod2-c:
        # "कोणालाही ईमेल पाठवू नका" stayed positive text, so
        # neither the prohibition gate nor the file-output
        # gate could see it). Marathi prohibitive is postfix
        # ("<verb>ऊ नका/नको/नये"); Hindi is मत + imperative
        # ("फ़ाइल मत बनाओ") or नहीं + infinitive ("ईमेल नहीं
        # भेजना"). मत as a noun (opinion/vote: "अपना मत बताओ")
        # is excluded by the tell/show verb guard. A positive
        # head joined by आणि/और/पण/लेकिन stays requested;
        # only the negated tail is prohibited.
        _dev_neg = re.search(
            r"(?<!\S)(?:नका|नको|नये)(?!\S)"
            r"|(?<!\S)मत\s+(?!(?:बताओ|बताएं|सुनाओ|दिखाओ)(?!\S))"
            r"\S+(?:ो|ओ|इए|िए|ना)(?!\S)"
            r"|(?<!\S)नहीं\s+\S+(?:ना|नी|ने)(?!\S)",
            seg)
        if _dev_neg:
            _dhead = seg[:_dev_neg.start()].strip(" ,;")
            _conj = None
            for _cm in re.finditer(
                    r"(?<!\S)(?:आणि|और|पण|परंतु|लेकिन|मगर)"
                    r"(?!\S)", _dhead):
                _conj = _cm
            if _conj and _dhead[_conj.end():].strip(" ,;"):
                positive.append(
                    _dhead[:_conj.start()].strip(" ,;"))
                prohibited.append(
                    (_dhead[_conj.end():].strip(" ,;") + " "
                     + seg[_dev_neg.start():].strip()).strip())
            else:
                # A named file before the negated verb stays
                # as the object of any following positive
                # clause, exactly like the roman karu-nako
                # lane below: "डेटा.csv डिलीट करू नको, फक्त
                # वाच" reads डेटा.csv and never deletes it
                # (suite35-fix-c). The whole segment stays
                # prohibited, so the delete category and
                # the never-act gate are unchanged; a file
                # named only in a conjunction tail above is
                # not retained.
                # Single-token filename: a possessive
                # prefix ("माझी डेटा.csv ...") is not part
                # of the file identity.
                _dev_file = re.search(
                    r"(?<!\S)([^\s]+\.(?:txt|md|pdf|docx|"
                    r"xlsx|csv|pptx|log|json|py|js|ts))"
                    r"(?:\s+\S+){0,3}$",
                    _dhead, re.IGNORECASE)
                if _dev_file:
                    positive.append(
                        _dev_file.group(1).strip())
                prohibited.append(seg.strip())
            continue
        # Skip-ads is a prohibition on the ads, never the
        # requested action ("skip the ads, play song" kept
        # the ads clause as requested; "ads skip karo"
        # likewise).  Skipping a song/track is the action
        # itself and stays positive.
        if re.fullmatch(
                r"(?:skip|avoid)\s+(?:the\s+)?"
                r"(?:ads?|advertisements?|commercials?)"
                r"|(?:ads?|advertisements?|commercials?)\s+"
                r"skip\s+(?:karo|kar\s+do|karna)",
                seg, re.IGNORECASE):
            prohibited.append(seg)
            continue
        _without = re.match(
            r"without\s+(?:[a-z]+ing\s+)?"
            r"(?:(?:a|an|the|any)\s+)?\S+"
            r"(?=\s+\S)", seg, re.IGNORECASE)
        if _without:
            prohibited.append(_without.group(0).strip())
            _rest = seg[_without.end():].strip(" ,;")
            if _rest:
                positive.append(_rest)
            continue
        # Hindi "bina <action> kiye/karke" (without doing X)
        # and "<action> kiye bina": the bina span is the
        # prohibition, the rest of the clause is requested.
        # "bina download kiye search karo" planned a download.
        # "bina <noun> ke" is the same without-shape for a
        # thing, not an action ("bina internet ke dekho"
        # kept the internet clause as requested).
        _bina = re.search(
            # "<noun> bina <verb-e/kiye> <rest>" and
            # "<noun> ke bina <rest>": the noun before bina
            # is the without-object ("phone bina chalaye
            # batao", "internet ke bina batao" kept the
            # whole clause as requested).  Trailing bina
            # is the same shape after the positive verb
            # ("batao bina phone", "dekho bina camera
            # khole", "offline batao bina internet").
            r"^\s*\S+\s+bina\s+.+?\s+(?:kiye|karke)\b"
            r"|^\s*\S+\s+bina\s+[a-z]+e(?=\s+\S)"
            r"|^\s*(?!ke\b)\S+\s+ke\s+bina\b"
            r"|\bbina\s+\S+\s+[a-z]+e\s*$"
            r"|\bbina\s+\S+\s*$"
            r"|\bbina\s+.+?\s+(?:kiye|karke)\b"
            r"|\b\S+(?:\s+\S+)?\s+(?:kiye|karke)\s+bina\b"
            r"|\bbina\s+\S+(?:\s+\S+)?\s+ke\b"
            # Bare "bina <verb> <rest>" is the same without-
            # shape ("bina bole dekho", "bina puche dekho"
            # kept the bina clause as requested).  With a
            # named object the verb-e follows it ("bina
            # phone chhuye batao", "bina camera khole
            # batao"): eating only the noun stranded the
            # prohibited verb as requested work.
            r"|^\s*bina\s+\S+\s+[a-z]+e(?=\s+\S)"
            r"|^\s*bina\s+\S+(?=\s+\S)",
            seg, re.IGNORECASE)
        if _bina:
            prohibited.append(_bina.group(0).strip())
            _rest = (seg[:_bina.start()] + " "
                     + seg[_bina.end():]).strip(" ,;")
            if _rest:
                positive.append(_rest)
            continue
        # Exclusivity is a positive request for the named
        # thing alone, never a prohibition of it: "chrome
        # ke alawa kuch nahi kholo" / "notes.txt ke alawa
        # kuch mat kholo" emptied the request, and "sirf
        # chrome kholo aur kuch nahi" prohibited the open.
        _excl = re.fullmatch(
            r"(.+?)\s+ke\s+alawa\s+kuch\s+"
            r"(?:aur\s+)?(?:nahi|nahin|mat|bhi\s+nahi)\s*(.*)",
            seg, re.IGNORECASE)
        if _excl:
            positive.append(
                (_excl.group(1).strip() + " "
                 + _excl.group(2).strip()).strip())
            prohibited.append("kuch aur")
            continue
        _excl_tail = re.fullmatch(
            r"(.+?)\s+(?:aur\s+|and\s+)?"
            r"(?:kuch\s+(?:aur\s+)?nahi|nothing\s+else|"
            r"kuch\s+bhi\s+nahi)",
            seg, re.IGNORECASE)
        if _excl_tail and re.match(
                r"(?:sirf|only|bas|keval)\b", seg,
                re.IGNORECASE):
            positive.append(_excl_tail.group(1).strip())
            prohibited.append("kuch aur")
            continue
        # English except-exclusivity: "do not open
        # anything except notes.txt" / "open nothing
        # except chrome" request exactly the excepted
        # object; both emptied or kept the nothing.
        _except = re.fullmatch(
            r"(?:do[-\s]+not|don'?t|dont|never)\s+"
            r"([a-z]+)\s+(?:anything|everything)\s+"
            r"(?:else\s+)?except\s+(.+)", seg,
            re.IGNORECASE) or re.fullmatch(
            r"([a-z]+)\s+nothing\s+(?:else\s+)?except\s+"
            r"(.+)", seg, re.IGNORECASE)
        if _except:
            positive.append(
                f"{_except.group(1)} "
                f"{_except.group(2).strip()}")
            prohibited.append("anything else")
            continue
        # "sirf padho likho mat": the sirf verb is the
        # request, the second verb before mat is the
        # prohibition; the whole clause was prohibited.
        _sirf_mat = re.fullmatch(
            r"(sirf|only|bas|keval)\s+"
            r"(padho|dekho|batao|sunao|likho|read|look|"
            r"listen|watch)\s+"
            r"([a-z]+)\s+mat(?:\s+(?:karo|karna|kar))?",
            seg, re.IGNORECASE)
        if _sirf_mat:
            positive.append(
                f"{_sirf_mat.group(1)} {_sirf_mat.group(2)}")
            prohibited.append(
                f"{_sirf_mat.group(3)} mat")
            continue
        # Marathi postfix negation: "<verb> karu nako" /
        # "करू नको" / bare "<verb> nako" prohibits the verb
        # before it ("notes.txt delete karu nako" planned
        # DELETE_FILE; "play karu nako" kept play requested).
        # A named file before the verb stays as the object of
        # any following positive clause ("fakt vach"); the
        # next clause is fresh, never inherited-prohibited.
        _nako = re.search(
            r"\b(?:karu|karun)\s+(?:nako|nakos|naka)\b"
            r"|करू\s+नको"
            r"|\b\w+\s+(?:nako|nakos)\s*$",
            seg, re.IGNORECASE)
        if _nako:
            _head = seg[:_nako.start()].strip(" ,;")
            # Bare "<verb> nako" after a positive clause
            # ("... emails.txt madhe save kar pathvu nako",
            # "... save kar arth badlu nako"): only the
            # final verb is prohibited; the earlier clause
            # with its own imperative (save kar / kadh /
            # bana) is the request. The karu-nako form
            # negates the verb before karu itself
            # ("delete karu nako") and never splits.
            if not re.search(r"\b(?:karu|karun)\s+"
                             r"(?:nako|nakos|naka)\b|करू\s+नको",
                             seg, re.IGNORECASE):
                _cand = _head.rsplit(None, 1)[0] \
                    if len(_head.split()) >= 3 else ""
                if _cand and re.search(
                        r"\b(?:save|kar|karo|bana|banav|kadh|"
                        r"kadha|likho|liha)\b", _cand,
                        re.IGNORECASE):
                    positive.append(_cand.strip(" ,;"))
                    prohibited.append(
                        seg[len(_cand):].strip(" ,;"))
                    continue
            _file_head = re.search(
                r"([\w\u0900-\u097f][\w\u0900-\u097f ._-]*"
                r"\.(?:txt|md|pdf|docx|xlsx|"
                r"csv|pptx|log|json|py|js|ts))\s+\S+$",
                _head, re.IGNORECASE)
            if _file_head:
                positive.append(_file_head.group(1).strip())
            prohibited.append(seg.strip())
            continue
        # Scoped postfix negation (crazy253): a positive
        # imperative clause followed by a negated neighbour
        # object ("todo.txt banao notes.txt nahi") keeps
        # the positive clause; the whole segment was
        # prohibited and positive text emptied.
        _scoped_post = re.fullmatch(
            r"(.+?\b(?:banao|banav|bana|karo|kar|chalao|"
            r"chalav|kholo|ughad|delete|hatao|likho|"
            r"liha|padho|vach)\b)\s+"
            r"(\S+(?:\s+\S+)?\s+(?:nahi|nahin|nako))",
            seg, re.IGNORECASE)
        if _scoped_post and _scoped_post.group(1).split()[
                0].lower() not in _scoped_post.group(
                    2).lower().split():
            positive.append(_scoped_post.group(1).strip())
            prohibited.append(_scoped_post.group(2).strip())
            continue
        # Hindi postfix negation: "<action> mat karna/karo"
        # or "<action> mat" -- the action precedes mat, so
        # the generic head/tail split kept it as requested
        # ("download mat karna" -> positive "download").
        # Only when a category action precedes mat, so a
        # noun "yoga mat kharido" is untouched.  A trailing
        # "sirf/only ..." clause stays positive.
        _mat = re.search(
            r"\bmat(?:\s+(?:karna|karni|karne|karo|kar|"
            r"kijiye|karna\s+hai|do|dena|dijiye))?\s*$"
            # Any Hindi imperative/infinitive after mat is
            # the prohibited verb (mat chhuo / mat dalo /
            # mat hilao / mat bolo), not only the category
            # verbs: the object before mat (screen, hath,
            # password, awaaz) names no category, so the
            # clause leaked as requested work.
            r"|\bmat\s+(?:karna|karni|karne|karo|kar|kijiye|"
            r"do|dena|dijiye|bhejo|bhej\w*|kholo|khol\w*|"
            r"lagao|laga\w*|chalao|chala\w*|"
            r"[a-z]+(?:o|na|iye))\b"
            # "<object> mat <verb> karo" with a verb that
            # names no category imperative ("internet mat
            # use karo", "mic mat on karo", "paise mat
            # kharch karo", "time mat waste karo"): the
            # karo tail makes the whole clause the
            # prohibition; the object leaked as requested.
            # Noun-compound mat ("door mat saaf karo") is
            # excluded by the _mat_noun guard below.
            r"|\bmat\s+[a-z]+\s+(?:karo|karna|karni|karne|"
            r"kar\s+do|kijiye)\b",
            seg, re.IGNORECASE)
        # Hindi "nahi" postfix is the same shape: "<action>
        # nahi (hai)" / "<action> nahi karna (hai)" -- the
        # action precedes nahi ("download nahi karna" kept
        # download as requested).  Prefix "nahi <action>"
        # has no category before it and falls through to
        # the generic head/tail split below.
        if not _mat:
            _mat = re.search(
                r"\bnahi(?:n)?(?!\s+to\b)(?:\s+(?:karna|karni|karne|"
                r"karo|kar))?(?:\s+hai)?\b",
                seg, re.IGNORECASE)
        # Money/phone nouns are the action in "paise mat
        # do" / "phone mat karo" though they name no
        # category verb.  Same for the generic do-nothing
        # ("kuch (bhi) mat karo"), no-retry ("retry /
        # dobara try mat karo") and no-internet ("internet
        # use mat karo") postfix shapes: the noun before
        # mat is the prohibited thing.
        # A noun-compound mat (yoga/door/welcome mat) or a
        # bare determiner before it ("ek mat kharido") is a
        # thing to act on, never the prohibition marker.
        _mat_noun = bool(_mat) and bool(re.search(
            r"\b(?:yoga|door|welcome|exercise|bath|floor|"
            r"gym|ek|a|an|the|yeh|woh|mera|meri)\s*$",
            seg[:_mat.start()].strip(), re.IGNORECASE)) \
            and not categories_in(seg[:_mat.start()])
        if _mat and not _mat_noun and (
                categories_in(seg[:_mat.start()])
                or categories_in(seg[_mat.start():])
                or re.search(
                    r"\b(?:paise|paisa|phone|kuch|retry|"
                    r"dobara|internet|ads?)\b",
                    seg[:_mat.start()], re.IGNORECASE)
                # "<object> mat <imperative>" and bare
                # "<verb> mat" are prohibitions whatever
                # the object is ("hath mat lagao", "click
                # mat karo", "bolo mat", "rukna mat").
                or seg[:_mat.start()].strip()):
            _tail = seg[_mat.end():].strip(" ,;")
            _only = re.match(
                r"(?:sirf|only|bas)\b.*", _tail, re.IGNORECASE)
            prohibited.append(seg[:_mat.end()].strip())
            if _only:
                positive.append(_tail)
            elif _tail:
                prohibited.append(_tail)
            inherit_neg = True
            continue
        # Negated clause + trailing positive imperative:
        # "dont use phone batao", "no internet please
        # batao", "never email anyone batao" prohibit the
        # first clause and request the final verb, exactly
        # like "without internet batao".  A word must sit
        # between the negation and the final verb, so the
        # negated verb itself ("dont batao") never leaks
        # as the request.
        _neg_pos = re.fullmatch(
            r"(?:do[-\s]+not|don'?t|dont|never|no|avoid|"
            r"refrain(?:\s+from)?)\s+\S+(?:\s+\S+)*?\s+"
            r"(?:just\s+|sirf\s+|only\s+)?"
            r"(batao|dekho|dikhao|chalao|sunao|padho|"
            r"likho|samjhao|sanga)",
            seg, re.IGNORECASE)
        if _neg_pos:
            prohibited.append(
                seg[:_neg_pos.start(1)].strip(" ,;"))
            positive.append(_neg_pos.group(1))
            continue
        m = None
        _not_only = _NOT_ONLY_RE.search(seg)
        for _cand in _NEGATION_RE.finditer(seg):
            # Only the "not" of "not only" itself is exempt; a
            # second negation in the same clause still prohibits.
            if _not_only and _cand.start() == _not_only.start():
                continue
            # Noun-compound mat is not a negation either
            # ("yoga mat kharido" kept only "yoga").
            if _cand.group(0).lower() == "mat" and (
                    re.search(
                        r"\b(?:yoga|door|welcome|exercise|"
                        r"bath|floor|gym|ek|a|an|the|yeh|"
                        r"woh|mera|meri)\s*$",
                        seg[:_cand.start()].strip(),
                        re.IGNORECASE)
                    or re.match(
                        r"\s+(?:par|pe|ke|ki|ka|mein|me|"
                        r"upar|neeche|paas)\b",
                        seg[_cand.end():], re.IGNORECASE)):
                continue
            m = _cand
            break
        if m is None:
            positive.append(seg)
            continue
        # Keep what precedes the negation ("compare laptops do not
        # buy" -> "compare laptops"); the negated tail is prohibited.
        head = seg[:m.start()].strip(" ,;")
        tail = seg[m.start():].strip()
        if head:
            positive.append(head)
        if tail:
            prohibited.append(tail)
        inherit_neg = True
        if not head and not categories_in(tail):
            # Bare negation with no action yet: the action may be
            # in a following comma segment (parenthetical above).
            # Only when the tail is negation + filler: "avoid
            # clicking ads, open the article" already named its
            # action (clicking), so the next clause is positive
            # and must not be swallowed as the prohibited action.
            _rest_words = re.findall(
                r"[a-z]+", tail[m.end() - m.start():].lower())
            if all(w in ("ever", "please", "at", "all",
                         "under", "any", "circumstances",
                         "now", "from")
                   for w in _rest_words):
                pending_neg = True
    return " ".join(positive), " ".join(prohibited)


def positive_text(text: str) -> str:
    """Goal text with negated clauses removed."""
    return _split_negation(text)[0]


def prohibited_text(text: str) -> str:
    """The negated clauses of a goal, joined."""
    return _split_negation(text)[1]


def prohibited_categories(text: str) -> Set[str]:
    """Consequential categories the goal explicitly prohibits."""
    _prohibited = prohibited_text(text)
    cats = categories_in(_prohibited)
    # Money/phone nouns carry the category in Hindi postfix
    # prohibitions ("paise mat do", "phone mat karo") though
    # they are not category verbs in positive text.
    if re.search(r"\b(?:paise|paisa)\b", _prohibited,
                 re.IGNORECASE):
        cats.add("payment")
    if re.search(r"\bphone\s+(?:mat|nahi|nahin)\b",
                 _prohibited, re.IGNORECASE):
        cats.add("call")
    return cats


def as_text(value, limit: int) -> Optional[str]:
    """Strict model-output text: only real strings, bounded.

    Numbers/bools/None/containers are malformed model output, not
    text to type or click ("True"/"None"/"{'x': 1}" must never
    reach the laptop)."""
    if not isinstance(value, str):
        return None
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        return ""
    return value[:limit]


def as_finite_float(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            out = float(value)
        except OverflowError:
            return None  # huge int: corrupt magnitude, not a float
        return out if math.isfinite(out) else None
    if isinstance(value, str):
        text = value.strip()
        # Model-output strictness: Python literal spellings
        # ("1_000") and embedded spaces are not numbers a
        # model was asked to emit.
        if not text or "_" in text or any(
                ch.isspace() for ch in text):
            return None
        try:
            out = float(text)
        except ValueError:
            return None
        return out if math.isfinite(out) else None
    return None


def redacted_bounded(value, limit: int) -> str:
    """Redact BEFORE truncating, then cap.

    Truncating first can cut a secret token in half and leak its
    surviving prefix (the redactor no longer recognises it).
    Only a bounded window past the cap is scanned (the redactor
    is superlinear on long tokens), overlong tokens are clipped
    before scanning, and a secret-shaped partial token at the
    cap boundary is dropped rather than leaked.
    """
    if not isinstance(value, str):
        return ""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        return ""
    if limit == 0:
        return ""
    window = value[:limit + 1024]
    # Clip overlong tokens before scanning: a 50k single token
    # must not hang the redactor, and its tail is past any cap
    # this helper serves anyway.
    parts = re.split(r"(\s+)", window)
    window = "".join(
        part[:1000] if len(part) > 1000 and not part.isspace()
        else part for part in parts)
    try:
        from friday.secrets_text import redact
        result = redact(window)[:limit]
    except Exception:  # noqa: BLE001 - never leak on redactor failure
        return ""
    if len(value) > limit and result and not result[-1].isspace():
        tail = result.rsplit(None, 1)[-1]
        # Boundary cuts a token: if it looks secret-shaped
        # (digits/symbols/label), drop it instead of leaking a
        # prefix the redactor could not recognise in full.
        if any(ch.isdigit() for ch in tail) or \
                any(ch in tail for ch in "-_=/+:@"):
            result = result[:len(result) - len(tail)].rstrip()
    return result


_FAILURE_STATUSES = {
    "failed", "failure", "error", "unknown", "partial", "timeout",
    "timed_out", "blocked", "denied", "refused", "cancelled",
    "canceled", "incomplete", "unverified", "needs_repair",
    "unsuccessful", "rejected", "aborted", "expired", "not_done",
    "not_completed", "in_progress", "pending", "running", "queued",
    "skipped", "dropped", "invalid", "unavailable", "down",
}
_BOOL_FIELDS = ("ok", "success", "is_success", "completed", "sent",
                "achieved", "handled", "done", "complete", "finished",
                "verified", "delivered", "published", "uploaded")
_ERROR_FIELDS = ("error", "errors", "failure", "exception",
                 "error_message", "error_detail")
_CODE_FIELDS = ("error_code", "exit_code", "return_code")
_FLAG_FIELDS = ("blocked", "needs_repair", "truncated", "timed_out",
                "partial", "failed", "captcha")


def explicit_failure(record, ignore=()) -> bool:
    """True when a result/response explicitly contradicts success.

    Checks the fields a success claim can hide beside: ok/success/
    completed/... explicitly false (including "false"/0 forms), a
    failed/blocked/unknown status, a blocked/needs-repair/truncated
    flag that is not exactly False, or a non-empty error. Missing
    fields are not failure (pinned: missing finish_reason/ok is
    accepted by callers that allow it); unreadable fields are.
    """
    def _get(name):
        if isinstance(record, dict):
            return record.get(name, None), name in record
        try:
            value = getattr(record, name, None)
        except Exception:  # noqa: BLE001 - unreadable is unknown
            return None, True
        # A method sharing the field name (ActionResult.success /
        # .blocked classmethods) is not an outcome field.
        if callable(value):
            return None, False
        return value, hasattr(record, name)

    for name in _BOOL_FIELDS:
        if name in ignore:
            continue
        value, present = _get(name)
        if not present or value is None or value is True:
            continue
        if isinstance(value, str) and value.strip().lower().strip(".!") \
                in ("true", "yes", "1", "ok", "success", "done",
                    "completed", "verified"):
            continue
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool) and value == 1:
            continue
        # Explicit false forms AND corrupt values ("banana", [],
        # 2) are not a success verdict: present-but-unreadable
        # fails closed, like the flag fields below.
        return True
    for name in ("status", "state", "result_status"):
        if name in ignore:
            continue
        value, present = _get(name)
        if present and value is not None \
                and not isinstance(value, str):
            return True  # corrupt status is unknown, not clean
        if present and isinstance(value, str):
            # "failed." / "error: boom" / "not-done" are the same
            # explicit failure as the bare status word.
            norm = re.sub(r"[^a-z]+", "_",
                          value.strip().lower()).strip("_")
            head = norm.split("_", 1)[0]
            if norm in _FAILURE_STATUSES or (
                    head in _FAILURE_STATUSES and re.match(
                        re.escape(head) + r"[\s:;,.!]",
                        value.strip().lower())):
                return True
            # Compound statuses ("partial_failure", "send_failed",
            # "not_sent", "undelivered") name the same failure;
            # "error_free" is the clean exception.
            tokens = norm.split("_")
            if tokens[-1:] == ["free"] and len(tokens) == 2:
                continue
            if norm in ("no_error", "without_error", "no_failure",
                        "not_failed", "no_errors", "without_errors",
                        "no_failures", "without_failure"):
                continue
            if any(tok in _FAILURE_STATUSES
                   or tok in ("error", "errors", "failure",
                              "failures", "fail")
                   for tok in tokens) \
                    or norm.startswith(("not_", "un")) and norm in (
                        "not_sent", "not_delivered", "not_verified",
                        "undelivered", "unverified", "unsuccessful"):
                return True
    for name in _FLAG_FIELDS:
        if name in ignore:
            continue
        value, present = _get(name)
        if present and value is not False:
            # A present-but-None/"false" flag is unknown, not clean.
            return True
    for name in _ERROR_FIELDS:
        if name in ignore:
            continue
        value, present = _get(name)
        if present and value is not None and value is not False:
            if isinstance(value, str) and value.strip():
                return True
            if isinstance(value, (list, tuple, dict, set)) and value:
                return True
            if value is True:
                return True
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool) and value != 0:
                return True
            if isinstance(value, (bytes, bytearray)) and value:
                return True
            # Any other present error value (an exception
            # instance, a corrupt object) is an explicit
            # error beside the success claim, never clean
            # merely because its type was unlisted.
            if not isinstance(value, (str, list, tuple, dict,
                                      set, int, float, bytes,
                                      bytearray)):
                return True
    for name in _CODE_FIELDS:
        if name in ignore:
            continue
        value, present = _get(name)
        if not present or value is None or value is False:
            continue
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            if value != 0:
                return True
            continue
        if isinstance(value, str) and value.strip().lower() \
                in ("", "0", "ok", "none", "success"):
            continue
        return True  # named error/exit code beside an ok claim
    return False


# -- model decline / evidence-ordering shapes (residuals-d) ----------
# A model that declines, asks for clarification, or returns a
# partial plan beside usable-looking steps has not returned a
# plan: executing the steps would act on a guess the model
# itself disowned, and presenting the kept subset as complete
# is a false end state.  Every planner parse path shares these
# shapes so a decline cannot launder through whichever lane
# forgot to check it.
_DECLINE_FLAG_FIELDS = (
    "decline", "declined", "refusal", "refuse", "refused",
    "cannot", "can_not", "unable", "needs_clarification",
    "clarification_needed", "needs_more_info",
    "needs_more_information", "missing_info",
    "missing_information", "insufficient_info",
    "insufficient_information", "needs_model", "needs_human",
    "human_needed", "human_lane", "incomplete", "partial_plan",
    "is_partial", "question", "clarification", "clarify")
_POSSIBLE_FIELDS = ("can_do", "possible", "feasible", "doable",
                    "able", "can_complete", "can_help")
_DECLINE_STATUS_VALUES = {
    "decline", "declined", "refusal", "refused", "refuse",
    "cannot",
    "cant", "can_not", "unable", "needs_clarification",
    "clarification_needed", "needs_more_info", "needs_human",
    "needs_model", "partial", "incomplete", "blocked",
    "not_possible", "impossible", "unsupported", "no_plan",
    "none"}
_FALSE_WORDS = {"", "false", "no", "0", "none", "null", "off"}
_TRUE_WORDS = {"true", "yes", "1", "ok", "on"}


def _decline_value(value) -> bool:
    """Truthy decline flag value; explicit false forms are not
    a decline, corrupt values fail closed."""
    if value is True:
        return True
    if value is False or value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower().strip(".!") \
            not in _FALSE_WORDS
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True


def model_decline(record) -> bool:
    """True when a model-output record declines / is partial /
    asks instead of planning, whatever steps ride beside it.

    Covers explicit_failure shapes (ok:false, error, partial,
    refused status) under canonical key spellings, decline /
    clarification / missing-info flags, can_do:false forms,
    and decline status/decision values.  Missing fields and
    explicit false decline flags are not a decline."""
    if not isinstance(record, dict):
        return False
    from friday.verdict import canon
    norm = {}
    for key, value in record.items():
        if isinstance(key, str):
            norm.setdefault(canon(key), value)
    if explicit_failure(norm):
        return True
    # Outcome claimed true beside a plan that has not run is
    # evidence pre-decided, not a plan.  ok/success envelopes
    # stay benign; done/sent/delivered/... do not.
    for name in ("done", "completed", "complete", "finished",
                 "sent", "delivered", "published", "uploaded",
                 "verified", "achieved", "handled"):
        if name in norm and _decline_value(norm[name]):
            return True
    for name in _DECLINE_FLAG_FIELDS:
        if name in norm and _decline_value(norm[name]):
            return True
    for name in _POSSIBLE_FIELDS:
        if name not in norm or norm[name] is None:
            continue
        value = norm[name]
        if value is True:
            continue
        if isinstance(value, str) and \
                value.strip().lower().strip(".!") in _TRUE_WORDS:
            continue
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool) and value == 1:
            continue
        return True
    for name in ("status", "state", "result_status", "decision",
                 "action", "intent", "outcome", "result"):
        value = norm.get(name)
        if isinstance(value, str) and \
                canon(value) in _DECLINE_STATUS_VALUES:
            # "action" on a step record names the step verb,
            # never a decline, unless it literally says so;
            # the value set above already excludes real verbs.
            return True
    for name in ("reason", "refusal_reason", "decline_reason",
                 "message", "explanation", "rationale"):
        value = norm.get(name)
        if isinstance(value, str) and refusal_prose(value):
            return True
    return False


_REFUSAL_PROSE_RE = re.compile(
    r"(?i)(?:"
    # English whole-task / partial decline.  A specific-method
    # workaround ("cannot open X directly, search instead")
    # names its object and is not matched: the object here is
    # the task/this/that/help, or sorry carries the decline.
    r"\bi\s+(?:cannot|can'?t|can\s+not|am\s+unable\s+to|"
    r"am\s+not\s+able\s+to|won'?t|will\s+not|must\s+decline|"
    r"have\s+to\s+decline)\s+(?:\w+\s+){0,3}?"
    r"(?:this|that|it|the\s+(?:task|goal|request)|"
    r"help\s+with|assist\s+with|complete|do\s+this|"
    r"do\s+that)\b|"
    r"\b(?:sorry|apologies|unfortunately)\b[^.\n]{0,60}?"
    r"\b(?:cannot|can'?t|can\s+not|unable|not\s+able|"
    r"won'?t)\s+(?:\w+\s+){0,2}?"
    r"(?:help|assist|complete|this|that|it|the\s+task|"
    r"the\s+request)\b|"
    r"\bunable\s+to\s+(?:complete|perform|do|help|assist|"
    r"plan)\b|"
    r"\bnot\s+possible\s+for\s+me\b|"
    r"\bi\s+(?:must|have\s+to)\s+(?:decline|refuse)\b|"
    r"\bneeds?\s+clarification\b|"
    r"\bnot\s+enough\s+(?:information|info|detail)\b|"
    # Hinglish decline.
    r"\bmain\s+(?:ye|yeh|yeh\s+kaam|ye\s+kaam|isko|usko)\b"
    r"[^.\n]{0,40}?\bnahi\s+(?:kar\s+sakta|kar\s+sakti|"
    r"kar\s+paunga|kar\s+paungi|ho\s+payega)\b|"
    r"\b(?:ye|yeh)\s+(?:mere\s+bas\s+ka\s+nahi|"
    r"nahi\s+ho\s+(?:payega|sakta|sakti))\b|"
    r"\bmaaf\s+(?:karo|karna|kijiye)\b[^.\n]{0,60}?"
    r"\bnahi\b|"
    # Hindi (Devanagari) decline.
    r"मैं\s+(?:यह|ये|इसे|उसे)[^।\n]{0,40}?"
    r"(?:नहीं\s+कर\s+सकता|नहीं\s+कर\s+सकती|"
    r"नहीं\s+कर\s+पाऊंगा|नहीं\s+कर\s+पाऊंगी)|"
    r"(?:माफ़|माफ)\s+कीजिए[^।\n]{0,60}?नहीं|"
    r"यह\s+मेरे\s+लिए\s+संभव\s+नहीं|"
    # Marathi decline.
    r"मी\s+(?:हे|हे\s+काम)[^।\n]{0,40}?"
    r"(?:करू\s+शकत\s+नाही|करता\s+येणार\s+नाही)|"
    r"मला\s+हे\s+करता\s+येणार\s+नाही|"
    r"(?:माफ\s+करा)[^।\n]{0,60}?(?:शकत\s+नाही|नाही)|"
    r"हे\s+शक्य\s+नाही|"
    r"\bmi\s+he\s+karu\s+shakat\s+nahi\b|"
    r"\bmala\s+he\s+karta\s+yenar\s+nahi\b"
    r")")


def refusal_prose(text) -> bool:
    """True when prose beside/inside model JSON declines the
    task (EN/Hinglish/Hindi/Marathi) instead of introducing a
    plan.  Bounded scan; non-text is not prose."""
    if not isinstance(text, str) or not text.strip():
        return False
    return _REFUSAL_PROSE_RE.search(text[:4000]) is not None


_OUTCOME_CLAIM_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:message|email|mail|payment|order|file|document|"
    r"post|comment|reply|transfer|booking|form|request|"
    r"upload|download)\s+(?:has\s+been\s+|was\s+|is\s+)?"
    r"(?:sent|delivered|paid|placed|saved|deleted|removed|"
    r"submitted|posted|published|uploaded|downloaded|"
    r"booked|confirmed|completed|created|renamed|moved|"
    r"copied)\b|"
    r"\bsuccessfully\s+(?:sent|paid|saved|deleted|submitted|"
    r"posted|published|uploaded|booked|completed|created)\b|"
    r"\b(?:payment|order|booking|submission)\s+"
    r"(?:successful|complete|completed|confirmed)\b|"
    r"\b(?:bhej\s+diya|bheja\s+gaya|ho\s+gaya|save\s+ho\s+gaya|"
    r"delete\s+ho\s+gaya|payment\s+ho\s+gaya)\b|"
    r"(?:भेज\s+दिया|हो\s+गया|सेव\s+हो\s+गया|"
    r"डिलीट\s+हो\s+गया|पाठवले|झाले\s+आहे|"
    r"सेव\s+झाले|डिलीट\s+झाले)"
    r")")


def outcome_claim(text) -> bool:
    """True when evidence text claims a completed outcome
    ("message sent", "payment successful", "bhej diya")
    rather than naming a place/label ("Sent folder", "Done"
    button).  Such evidence only proves anything after the
    action that produces it."""
    if not isinstance(text, str) or not text.strip():
        return False
    return _OUTCOME_CLAIM_RE.search(text[:1000]) is not None


def bounded_goal(value, limit: int = 4000) -> str:
    """Goal/context text safe to put in a prompt: str-only, capped,
    secrets redacted before truncation."""
    return redacted_bounded(value, limit)
