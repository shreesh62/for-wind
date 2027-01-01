"""Request Classifier — determines intent complexity and target mode.

Classifies every user request into:
1. Mode: JARVIS (assistant) or FRIDAY (agent)
2. Complexity Level: 0-3

This runs BEFORE any heavy processing to ensure fast routing.
Simple questions never touch the agent pipeline.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from enum import IntEnum, Enum
from typing import List, Optional, Set


class RequestMode(str, Enum):
    """Which mode handles this request."""

    JARVIS = "jarvis"   # Assistant mode — fast, conversational
    FRIDAY = "friday"   # Agent mode — perception, planning, execution
    HYBRID = "hybrid"   # Starts JARVIS, may escalate to FRIDAY


class ComplexityLevel(IntEnum):
    """How complex is this request to fulfill."""

    SIMPLE_QUESTION = 0   # Jarvis: direct answer, no action
    SIMPLE_ACTION = 1     # Friday: single action + verify
    MULTI_STEP = 2        # Friday: mini plan + sequential execution
    COMPLEX_GOAL = 3      # Friday: full agent loop


@dataclass
class ClassificationResult:
    """Result of classifying a user request."""

    mode: RequestMode
    complexity: ComplexityLevel
    confidence: float  # 0-1
    reasoning: str = ""
    detected_intents: List[str] = None
    wake_word_override: Optional[str] = None  # "jarvis" or "friday"

    def __post_init__(self):
        # Corrupt classification fields fail to safe defaults:
        # bogus mode/complexity, NaN confidence and a string
        # intents (char-iterable) must not steer routing.
        mode = self.mode
        if isinstance(mode, str) and not isinstance(mode, RequestMode):
            try:
                mode = RequestMode(_normalise(mode))
            except ValueError:
                mode = RequestMode.JARVIS
        elif not isinstance(mode, RequestMode):
            mode = RequestMode.JARVIS
        self.mode = mode
        complexity = self.complexity
        if isinstance(complexity, str):
            try:
                complexity = ComplexityLevel[
                    _normalise(complexity).upper()
                    .replace("-", "_").replace(" ", "_")]
            except KeyError:
                complexity = ComplexityLevel.SIMPLE_QUESTION
        elif isinstance(complexity, bool) or not isinstance(
                complexity, (int, ComplexityLevel)):
            complexity = ComplexityLevel.SIMPLE_QUESTION
        else:
            try:
                complexity = ComplexityLevel(int(complexity))
            except ValueError:
                complexity = ComplexityLevel.SIMPLE_QUESTION
        self.complexity = complexity
        confidence = self.confidence
        if isinstance(confidence, bool) \
                or not isinstance(confidence, (int, float)):
            # True/"0.9" are not a measured confidence.
            confidence = 0.0
        try:
            confidence = float(confidence)
        except (TypeError, ValueError, OverflowError):
            confidence = 0.0
        import math as _math
        self.confidence = confidence if _math.isfinite(confidence) \
            and 0.0 <= confidence <= 1.0 else 0.0
        self.reasoning = self.reasoning[:500] \
            if isinstance(self.reasoning, str) else ""
        intents = self.detected_intents
        cleaned = [_normalise(i)[:64] for i in intents[:32]
                   if isinstance(i, str) and i.strip()] \
            if isinstance(intents, (list, tuple)) else []
        # The same intent repeated (or re-cased) is one piece
        # of evidence, not several.
        self.detected_intents = list(dict.fromkeys(cleaned))
        wake = self.wake_word_override
        if isinstance(wake, str):
            wake = "".join(
                ch for ch in unicodedata.normalize("NFKC", wake)
                if unicodedata.category(ch) != "Cf").strip().lower()
        self.wake_word_override = wake \
            if wake in ("jarvis", "friday") else None

    def __repr__(self) -> str:
        return (f"ClassificationResult(mode={self.mode!r}, "
                f"complexity={self.complexity!r}, "
                f"confidence={self.confidence!r}, "
                f"intents={len(self.detected_intents or [])})")


def _normalise(value: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", value)
        if unicodedata.category(ch) != "Cf").strip().lower()


# --- Keyword sets for classification ---

# Action verbs that require FRIDAY. Indic roman + Devanagari
# imperatives are the same actions (live prod13-c: a pure
# Marathi-roman / Hindi-Devanagari research-and-save goal
# classified JARVIS simple-question because no English verb
# appeared and Devanagari words were tokenised away).
_ACTION_VERBS: Set[str] = {
    "open", "close", "click", "type", "search", "navigate",
    "send", "message", "email", "download", "upload", "install",
    "create", "delete", "move", "copy", "rename", "save",
    "play", "pause", "stop", "scroll", "focus", "switch",
    "launch", "run", "start", "minimize", "maximize",
    "screenshot", "capture", "record",
    # Hinglish / Marathi-roman imperatives
    "kholo", "khol", "ughad", "ughda", "shodha", "shodh",
    "khojo", "dhundho", "jatan", "bhejo", "pathav", "pathva",
    "liha", "likho", "banva", "banao", "chalao", "chalav",
    "chalu", "vadhav", "dakhva", "dikhao", "padho", "vacha",
    "tapas", "tapasa", "bagha", "paha",
    # Adjustment imperatives (prod15-c: "volume kami kara"
    # / "volume ghatao" classified JARVIS while the increase
    # twin "volume vadhav" was FRIDAY; decrease/do are the
    # same action class in both scripts).
    "kami", "kara", "karo", "ghatao", "badhao", "vadha",
    # Play/remove imperatives (prod16-c: "gana baja do",
    # Marathi-Devanagari play and remove-file goals
    # classified JARVIS while their English twins were
    # FRIDAY; question forms still route JARVIS above).
    "baja", "bajao", "bajav", "vajav", "vajva", "lava",
    "lav", "hatao", "hata",
    # Stop/show imperatives (prod17-c offline probe:
    # "video thambav" / "video roko" / "screen var dakhav"
    # classified JARVIS while "stop the video" was FRIDAY;
    # dakhav is the bare stem of dakhva above).
    "thambav", "thambva", "thamb", "roko", "rok", "dakhav",
    # Take/keep imperatives (prod21-c probe: "photo ghya" /
    # "फोटो लो" / "reminder theva" / "रिमाइंडर रखो" classified
    # JARVIS while "screenshot ghya" was FRIDAY only on the
    # English noun; take a photo/backup and keep/set a
    # reminder are the same action class in both scripts.
    # Gerundive how-to tails (ghyaycha/thevaycha) are
    # distinct tokens and still route JARVIS below.)
    "ghya", "ghe", "lo", "theva", "thev", "rakho", "rakh",
    # Set/take-out imperatives (prod22-c probe: Hindi
    # "reminder lagao" / "photo nikalo" classified JARVIS
    # while Marathi "reminder lav" and the English-noun
    # "screenshot nikalo" were FRIDAY; set an alarm and
    # take out a photo/print are the same action class.
    # "laga" alone stays out: "mujhe laga ki..." is
    # "I thought", so only lagao and the laga-do compound
    # in classify() count. Past/question forms
    # (lagaya/nikala + kya) are distinct tokens and the
    # final-particle question rule below keeps them JARVIS.)
    "lagao", "nikalo", "nikal",
    # Capture imperatives (prod23-c probe: Hindi "photo
    # kheecho" and Marathi "photo kadh" classified JARVIS
    # while "photo nikalo" / "फोटो काढा" were FRIDAY;
    # kheechna/kadhne is the same take-a-photo/print
    # action class. Past/question and how-to forms
    # (kheechli/kadhla + ka/kya, kheechte/kadhaycha) are
    # distinct tokens and stay JARVIS.)
    "kheecho", "kheech", "kheencho", "kheench",
    "kadh", "kadha",
    # Bare-stem imperatives (prod18-c probe: "video band
    # kar" / "folder banav" classified JARVIS while the
    # polite twins "band karo" / "banva" were FRIDAY; the
    # bare stem is the same command in both scripts).
    "band", "kar", "banav",
    # Devanagari imperatives (Hindi + Marathi)
    "खोलो", "खोलें", "उघडा", "उघड", "खोजो", "शोधा", "सहेजो",
    "जतन", "भेजो", "पाठवा", "लिहा", "लिखो", "बनाओ", "बनवा",
    "चलाओ", "चालू", "पढ़ो", "वाचा", "दिखाओ", "दाखवा",
    "तपासा", "बघा", "पहा", "कमी", "करा", "करो", "घटाओ",
    "बढ़ाओ", "वाढवा", "बजा", "बजाओ", "वाजव", "वाजवा",
    "लाव", "लावा", "हटव", "हटवा", "काढा",
    "थांबव", "थांबवा", "रोको", "दाखव",
    # Take/keep Devanagari twins of the prod21-c class above.
    "घ्या", "घे", "लो", "ठेवा", "ठेव", "रखो", "रख",
    # Set/take-out Devanagari twins of the prod22-c class.
    "लगाओ", "निकालो", "निकाल",
    # Capture Devanagari twins of the prod23-c class
    # (काढा above is the polite Marathi form; bare काढ
    # and Hindi खींचो/खींच were missing).
    "खींचो", "खींच", "काढ",
    # Bare Devanagari stems, same class as above
    # (prod18-c: "आवाज वाढव" / "क्रोम बंद कर" / "फोल्डर बनव"
    # / "ईमेल पाठव" / "गुगलवर शोध" were JARVIS while
    # वाढवा/बनवा/पाठवा/शोधा were FRIDAY).
    "वाढव", "बंद", "कर", "बनव", "पाठव", "शोध", "डिलीट",
}

# Leading-imperative desktop verbs (prod20-c probe:
# "mute the microphone" / "restart the laptop" / "print
# this document" classified JARVIS simple-question while
# "open chrome" was FRIDAY). Imperative position only: as
# nouns ("the restart button", "a pair of shoes") or in a
# how-to ("restart kaise karein", "mute kasa karu") these
# words are not commands, so they never join _ACTION_VERBS
# (matched anywhere) and an Indic question word beside
# them keeps the question route.
_LEADING_ACTION_VERBS: Set[str] = {
    "mute", "unmute", "lock", "unlock", "rotate", "flip",
    "crop", "compress", "extract", "print", "scan", "dim",
    "brighten", "zoom", "refresh", "reload", "bookmark",
    "pin", "unpin", "eject", "format", "defragment",
    "restart", "shutdown", "hibernate", "mirror",
    "duplicate", "disconnect", "toggle", "enable",
    "disable", "hide", "wake",
    # "set an alarm/timer" (prod22-c probe) was JARVIS
    # while "create a reminder" was FRIDAY. Leading only:
    # "what is set theory" leads with the question word,
    # and an Indic question word beside it keeps JARVIS.
    "set",
}

# Indic conjunctions/sequencers: multi-step only beside an
# action verb (ani/aur also open plain questions, so alone
# they prove nothing).
_INDIC_MULTI: Set[str] = {
    "ani", "aur", "mag", "phir", "nantar", "tyanantar",
    "आणि", "और", "मग", "फिर", "नंतर", "त्यानंतर",
}

# Indic question words: a question with no action verb is a
# question even without "?" (paani kevha dyayche).
_INDIC_QUESTION_WORDS: Set[str] = {
    "kevha", "kadhi", "kasa", "kashi", "kuthe", "kon",
    # Neuter/plural how (prod22-c probe: "गाणं कसं चालू
    # करायचं" / "gaana kas chalu karaycha" routed FRIDAY
    # on the action word while the कसा/kasa twins were
    # JARVIS; कसं/kas and कसे/kase are the same question).
    "kas", "kase",
    "kab", "kaise", "kahan", "kaun", "kyun",
    # Roman what (prod22-c: "set theory kya hai" routed
    # FRIDAY on leading set while the क्या twin was
    # JARVIS; roman kya/kay were missing beside क्या/काय).
    "kya", "kay",
    "केव्हा", "कधी", "कसा", "कशी", "कुठे", "कोण",
    "कसं", "कसे",
    "कब", "कैसे", "कहाँ", "कौन", "क्यों", "काय", "क्या",
}

# Multi-step indicators
_MULTI_STEP_INDICATORS: Set[str] = {
    "and then", "after that", "next", "also", "then",
    "followed by", "once done", "when finished",
}

# Complex goal indicators
_COMPLEX_INDICATORS: Set[str] = {
    "research", "compare", "analyze and", "build a spreadsheet",
    "summarize all", "download all", "find the best",
    "create a report", "automate", "set up",
    "workflow", "pipeline", "process all",
}

# Question patterns (JARVIS mode)
_QUESTION_PATTERNS: List[str] = [
    r"^(what|who|where|when|why|how|which|can you explain|explain|tell me|describe)\b",
    r"^(is|are|was|were|do|does|did|will|would|could|should|shall)\b",
    r"\?$",
    r"^(help me understand|clarify|define|summarize)\b",
    r"^(compare|contrast|difference between)\b.*\?",
]

# App targets that indicate action
_APP_TARGETS: Set[str] = {
    "chrome", "whatsapp", "instagram", "gmail", "spotify",
    "notepad", "vscode", "terminal", "explorer", "settings",
    "youtube", "amazon", "twitter", "discord", "telegram",
    "excel", "word", "powerpoint", "outlook",
    "brave", "firefox", "browser",
    "ब्राउज़र", "ब्रेव्ह", "क्रोम", "जीमेल", "व्हाट्सअॅप",
}


class RequestClassifier:
    """Classifies user requests into mode + complexity.

    Fast heuristic classifier that runs before any LLM call.
    Should add < 1ms latency. Uses keyword matching and patterns.

    Usage:
        classifier = RequestClassifier()
        result = classifier.classify("Explain how Python decorators work")
        # result.mode == RequestMode.JARVIS
        # result.complexity == ComplexityLevel.SIMPLE_QUESTION

        result = classifier.classify("Open WhatsApp and send Om hello")
        # result.mode == RequestMode.FRIDAY
        # result.complexity == ComplexityLevel.MULTI_STEP
    """

    def classify(
        self,
        text: str,
        wake_word: Optional[str] = None,
    ) -> ClassificationResult:
        """Classify a user request.

        Args:
            text: The user's request text
            wake_word: If detected, "jarvis" or "friday" — overrides mode

        Returns:
            ClassificationResult with mode, complexity, and reasoning
        """
        if not isinstance(text, str):
            text = ""
        # Bounded: classification is a <1ms heuristic, not a
        # place to lower/split an unbounded prompt.
        if len(text) > 20000:
            # Classifying a truncated prefix could miss an
            # action tail; unknown, never confident.
            return ClassificationResult(
                mode=RequestMode.JARVIS,
                complexity=ComplexityLevel.SIMPLE_QUESTION,
                confidence=0.0,
                reasoning="Request too long to classify safely")
        text_lower = _normalise(text)
        # Devanagari words tokenise too: [a-z0-9] alone made
        # a pure Devanagari action goal wordless.
        words = set(re.findall(
            r"[a-z0-9]+|[\u0900-\u097f]+", text_lower))

        # Wake word override
        if isinstance(wake_word, str) and wake_word.strip():
            wake = _normalise(wake_word)
            if wake == "friday":
                return self._classify_as_friday(text_lower, words, wake)
            elif wake == "jarvis":
                return self._classify_as_jarvis(text_lower, words, wake)

        # Check for action verbs
        has_action = bool(words & _ACTION_VERBS)
        # Compound set-imperative "laga do/de" (prod22-c):
        # bare "laga" is also "I thought" (mujhe laga ki),
        # so it counts only fused with do/de, both scripts.
        _seq = re.findall(
            r"[a-z0-9]+|[\u0900-\u097f]+", text_lower)
        if any(pair in (("laga", "do"), ("laga", "de"),
                        ("लगा", "दो"), ("लगा", "दे"))
               for pair in zip(_seq, _seq[1:])):
            has_action = True
        _lead = re.findall(
            r"[a-z0-9]+|[\u0900-\u097f]+", text_lower)
        while _lead and _lead[0] in ("please", "hey"):
            _lead.pop(0)
        if _lead and _lead[0] in _LEADING_ACTION_VERBS \
                and not (words & _INDIC_QUESTION_WORDS):
            has_action = True

        # A question followed by an imperative clause is an
        # action request with a question head, not a pure
        # question: the tail must not be dropped. An Indic
        # question word with no action verb is the same pure
        # question without the "?". A how-to tail is a pure
        # question even beside an action word (prod17-c:
        # "awaz kami kasa karaycha" routed FRIDAY on kami,
        # while its "?" twin was JARVIS): the speaker asks
        # how, not for the action itself. Only a final
        # how-to form counts, so an imperative after it
        # still routes FRIDAY via the action tail.
        _ordered = re.findall(
            r"[a-z0-9]+|[\u0900-\u097f]+", text_lower)
        # An action verb inside the how-to clause itself is
        # part of the question (prod18-c: "file delete
        # kashi karaychi" routed FRIDAY on delete while the
        # "?" twin was JARVIS); only an imperative in a
        # separate clause beside it ("gana lava, awaz kami
        # kasa karaycha") is a live command.
        _qpos = next(
            (i for i, w in enumerate(_ordered)
             if w in _INDIC_QUESTION_WORDS
             or w in ("ka", "kya", "का", "क्या")), None)
        _beside = False
        if _qpos:
            _prefix = _ordered[:_qpos]
            _seps = [i for i, w in enumerate(_prefix)
                     if w in ("ani", "aur", "and",
                              "आणि", "और")]
            if _seps and any(
                    w in _ACTION_VERBS
                    for w in _prefix[:_seps[0]]):
                _beside = True
            _head = re.split(r"[,;]", text_lower, maxsplit=1)
            if len(_head) > 1 and not (
                    set(re.findall(
                        r"[a-z0-9]+|[\u0900-\u097f]+",
                        _head[0])) & _INDIC_QUESTION_WORDS) \
                    and set(re.findall(
                        r"[a-z0-9]+|[\u0900-\u097f]+",
                        _head[0])) & _ACTION_VERBS:
                _beside = True
        # The how-to tail is a gerundive form, not only
        # karaycha (prod19-c probe: "screenshot kasa
        # ghyaycha" routed FRIDAY on screenshot while its
        # karaycha twin was JARVIS). Marathi -aycha/-ayche/
        # -aychi (Devanagari -ायचा/-ायचे/-ायची) on any verb
        # stem, and Hindi infinitive + hai, are the same
        # question tail; an imperative never ends so.
        def _gerundive(word):
            # Neuter -ायचं / oblique -ायच्या beside
            # -ायचा/-ायचे/-ायची (prod22-c: "गाणं कसं चालू
            # करायचं" routed FRIDAY on चालू).
            return len(word) > 5 and word.endswith(
                ("aycha", "ayche", "aychi", "aychya",
                 "ायचा", "ायचे", "ायची", "ायचं", "ायच्या"))
        # Habitual how-to (prod22-c probe: "message kaise
        # bhejte hain" / "screenshot kaise lete hain" /
        # "download kaise karte hain" routed FRIDAY on the
        # English noun while the infinitive+hai twins were
        # JARVIS): question word + habitual -te/-ti/-ta
        # (Devanagari -ते/-ती/-ता) + hain/हैं is the same
        # how question, with or without a tell-me tail
        # (batao/बताओ/sang/सांग). An imperative after it
        # ("..., abhi bhejo") ends differently and still
        # routes FRIDAY.
        def _habitual(word):
            return len(word) > 3 and word.endswith(
                ("te", "ti", "ta", "ते", "ती", "ता"))
        _habit_tail = (
            len(_ordered) >= 2
            and _ordered[-1] in ("hain", "हैं")
            and _habitual(_ordered[-2])) or (
            len(_ordered) >= 3
            and _ordered[-1] in ("batao", "बताओ",
                                 "sang", "सांग")
            and _ordered[-2] in ("hain", "हैं")
            and _habitual(_ordered[-3]))
        _how_to = bool(words & _INDIC_QUESTION_WORDS) \
            and not _beside and bool(_ordered) and (
            _gerundive(_ordered[-1])
            or _habit_tail
            or (len(_ordered) >= 2
                and _ordered[-1] in ("ahe", "आहे")
                and _gerundive(_ordered[-2]))
            or (len(_ordered) >= 2
                and _ordered[-1] in ("hai", "है")
                and len(_ordered[-2]) > 3
                and _ordered[-2].endswith(("na", "ना"))))
        # Final yes/no particle (prod22-c probe:
        # "screenshot ghetla ka" / "message pathavla ka" /
        # "download hua kya" routed FRIDAY on the English
        # noun while their Devanagari twins were JARVIS):
        # a trailing ka/kya (का/क्या) asks whether it
        # happened, it does not order it. Mid-sentence ka
        # (possessive) and an imperative tail after the
        # question ("kya kar rahe ho, screenshot lo") are
        # untouched: only the final token counts.
        _yes_no_q = bool(_ordered) and not _beside \
            and _ordered[-1] in ("ka", "kya", "का", "क्या")
        if (self._is_question(text_lower)
                or (words & _INDIC_QUESTION_WORDS
                    and not has_action)
                or _how_to or _yes_no_q) \
                and not self._has_action_tail(text_lower):
            return ClassificationResult(
                mode=RequestMode.JARVIS,
                complexity=ComplexityLevel.SIMPLE_QUESTION,
                confidence=0.85,
                reasoning="Detected question pattern",
            )

        # Check for app targets
        has_target = bool(words & _APP_TARGETS)

        # Check for multi-step indicators; Indic conjunctions
        # count only beside an action verb (see _INDIC_MULTI).
        has_multi = any(indicator in text_lower for indicator in _MULTI_STEP_INDICATORS) \
            or (has_action and bool(words & _INDIC_MULTI))

        # Check for complex goal indicators
        has_complex = any(indicator in text_lower for indicator in _COMPLEX_INDICATORS)

        # Determine complexity
        if has_complex:
            return ClassificationResult(
                mode=RequestMode.FRIDAY,
                complexity=ComplexityLevel.COMPLEX_GOAL,
                confidence=0.8,
                reasoning="Complex goal indicators detected",
                detected_intents=self._extract_intents(text_lower, words),
            )

        if has_multi or (has_action and "and" in words):
            return ClassificationResult(
                mode=RequestMode.FRIDAY,
                complexity=ComplexityLevel.MULTI_STEP,
                confidence=0.8,
                reasoning="Multi-step action with connectors",
                detected_intents=self._extract_intents(text_lower, words),
            )

        if has_action and has_target:
            return ClassificationResult(
                mode=RequestMode.FRIDAY,
                complexity=ComplexityLevel.SIMPLE_ACTION,
                confidence=0.85,
                reasoning="Action verb + app target",
                detected_intents=self._extract_intents(text_lower, words),
            )

        if has_action:
            return ClassificationResult(
                mode=RequestMode.FRIDAY,
                complexity=ComplexityLevel.SIMPLE_ACTION,
                confidence=0.7,
                reasoning="Action verb detected",
                detected_intents=self._extract_intents(text_lower, words),
            )

        # Default: JARVIS (conversational)
        return ClassificationResult(
            mode=RequestMode.JARVIS,
            complexity=ComplexityLevel.SIMPLE_QUESTION,
            confidence=0.6,
            reasoning="No action indicators; defaulting to assistant mode",
        )

    def _classify_as_friday(
        self, text_lower: str, words: set, wake_word: str
    ) -> ClassificationResult:
        """Classify with FRIDAY wake word override."""
        has_multi = any(ind in text_lower for ind in _MULTI_STEP_INDICATORS)
        has_complex = any(ind in text_lower for ind in _COMPLEX_INDICATORS)

        if has_complex:
            level = ComplexityLevel.COMPLEX_GOAL
        elif has_multi or "and" in words:
            level = ComplexityLevel.MULTI_STEP
        else:
            level = ComplexityLevel.SIMPLE_ACTION

        return ClassificationResult(
            mode=RequestMode.FRIDAY,
            complexity=level,
            confidence=0.95,
            reasoning="FRIDAY wake word override",
            detected_intents=self._extract_intents(text_lower, words),
            wake_word_override=wake_word,
        )

    def _classify_as_jarvis(
        self, text_lower: str, words: set, wake_word: str
    ) -> ClassificationResult:
        """Classify with JARVIS wake word override."""
        return ClassificationResult(
            mode=RequestMode.JARVIS,
            complexity=ComplexityLevel.SIMPLE_QUESTION,
            confidence=0.95,
            reasoning="JARVIS wake word override",
            wake_word_override=wake_word,
        )

    def _has_action_tail(self, text: str) -> bool:
        segments = re.split(r"[?.!;]+", text)
        for segment in segments[1:]:
            words = re.findall(
                r"[a-z0-9]+|[\u0900-\u097f]+", segment)
            while words and words[0] in (
                    "please", "and", "then", "also",
                    "ani", "aur", "आणि", "और"):
                words.pop(0)
            if words and words[0] in _ACTION_VERBS:
                return True
        return False

    def _is_question(self, text: str) -> bool:
        """Determine if text is a question."""
        for pattern in _QUESTION_PATTERNS:
            if re.search(pattern, text):
                return True
        return False

    def _extract_intents(self, text: str, words: set) -> List[str]:
        """Extract detected action intents."""
        intents = []
        for verb in _ACTION_VERBS:
            if verb in words:
                intents.append(verb)
        return intents[:5]  # Cap at 5
