"""Literal-prefilter gate for module-level ``re`` searches.

The parser/planner run well over a thousand distinct regexes
against one command.  On a short command that is a couple of
milliseconds; on a long paste every pattern rescans the whole
text, so diffuse regex cost grows with paste length even when
almost no lane can possibly match (speed28 gated three lanes
by hand; crazy201 generalises the gate).

For each pattern we derive, once and lazily, *mandatory
literal sets*: for every top-level alternative, a list of
literal sets such that any text it matches contains at
least one literal from every set (``nahi`` and one of
``hai/hain/is`` for a correction shape, not just the
first).  The derivation walks the pattern AST and only
ever picks mandatory elements (literal runs, mandatory
subpatterns/branches/repeats, positive assertions), so
each set is a necessary condition, never a guess: if some
set has no literal in the text, that alternative cannot
match, and when no alternative can, the search is
skipped; otherwise the real regex runs unchanged.  A
gate may skip work, never a verdict.

Case-insensitive patterns gate on the same literals with
checked against the lowered text (see _FOLD_SPECIALS)
("s" also matches "ſ", "k" matches "K", "i" matches
"İ"/"ı" -- verified exhaustively).  Patterns that cannot
be gated exactly fall back to the plain regex: alternatives
with no guaranteed literal, non-ASCII alphabetic literals
under IGNORECASE, oversized gates, and anything the
derivation does not understand.  Short texts never pay for
derivation or gate checks.

Span alternatives (``A [^.]* B``) need more: the trigger
literal is present in a long paste, so the literal gate
opens, and the regex rescans to end-of-text from every A
occurrence -- quadratic when B never occurs.  For those
patterns a span gate is derived too (speed28 for one
hand-gated pattern, generalised here in crazy203 after a
nested alternation group silently disabled that gate):
alternatives are expanded through plain alternation
groups, non-span alternatives compile into a remainder
pattern, and each span alternative gets a necessary
left-literal-before-right-literal condition plus, when
its fragments are end-determined, a linear span-chain
evaluation.  The span gate only ever proves "no match"
(or, for boolean callers, "match" via a chain); anything
undecided runs the plain regex unchanged.
"""

from __future__ import annotations

import re as _re
from re import _constants as _C
from re import _parser as _sre

# Only long text pays: below this a plain regex scan is
# cheaper than a gate check (same threshold as speed28's
# span gate).
_LONG = 512
# A gate wider than this costs more to check than the scan
# it might save.
_MAX_GATE = 256
# Patterns are source literals (finite), but a caller could
# build patterns dynamically; bound the cache so it cannot
# grow or retain caller text without limit.
_MAX_CACHE = 16384

# (pattern, flags) -> checker or None (ungateable).  A
# checker is (gate literals or None, icase, span gate or
# None); gate literals are checked by substring scans
# (each a C two-way search; an alternation regex retries
# every branch at every position and measured slower),
# lowered and checked against the lowered text for
# case-insensitive patterns.
_CACHE: dict = {}

# Identity-keyed haystack cache for long text: one parse
# runs >1000 gate checks against a handful of long string
# objects, and each check used to re-lower the whole paste
# and rescan it per literal.  Entries hold a reference to
# the string, so identity can never alias a different
# string; bounded to a few recent pastes.  Each entry is
# [string, lowered, lowered_charset, original_charset,
# lowered_presence, original_presence]: literal presence
# verdicts memoised per haystack (deep-gaps2-d), since one
# parse asks ~1400 gate questions whose literals repeat
# across patterns, and each unmemoised survivor rescanned
# the whole paste.
# A literal can only occur if every character of it occurs
# in the haystack, so a charset miss proves absence
# without a scan; survivors still get the exact substring
# check, so gate verdicts are unchanged (run14 speed).
_HAY_CACHE: list = []
_HAY_CACHE_MAX = 8


def _hay_entry(string):
    for entry in _HAY_CACHE:
        if entry[0] is string:
            return entry
    entry = [string, None, None, None, {}, {}]
    _HAY_CACHE.append(entry)
    del _HAY_CACHE[:-_HAY_CACHE_MAX]
    return entry

# (pattern, flags) -> compiled pattern.  The stdlib re cache
# holds 512 entries; the parser/planner lanes run well over
# a thousand distinct patterns per command, so re.search(...)
# thrashes it and recompiles on nearly every call (measured
# ~1,500 _compile calls per parse).  This cache is sized for
# the real pattern inventory and bounded the same way.
_COMPILED: dict = {}

# Optional pacing hook, registered by friday.warmup: called
# on a compile/gate-derivation cache miss so background
# warmup can yield mid-shape while a foreground command
# holds its lease (prod18-c: yields only between shapes
# left single 1.8-2.5s compile shapes competing with the
# first goal for the GIL, so a racing first goal was no
# faster than cold). The hook decides whether to sleep;
# foreground callers must never sleep in it.
_compile_yield_hook = None


def set_compile_yield_hook(hook) -> None:
    global _compile_yield_hook
    _compile_yield_hook = hook if callable(hook) else None


def _yield_before_compile() -> None:
    hook = _compile_yield_hook
    if hook is not None:
        try:
            hook()
        except Exception:  # noqa: BLE001 - pacing only
            pass


def _compiled(pattern, flags):
    # Hit path is the hot one (~160k calls per 64 safety-gate
    # commands in suite33 profiling): subscript + KeyError
    # beats .get + None check there.  Most calls carry no
    # flags; keying those by the pattern alone (a str/bytes
    # key can never collide with a (pattern, flags) tuple)
    # skips the tuple build + tuple hash on every one of
    # the ~1000 gated calls a single command makes
    # (run49-fix-c profiling).
    key = pattern if not flags else (pattern, flags)
    try:
        return _COMPILED[key]
    except KeyError:
        _yield_before_compile()
        # The foreground command may have compiled this
        # pattern while warmup yielded; reuse it.
        cached = _COMPILED.get(key)
        if cached is not None:
            return cached
        compiled = _re.compile(pattern, flags)
        if len(_COMPILED) >= _MAX_CACHE:
            _COMPILED.clear()
        _COMPILED[key] = compiled
        return compiled

# Span-gate derivation is the expensive half of _derive
# (AST walk + alternative expansion + fragment compiles),
# and it can only matter for a search whose literal gate
# already opened: a closed literal gate proves no match
# without it, and match/fullmatch never consult it.  So a
# checker starts with this sentinel and the span gate is
# derived on first such search, then cached in its place.
# Deriving both up front made the first long paste pay
# for ~500 span derivations it never used (Windows run9:
# 2.45s parse against the 2.0s budget).
_SPAN_PENDING = object()

# Unicode fold variants beyond ASCII upper/lower, verified
# exhaustively against re.IGNORECASE: i also matches
# U+0130/U+0131, k matches U+212A, s matches U+017F.  Of
# these only U+212A lowers to the ASCII letter; text
# containing the other three bypasses the lowered check
# (gate opens, plain regex runs).
_FOLD_SPECIALS = "İıſ"


def _fold_safe(lowered_lit: str) -> bool:
    """A lowered literal whose presence in the lowered
    text is necessary for an IGNORECASE match.  ASCII and
    caseless scripts (Devanagari: lower == upper == the
    character itself, so case folding cannot produce a
    different character) are safe; cased non-ASCII
    letters are not (é/É, ſ/s, ς/σ, İ/i fold across
    characters whose lowerings differ)."""
    return all(
        c.lower() == c and (c.isascii() or c.upper() == c)
        for c in lowered_lit if c.isalpha())


def _score(lit: str) -> int:
    return len(lit) + (2 if len(lit) >= 2 and any(
        not c.isalpha() for c in lit) else 0)


def _hitting(seq):
    """Literal set every match of ``seq`` must draw from:
    pick the mandatory element whose alternatives are most
    selective.  None when no element guarantees a literal."""

    best = None
    run = ""

    def consider(s):
        nonlocal best
        if s and (best is None or min(map(_score, s))
                  > min(map(_score, best))):
            best = s

    for op, arg in seq:
        if op == _C.LITERAL:
            run += chr(arg)
            continue
        if run:
            consider({run})
            run = ""
        if op == _C.SUBPATTERN:
            # (group, add_flags, del_flags, subpattern); a
            # scoped (?i:...) is handled by the caller's
            # lowered-text checker, which over-approximates
            # exact literals elsewhere in the pattern.
            consider(_hitting(list(arg[-1])))
        elif op == _C.BRANCH:
            sets = [_hitting(list(b)) for b in arg[1]]
            if all(sets):
                consider(set().union(*sets))
        elif op in (_C.MAX_REPEAT, _C.MIN_REPEAT):
            if arg[0] >= 1:
                consider(_hitting(list(arg[2])))
        elif op == _C.ASSERT:
            # Positive lookahead/behind contents must match
            # somewhere in the text, so their literals are
            # mandatory too.  ASSERT_NOT is never read.
            consider(_hitting(list(arg[-1])))
        elif op == getattr(_C, "ATOMIC_GROUP", None):
            consider(_hitting(list(arg)))
    if run:
        consider({run})
    return best


def _mandatory_sets(seq):
    """Literal sets every match of ``seq`` must draw from,
    one per mandatory element: a match contains at least
    one literal from each set.  Elements that guarantee
    no literal (digit classes, optional groups) add no
    set; they weaken the gate, never falsify it."""
    sets, run = [], ""

    def flush():
        nonlocal run
        if run:
            sets.append({run})
            run = ""

    for op, arg in seq:
        if op == _C.LITERAL:
            run += chr(arg)
            continue
        flush()
        if op == _C.SUBPATTERN:
            inner = list(arg[-1])
            if len(inner) == 1 and inner[0][0] == _C.BRANCH:
                hits = _hitting(inner)
                if hits:
                    sets.append(set(hits))
            else:
                sets.extend(_mandatory_sets(inner))
        elif op == _C.BRANCH:
            branch_hits = [_hitting(list(b))
                           for b in arg[1]]
            if all(branch_hits):
                sets.append(set().union(*branch_hits))
        elif op in _REPEAT_OPS:
            if arg[0] >= 1:
                sets.extend(_mandatory_sets(list(arg[2])))
        elif op == _C.ASSERT:
            # Positive assertion contents must match
            # somewhere in the text.  ASSERT_NOT is
            # never read.
            sets.extend(_mandatory_sets(list(arg[-1])))
        elif op == getattr(_C, "ATOMIC_GROUP", None):
            sets.extend(_mandatory_sets(list(arg)))
    flush()
    unique = []
    for s in sets:
        if s and s not in unique:
            unique.append(s)
    # A superset adds nothing beside its subset: drawing
    # from the subset already draws from the superset.
    return [s for s in unique
            if not any(other < s for other in unique)]


# ------------------------------------------------- span chains
# ``A [^.]* B`` as a regex rescans to end-of-text from
# every A occurrence.  The helpers below answer the same
# boolean question from occurrence lists: a chain exists
# iff occurrences line up in order with no "." in any gap.
# Occurrence starts are complete (the wrapper lookahead
# succeeds at every start where the fragment can match);
# ends are the first match the engine finds at that start,
# so a fragment used before the last position must be
# end-determined (see _end_determined) for the chain to
# answer exactly what the span regex answers.
_OCC_WRAPPERS: dict = {}


def _occurrences(pattern, low):
    """All occurrences, overlaps included, as parallel
    (starts, ends) lists."""
    wrapper = _OCC_WRAPPERS.get(pattern)
    if wrapper is None:
        if len(_OCC_WRAPPERS) >= _MAX_CACHE:
            _OCC_WRAPPERS.clear()
        wrapper = _re.compile(
            "(?=(" + pattern.pattern + "))", pattern.flags)
        _OCC_WRAPPERS[pattern] = wrapper
    starts, ends = [], []
    for m in wrapper.finditer(low):
        starts.append(m.start(1))
        ends.append(m.end(1))
    return starts, ends


def _next_occurrence(occ, pos, limit):
    """Earliest-ending occurrence with pos <= start <=
    limit, or None.  Overlapping occurrences can end out
    of start order, and the earliest end leaves the most
    room for the rest of a chain; candidates starting at
    or after the current best end cannot end earlier, so
    the scan stays inside one match-length window."""
    import bisect
    starts, ends = occ
    i = bisect.bisect_left(starts, pos)
    if i >= len(starts) or starts[i] > limit:
        return None
    best = i
    j = i + 1
    while j < len(starts) and starts[j] <= limit \
            and starts[j] < ends[best]:
        if ends[j] < ends[best]:
            best = j
        j += 1
    return starts[best], ends[best]


def _span_chain(low, *patterns, dot_free=True):
    """bool(re.search(A + "[^.]*" + B + ..., low)), linear;
    with dot_free=False the gaps are ".*" instead.  Every
    pattern except the last must be end-determined."""
    import bisect
    # Sequential, bailing on the first absent fragment:
    # the verdict is already False then, and a later
    # fragment can be the expensive one -- the compound
    # lane's digit-amount alternative rescans a long
    # digit/comma paste quadratically (``\d[\d,]*`` then
    # backtracks for a currency word at every position),
    # which a plain paste with no conjunction paid whole
    # even though the chain could never close.
    occ_lists = []
    for pattern in patterns:
        occ = _occurrences(pattern, low)
        if not occ[0]:
            return False
        occ_lists.append(occ)
    dots = [m.start() for m in _re.finditer(r"\.", low)] \
        if dot_free else []
    for first_end in occ_lists[0][1]:
        pos = first_end
        for occ in occ_lists[1:]:
            if dot_free:
                d = bisect.bisect_left(dots, pos)
                limit = dots[d] if d < len(dots) else len(low)
            else:
                limit = len(low)
            nxt = _next_occurrence(occ, pos, limit)
            if nxt is None:
                break
            pos = nxt[1]
        else:
            return True
    return False


# ------------------------------------------------- span gate
_REPEAT_OPS = (_C.MAX_REPEAT, _C.MIN_REPEAT,
               _C.POSSESSIVE_REPEAT)


def _is_span(op, arg):
    """A repeat of any-char or not-dot: the quadratic
    shape, whatever its bounds."""
    if op not in _REPEAT_OPS:
        return False
    inner = list(arg[2])
    return len(inner) == 1 and (
        inner[0][0] == _C.ANY
        or (inner[0][0] == _C.NOT_LITERAL
            and inner[0][1] == 46))  # [^.]*


def _walk(seq):
    for op, arg in seq:
        yield op, arg
        if op == _C.SUBPATTERN:
            yield from _walk(list(arg[-1]))
        elif op == _C.BRANCH:
            for branch in arg[1]:
                yield from _walk(list(branch))
        elif op in _REPEAT_OPS:
            yield from _walk(list(arg[2]))
        elif op in (_C.ASSERT, _C.ASSERT_NOT):
            yield from _walk(list(arg[-1]))
        elif op == getattr(_C, "ATOMIC_GROUP", None):
            yield from _walk(list(arg))


def _contains_span(seq):
    return any(_is_span(op, arg) for op, arg in _walk(seq))


def _flatten(seq):
    """Splice mandatory plain subpatterns into the
    sequence (their contents match in place, in order).
    A subpattern holding a bare alternation stays whole:
    its alternatives are not sequence elements."""
    out = []
    for op, arg in seq:
        if op == _C.SUBPATTERN:
            inner = list(arg[-1])
            if len(inner) == 1 and inner[0][0] == _C.BRANCH:
                out.append((op, arg))
            else:
                out.extend(_flatten(inner))
        else:
            out.append((op, arg))
    return out


def _split_top(src):
    """Split on top-level ``|`` (outside groups/classes)."""
    parts, depth, in_class, esc, start = [], 0, False, \
        False, 0
    for i, ch in enumerate(src):
        if esc:
            esc = False
        elif ch == "\\":
            esc = True
        elif in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            parts.append(src[start:i])
            start = i + 1
    parts.append(src[start:])
    return parts


def _class_end(src, i):
    """Index just past the character class at src[i]."""
    j = i + 1
    if j < len(src) and src[j] == "^":
        j += 1
    if j < len(src) and src[j] == "]":
        j += 1
    while j < len(src):
        if src[j] == "\\":
            j += 2
            continue
        if src[j] == "]":
            return j + 1
        j += 1
    return len(src)


def _group_at(src, i):
    """(end, kind, inner_start, inner_end) for the group
    opening at src[i], or None if unbalanced.  Kinds:
    plain/capture/scoped groups may be distributed or
    unwrapped; assert/assert_not/atomic/other may not."""
    if src.startswith("(?#", i):
        close = src.find(")", i + 3)
        if close < 0:
            return None
        return close + 1, "other", i + 3, close
    kind, inner_start = "capture", i + 1
    if src.startswith("(?:", i):
        kind, inner_start = "plain", i + 3
    elif src.startswith("(?=", i) or \
            src.startswith("(?<=", i):
        kind = "assert"
        inner_start = i + (4 if src[i + 2] == "<" else 3)
    elif src.startswith("(?!", i) or \
            src.startswith("(?<!", i):
        kind = "assert_not"
        inner_start = i + (4 if src[i + 2] == "<" else 3)
    elif src.startswith("(?>", i):
        kind, inner_start = "atomic", i + 3
    elif src.startswith("(?", i):
        m = _re.match(r"\(\?([a-zA-Z]*)(?:-([a-zA-Z]*))?:",
                      src[i:])
        if m:
            kind = "scoped"
            inner_start = i + m.end()
        else:
            m = _re.match(r"\(\?[a-zA-Z]+\)", src[i:])
            if m:  # global flags (?i): an atom, no inner
                return i + m.end(), "other", i, i
            kind, inner_start = "other", i + 2
    depth, j = 0, i
    while j < len(src):
        ch = src[j]
        if ch == "\\":
            j += 2
            continue
        if ch == "[":
            j = _class_end(src, j)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return j + 1, kind, inner_start, j
        j += 1
    return None


def _quantified_at(src, i):
    """True when a quantifier applies at src[i]."""
    if i >= len(src):
        return False
    if src[i] in "*+?":
        return True
    return bool(_re.match(r"\{\d*(?:,\d*)?\}", src[i:]))


# Backreferences, named groups and conditionals tie an
# alternative to group numbering; distributing or
# reordering alternatives would change their meaning, so
# such a branch is never expanded (it stays whole and is
# classified conservatively).  The check is textual and
# may refuse a harmless literal in a class: that only
# costs speed, never a verdict.
_UNEXPANDABLE = _re.compile(r"\\[1-9]|\(\?P[=<]|\(\?\(")
# A global inline flag group applies to the rest of the
# whole pattern; splitting an alternative into fragments
# or a remainder subset would lose or spread it, so such
# alternatives are never chained or remainders.
_GLOBAL_FLAGS = _re.compile(r"\(\?[a-zA-Z]+(?:-[a-zA-Z]+)?\)")
_MAX_ALTERNATIVES = 1024


def _expand_alternatives(src, depth=0):
    """Equivalent list of alternative sources for ``src``,
    distributing plain/capture/scoped alternation groups
    and unwrapping plain/capture groups, or None when
    expansion is unsafe or would blow up.  Only depth-0
    unquantified groups are touched: distribution inside
    a quantified/assertion/atomic group is not the same
    language, so those groups stay whole."""
    if depth > 64 or _UNEXPANDABLE.search(src):
        return None
    parts = _split_top(src)
    if len(parts) > 1:
        out = []
        for part in parts:
            expanded = _expand_alternatives(part, depth + 1)
            if expanded is None:
                return None
            out.extend(expanded)
            if len(out) > _MAX_ALTERNATIVES:
                return None
        return out
    i = 0
    while i < len(src):
        ch = src[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            i = _class_end(src, i)
            continue
        if ch != "(":
            i += 1
            continue
        group = _group_at(src, i)
        if group is None:
            return None
        end, kind, inner_start, inner_end = group
        # Only groups hiding a span are touched: expanding
        # every word-list group would multiply alternatives
        # combinatorially ((a|b)[^.]* (c|d) as four entries
        # instead of one) for no gain, since a span already
        # at the top level needs no exposure.
        if kind in ("plain", "capture", "scoped") and \
                not _quantified_at(src, end) and any(
                    token in src[inner_start:inner_end]
                    for token in ("[^", ".*", ".+")):
            inner = src[inner_start:inner_end]
            alts = _split_top(inner)
            if len(alts) > 1:
                out = []
                for alt in alts:
                    expanded = _expand_alternatives(
                        src[:i] + alt + src[end:], depth + 1)
                    if expanded is None:
                        return None
                    out.extend(expanded)
                    if len(out) > _MAX_ALTERNATIVES:
                        return None
                return out
            if kind in ("plain", "capture"):
                return _expand_alternatives(
                    src[:i] + inner + src[end:], depth + 1)
        i = end
    return [src]


def _matcher_kind(op, arg):
    """'space', 'word', 'literal' or None for a one-char
    matcher whose every match is whitespace / a word
    character / one literal character."""
    if op == _C.LITERAL:
        ch = chr(arg)
        if ch.isspace():
            return "space"
        if ch.isalnum() or ch == "_":
            return "word"
        return "literal"
    if op != _C.IN:
        return None
    kinds = set()
    for iop, iarg in arg:
        if iop == _C.CATEGORY:
            if iarg == _C.CATEGORY_SPACE:
                kinds.add("space")
            elif iarg == _C.CATEGORY_WORD:
                kinds.add("word")
            else:
                return None
        elif iop == _C.LITERAL:
            kinds.add(_matcher_kind(iop, iarg))
        elif iop == _C.RANGE:
            lo, hi = chr(iarg[0]), chr(iarg[1])
            if not (lo.isalnum() and hi.isalnum()
                    and (lo.islower() and hi.islower()
                         or lo.isupper() and hi.isupper()
                         or lo.isdigit() and hi.isdigit())):
                return None
            kinds.add("word")
        else:
            return None
    if len(kinds) == 1:
        return kinds.pop()
    return None


def _starts_non_space(seq):
    """The sequence's first matched character is
    guaranteed non-whitespace."""
    for op, arg in seq:
        if op == _C.LITERAL:
            return not chr(arg).isspace()
        if op == _C.BRANCH:
            return all(
                branch and branch[0][0] == _C.LITERAL
                and not chr(branch[0][1]).isspace()
                for branch in arg[1])
        if op == _C.SUBPATTERN:
            return _starts_non_space(list(arg[-1]))
        if op in (_C.AT, _C.ASSERT, _C.ASSERT_NOT):
            continue
        return False
    return False


def _variable_repeat_determined(arg, rest):
    """A variable repeat whose end the following element
    pins down: whitespace before a non-space literal
    (``saved\\s+card`` -- the repeat must stop exactly
    where the literal starts), or a word-character repeat
    before ``\\b`` (``badal\\w*\\b`` -- only the end of
    the word is a boundary), or a mandatory non-word
    repeat before ``\\b`` (only the run's end can be)."""
    inner = list(arg[2])
    if len(inner) != 1 or not rest:
        return False
    kind = _matcher_kind(inner[0][0], inner[0][1])
    if kind is None:
        return False
    if kind == "space" and _starts_non_space(rest):
        return True
    if rest[0][0] == _C.AT and \
            rest[0][1] == _C.AT_BOUNDARY:
        if kind == "word":
            return True
        if arg[0] >= 1 and kind in ("space", "literal"):
            return True
    return False


def _end_determined(seq, icase):
    """Every match of ``seq`` at a given start ends at the
    same place, so the occurrence wrapper's single end per
    start is the only end a span regex could use.
    Conservative: variable repeats (unless the following
    element pins their end, see
    _variable_repeat_determined) and branches whose
    alternatives are not plain non-prefix literals are
    refused; assertions (zero width) and atomic groups
    (the wrapper reproduces their committed choice) do
    not affect the end."""
    for index, (op, arg) in enumerate(seq):
        if op in _REPEAT_OPS:
            if arg[0] != arg[1] and not \
                    _variable_repeat_determined(
                        arg, seq[index + 1:]):
                return False
            if not _end_determined(list(arg[2]), icase):
                return False
        elif op == _C.BRANCH:
            alts = []
            for branch in arg[1]:
                chars = []
                for bop, barg in branch:
                    if bop != _C.LITERAL:
                        return False
                    chars.append(chr(barg))
                alts.append("".join(chars))
            if icase:
                alts = [alt.lower() for alt in alts]
                if any(not _fold_safe(alt) for alt in alts):
                    return False
            for a in alts:
                for b in alts:
                    if a is not b and b.startswith(a):
                        return False
        elif op == _C.SUBPATTERN:
            if not _end_determined(list(arg[-1]), icase):
                return False
        elif op in (_C.GROUPREF, _C.GROUPREF_EXISTS):
            return False
    return True


def _chain_fragments(alt_src, flat, flags, icase):
    """(fragment patterns, dot_free) for a span
    alternative whose span regex the linear chain answers
    exactly, or None.  Requires: spans only at the top
    level, written ``[^.]*`` (or uniformly ``.*``), no
    backreferences, and every fragment but the last
    end-determined."""
    if _GLOBAL_FLAGS.search(alt_src):
        return None
    if any(op in (_C.GROUPREF, _C.GROUPREF_EXISTS)
           for op, _ in _walk(flat)):
        return None
    top_spans = [i for i, (op, arg) in enumerate(flat)
                 if _is_span(op, arg)]
    if not top_spans:
        return None
    if sum(1 for op, arg in _walk(flat)
           if _is_span(op, arg)) != len(top_spans):
        return None  # a nested span hides in a fragment
    # Split the source at depth-0 span tokens; the count
    # must agree with the AST or the spans are written in
    # a shape the chain does not model ([^.]+, [^.]{0,},
    # possessive, scoped groups, ...).
    tokens, i = [], 0
    while i < len(alt_src):
        ch = alt_src[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            if alt_src.startswith("[^.]*", i):
                tokens.append((i, "[^.]*"))
                i += 5
                continue
            i = _class_end(alt_src, i)
            continue
        if ch == "(":
            group = _group_at(alt_src, i)
            if group is None:
                return None
            i = group[0]
            continue
        if alt_src.startswith(".*", i):
            tokens.append((i, ".*"))
            i += 2
            continue
        i += 1
    if len(tokens) != len(top_spans):
        return None
    if len({token for _, token in tokens}) != 1:
        return None  # mixed dot-free and dot-crossing gaps
    if tokens[0][1] == ".*" and not flags & _re.DOTALL:
        # Without DOTALL the gap cannot cross a newline;
        # the chain's any-gap would over-prove.
        return None
    frag_srcs, start = [], 0
    for pos, token in tokens:
        frag_srcs.append(alt_src[start:pos])
        start = pos + len(token)
    frag_srcs.append(alt_src[start:])
    fragments = []
    for index, frag_src in enumerate(frag_srcs):
        try:
            frag_seq = list(_sre.parse(frag_src, flags))
            fragment = _re.compile(frag_src, flags)
        except Exception:  # noqa: BLE001 - not chainable
            return None
        if _contains_span(frag_seq):
            return None
        if index < len(frag_srcs) - 1 and not \
                _end_determined(frag_seq, icase):
            return None
        fragments.append(fragment)
    return tuple(fragments), tokens[0][1] == "[^.]*"


def derive_span_gate(pattern, flags=0):
    """Span gate for a pattern with ``A [^.]* B``
    alternatives, or None when it has none / derivation
    is unsafe.  Returns (span entries, non-span remainder
    pattern or None, remainder gate literals, icase,
    remainder-undecided, remainder branch gate or None).
    Each span entry is (left
    literals, right literals, chain or None): a match of
    that alternative implies a left literal occurs before
    a right literal, and when a chain is present it
    decides the alternative exactly in linear time."""
    if hasattr(pattern, "pattern"):
        flags = pattern.flags
        pattern = pattern.pattern
    if not isinstance(pattern, str):
        return None
    if flags & _re.VERBOSE or _re.search(
            r"\(\?[a-zA-Z-]*x", pattern):
        # The textual expansion/splitting does not model
        # verbose-mode comments and ignored whitespace.
        return None
    icase = bool(flags & _re.IGNORECASE) or bool(
        _re.search(r"\(\?[a-zA-Z-]*i", pattern))
    try:
        top = list(_sre.parse(pattern, flags))
    except Exception:  # noqa: BLE001 - plain regex
        return None
    if not _contains_span(top):
        return None
    def stored(literals):
        # "" is the always-present literal: a side with no
        # guaranteed literal, or one whose fold behaviour
        # is not checked, weakens the condition to
        # presence-only, never falsifies it.
        if not literals:
            return ("",)
        if icase:
            lowered = {lit.lower() for lit in literals}
            if any(not _fold_safe(lit) for lit in lowered):
                return ("",)
            return tuple(sorted(lowered))
        return tuple(sorted(set(literals)))

    span, nonspan_src, nonspan_gate = [], [], set()
    remainder_undecided = False

    def add_nonspan(src, seq):
        nonlocal remainder_undecided
        if _UNEXPANDABLE.search(src) or \
                _GLOBAL_FLAGS.search(src):
            # Group numbering in a remainder subset could
            # shift a backreference/conditional onto a
            # different group, and a global flag group
            # would spread to other alternatives; leave
            # those alternatives undecided (plain regex)
            # instead of guessing.
            remainder_undecided = True
            return
        nonspan_src.append(src)
        nonspan_gate.update(stored(_hitting(seq)))

    def add_span(alt_src, flat):
        top_spans = [i for i, (op, arg) in enumerate(flat)
                     if _is_span(op, arg)]
        if top_spans:
            left = _hitting(flat[:top_spans[0]])
            right = _hitting(flat[top_spans[0] + 1:])
            chain = _chain_fragments(
                alt_src, flat, flags, icase)
        else:
            # Span nested where expansion could not reach
            # it (quantified/assertion/atomic group): the
            # branch hitting set is the necessary
            # condition, and a pass runs the plain regex.
            left, right, chain = _hitting(flat), None, None
        span.append((stored(left), stored(right), chain))

    def classify(src, seq):
        """Classify one alternative; False on derivation
        failure (plain regex for the whole pattern)."""
        flat = _flatten(seq)
        if not _contains_span(flat):
            add_nonspan(src, seq)
            return True
        top_spans = [i for i, (op, arg) in enumerate(flat)
                     if _is_span(op, arg)]
        if top_spans and sum(
                1 for op, arg in _walk(flat)
                if _is_span(op, arg)) == len(top_spans):
            # Span already exposed: one entry for the
            # whole alternative, word-list groups intact.
            add_span(src, flat)
            return True
        # A span hides inside a group: expand through
        # plain alternation groups to expose it.  When
        # expansion is unsafe or cannot reach it, the
        # alternative stays whole and add_span classifies
        # it conservatively.
        expanded = _expand_alternatives(src)
        if expanded is None or expanded == [src]:
            add_span(src, flat)
            return True
        for alt_src in expanded:
            try:
                alt_top = list(_sre.parse(alt_src, flags))
            except Exception:  # noqa: BLE001 - plain regex
                return False
            if len(alt_top) == 1 and \
                    alt_top[0][0] == _C.BRANCH:
                # Expansion should have distributed this;
                # treat the alternative conservatively.
                if _contains_span(alt_top):
                    add_span(alt_src, _flatten(alt_top))
                else:
                    add_nonspan(alt_src, alt_top)
                continue
            if not classify(alt_src, alt_top):
                return False
        return True

    sources = _split_top(pattern)
    if len(top) == 1 and top[0][0] == _C.BRANCH and \
            len(sources) == len(top[0][1][1]):
        pairs = list(zip(
            sources, [list(b) for b in top[0][1][1]]))
    else:
        # The AST factored a common prefix/suffix out of
        # the alternatives, so source branches no longer
        # align with AST branches; classify from source
        # alternatives instead (expansion distributes any
        # span-hiding group on the way).
        expanded = _expand_alternatives(pattern)
        if expanded is None:
            pairs = [(pattern, top)]
        else:
            pairs = []
            for alt_src in expanded:
                try:
                    pairs.append((alt_src, list(
                        _sre.parse(alt_src, flags))))
                except Exception:  # noqa: BLE001
                    return None
    for src, seq in pairs:
        if not classify(src, seq):
            return None
    if not span:
        return None
    nonspan = None
    nonspan_branches = None
    if nonspan_src:
        try:
            nonspan = _re.compile(
                "|".join(nonspan_src), flags)
        except Exception:  # noqa: BLE001 - plain regex
            return None
        # Branch-wise mandatory-literal gate for the
        # remainder: the flat gate above opens on ANY
        # remainder literal, so a long paste repeating one
        # trigger word ("remove blah" x700) paid a full
        # remainder scan (~22ms) even though every
        # remainder alternative also needs a counterpart
        # literal that is absent.  A branch can match only
        # when every mandatory set has a literal present;
        # when no branch qualifies the remainder provably
        # cannot match and its scan is skipped.  Derivation
        # failure keeps the flat gate (scan as before).
        try:
            branches, _bicase = _derive_gate(
                nonspan.pattern, flags)
        except Exception:  # noqa: BLE001 - flat gate stands
            branches = None
        if branches is not None:
            if icase:
                branches = tuple(
                    tuple(tuple(lit.lower() for lit in s)
                          for s in branch)
                    for branch in branches)
            nonspan_branches = branches
    return (tuple(span), nonspan,
            tuple(sorted(nonspan_gate)), icase,
            remainder_undecided, nonspan_branches)


def evaluate_span_gate(derived, text):
    """(verdict, remainder match): True when a span chain
    or the non-span remainder proves a match, False when
    every alternative is proved impossible, None when
    undecided (an unchainable alternative's condition
    passed, or fold specials bypass the lowered check)
    and the plain regex must decide."""
    (span, nonspan, nonspan_gate, icase,
     remainder_undecided, *rest) = derived
    nonspan_branches = rest[0] if rest else None
    if icase and any(c in text for c in _FOLD_SPECIALS):
        return None, None
    hay = text.lower() if icase else text
    positions = {}

    def pos(lit):
        if lit not in positions:
            positions[lit] = (hay.find(lit), hay.rfind(lit))
        return positions[lit]

    undecided = remainder_undecided
    for left, right, chain in span:
        left_pos = [pos(lit)[0] for lit in left
                    if pos(lit)[0] >= 0]
        if not left_pos:
            continue
        right_pos = [pos(lit)[1] for lit in right
                     if pos(lit)[1] >= 0]
        if not right_pos:
            continue
        if "" not in left and "" not in right and \
                min(left_pos) >= max(right_pos):
            continue
        if chain is None:
            undecided = True
            continue
        fragments, dot_free = chain
        if _span_chain(text, *fragments, dot_free=dot_free):
            return True, None
    if nonspan is not None and any(
            lit in hay for lit in nonspan_gate):
        # Branch gate (when derived) is the sharper proof:
        # no branch with every mandatory set present means
        # the remainder cannot match, whatever single
        # trigger literal opened the flat gate.
        branches_open = True
        if nonspan_branches is not None:
            present = {}

            def _present(lit):
                if lit not in present:
                    present[lit] = lit in hay
                return present[lit]

            branches_open = any(
                all(any(_present(lit) for lit in literals)
                    for literals in branch)
                for branch in nonspan_branches)
        if branches_open:
            match = nonspan.search(text)
            if match is not None:
                return True, match
    if undecided:
        return None, None
    return False, None


def _derive_gate(pattern, flags):
    """(gate branches or None, case_insensitive).  Gate
    branches is a tuple per top-level alternative of
    mandatory literal sets (tuples, most selective
    first): the gate opens only when some alternative
    has a literal from every set present."""
    if not isinstance(pattern, str):
        return None, False
    # Inline (?i) / (?ai:...) anywhere counts too; the
    # lowered-text checker then over-approximates any
    # exact-case literals, which only opens the gate more.
    icase = bool(flags & _re.IGNORECASE) or bool(
        _re.search(r"\(\?[a-zA-Z-]*i", pattern))
    try:
        top = list(_sre.parse(pattern, flags))
        if len(top) == 1 and top[0][0] == _C.BRANCH:
            branches = [list(b) for b in top[0][1][1]]
        else:
            branches = [top]
        gate = []
        for branch in branches:
            sets = _mandatory_sets(branch)
            if icase:
                # Cased non-ASCII literals are not
                # fold-checked (Devanagari has no case,
                # but é/ß/ﬀ do); drop those sets rather
                # than guess a class.
                sets = [s for s in sets if all(
                    _fold_safe(lit.lower()) for lit in s)]
            if not sets:
                return None, icase
            sets.sort(key=lambda s: min(map(_score, s)),
                      reverse=True)
            gate.append(tuple(
                tuple(sorted(s, key=len, reverse=True))
                for s in sets[:6]))
    except Exception:  # noqa: BLE001 - ungateable, plain re
        return None, icase
    total = sum(len(s) for branch in gate for s in branch)
    if total > 1024:
        # Keep only each alternative's most selective set
        # (the pre-crazy203 gate); refuse if even that is
        # wider than a scan it might save.
        gate = [(branch[0],) for branch in gate]
        if sum(len(branch[0]) for branch in gate) > \
                _MAX_GATE:
            return None, icase
    return tuple(gate), icase


def _derive(pattern, flags):
    """(gate branches or None, case_insensitive, span
    gate, None, or _SPAN_PENDING).  The literal gate and
    the span gate are derived independently: either may
    exist without the other, and each only ever skips
    work it proves unnecessary.  A pattern that could
    have a span gate gets _SPAN_PENDING; _span_gate
    derives it only when a search actually needs it."""
    gate, icase = _derive_gate(pattern, flags)
    span = None
    if isinstance(pattern, str) and (
            "[^" in pattern or ".*" in pattern
            or ".+" in pattern):
        span = _SPAN_PENDING
    return gate, icase, span


def _span_gate(pattern, flags, checker):
    """The checker's span gate, deriving and caching it
    on first need.  None when the pattern has none."""
    span = checker[2]
    if span is not _SPAN_PENDING:
        return span
    try:
        span = derive_span_gate(pattern, flags)
    except Exception:  # noqa: BLE001 - plain regex
        span = None
    key = (pattern, flags)
    if _CACHE.get(key) is checker:
        _CACHE[key] = (checker[0], checker[1], span)
    return span


def derive_literal_gate(pattern, flags=0):
    """Gate literals for ``pattern`` as a tuple, or None
    when no exact gate exists.  Every match of the pattern
    contains at least one returned literal, verbatim for
    case-sensitive patterns and up to case folding (see
    _FOLD_SPECIALS) for case-insensitive ones."""
    gate, _icase = _derive_gate(pattern, flags)
    if gate is None:
        return None
    literals = set()
    for branch in gate:
        literals.update(branch[0])
    return tuple(sorted(literals, key=len, reverse=True))


def _checker(pattern, flags):
    """Cached (gate branches or None, icase, span gate or
    None) for a pattern; gate literals are stored lowered
    when icase.  None when neither gate exists."""
    key = (pattern, flags)
    checker = _CACHE.get(key, False)
    if checker is False:
        _yield_before_compile()
        checker = _CACHE.get(key, False)
    if checker is False:
        gate, icase, span = _derive(pattern, flags)
        if gate is None and span is None:
            checker = None
        else:
            if gate is not None:
                if icase:
                    gate = tuple(
                        tuple(tuple(lit.lower() for lit in s)
                              for s in branch)
                        for branch in gate)
                # Pair each literal with its charset once
                # (deep-gaps2-d): the long-text check built
                # set(lit) per literal per gate question.
                gate = tuple(
                    tuple(tuple((lit, frozenset(lit))
                                for lit in s)
                          for s in branch)
                    for branch in gate)
            checker = (gate, icase, span)
        if len(_CACHE) >= _MAX_CACHE:
            _CACHE.clear()
        _CACHE[key] = checker
    return checker


def _gate_open_checker(checker, string) -> bool:
    """False only when the literal gate proves the text
    cannot match."""
    gate, icase, _span = checker
    if gate is None:
        return True
    if len(string) <= _LONG:
        if icase:
            if any(c in string for c in _FOLD_SPECIALS):
                return True
            hay = string.lower()
        else:
            hay = string
        return any(
            all(any(lit in hay for lit, _chars in literals)
                for literals in branch)
            for branch in gate)
    entry = _hay_entry(string)
    if icase:
        # Case-insensitive: a match contains a fold
        # variant of some literal from every mandatory
        # set, and every variant lowers to the lowered
        # literal except İ/ı/ſ (see _FOLD_SPECIALS).
        if any(c in string for c in _FOLD_SPECIALS):
            return True
        if entry[1] is None:
            entry[1] = string.lower()
            entry[2] = set(entry[1])
        hay, charset, presence = entry[1], entry[2], entry[4]
    else:
        hay = string
        if entry[3] is None:
            entry[3] = set(hay)
        charset, presence = entry[3], entry[5]
    # Explicit loops (deep-gaps2-d): the any/all generator
    # nest cost more than the substring scans it guarded at
    # ~1400 gate questions per long parse.  Same verdict:
    # some branch whose every mandatory set has a present
    # literal.
    for branch in gate:
        for literals in branch:
            for lit, chars in literals:
                present = presence.get(lit)
                if present is None:
                    present = chars <= charset and lit in hay
                    if len(presence) < 8192:
                        presence[lit] = present
                if present:
                    break
            else:
                break
        else:
            return True
    return False


def _gate_open(pattern, string, flags) -> bool:
    """False only when the search provably cannot match."""
    if len(string) <= _LONG or type(string) is not str \
            or type(pattern) is not str:
        return True
    checker = _checker(pattern, flags)
    if checker is None:
        return True
    return _gate_open_checker(checker, string)


class GatedRe:
    """Drop-in stand-in for the ``re`` module in hot lanes.

    ``search``/``match``/``fullmatch`` skip the regex on long
    text when the literal gate proves it cannot match; every
    other attribute delegates to the real module unchanged.
    """

    # Flag constants are bound at construction: hot lanes
    # read re.IGNORECASE ~1000 times per parse, and routing
    # each read through __getattr__ + getattr(mod) was pure
    # overhead (suite33 safety-gate profiling).  Values are
    # the wrapped module's own, so semantics are identical;
    # a module without a flag leaves the slot unset and
    # __getattr__ still delegates (and raises) as before.
    __slots__ = ("_mod", "IGNORECASE", "I", "MULTILINE", "M",
                 "DOTALL", "S", "VERBOSE", "X", "ASCII", "A",
                 "UNICODE", "U", "LOCALE", "L")

    def __init__(self, mod=_re):
        self._mod = mod
        for _name in self.__slots__[1:]:
            if hasattr(mod, _name):
                setattr(self, _name, getattr(mod, _name))

    def __getattr__(self, name):
        return getattr(self._mod, name)

    def search(self, pattern, string, flags=0):
        if _compile_yield_hook is not None:
            _yield_before_compile()
        if len(string) > _LONG and type(string) is str \
                and type(pattern) is str:
            checker = _checker(pattern, flags)
            if checker is not None:
                if not _gate_open_checker(checker, string):
                    return None
                span = _span_gate(pattern, flags, checker)
                if span is not None:
                    # Negative filter only: a proved
                    # no-match skips the quadratic scan;
                    # anything else runs the plain regex,
                    # so match objects are always the real
                    # ones.
                    verdict, _match = evaluate_span_gate(
                        span, string)
                    if verdict is False:
                        return None
        if type(pattern) is str or type(pattern) is bytes:
            # Cache lookup inlined (suite44-fix-b): ~1,500
            # gated calls per planner goal, the _compiled
            # call itself was measurable overhead.  Same
            # keying as _compiled; miss delegates to it.
            try:
                compiled = _COMPILED[
                    pattern if not flags else (pattern, flags)]
            except KeyError:
                compiled = _compiled(pattern, flags)
            return compiled.search(string)
        return self._mod.search(pattern, string, flags)

    def match(self, pattern, string, flags=0):
        if _compile_yield_hook is not None:
            _yield_before_compile()
        # Gate check inlined (same verdict as _gate_open):
        # short text, the overwhelmingly common case, pays
        # one len() instead of a helper call.
        if len(string) > _LONG and type(string) is str \
                and type(pattern) is str:
            checker = _checker(pattern, flags)
            if checker is not None and not _gate_open_checker(
                    checker, string):
                return None
        if type(pattern) is str or type(pattern) is bytes:
            # Cache lookup inlined (suite44-fix-b): ~1,500
            # gated calls per planner goal, the _compiled
            # call itself was measurable overhead.  Same
            # keying as _compiled; miss delegates to it.
            try:
                compiled = _COMPILED[
                    pattern if not flags else (pattern, flags)]
            except KeyError:
                compiled = _compiled(pattern, flags)
            return compiled.match(string)
        return self._mod.match(pattern, string, flags)

    def fullmatch(self, pattern, string, flags=0):
        if _compile_yield_hook is not None:
            _yield_before_compile()
        # Gate check inlined (same verdict as _gate_open):
        # short text, the overwhelmingly common case, pays
        # one len() instead of a helper call.
        if len(string) > _LONG and type(string) is str \
                and type(pattern) is str:
            checker = _checker(pattern, flags)
            if checker is not None and not _gate_open_checker(
                    checker, string):
                return None
        if type(pattern) is str or type(pattern) is bytes:
            # Cache lookup inlined (suite44-fix-b): ~1,500
            # gated calls per planner goal, the _compiled
            # call itself was measurable overhead.  Same
            # keying as _compiled; miss delegates to it.
            try:
                compiled = _COMPILED[
                    pattern if not flags else (pattern, flags)]
            except KeyError:
                compiled = _compiled(pattern, flags)
            return compiled.fullmatch(string)
        return self._mod.fullmatch(pattern, string, flags)

    # The remaining module-level entry points share the
    # compiled cache (no gate: sub/split must return the
    # transformed text, and their scans are the work asked
    # for).  Semantics are the compiled pattern's, identical
    # to the module functions.
    def sub(self, pattern, repl, string, count=0, flags=0):
        if type(pattern) is str or type(pattern) is bytes:
            return _compiled(pattern, flags).sub(
                repl, string, count=count)
        return self._mod.sub(pattern, repl, string,
                             count=count, flags=flags)

    def subn(self, pattern, repl, string, count=0, flags=0):
        if type(pattern) is str or type(pattern) is bytes:
            return _compiled(pattern, flags).subn(
                repl, string, count=count)
        return self._mod.subn(pattern, repl, string,
                              count=count, flags=flags)

    def findall(self, pattern, string, flags=0):
        if type(pattern) is str or type(pattern) is bytes:
            return _compiled(pattern, flags).findall(string)
        return self._mod.findall(pattern, string, flags)

    def finditer(self, pattern, string, flags=0):
        if type(pattern) is str or type(pattern) is bytes:
            return _compiled(pattern, flags).finditer(string)
        return self._mod.finditer(pattern, string, flags)

    def split(self, pattern, string, maxsplit=0, flags=0):
        if type(pattern) is str or type(pattern) is bytes:
            return _compiled(pattern, flags).split(
                string, maxsplit=maxsplit)
        return self._mod.split(pattern, string,
                               maxsplit=maxsplit, flags=flags)
