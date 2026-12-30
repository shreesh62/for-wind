"""Verbal arithmetic -> a plain expression a calculator GUI can type.

"17.5 percent of 8640 plus the square root of 529" is everyday
speech, not a model-planning problem: convert it deterministically
to ``((17.5/100)*8640)+23`` with a safe AST evaluation for the
expected result.  Square roots are folded to their numeric value
(exact for perfect squares) because the standard calculator mode
has no typeable sqrt operator; percent-of keeps its structure so
the display shows the work.  Anything outside the grammar returns
None -- never a guessed expression.
"""
from __future__ import annotations

import ast
import math
import operator as _op
import re
from typing import Optional, Tuple

_NUM = r"[0-9]+(?:\.[0-9]+)?"
_WORD_NUM = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000,
    # Hindi (roman) number words.
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4,
    "paanch": 5, "panch": 5, "paach": 5, "chhe": 6, "chhah": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10, "gyarah": 11, "barah": 12,
    "baarah": 12, "terah": 13, "chaudah": 14, "pandrah": 15,
    "solah": 16, "satrah": 17, "sattrah": 17, "atharah": 18,
    "unnis": 19, "bees": 20, "ikkees": 21, "baais": 22,
    "teis": 23, "chaubees": 24, "pachchees": 25, "pachis": 25,
    "chhabbees": 26, "sattaais": 27, "athaais": 28,
    "untees": 29, "tees": 30, "iktees": 31, "battees": 32,
    "taintees": 33, "chauntees": 34, "paintees": 35,
    "chhattees": 36, "saintees": 37, "adtees": 38,
    "untaalees": 39, "chaalees": 40, "iktaalees": 41,
    "bayaalees": 42, "taintaalees": 43, "chavaalees": 44,
    "paitaalees": 45, "chhiyaalees": 46, "saitaalees": 47,
    "adtaalees": 48, "unchaas": 49, "pachaas": 50,
    "ikyaavan": 51, "baavan": 52, "tirpan": 53,
    "chauvan": 54, "pachpan": 55, "chhappan": 56,
    "sattaavan": 57, "athaavan": 58, "unsath": 59,
    "saath": 60, "sath": 60, "sattar": 70, "assi": 80,
    "nabbe": 90, "sau": 100, "hazaar": 1000, "hazar": 1000,
    "lakh": 100000, "crore": 10000000,
    "million": 1000000, "billion": 1000000000,
    "trillion": 1000000000000, "arab": 1000000000,
    "kharab": 100000000000, "dozen": 12,
    # Marathi (roman) number words.  Overlaps with Hindi above
    # carry the same value; distinct spellings are added here.
    "don": 2, "pach": 5, "saha": 6, "sat": 7, "nav": 9,
    "daha": 10, "akra": 11, "baara": 12, "tera": 13,
    "chauda": 14, "pandhra": 15, "sola": 16, "satara": 17,
    "athara": 18, "ekonis": 19, "vees": 20, "veess": 20,
    "ekvis": 21, "baavis": 22, "tevis": 23, "chovis": 24,
    "pachvis": 25, "savvis": 26, "sattavis": 27,
    "aththavis": 28, "ekonatis": 29, "tis": 30,
    "ekatis": 31, "battis": 32, "tehatis": 33,
    "chautis": 34, "pastis": 35, "chhatis": 36,
    "sadatis": 37, "adatis": 38, "ekonachalis": 39,
    "chalis": 40, "ekkechalis": 41, "bechalis": 42,
    "trechalis": 43, "chavvechalis": 44, "panchechalis": 45,
    "sehechalis": 46, "sattehchalis": 47, "athhechalis": 48,
    "ekonapannas": 49, "pannas": 50, "ekkyavan": 51,
    "bavan": 52, "trepan": 53, "choppan": 54, "panchavan": 55,
    "chhappanna": 56, "sattavan": 57, "aththavan": 58,
    "ekonasath": 59, "sathth": 60,
    "ainshi": 80, "navvad": 90, "shambhar": 100,
    "hajar": 1000,
    # Spelling variants people actually type (panchvis for
    # pachvis, bavis for baavis) -- same values, wider gate.
    "panchvis": 25, "panchvees": 25, "bavis": 22,
    "chouvis": 24, "athavis": 28,
    # Round11 typed spellings (crazy283): athra/bara/
    # chaalis are the same numbers as athara/baara/chalis.
    "athra": 18, "bara": 12, "chaalis": 40, "chalees": 40,
    # Round12 typed spellings (crazy300): vis/pachas are
    # the same numbers as vees/pachaas; without them
    # sattar/navvad vaja and do/teen-sau-pachas compounds
    # fell to the model lane or queued as work.
    "vis": 20, "pachas": 50,
    # Round15 typed spelling (crazy353): dus is the same
    # ten as das; "chaalis me se dus ghatao uska dugna"
    # queued as work beside its sibling.
    "dus": 10,
    # Hindi 61-99 (the table stopped at 60/70/80/90).
    "iksath": 61, "basath": 62, "tirsath": 63,
    "chausath": 64, "painsath": 65, "chhiyaasath": 66,
    "sarsath": 67, "arhsath": 68, "unhattar": 69,
    "ikhattar": 71, "bahattar": 72, "tihattar": 73,
    "chauhattar": 74, "pachhattar": 75, "chhihattar": 76,
    "sathhattar": 77, "athhattar": 78, "unasi": 79,
    "ikyaasi": 81, "bayaasi": 82, "tiraasi": 83,
    "chauraasi": 84, "pachaasi": 85, "chhiyaasi": 86,
    "sataasi": 87, "athaasi": 88, "nawaasi": 89,
    "ikyaanve": 91, "baanve": 92, "tiraanve": 93,
    "chauraanve": 94, "pachaanve": 95, "chhiyaanve": 96,
    "sataanve": 97, "athaanve": 98, "ninyaanve": 99,
    # Marathi 61-99.
    "eksasht": 61, "basasht": 62, "tresasht": 63,
    "chaurasht": 64, "pasasht": 65, "sahasasht": 66,
    "sadsasht": 67, "adsasht": 68, "ekonhattar": 69,
    "ekkahattar": 71, "trehattar": 73, "chaurhattar": 74,
    "panchhattar": 75, "shahattar": 76,
    "sattyahattar": 77, "aththyahattar": 78,
    "ekonainshi": 79, "ekkyainshi": 81, "byainshi": 82,
    "tryainshi": 83, "chauryainshi": 84,
    "panchyainshi": 85, "shahainshi": 86,
    "sattyainshi": 87, "aththyainshi": 88,
    "ekonnavvad": 89, "ekkyanavvad": 91,
    "byanavvad": 92, "tryanavvad": 93,
    "chauryanavvad": 94, "panchyanavvad": 95,
    "shahannav": 96, "sattyanavvad": 97,
    "aththyanavvad": 98, "navvyanavvad": 99,
    # Counting units that multiply like dozen: a score is
    # twenty, a pair/jodi is two.
    "score": 20, "pair": 2, "jodi": 2,
}
# Scale words multiply the running group, Indian system included:
# "ek sau pachvis" = 125, "do lakh pachas hazaar" = 250000.
_SCALE = {"hundred": 100, "sau": 100, "shambhar": 100,
          "thousand": 1000, "hazaar": 1000, "hazar": 1000,
          "hajar": 1000, "lakh": 100000, "crore": 10000000,
          "million": 1000000, "billion": 1000000000,
          "trillion": 1000000000000, "arab": 1000000000,
          "kharab": 100000000000, "dozen": 12,
          "score": 20, "pair": 2, "jodi": 2}
# Hindi fraction words: saadhe paanch = 5.5, paune do = 1.75,
# sava do = 2.25; dedh/dhaai/aadha stand alone (1.5/2.5/0.5).
_FRACTION_WORDS = ("saadhe", "sadhe", "paune", "sava", "sawa",
                   "dedh", "dhaai", "dhai")
# Devanagari digits and operator words transliterate onto the
# same grammar, so script never changes the arithmetic.
_DEVANAGARI = {
    "०": "0", "१": "1", "२": "2", "३": "3", "४": "4",
    "५": "5", "६": "6", "७": "7", "८": "8", "९": "9",
    "गुणिले": " gunile ", "गुणा": " guna ", "अधिक": " adhik ",
    # Round13 (crazy317): "१०० मधून २५ वजा किती" fell to
    # the model lane; madhun is the from-word of vaja.
    "मधून": " madhun ",
    "वजा": " vaja ", "घटा": " ghata ", "जोड": " jod ",
    "भागिले": " bhagile ", "भाग": " bhaag ",
    "टक्के": " takke ", "प्रतिशत": " pratishat ",
    "वर्गमूळ": " vargmul ", "वर्ग": " varg ", "घन": " ghan ",
    "निम्मा": " nimma ", "आधा": " aadha ",
    "चा": " cha ", "चे": " che ", "ची": " chi ",
    "किती": " ", "कितना": " ", "कितने": " ", "कितनी": " ",
    # Devanagari number words (Marathi + Hindi spellings):
    # script must never change the arithmetic, so "शंभर वजा
    # पंचवीस" runs the same grammar as "shambhar vaja
    # panchvis".  Replacement is longest-first (दोन before
    # दो) in verbal_arithmetic.
    "शून्य": " zero ", "एक": " ek ", "दोन": " don ",
    "दो": " do ", "तीन": " teen ", "चार": " char ",
    "पाच": " pach ", "पाँच": " paanch ", "सहा": " saha ",
    "छह": " chhe ", "सात": " saat ", "आठ": " aath ",
    "नऊ": " nav ", "नौ": " nau ", "दहा": " daha ",
    "दस": " das ", "अकरा": " akra ", "ग्यारह": " gyarah ",
    "बारा": " baara ", "बारह": " barah ", "तेरा": " tera ",
    "तेरह": " terah ", "चौदा": " chauda ",
    "चौदह": " chaudah ", "पंधरा": " pandhra ",
    "पंद्रह": " pandrah ", "सोळा": " sola ",
    "सोलह": " solah ", "सतरा": " satara ",
    "सत्रह": " satrah ", "अठरा": " athara ",
    "अठारह": " atharah ", "एकोणीस": " ekonis ",
    "उन्नीस": " unnis ", "वीस": " vees ", "बीस": " bees ",
    "एकवीस": " ekvis ", "इक्कीस": " ikkees ",
    "बावीस": " baavis ", "बाईस": " baais ",
    "तेवीस": " tevis ", "तेईस": " teis ",
    "चोवीस": " chovis ", "चौबीस": " chaubees ",
    "पंचवीस": " panchvis ", "पच्चीस": " pachchees ",
    "सव्वीस": " savvis ", "छब्बीस": " chhabbees ",
    "सत्तावीस": " sattavis ", "सत्ताईस": " sattaais ",
    "अठ्ठावीस": " aththavis ", "अट्ठाईस": " athaais ",
    "एकोणतीस": " ekonatis ", "उनतीस": " untees ",
    "तीस": " tis ", "एकतीस": " ekatis ",
    "इकतीस": " iktees ", "बत्तीस": " battis ",
    "तेहतीस": " tehatis ", "तैंतीस": " taintees ",
    "चौतीस": " chautis ", "चौंतीस": " chauntees ",
    "पस्तीस": " pastis ", "पैंतीस": " paintees ",
    "छत्तीस": " chhatis ", "सदतीस": " sadatis ",
    "सैंतीस": " saintees ", "अडतीस": " adatis ",
    "अड़तीस": " adtees ", "एकोणचाळीस": " ekonachalis ",
    "उनतालीस": " untaalees ", "चाळीस": " chalis ",
    "चालीस": " chaalees ", "पन्नास": " pannas ",
    "पचास": " pachaas ", "साठ": " sathth ",
    "सत्तर": " sattar ", "ऐंशी": " ainshi ",
    "अस्सी": " assi ", "नव्वद": " navvad ",
    "नब्बे": " nabbe ", "शंभर": " shambhar ",
    "सौ": " sau ", "हजार": " hajar ", "हज़ार": " hazaar ",
    "लाख": " lakh ", "करोड": " crore ", "करोड़": " crore ",
    "डझन": " dozen ", "जोडी": " jodi ",
}

# Operator/postfix vocabulary: the single source the parser
# gate derives from (vocabulary() below), so a number word or
# operator added to this grammar can never again be invisible
# to the gate that decides whether arithmetic runs at all
# (merge interaction: Marathi forms fell out of the gate's
# hand-copied list while the grammar owned them).
_ADD_WORDS = ("+", "plus", "add", "jod", "jodo", "adhik",
              "milakar", "milake", "milav", "milava")
_SUB_WORDS = ("-", "minus", "subtract", "ghata", "ghatao",
              "vaja", "kam")
_MUL_WORDS = ("*", "x", "times", "multiplied", "guna",
              "gunile", "gunakar")
_DIV_WORDS = ("/", "divided", "bhaag", "bhagile", "bhaago")
_PERCENT_WORDS = ("percent", "%", "takke", "pratishat")
_POSTFIX_WORDS = ("squared", "varg", "cubed", "ghan",
                  "aadha", "nimma", "nimmi", "nimme", "ardha",
                  "ardhi", "half", "dugna", "double", "duppat",
                  "triple", "tiguna", "tippat", "quadruple",
                  "chauguna")
_ROOT_WORDS = ("vargmul", "ghanmul")
_POSSESSIVE_WORDS = ("ka", "cha", "ki", "che", "chi")
# English fraction denominator words: "three quarters",
# "one third" -- mixed numbers and fraction-of shapes.
_FRACTION_DENOMS = {
    "half": 2, "halves": 2, "quarter": 4, "quarters": 4,
    "third": 3, "thirds": 3, "fourth": 4, "fourths": 4,
    "fifth": 5, "fifths": 5, "sixth": 6, "sixths": 6,
    "seventh": 7, "sevenths": 7, "eighth": 8, "eighths": 8,
    "ninth": 9, "ninths": 9, "tenth": 10, "tenths": 10,
}
_STRUCTURAL_WORDS = ("of", "by", "root", "square", "cube",
                     "sqrt", "negative", "over", "mod",
                     "modulo", "remainder", "and") \
    + _FRACTION_WORDS + tuple(_FRACTION_DENOMS)


def vocabulary() -> frozenset:
    """Every word this grammar can consume: number words,
    scales, Devanagari operator spellings and the operator/
    postfix/structural sets above. Callers gating on
    "could this be arithmetic" must derive from here, never
    from a second hand-maintained list."""
    words = set(_WORD_NUM) | set(_SCALE) | set(_DEVANAGARI)
    for group in (_ADD_WORDS, _SUB_WORDS, _MUL_WORDS,
                  _DIV_WORDS, _PERCENT_WORDS, _POSTFIX_WORDS,
                  _POSSESSIVE_WORDS, _STRUCTURAL_WORDS,
                  _ROOT_WORDS):
        words.update(group)
    # Semantic-shape tables defined below (months, amounts,
    # units): resolved at call time so every word this module
    # can consume gates, not only the verbal grammar's. A
    # month/unit word missing here was the same drift class
    # as the Marathi operators (fileops55).
    for name in ("_MONTHS", "_AMT_WORDS", "_SCALE_WORDS",
                 "_UNITS", "_FRACTION_DENOMS"):
        table = globals().get(name) or ()
        for word in table:
            words.update(str(word).split())
    return frozenset(words)


_TOKEN_RE = re.compile(
    r"\s*(?:(?P<num>[0-9]+(?:\.[0-9]+)?)"
    r"|(?P<word>[a-z]+)"
    r"|(?P<sym>[+\-*/()%^]))", re.IGNORECASE)


def _fmt(value: float) -> str:
    if isinstance(value, float) and value.is_integer() \
            and abs(value) < 1e15:
        return str(int(value))
    rounded = round(float(value), 10)
    if rounded == 0 and float(value) != 0:
        # A tiny nonzero result is not zero.
        return repr(float(value))
    return repr(rounded).rstrip("0").rstrip(".")


class _Parser:
    """Recursive descent over verbal/symbolic arithmetic.

    expr   := term (('+'|'-'|'plus'|'minus') term)*
    term   := factor (('*'|'/'|'times'|'divided by'|...) factor)*
    factor := primary ('percent of' primary | '%' | 'squared' |
              'cubed')*
    primary:= number | word-number | '(' expr ')' |
              ('square root of'|'sqrt') primary |
              ('-'|'negative') primary
    """

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def _peek(self, offset=0):
        i = self.pos + offset
        return self.tokens[i] if i < len(self.tokens) else None

    def _eat(self, *words):
        tok = self._peek()
        if tok is not None and tok in words:
            self.pos += 1
            return True
        return False

    def parse(self) -> Optional[str]:
        if not self.tokens:
            return None
        out = self._expr()
        if out is None or self.pos != len(self.tokens):
            return None
        return out

    def _expr(self):
        left = self._term()
        if left is None:
            return None
        while True:
            if self._eat(*_ADD_WORDS):
                right = self._term()
                if right is None:
                    return None
                left = f"({left}+{right})"
            elif self._eat(*_SUB_WORDS):
                right = self._term()
                if right is None:
                    return None
                left = f"({left}-{right})"
            else:
                return left

    def _term(self):
        left = self._factor()
        if left is None:
            return None
        while True:
            if self._eat(*_MUL_WORDS):
                self._eat("by")
                right = self._factor()
                if right is None:
                    return None
                left = f"({left}*{right})"
            elif self._eat(*_DIV_WORDS):
                self._eat("by")
                right = self._factor()
                if right is None:
                    return None
                left = f"({left}/{right})"
            elif self._eat("mod", "modulo", "remainder"):
                right = self._factor()
                if right is None:
                    return None
                left = f"({left}%{right})"
            elif self._eat("over"):
                right = self._factor()
                if right is None:
                    return None
                left = f"({left}/{right})"
            else:
                return left

    def _fraction_phrase(self):
        """[numerator] denominator-word -> value expr or None.

        "three quarters" = 3/4, bare "quarter"/"half" = 1/4,
        1/2 (the article is filtered before tokenising).
        Rolls back fully when the shape is not a fraction."""
        save = self.pos
        tok = self._peek()
        if tok in _FRACTION_DENOMS:
            self.pos += 1
            return _fmt(1.0 / _FRACTION_DENOMS[tok])
        num = None
        if tok is not None and re.fullmatch(_NUM, tok):
            num = float(tok)
        elif tok in _WORD_NUM and _WORD_NUM[tok] <= 20:
            num = float(_WORD_NUM[tok])
        if num is not None \
                and self._peek(1) in _FRACTION_DENOMS:
            den = _FRACTION_DENOMS[self._peek(1)]
            self.pos += 2
            return _fmt(num / den)
        self.pos = save
        return None

    def _factor(self):
        left = self._primary()
        if left is None:
            return None
        # Mixed number, word form: "two and a half",
        # "5 and one third".  Only when a real fraction
        # phrase follows the "and" -- "5 and 3" still
        # refuses (and is never a silent plus).
        if self._peek() == "and":
            save = self.pos
            self.pos += 1
            frac = self._fraction_phrase()
            if frac is not None:
                left = f"({left}+{frac})"
            else:
                self.pos = save
        # Mixed number, digit form: "3 1/2" is 3.5, never
        # two adjacent amounts.
        if re.fullmatch(r"[0-9]+", left) \
                and self._peek() is not None \
                and re.fullmatch(_NUM, self._peek()) \
                and self._peek(1) == "/" \
                and self._peek(2) is not None \
                and re.fullmatch(_NUM, self._peek(2)) \
                and float(self._peek(2)) != 0:
            frac = float(self._peek()) / float(self._peek(2))
            if frac < 1:
                self.pos += 3
                left = _fmt(float(left) + frac)
        while True:
            if self._peek() in _PERCENT_WORDS \
                    and self._peek(1) in ("ka", "cha") \
                    and self._peek(2) is not None \
                    and (re.fullmatch(_NUM, self._peek(2))
                         or self._peek(2) in _WORD_NUM) \
                    and self._peek(3) in _PERCENT_WORDS:
                # Percent of percent, Hinglish order:
                # "50 percent ka 50 percent" is 25 percent,
                # not 0.25 (the percent-of branch below read
                # it as 50% of 50, then /100 again).
                amount = self._peek(2)
                amount = float(amount) if re.fullmatch(
                    _NUM, amount) else _WORD_NUM[amount]
                self.pos += 4
                left = f"(({left}*{_fmt(amount)})/100)"
            elif self._peek() in _PERCENT_WORDS \
                    and self._peek(1) in ("of", "ka", "cha"):
                self.pos += 2
                base = self._primary()
                if base is None:
                    return None
                left = f"(({left}/100)*{base})"
            elif self._peek() in _POSSESSIVE_WORDS \
                    and self._peek(1) in (
                        _POSTFIX_WORDS + _ROOT_WORDS):
                # Possessive postfix: "3 ka varg", "144 ka
                # vargmul", "73 cha nimma" -- the operation
                # belongs to the number before it, in any
                # position of a compound expression.
                word = self._peek(1)
                self.pos += 2
                left = self._apply_postfix(left, word)
                if left is None:
                    return None
            elif self._peek() in ("ka", "cha") and (
                    self._peek(1) is not None
                    and (re.fullmatch(_NUM, self._peek(1))
                         or self._peek(1) in _WORD_NUM)):
                # Base-first percent: "240 ka 15 percent" /
                # "240 cha 15 takke".  Only when a percent
                # word follows the amount; otherwise this is
                # not arithmetic this grammar owns.
                save = self.pos
                self.pos += 1
                amount = self._primary()
                if amount is None or not self._eat(
                        *_PERCENT_WORDS):
                    self.pos = save
                    return left
                left = f"(({amount}/100)*{left})"
            elif self._eat(*_PERCENT_WORDS):
                left = f"({left}/100)"
            elif self._peek() in _POSTFIX_WORDS:
                word = self._peek()
                self.pos += 1
                left = self._apply_postfix(left, word)
                if left is None:
                    return None
            elif self._eat("^"):
                exp = self._primary()
                if exp is None:
                    return None
                # Calculator standard mode has no typeable power
                # key; fold small integer powers by repetition.
                try:
                    n = int(float(exp))
                except ValueError:
                    return None
                if str(n) != exp.strip("()") or not 0 <= n <= 6:
                    return None
                left = "(" + "*".join([left] * n) + ")" \
                    if n else "1"
            else:
                return left

    @staticmethod
    def _apply_postfix(left, word):
        if word in ("squared", "varg"):
            return f"({left}*{left})"
        if word in ("cubed", "ghan"):
            return f"({left}*{left}*{left})"
        if word in ("aadha", "nimma", "nimmi", "nimme",
                    "ardha", "ardhi", "half"):
            return f"({left}/2)"
        if word in ("dugna", "double", "duppat"):
            return f"({left}*2)"
        if word in ("triple", "tiguna", "tippat"):
            return f"({left}*3)"
        if word in ("quadruple", "chauguna"):
            return f"({left}*4)"
        if word in ("vargmul", "ghanmul"):
            value = evaluate(left)
            if value is None:
                return None
            if word == "vargmul":
                if value < 0:
                    return None
                return _fmt(math.sqrt(value))
            return _fmt(math.copysign(abs(value) ** (1 / 3),
                                      value))
        return None

    def _primary(self):
        tok = self._peek()
        if tok is None:
            return None
        if tok in ("-", "negative", "minus"):
            self.pos += 1
            inner = self._primary()
            return f"(-{inner})" if inner is not None else None
        if tok == "+":
            self.pos += 1
            return self._primary()
        if tok == "(":
            self.pos += 1
            inner = self._expr()
            if inner is None or not self._eat(")"):
                return None
            return f"({inner})"
        if tok in _FRACTION_WORDS:
            self.pos += 1
            self._eat("of")
            if tok in ("saadhe", "sadhe", "paune", "sava",
                       "sawa"):
                # The fraction binds to the unit count, then
                # the scale multiplies: "saadhe teen lakh" is
                # 3.5 lakh, "sava crore" 1.25 crore, "paune
                # lakh" 0.75 lakh -- never scale +/- 0.25.
                delta = 0.5 if tok in ("saadhe", "sadhe") \
                    else -0.25 if tok == "paune" else 0.25
                nxt, nxt1 = self._peek(), self._peek(1)
                if nxt in _SCALE:
                    self.pos += 1
                    return _fmt((1 + delta) * _SCALE[nxt])
                unit = None
                if nxt is not None \
                        and re.fullmatch(_NUM, nxt):
                    unit = float(nxt)
                elif nxt in _WORD_NUM \
                        and nxt not in _SCALE:
                    unit = float(_WORD_NUM[nxt])
                if unit is not None and nxt1 in _SCALE:
                    self.pos += 2
                    return _fmt((unit + delta)
                                * _SCALE[nxt1])
            inner = self._primary()
            if tok in ("dedh", "dhaai", "dhai"):
                base = 1.5 if tok == "dedh" else 2.5
                if inner is None:
                    return _fmt(base)
                value = evaluate(inner)
                return _fmt(base * value) \
                    if value is not None else None
            if inner is None:
                return None
            value = evaluate(inner)
            if value is None:
                return None
            if tok in ("saadhe", "sadhe"):
                return _fmt(value + 0.5)
            if tok == "paune":
                return _fmt(value - 0.25)
            return _fmt(value + 0.25)  # sava/sawa
        if tok in ("half", "aadha", "nimma", "nimmi", "nimme",
                   "ardha", "ardhi", "dugna", "double",
                   "triple", "tiguna", "quadruple",
                   "chauguna"):
            # Prefix form: "half of 73", "aadha 73" (the
            # postfix possessive form lives in _factor).
            self.pos += 1
            _had_of = self._eat("of")
            inner = self._primary()
            if inner is None:
                # Standalone fraction: "aadha plus aadha" = 1.
                # "half of" with nothing after refuses.
                return "0.5" if tok in (
                    "half", "aadha", "nimma", "nimmi",
                    "nimme", "ardha", "ardhi") and \
                    not _had_of else None
            return self._apply_postfix(inner, tok)
        if tok in ("vargmul", "ghanmul"):
            self.pos += 1
            self._eat("of")
            inner = self._primary()
            if inner is None:
                # Standalone fraction: "aadha plus aadha" = 1.
                return "0.5" if tok in (
                    "half", "aadha", "nimma", "nimmi",
                    "nimme", "ardha", "ardhi") else None
            return self._apply_postfix(inner, tok)
        if tok in ("sqrt",) or (
                tok == "square" and self._peek(1) == "root"):
            self.pos += 1 if tok == "sqrt" else 2
            self._eat("of")
            inner = self._primary()
            if inner is None:
                return None
            value = evaluate(inner)
            if value is None or value < 0:
                return None
            return _fmt(math.sqrt(value))
        if tok == "cube" and self._peek(1) == "root":
            self.pos += 2
            self._eat("of")
            inner = self._primary()
            if inner is None:
                return None
            value = evaluate(inner)
            if value is None:
                return None
            root = math.copysign(abs(value) ** (1 / 3), value)
            return _fmt(root)
        if tok in _FRACTION_DENOMS or (
                (re.fullmatch(_NUM, tok)
                 or (tok in _WORD_NUM
                     and _WORD_NUM[tok] <= 20))
                and self._peek(1) in _FRACTION_DENOMS):
            # Fraction phrase primary: "three quarters of
            # 240", "one third plus one sixth".
            frac = self._fraction_phrase()
            if frac is None:
                return None
            if self._eat("of"):
                inner = self._primary()
                if inner is None:
                    return None
                return f"({frac}*{inner})"
            return frac
        if re.fullmatch(_NUM, tok):
            # Digit + scale is one number, compoundable:
            # "50 thousand", "2 lakh 50 hazaar" (= 250000).
            # The digit branch returned bare "50" and the
            # scale word stranded the whole expression.
            total = 0.0
            current = float(tok)
            self.pos += 1
            seen_scale = False
            _last_big = None
            _seen_hundred = False
            _trailing = False
            while True:
                nxt = self._peek()
                if nxt in _SCALE:
                    # Repeated/ascending scales are not a
                    # number: "2 thousand thousand" /
                    # "2 thousand lakh" must refuse, never
                    # sum into a different amount.
                    if _SCALE[nxt] == 100:
                        if _seen_hundred or current == 0:
                            return None
                        _seen_hundred = True
                    else:
                        if current == 0 or (
                                _last_big is not None
                                and _SCALE[nxt] >= _last_big):
                            return None
                        _last_big = _SCALE[nxt]
                        _seen_hundred = False
                    seen_scale = True
                    _trailing = False
                    self.pos += 1
                    if _SCALE[nxt] == 100:
                        current = (current or 1) * 100
                    else:
                        total += (current or 1) * _SCALE[nxt]
                        current = 0.0
                elif seen_scale and nxt is not None and (
                        re.fullmatch(_NUM, nxt)
                        or nxt in _WORD_NUM):
                    # Trailing group after a scale:
                    # "2 lakh 50 hazaar", "50 thousand 500".
                    # ONE trailing amount per group: a second
                    # bare amount ("50 thousand 500 600") is
                    # not silently added into the group.
                    if _trailing or nxt in _SCALE:
                        return None
                    _trailing = True
                    self.pos += 1
                    current += float(nxt) if re.fullmatch(
                        _NUM, nxt) else _WORD_NUM[nxt]
                else:
                    break
            value = total + current
            return _fmt(value) if seen_scale else tok
        if tok in _WORD_NUM:
            # Simple word numbers, incl. "twenty five" and
            # "two hundred" / "three thousand" compounds.
            total = 0
            current = 0
            seen = False
            seen_scale = False
            _last = None  # unit|tens|hundred|big
            _last_big = None
            _seen_hundred = False
            while self._peek() in _WORD_NUM or (
                    # "two hundred and fifty": the "and" joins
                    # scale to remainder inside ONE number.
                    # Only after a scale, so "two and three"
                    # is never silently summed into five.
                    self._peek() == "and" and seen_scale
                    and self._peek(1) in _WORD_NUM):
                if self._peek() == "and":
                    self.pos += 1
                    continue
                word = self._peek()
                self.pos += 1
                seen = True
                n = _WORD_NUM[word]
                if word in _SCALE and _SCALE[word] == 100:
                    # "hundred hundred" / "five hundred five
                    # hundred" is not a number.
                    if _seen_hundred or _last == "hundred":
                        return None
                    _seen_hundred = True
                    _last = "hundred"
                    current = (current or 1) * 100
                    seen_scale = True
                elif word in _SCALE:
                    # Repeated/ascending big scales refuse:
                    # "thousand thousand" is not 2000 and
                    # "thousand lakh" is not a sum.
                    if _last == "big" or (
                            _last_big is not None
                            and _SCALE[word] >= _last_big):
                        return None
                    _last_big = _SCALE[word]
                    _seen_hundred = False
                    _last = "big"
                    total += (current or 1) * _SCALE[word]
                    current = 0
                    seen_scale = True
                else:
                    # Adjacent complete amounts do not sum:
                    # "five five" / "one two" / "twenty
                    # twenty" refuse.  Only tens+unit
                    # ("twenty five") and a fresh amount
                    # after a scale ("hundred twenty five",
                    # "lakh pachaas hazaar") compound.
                    _is_tens = n in (20, 30, 40, 50, 60, 70,
                                     80, 90)
                    if _last == "unit":
                        return None
                    if _last == "tens" and not 1 <= n <= 9:
                        return None
                    _last = "tens" if _is_tens else "unit"
                    current += n
            return str(total + current) if seen else None
        return None


def evaluate(expr: str) -> Optional[float]:
    """Safe AST evaluation of a plain +-*/() expression."""
    if not isinstance(expr, str) or len(expr) > 300:
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError, MemoryError,
            RecursionError):
        return None
    if sum(1 for _ in ast.walk(tree)) > 200:
        return None
    ops = {ast.Add: _op.add, ast.Sub: _op.sub,
           ast.Mult: _op.mul, ast.Div: _op.truediv,
           ast.Mod: _op.mod,
           ast.USub: _op.neg, ast.UAdd: _op.pos}

    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) \
                and isinstance(node.value, (int, float)) \
                and not isinstance(node.value, bool):
            if abs(node.value) > 1e15:
                raise ValueError("too large")
            return float(node.value)
        if isinstance(node, ast.BinOp) \
                and type(node.op) in ops:
            return ops[type(node.op)](
                walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp) \
                and type(node.op) in ops:
            return ops[type(node.op)](walk(node.operand))
        raise ValueError("unsupported")

    try:
        value = walk(tree)
    except Exception:
        return None
    return value if math.isfinite(value) else None


def verbal_arithmetic(text: str) -> Optional[Tuple[str, str]]:
    """(typeable_expression, expected_result) or None.

    Accepts verbal ("25 percent of 80 plus 10", "square root of
    144 divided by 3") and symbolic ("(2+3)*4") arithmetic, and
    nothing else: leftover words refuse the whole conversion.
    """
    if not isinstance(text, str):
        return None
    raw = " ".join(text.strip().lower().split()).strip(" .?!")
    # Longest first: दोन (don) must win over its prefix दो.
    for src, dst in sorted(_DEVANAGARI.items(),
                           key=lambda kv: -len(kv[0])):
        raw = raw.replace(src, dst)
    raw = " ".join(raw.split())
    # Comma-grouped digits are one number (crazy283):
    # "1,000 + 500" / "1,00,000 me se 50,000 ghatao" split
    # at the grouping comma into fragments.
    raw = re.sub(r"(?<=\d),(?=\d)", "", raw)
    # Hyphenated word numbers are one number ("twenty-five"),
    # never a subtraction; numeric hyphens stay minus signs.
    raw = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", raw)
    raw = re.sub(r"^(?:the\s+)?(?:answer\s+to\s+)?", "", raw)
    # "sattar madhun vees vaja" / "teen sau me se sau
    # ghatao" (crazy262): the from-phrase subtraction with
    # word numbers fell out of the grammar (digit forms
    # were owned by parser shapes); reorder to A vaja B.
    _from262 = re.fullmatch(
        r"(.+?)\s+(?:madhun|me se|mein se|madhe se)\s+"
        r"(.+?)\s+(?:vaja|ghatao|ghata|kami kar|"
        r"kami karo)(?:\s+(?:kiti|kitna|kitne|karo|kar))?",
        raw)
    if _from262:
        raw = _from262.group(1) + " vaja " + _from262.group(2)
    if not raw or len(raw) > 300:
        return None
    tokens = []
    pos = 0
    while pos < len(raw):
        m = _TOKEN_RE.match(raw, pos)
        if not m or m.end() == pos:
            return None
        pos = m.end()
        tokens.append((m.group("num") or m.group("word")
                       or m.group("sym")).lower())
    # Filler that carries no operation.
    tokens = [t for t in tokens if t not in ("the", "a", "an")]
    expr = _Parser(tokens).parse()
    if expr is None:
        return None
    value = evaluate(expr)
    if value is None:
        return None
    return expr, _fmt(value)


# ----------------------------------------------------------------
# Semantic arithmetic shapes the pure expression grammar cannot
# own: money word shapes, calendar dates, unit conversion,
# ratio sharing and simple word problems.  Whole-shape matches
# over supplied numbers only -- anything else returns None and
# the caller keeps its existing lanes.  Returns the parser's
# arithmetic dict shape {expression, result, answer_text?}.
# ----------------------------------------------------------------
import calendar as _calendar
import datetime as _datetime

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2,
    "mar": 3, "march": 3, "apr": 4, "april": 4, "may": 5,
    "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8,
    "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_DATE_RE = re.compile(
    r"\b([0-9]{1,2})\s+(" + "|".join(_MONTHS) + r")\s+"
    r"([0-9]{4})\b|\b([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})\b")
# Amounts in semantic shapes: digits or a small word number,
# each optionally scaled (lakh/crore/thousand/million...).
_AMT_WORDS = {
    "ek": 1, "do": 2, "don": 2, "teen": 3, "char": 4,
    "paanch": 5, "panch": 5, "chhe": 6, "saat": 7,
    "aath": 8, "nau": 9, "das": 10, "one": 1, "two": 2,
    "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "aadha": 0.5,
    "dedh": 1.5, "dhaai": 2.5,
}
_SCALE_WORDS = {
    "hundred": 100, "sau": 100, "thousand": 1000,
    "hazaar": 1000, "hazar": 1000, "lakh": 100000,
    "crore": 10000000, "million": 1000000,
    "billion": 1000000000,
}
_AMT = (r"(?:([0-9][0-9,]*(?:\.[0-9]+)?)|("
        + "|".join(sorted(_AMT_WORDS, key=len, reverse=True))
        + r"))\s*(" + "|".join(_SCALE_WORDS) + r")?")


def _amt_value(groups):
    """(digit, word, scale) capture triple -> float value."""
    digit, word, scale = (g or None for g in groups)
    if digit is not None:
        value = float(digit.replace(",", ""))
    elif word is not None:
        value = float(_AMT_WORDS[word])
    else:
        return None
    if scale:
        value *= _SCALE_WORDS[scale]
    return value


def _find_dates(low):
    dates = []
    for m in _DATE_RE.finditer(low):
        try:
            if m.group(1):
                d = _datetime.date(int(m.group(3)),
                                   _MONTHS[m.group(2)],
                                   int(m.group(1)))
            else:  # dd/mm/yyyy, Indian order
                d = _datetime.date(int(m.group(6)),
                                   int(m.group(5)),
                                   int(m.group(4)))
        except ValueError:
            continue
        dates.append(d)
    return dates


def _add_months(d, months):
    total = (d.year * 12 + d.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    day = min(d.day, _calendar.monthrange(year, month)[1])
    return _datetime.date(year, month, day)


def _semantic_dates(low, today):
    dates = _find_dates(low)
    # Age from a birth date (today, or a stated on-date).
    if dates and re.search(
            r"\b(age|umar|old|born|janam|janm)\b", low):
        birth = dates[0]
        on = dates[1] if len(dates) > 1 else today
        if on is None or birth > on:
            return None
        years = on.year - birth.year - (
            (on.month, on.day) < (birth.month, birth.day))
        return {"expression": f"age born {birth.isoformat()}",
                "result": float(years),
                "answer_text": f"{years} saal ki umar hogi "
                               f"({birth.strftime('%d %B %Y')} "
                               f"se {on.strftime('%d %B %Y')} "
                               f"tak)."}
    # Days/years between two stated dates.
    if len(dates) >= 2 and re.search(
            r"\b(between|se|tak|din|days?|saal|years?|"
            r"bache)\b", low):
        a, b = dates[0], dates[1]
        if re.search(r"\b(saal|years?)\b", low) and not \
                re.search(r"\b(din|days?)\b", low):
            lo, hi = min(a, b), max(a, b)
            years = hi.year - lo.year - (
                (hi.month, hi.day) < (lo.month, lo.day))
            return {"expression": "years between dates",
                    "result": float(years),
                    "answer_text": f"{years} saal ka antar "
                                   f"hai."}
        days = abs((b - a).days)
        return {"expression": "days between dates",
                "result": float(days),
                "answer_text": f"{days} din ka antar hai "
                               f"({a.strftime('%d %B %Y')} se "
                               f"{b.strftime('%d %B %Y')} tak)."}
    # Date arithmetic from a stated date, either order:
    # "25 december 2026 ke 40 din baad", "90 days after
    # 25 december 2026", "31 january ke 1 mahine baad".
    _unit = (r"(din|days?|hafte|hafta|weeks?|mahine|mahina|"
             r"months?|saal|years?)")
    _dir = r"(baad|pehle|pahle|after|before|later|ago)"
    m = None
    base = None
    if dates:
        m = re.search(r"([0-9]+)\s+" + _unit + r"\s+" + _dir,
                      low)
        base = dates[0]
    elif today is not None and re.search(
            r"\b(date|tarikh|tareekh|kaunsi|kaun si)\b", low):
        # Relative week/month/year offsets from today; plain
        # din/days offsets stay with the parser's date lane
        # (its date_offset_days slot is asserted elsewhere).
        m = re.search(
            r"([0-9]+)\s+(hafte|hafta|weeks?|mahine|mahina|"
            r"months?|saal|years?)\s+" + _dir, low)
        base = today
    if m and base is not None:
        n, unit, direction = int(m.group(1)), m.group(2), \
            m.group(3)
        sign = -1 if direction in ("pehle", "pahle",
                                   "before", "ago") else 1
        if unit in ("din", "day", "days"):
            out = base + _datetime.timedelta(days=sign * n)
        elif unit in ("hafte", "hafta", "week", "weeks"):
            out = base + _datetime.timedelta(
                days=sign * 7 * n)
        elif unit in ("mahine", "mahina", "month", "months"):
            out = _add_months(base, sign * n)
        else:
            out = _add_months(base, sign * 12 * n)
        word = "pehle" if sign < 0 else "baad"
        return {"expression": f"date {sign * n} {unit}",
                "result": float(n),
                "answer_text": f"{n} {unit} {word} "
                               f"{out.strftime('%d %B %Y')} "
                               f"hoga."}
    # Days in a stated month/year: a named month wins over
    # the year total ("2028 me february me kitne din" is
    # 29, not 366; february 1900 is 28, 2000 is 29).
    m = re.search(r"\b(19|20)[0-9]{2}\b[^.]{0,240}\bkitne din\b|"
                  r"\bkitne din\b[^.]{0,240}\b(19|20)[0-9]{2}\b",
                  low)
    if m:
        year = int(re.search(r"\b(?:19|20)[0-9]{2}\b",
                             low).group(0))
        month = next((num for name, num in _MONTHS.items()
                      if re.search(r"\b" + name + r"\b", low)),
                     None)
        if month:
            days = _calendar.monthrange(year, month)[1]
            return {"expression": f"days in month {month} "
                                  f"{year}",
                    "result": float(days),
                    "answer_text": f"Us mahine mein = {days} "
                                   f"din hote hain "
                                   f"({year})."}
        days = 366 if _calendar.isleap(year) else 365
        return {"expression": f"days in {year}",
                "result": float(days),
                "answer_text": f"{year} mein = {days} din "
                               f"hote hain."}
    return None


# Unit conversion table: (dimension, factor to base unit).
_UNITS = {
    "acre": ("area", 4046.8564224),
    "hectare": ("area", 10000.0),
    "guntha": ("area", 101.17141056),
    "square feet": ("area", 0.09290304),
    "square foot": ("area", 0.09290304),
    "sq ft": ("area", 0.09290304),
    "square metre": ("area", 1.0),
    "square metres": ("area", 1.0),
    "square meter": ("area", 1.0),
    "square meters": ("area", 1.0),
    "litre": ("volume", 1000.0), "litres": ("volume", 1000.0),
    "liter": ("volume", 1000.0), "liters": ("volume", 1000.0),
    "ml": ("volume", 1.0), "millilitre": ("volume", 1.0),
    "dozen": ("count", 12.0), "pair": ("count", 2.0),
    "jodi": ("count", 2.0), "score": ("count", 20.0),
}
_UNIT_ALT = "|".join(sorted(_UNITS, key=len, reverse=True))


def _semantic_units(low):
    # Fraction modifiers change the amount ("paune do litre"
    # is 1.75, "sava do litre" 2.25): defer to the parser
    # patterns that price them, never convert the bare digit.
    if re.search(r"\b(paune|sava)\b", low):
        return None
    # Compound count total: "ek dozen kele aur aadha dozen
    # aur kul kitne" sums every count group, never just one.
    groups = re.findall(
        _AMT + r"\s+(" + _UNIT_ALT + r")\b", low)
    count_groups = [g for g in groups
                    if _UNITS[g[3]][0] == "count"]
    if len(count_groups) >= 2 and re.search(
            r"\b(kul|total|kitne|kitna)\b", low):
        total = sum(_amt_value(g[:3]) * _UNITS[g[3]][1]
                    for g in count_groups)
        return {"expression": "count total",
                "result": float(total)}
    # Conversion: amount unit [kitne/in/mein] unit, either
    # connector order ("2 hectare square feet mein").
    m = re.search(
        _AMT + r"\s+(" + _UNIT_ALT + r")\b"
        r"(?:\s+(?:mein|me|in|to))?"
        r"(?:\s+(?!" + _UNIT_ALT + r"\b)[a-z]+)?"
        r"\s*(?:kitne|kitna|kitni|in|mein|me|to|hote hain|"
        r"hota hai)?\s*(" + _UNIT_ALT + r")?\b", low)
    if m:
        amount = _amt_value(m.groups()[:3])
        src = m.group(4)
        dst = m.group(5)
        _digits = re.findall(r"[0-9]+(?:\.[0-9]+)?", low)
        # A second stated number makes it a word problem,
        # not a bare conversion/count: dozen price ("ek
        # dozen ande 72 ke hai ek anda kitna" is 6, never
        # "1 dozen = 12"), glass total ("8 glass ek glass
        # 250 ml total kitne litre" is 2, not 0.25).
        if len(_digits) > (1 if m.group(1) else 0) and (
                _UNITS[src][0] == "count"
                or re.search(r"\b(kul|total)\b", low)):
            return None
        if amount is not None and dst and \
                _UNITS[src][0] == _UNITS[dst][0] and \
                src != dst:
            result = amount * _UNITS[src][1] / _UNITS[dst][1]
            return {"expression": f"{amount:g} {src} in "
                                  f"{dst}",
                    "result": round(result, 4)}
        # Count with a noun: "4 pair shoes kitne shoes",
        # "do dozen ande kitne hote hain", "ek jodi mein
        # kitne" -- the count unit itself is the answer.
        if amount is not None and _UNITS[src][0] == "count" \
                and re.search(r"\b(kitne|kitna|kitni|"
                              r"how many)\b", low):
            return {"expression": f"{amount:g} {src}",
                    "result": float(amount
                                    * _UNITS[src][1])}
    # Bare definition: "score kitna hota hai".
    m = re.fullmatch(
        r"(dozen|pair|jodi|score)\s+(?:kitna|kitne|kitni)"
        r"(?:\s+hota hai|\s+hote hain)?", low)
    if m:
        return {"expression": f"1 {m.group(1)}",
                "result": float(_UNITS[m.group(1)][1])}
    # Litre into stated-size glasses: "1 litre kitne glass
    # 250 ml wale".
    m = re.search(_AMT + r"\s+(?:litre|liter)\b[^.]{0,240}?"
                  r"glass[^.]{0,240}?([0-9]+)\s*ml\b", low)
    if m and float(m.group(4)):
        amount = _amt_value(m.groups()[:3])
        return {"expression": "litre in glasses",
                "result": amount * 1000.0 / float(m.group(4))}
    return None


# Intra-sentence component gaps in this module are bounded
# ([^.]{0,240}, prod-final-d): an unbounded [^.]* rescans to
# end-of-text from every amount, so a 4.5k money paste with no
# sentence dots took >20s in parse().  Components of one
# arithmetic question sit within a clause; 240 chars is
# generous headroom over every real phrasing.
def _semantic_money(low):
    # Scale conversion, direction-aware: "75 lakh kitne
    # crore" is 0.75 (the legacy lane answered 100 for any
    # crore+lakh mention), "500 thousand kitne lakh" is 5.
    m = re.search(
        _AMT + r"\s+(?:mein|me|in)?\s*(?:kitne|kitna|kitni)"
        r"\s+(" + "|".join(_SCALE_WORDS) + r")\b", low) or \
        re.search(_AMT + r"\s+(?:in|to)\s+("
                  + "|".join(_SCALE_WORDS) + r")\b", low)
    if m and m.group(3):
        amount = _amt_value(m.groups()[:3])
        return {"expression": f"in {m.group(4)}",
                "result": amount / _SCALE_WORDS[m.group(4)]}
    # Zeros in a stated amount: "10 lakh mein kitne zero"
    # is 6, "2 lakh 50 thousand mein kitne zero" is 4 --
    # count the zeros of the actual amount, not the unit.
    if re.search(r"\bkitne zero\b", low):
        total = 0.0
        seen = False
        for g in re.finditer(_AMT, low):
            if g.group(3):
                total += _amt_value(g.groups())
                seen = True
        if seen and total > 0:
            zeros = len(str(int(total))) - len(
                str(int(total)).rstrip("0"))
            return {"expression": "zeros in amount",
                    "result": float(zeros),
                    "answer_text": f"{int(total):,} mein "
                                   f"{zeros} zero hote hain."}
    # EMI, any word order with the emi word present:
    # principal (scaled amount) + rate percent + tenure.
    if re.search(r"\bemi\b", low) and not re.search(
            r"\b(bina interest|zero interest|no interest)\b",
            low):
        rate = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*"
                         r"(?:percent|%)", low)
        tenure = re.search(
            r"([0-9]+(?:\.[0-9]+)?)\s*"
            r"(saal|years?|mahine|months?)\b", low)
        principal = None
        for g in re.finditer(_AMT, low):
            value = _amt_value(g.groups())
            if value and value >= 1000 and (
                    rate is None
                    or abs(value - float(rate.group(1))) > 0):
                principal = max(principal or 0, value)
        if rate and tenure and principal:
            months = float(tenure.group(1)) * (
                12 if tenure.group(2) in ("saal", "year",
                                          "years") else 1)
            r = float(rate.group(1)) / 1200.0
            if r > 0 and months > 0:
                emi = principal * r * (1 + r) ** months / (
                    (1 + r) ** months - 1)
                return {"expression": f"EMI {principal:g} at "
                                      f"{rate.group(1)}% for "
                                      f"{months:g} months",
                        "result": round(emi, 2)}
    # Monthly interest amount: "10 lakh par 1 percent
    # monthly interest" is 10000, not an annualised split.
    m = re.search(
        _AMT + r"\b[^.]{0,240}?([0-9]+(?:\.[0-9]+)?)\s*"
        r"(?:percent|%)\s+(?:monthly|mahina|per month)\b"
        r"[^.]{0,240}\b(?:interest|byaj)\b", low) or re.search(
        _AMT + r"\b[^.]{0,240}?([0-9]+(?:\.[0-9]+)?)\s*"
        r"(?:percent|%)\s+(?:mahina|monthly)\s+"
        r"(?:byaj|interest)\b", low)
    if m:
        principal = _amt_value(m.groups()[:3])
        return {"expression": "monthly interest",
                "result": principal * float(m.group(4))
                / 100.0}
    # Successive discounts, English order: "successive
    # discount 20 percent and 10 percent on 1000".
    m = re.search(
        r"successive discounts?\s+([0-9]+(?:\.[0-9]+)?)\s*"
        r"(?:percent|%)\s+(?:and|aur|phir)\s+"
        r"([0-9]+(?:\.[0-9]+)?)\s*(?:percent|%)\s+"
        r"(?:on|par)\s+" + _AMT, low)
    if m:
        price = _amt_value(m.groups()[2:5])
        result = price * (1 - float(m.group(1)) / 100.0) \
            * (1 - float(m.group(2)) / 100.0)
        return {"expression": "successive discount",
                "result": result}
    # GST-inclusive reverse, Hinglish: "1180 gst samet hai
    # 18 percent gst alag karo base kitna" is 1000.
    m = re.search(
        _AMT + r"\b[^.]{0,240}\bgst\s+(?:samet|included|shamil)\b"
        r"[^.]{0,240}?([0-9]+(?:\.[0-9]+)?)\s*(?:percent|%)", low)
    if m:
        total = _amt_value(m.groups()[:3])
        return {"expression": "base before GST",
                "result": total / (1 + float(m.group(4))
                                   / 100.0)}
    # Monthly salary annualised: "30 thousand salary ka
    # saal bhar kitna".
    m = re.search(
        _AMT + r"\s+(?:salary|tankhwah|rent|kiraya)\b"
        r"[^.]{0,240}\b(?:saal bhar|saal ka|annual|per year|"
        r"yearly)\b", low) or re.search(
        r"\b(?:salary|tankhwah|rent|kiraya)\s+" + _AMT
        + r"\b[^.]{0,240}\b(?:saal bhar|saal ka|annual|per year|"
        r"yearly)\b", low)
    if m:
        return {"expression": "monthly x 12",
                "result": _amt_value(m.groups()[:3]) * 12.0}
    return None


def _semantic_ratio_work(low):
    # Multi-part ratio share: a stated total or a stated
    # difference (antar) between named parts plus a hissa/
    # kul question asks for a part/total, never
    # simplification ("ratio 2:3:5 kul 100 beech wala hissa"
    # is 30; "bade aur chhote hisse ka antar 20 kul kitna"
    # derives the unit from the part difference).
    m = re.search(r"\b[0-9]+(?:\s*:\s*[0-9]+){2,}\b", low)
    if m and re.search(
            r"\b(hissa|hisse|baanto|baant|share|divide|"
            r"antar|kul)\b", low) \
            and not re.search(r"\b(simplify|simple)\b", low):
        parts = [int(x) for x in
                 re.findall(r"[0-9]+", m.group(0))]
        rest = [float(x) for x in re.findall(
            r"[0-9]+(?:\.[0-9]+)?",
            low[:m.start()] + " " + low[m.end():])]
        if rest and sum(parts) and len(parts) >= 3:
            ordered = sorted(parts)
            named = {
                "bada": ordered[-1], "bade": ordered[-1],
                "badi": ordered[-1],
                "chhota": ordered[0], "chhote": ordered[0],
                "chota": ordered[0], "chhoti": ordered[0],
                "beech": parts[len(parts) // 2],
            }
            shares = None
            if re.search(r"\bantar\b", low):
                before = low.split("antar")[0]
                pair = [named[w] for w in
                        ("bade", "bada", "beech", "chhote",
                         "chhota")
                        if re.search(r"\b" + w + r"\b", before)]
                # Dedupe keeping order (bade+bada same part).
                pair = list(dict.fromkeys(pair))
                if len(pair) >= 2 and pair[0] != pair[1]:
                    unit = rest[-1] / abs(pair[0] - pair[1])
                    shares = [p_ * unit for p_ in parts]
            else:
                total = max(rest)
                shares = [total * p_ / sum(parts)
                          for p_ in parts]
            if shares is not None:
                asked = low.rsplit(" hai ", 1)[-1]
                if re.search(r"\bkul\b", asked):
                    value = sum(shares)
                elif re.search(r"\bbeech\b", asked):
                    value = shares[len(parts) // 2]
                elif re.search(r"\b(chhota|chota|chhoti)\b",
                               asked):
                    value = min(shares)
                elif re.search(r"\b(bada|bade|badi)\b",
                               asked):
                    value = max(shares)
                else:
                    value = shares[0]
                return {"expression": "ratio share",
                        "result": float(value),
                        "answer_text": "Hisse = "
                                       + ", ".join(
                                           f"{s_:g}"
                                           for s_ in shares)
                                       + f"; manga = "
                                         f"{value:g}."}
    # Three-part ratio simplification: "18:24:30 ratio
    # simplify karo" is 3:4:5.
    m = re.search(r"\b([0-9]+)\s*:\s*([0-9]+)\s*:\s*([0-9]+)\b",
                  low)
    if m and re.search(r"\b(ratio|simplify|simple)\b", low):
        parts = [int(m.group(i)) for i in (1, 2, 3)]
        g = math.gcd(math.gcd(parts[0], parts[1]), parts[2]) \
            or 1
        simple = [p_ // g for p_ in parts]
        return {"expression": "ratio simplified",
                "result": float(simple[0]),
                "answer_text": ":".join(map(str, parts))
                               + " simplified ratio "
                               + ":".join(map(str, simple))
                               + " hai."}
    # Ratio sharing without bada/chota hissa: "ratio 2:3
    # mein 500 baanto" is 200 aur 300.
    m = None if re.search(r"\b(bada|chota|chhota)\s+hissa\b",
                          low) else re.search(
        r"\bratio\s+([0-9]+)\s*:\s*([0-9]+)\b[^.]{0,240}?"
        + _AMT + r"\b[^.]{0,240}\b(baanto|baant|share|divide)\b",
        low)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        total = _amt_value(m.groups()[2:5])
        if a + b and total:
            first = total * a / (a + b)
            second = total * b / (a + b)
            return {"expression": f"ratio {a}:{b} share",
                    "result": float(first),
                    "answer_text": f"{first:g} aur "
                                   f"{second:g} hissa "
                                   f"milega."}
    # Work together: two solo durations + together/milkar
    # is harmonic, never their sum ("6 days + 3 days
    # together" answered 9).
    if re.search(r"\b(together|milkar|saath|dono)\b", low) \
            and re.search(r"\b(work|kaam|days?|din|ghante|"
                          r"hours?)\b", low) and not \
            re.search(r"\b(akela|alone|solo)\b", low) and not \
            re.search(
                # Signed-rate problems are not harmonic work:
                # fill-vs-empty tank (emptying faster never
                # fills) and boat/stream speeds belong to
                # the parser patterns that sign them.
                r"\b(khali|empty|drain|naav|boat|dhara|"
                r"stream|tanki|tank|nal)\b", low):
        durations = [float(x) for x in re.findall(
            r"([0-9]+(?:\.[0-9]+)?)\s*"
            r"(?:days?|din|ghante|hours?)\b", low)]
        if len(durations) == 2 and all(durations):
            together = 1.0 / sum(1.0 / d for d in durations)
            return {"expression": "work together",
                    "result": together}
    # Inverse workers: "5 workers 10 din mein kaam to 10
    # workers kitne din" -- man-days stay constant.
    m = re.search(
        r"([0-9]+)\s+(?:workers?|aadmi|log|mazdoor)\b"
        r"[^.]{0,240}?([0-9]+(?:\.[0-9]+)?)\s*(?:din|days?)\b"
        r"[^.]{0,240}?([0-9]+)\s+(?:workers?|aadmi|log|mazdoor)\b",
        low)
    if m and float(m.group(3)):
        result = float(m.group(1)) * float(m.group(2)) \
            / float(m.group(3))
        return {"expression": "man-days",
                "result": result}
    return None


def semantic_arithmetic(text, today=None, dates_only=False):
    """Deterministic semantic shapes, or None.

    ``today`` (a datetime.date) enables age/relative-date
    shapes; without it only stated-date shapes answer, never
    a guessed today.  Action/schedule phrasing is refused so
    a calculation shape can never swallow a command."""
    if not isinstance(text, str) or not text.strip():
        return None
    # Long digit/comma run (prod8-d): same bound as the
    # parser arithmetic lane -- an operand past 19 digits
    # is not float-exact everyday arithmetic, and the
    # number-token shapes partition such a run
    # ambiguously.  Refuse whole, never truncate.
    if re.search(r"[0-9][0-9,]{18,}[0-9]", text):
        return None
    low = " ".join(text.strip().lower().split()).strip(" .?!")
    if re.search(r"\b(remind|reminder|schedule|kharido|"
                 r"kharidna|bhej|bhejo|send|open|kholo|"
                 r"play|chalao|book|order|pay|transfer)\b",
                 low):
        return None
    result = _semantic_dates(low, today)
    if result is not None or dates_only:
        return result
    for lane in (_semantic_ratio_work, _semantic_units,
                 _semantic_money):
        result = lane(low)
        if result is not None:
            return result
    return None
