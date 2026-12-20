"""Answer-lane prompt + privacy classification (non-voice core).

One place decides (a) whether a question is personal (memory
context attached, personal sensitivity, public-only providers
blocked) or public (free routes allowed, no memory attached), and
(b) the exact system prompt a model gets for a spoken/typed
answer: identity, detected language AND script, brevity unless
detail was asked for, no live-data pretence.

Nothing here hardcodes an answer to any question. The model still
answers; this only stops routing/prompting from making a capable
model look broken (markdown essays, wrong script, identity
blurbs, personal false-positives blocking every free route).
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

# Generic how-to with a possessive is public ("how do I prepare
# for my exam", "मुझे एक चुटकुला सुनाओ"). Personal needs a
# stored-fact / relationship reference, not a pronoun alone.
_PERSONAL_NOUNS = (
    r"girlfriend|boyfriend|mom|mumma|mummy|mother|father|family|"
    r"password|address|phone|whatsapp|instagram|deadline|birthday|"
    r"anniversary|favourite|favorite|budget|email|inbox|schedule|"
    r"reminder|dost|friend|exam|interview|flight|booking|"
    r"appointment|meeting|salary|bank|account")
_PERSONAL_NOUNS_DEV = (
    r"परीक्षा|जन्मदिन|पता|फ़ोन|फोन|परिवार|माँ|मम्मी|पिता|दोस्त|"
    r"बजट|ईमेल|परीक्षा|वाढदिवस|पत्ता|कुटुंब|आई|वडील|मित्र")
_POSSESSIVE = r"(?:my|mine|mera|meri|mere|our|majha|majhi|majhe|maza|mazi)"
_POSSESSIVE_DEV = r"(?:मेरा|मेरी|मेरे|माझा|माझी|माझे|आमचा|आमची)"
_WH = r"(?:what|when|where|who|kab|kya|kaun|kitna|kitni|kevha|kay|kon|kiti)"
_WH_DEV = r"(?:कब|क्या|कौन|कहाँ|कहां|कितना|केव्हा|काय|कोण|किती)"


def is_personal_question(text: str) -> bool:
    """True only for stored-fact / relationship questions.

    Quoted content (translate: "...") never marks a question
    personal. A bare pronoun ("mujhe joke sunao", "मुझे चुटकुला
    सुनाओ", "mala joke sang") is a request form, not personal
    data, and must stay public so free routes can answer it.
    """
    low = re.sub(r"'[^']*'|\"[^\"]*\"", " ", (text or "").lower())
    # Possessive + personal noun, either script.
    if re.search(rf"\b{_POSSESSIVE}\b[^.?!]{{0,40}}\b(?:{_PERSONAL_NOUNS})\b", low):
        # ...unless it is a generic how-to ("how do I prepare for
        # my exam", "my cycle chain kaise theek karun" style repair
        # how-tos are public knowledge, not stored facts).
        if re.search(r"\b(how (do|can|to)|kaise|kese|kasa|kashi|"
                     r"kya karu|kya karun|kay karu|prepare|study|"
                     r"write|fix|repair|theek kar|slow)\b", low) \
                and not re.search(rf"\b{_WH}\b[^.?!]{{0,30}}\b(?:hai|hain|ahe)\b", low):
            return False
        return True
    if re.search(rf"{_POSSESSIVE_DEV}[^.?!]{{0,40}}(?:{_PERSONAL_NOUNS_DEV})", low):
        if re.search(r"(कैसे|कसे|कशी|कसा|तैयारी|दुरुस्त|"
                     r"क्या करूँ|क्या करूं|काय करू|धीमा|मंद)", low):
            return False
        return True
    # Possessive + wh-question about a stored fact: "mera exam kab
    # hai", "what is my deadline", "माझी परीक्षा केव्हा आहे".
    if re.search(rf"\b{_POSSESSIVE}\b", low) and \
            re.search(rf"\b{_WH}\b", low) and \
            re.search(r"\b(hai|hain|is|are|was|ahe|aahe)\b", low):
        return True
    if re.search(_POSSESSIVE_DEV, low) and re.search(_WH_DEV, low):
        return True
    # Stored-fact nouns in a wh-question without possessive.
    if re.search(r"\b(deadline|birthday|anniversary)\b", low) and \
            re.search(r"\b(what|when|kab|kya hai)\b", low):
        return True
    if re.search(r"\b(girlfriend|boyfriend|mumma)\b", low):
        return True
    # Follow-up context injected by the engine carries its own
    # marker; personal-ness was decided on the original turn and
    # is encoded there, never re-guessed from the combined text.
    if "[personal context]" in low:
        return True
    return False


_LANGUAGE_LABELS = {
    "en": "English",
    "hinglish": "Hinglish (Hindi in Roman script)",
    "hi-devanagari": "Hindi in Devanagari script",
    "mr-devanagari": "Marathi in Devanagari script",
    "mr-roman": "Marathi in Roman script",
    "hi-roman": "Hindi in Roman script",
}

# The directive repeated IN the target language/script. Small
# free models follow an English-only instruction to "answer in
# Marathi" by garbling Marathi or answering as themselves; an
# anchor sentence in the target register is what actually holds
# language, script and simple everyday vocabulary. These are
# instructions, never answers to any question.
_LANGUAGE_ANCHORS = {
    "en": "Answer in simple, everyday English.",
    "hinglish": (
        "Jawab sirf Hinglish mein do, Roman script mein. Asaan, "
        "roz ki boli wali Hindi bolo. Devanagari bilkul mat use "
        "karo. Mushkil ya bane hue shabd mat use karo; jo shabd "
        "pakka nahi pata, uski jagah asaan shabd ya English ka "
        "technical shabd use karo."),
    "hi-devanagari": (
        "जवाब सिर्फ़ हिंदी में दो, देवनागरी लिपि में। आसान, रोज़ "
        "की बोली वाली हिंदी बोलो। कठिन या बने हुए शब्द मत "
        "इस्तेमाल करो; जो शब्द पक्का नहीं पता, उसकी जगह आसान "
        "शब्द या अंग्रेज़ी का तकनीकी शब्द इस्तेमाल करो।"),
    "mr-devanagari": (
        "उत्तर फक्त मराठीत दे, देवनागरी लिपीत. सोपी, रोजची "
        "मराठी वापर. अवघड किंवा बनवलेले शब्द वापरू नकोस; जो "
        "शब्द नक्की माहित नाही, त्याऐवजी सोपा शब्द किंवा "
        "इंग्रजी तांत्रिक शब्द वापर."),
    "mr-roman": (
        "Uttar fakt Roman Marathi madhe de. Sopi, rojchi "
        "Marathi vapr. Devanagari ajibaat vapru nako. Avghad "
        "kinva banavlele shabd vapru nako; jo shabd nakki mahit "
        "nahi, tyaivaji sopa shabd kinva English technical "
        "shabd vapr."),
    "hi-roman": (
        "Jawab sirf Roman Hindi mein do. Asaan, roz ki Hindi "
        "bolo. Devanagari mat use karo."),
}

_DETAIL = re.compile(
    r"\b(detail|detailed|in depth|deep dive|step by step|"
    r"long|essay|full explanation|samjhao detail|detail mein|"
    r"detail madhe|vistaar|vistar|savistar|"
    r"सविस्तर|विस्तार)\b",
    re.IGNORECASE)


def wants_detail(text: str) -> bool:
    return bool(_DETAIL.search(text or "")) or len(text or "") > 400


def answer_language_for(text: str, *, prev=None) -> str:
    """Language/script for this answer.

    Explicit request > the follow-up's own language > inherited
    previous language for a bare follow-up ("mag?", "aur?",
    "more?") that carries no language frame of its own.
    ``prev`` is (question, answer) or None.
    """
    from friday.conversation.parser import (
        detect_language, explicit_language_request, language_scores)
    explicit = explicit_language_request(text or "")
    if explicit:
        return explicit
    lang = detect_language(text or "")
    if prev:
        scores = language_scores(text or "")
        families = ("hinglish", "mr-roman", "hi-devanagari",
                    "mr-devanagari")
        own = max(scores[f] for f in families)
        words = re.findall(r"[a-z\u0900-\u097f]+",
                           (text or "").lower())
        if len(words) <= 3 and own == 0:
            # Language-neutral bare follow-up ("more?") inherits.
            return detect_language(prev[0])
        if len(words) <= 3 and own < 2:
            # One weak frame word ("aur?", "ani?") still names
            # its language; detection threshold is for sentences.
            return max(families, key=lambda f: scores[f])
    return lang


def answer_system_prompt(language: str = "en", *,
                         detail: bool = False,
                         assistant_name: str = "JARVIS") -> str:
    label = _LANGUAGE_LABELS.get(language or "en",
                                 "the user's language")
    anchor = _LANGUAGE_ANCHORS.get(language or "en", "")
    brevity = (
        "Give a thorough, well-structured answer; short headings "
        "or a list are fine when they help. Still no filler."
        if detail else
        "At most three short plain sentences. No markdown, no "
        "headings, bullets, tables or citations.")
    return (
        f"You are {assistant_name}, the user's personal "
        f"assistant. Answer only in {label}. {anchor} "
        "Answer the actual question directly in the first "
        "sentence; do not repeat the question, do not introduce "
        "yourself unless asked who you are, and never claim to "
        "be another model or company. Use simple everyday words; "
        "an English technical term is fine when it is the normal "
        "word, explained simply. Never invent words. "
        f"{brevity} "
        "For general advice or how-to questions, just give the "
        "advice; do not say you cannot access the user's things. "
        "If the question needs live data (news, weather, "
        "prices, scores) that you cannot check, say so plainly "
        "instead of inventing it, and offer to look it up. If "
        "the question is ambiguous, give the most likely useful "
        "answer and note briefly what it depends on.")


def build_answer_messages(text: str, *, prev=None,
                          memory_context: str = "",
                          assistant_name: str = "JARVIS",
                          correction: str = "",
                          previous_answer: str = ""
                          ) -> Tuple[List[dict], str, str]:
    """(messages, sensitivity, language).

    System prompt is a real system message, not concatenated
    into the user turn: small models treat embedded instructions
    as part of the question and drift. Follow-up context is
    structured turns, so language detection runs on the
    follow-up itself, never on an English instruction blob.
    """
    language = answer_language_for(text, prev=prev)
    personal = is_personal_question(text) or bool(
        prev and is_personal_question(prev[0]))
    system = answer_system_prompt(
        language, detail=wants_detail(text),
        assistant_name=assistant_name)
    messages = [{"role": "system", "content": system}]
    if prev:
        messages.append({"role": "user", "content": prev[0]})
        messages.append({"role": "assistant",
                         "content": prev[1]})
    user = text
    if personal and memory_context:
        user = f"Memory:\n{memory_context}\n\nUser: {text}"
    messages.append({"role": "user", "content": user})
    if correction and previous_answer:
        messages.append({"role": "assistant",
                         "content": previous_answer})
        messages.append({"role": "user", "content": correction})
    return messages, ("personal" if personal else "public"), language


def build_answer_prompt(text: str, *, language: str = "en",
                        memory_context: str = "",
                        assistant_name: str = "JARVIS"
                        ) -> Tuple[str, str]:
    """Legacy (prompt, sensitivity) shape for older callers."""
    system = answer_system_prompt(
        language, detail=wants_detail(text),
        assistant_name=assistant_name)
    if is_personal_question(text):
        prompt = system + "\n\n" + (
            f"Memory:\n{memory_context}\n\nUser: {text}"
            if memory_context else f"User: {text}")
        return prompt, "personal"
    return system + f"\n\nUser: {text}", "public"


_IDENTITY_CLAIM = re.compile(
    r"(nemotron|नेमोट्रॉन|नेव्हाटन|नेमोट्रान|"
    r"(trained|developed|created|built) by (nvidia|meta|google|"
    r"openai)|nvidia (ke|के) (researchers|शोधकर्ताओं)|"
    r"(एनवीडिया|एनवीआईडीआईए|नव्हिडिया)[^।.]{0,40}"
    r"(प्रशिक्षित|बनाया|विकसित|trained)|"
    r"i am an? (ai )?(language )?model\b|"
    r"as an ai( language model)?\b|"
    r"(मैं|मी|मेरा नाम|माझे नाव)[^।.]{0,30}"
    r"(भाषा मॉडल|लैंग्वेज मॉडल|language model)|"
    r"एक भाषा मॉडल (हूँ|हूं|आहे|के रूप में))",
    re.IGNORECASE)


def is_identity_claim(answer: str) -> bool:
    """Model answering as itself instead of JARVIS / the topic,
    in any supported language/script (Marathi answers claiming
    to be Nemotron were the common live failure). Detected
    generally so the caller can retry once with a correction,
    never by hardcoding the real answer. Merely mentioning a
    company in a topical answer is not a claim."""
    return bool(_IDENTITY_CLAIM.search(answer or ""))


# ------------------------------------------------------------------
# Quality gate: general checks, no question-specific content.
_REFUSAL_LANGUAGE = re.compile(
    r"(cannot understand this language|can't understand this "
    r"language|please (answer|ask|write) in english|"
    r"i understand (marathi|hindi)\.? how can i help)",
    re.IGNORECASE)
_FOREIGN_SCRIPT = re.compile(
    r"[\u0400-\u04FF\u4E00-\u9FFF\u3040-\u30FF"
    r"\uAC00-\uD7AF\uFFFD]")
_MARKDOWN = re.compile(r"(?m)^\s*(#{1,6}\s|[-*]\s|\d+[.)]\s)"
                       r"|\*\*")


def check_answer_quality(answer: str, language: str, *,
                         detail: bool = False) -> List[str]:
    """Problem labels for one answer; [] means ship it.

    Catches the measured live failures: identity claims, wrong
    script, wrong language (Hindi for Marathi and vice versa),
    refusal-to-understand, foreign-script/replacement garble,
    repetition loops, markdown essays for a spoken answer, and
    truncation. Language mismatch only fires when the other
    language's marker score clearly dominates, so normal
    code-switching and English technical terms pass.
    """
    text = (answer or "").strip()
    if not text:
        return ["empty"]
    problems = []
    if is_identity_claim(text):
        problems.append("identity_claim")
    if _REFUSAL_LANGUAGE.search(text):
        problems.append("refusal_language")
    if _FOREIGN_SCRIPT.search(text):
        problems.append("foreign_script")
    dev = len(re.findall(r"[\u0900-\u097F]", text))
    lat = len(re.findall(r"[A-Za-z]", text))
    want_dev = language.endswith("devanagari")
    if want_dev and dev < max(4, lat):
        problems.append("wrong_script")
    if not want_dev and language != "en" and dev > 8 and \
            dev > lat * 0.3:
        problems.append("wrong_script")
    if language == "en" and dev > 8:
        problems.append("wrong_script")
    from friday.conversation.parser import language_scores
    scores = language_scores(text)
    family = {"mr-roman": "mr-roman", "mr-devanagari":
              "mr-devanagari", "hinglish": "hinglish",
              "hi-roman": "hinglish",
              "hi-devanagari": "hi-devanagari",
              "en": "en"}.get(language, "en")
    sibling = {"mr-roman": "hinglish", "hinglish": "mr-roman",
               "mr-devanagari": "hi-devanagari",
               "hi-devanagari": "mr-devanagari"}.get(family)
    if sibling and "wrong_script" not in problems:
        if scores[sibling] >= 4 and \
                scores[sibling] > scores[family] + 2:
            problems.append("wrong_language")
    if family == "en" and max(scores["hinglish"],
                              scores["mr-roman"]) >= 6:
        problems.append("wrong_language")
    words = re.findall(r"\S+", text.lower())
    if len(words) >= 12:
        tri = [" ".join(words[i:i + 3])
               for i in range(len(words) - 2)]
        if max((tri.count(x) for x in set(tri)), default=0) >= 3:
            problems.append("repeat_loop")
    if not detail:
        if _MARKDOWN.search(text):
            problems.append("markdown")
        if len(text) > 650:
            problems.append("too_long")
    if len(text) > 40 and text[-1] not in ".!?।\"')":
        problems.append("truncated")
    return problems


def correction_instruction(problems: List[str],
                           language: str) -> str:
    """One corrective user turn for the retry. Names the failure
    generally and restates the target-language anchor."""
    label = _LANGUAGE_LABELS.get(language, "the user's language")
    anchor = _LANGUAGE_ANCHORS.get(language, "")
    reasons = {
        "identity_claim": "you introduced yourself as another "
                          "model instead of answering",
        "refusal_language": "you refused the language instead "
                            "of answering",
        "wrong_script": "you used the wrong script",
        "wrong_language": "you answered in the wrong language",
        "foreign_script": "your answer contained garbled "
                          "characters",
        "repeat_loop": "your answer repeated itself",
        "markdown": "your answer used markdown formatting",
        "too_long": "your answer was too long",
        "truncated": "your answer was cut off",
        "empty": "you gave no answer",
    }
    why = "; ".join(reasons.get(p, p) for p in problems)
    return (f"That answer was not usable: {why}. Answer my "
            f"question again, only in {label}, in at most three "
            f"short plain sentences with simple everyday words. "
            f"{anchor}")


# ------------------------------------------------------------------
# Devanagari -> Roman transliteration (salvage path): a correct
# Marathi/Hindi answer in the wrong script is converted
# deterministically instead of spending another model call.
# General akshara rules, not word lists.
_DEV_VOWELS = {
    "अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u",
    "ऊ": "oo", "ऋ": "ru", "ए": "e", "ऐ": "ai", "ओ": "o",
    "औ": "au", "ऑ": "o", "ऍ": "e"}
_DEV_MATRAS = {
    "ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo",
    "ृ": "ru", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
    "ॉ": "o", "ॅ": "e"}
_DEV_CONSONANTS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "ng",
    "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "ny",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
    "ष": "sh", "स": "s", "ह": "h", "ळ": "l", "क्ष": "ksh",
    "ज्ञ": "dnya", "फ़": "f", "ज़": "z", "ड़": "d", "ढ़": "dh"}


def transliterate_devanagari_to_roman(text: str) -> str:
    out = []
    chars = list(text or "")
    i = 0
    while i < len(chars):
        ch = chars[i]
        two = "".join(chars[i:i + 2])
        if two in _DEV_CONSONANTS and len(two) == 2:
            base, i = _DEV_CONSONANTS[two], i + 2
        elif ch in _DEV_CONSONANTS:
            base, i = _DEV_CONSONANTS[ch], i + 1
        elif ch in _DEV_VOWELS:
            out.append(_DEV_VOWELS[ch])
            i += 1
            continue
        elif ch == "ं" or ch == "ँ":
            out.append("n")
            i += 1
            continue
        elif ch == "ः":
            out.append("h")
            i += 1
            continue
        elif ch == "्" or ch == "़":
            i += 1
            continue
        else:
            out.append(ch)
            i += 1
            continue
        # Consonant: inherent "a" unless matra/virama follows.
        nxt = chars[i] if i < len(chars) else ""
        if nxt in _DEV_MATRAS:
            out.append(base + _DEV_MATRAS[nxt])
            i += 1
        elif nxt == "्":
            out.append(base)
            i += 1
        elif nxt == "़":
            out.append(base + "a")
            i += 1
        else:
            out.append(base + "a")
    roman = "".join(out)
    # Word-final inherent schwa is not pronounced in Hindi/
    # Marathi ("aakasha" -> "aakash", "rangaa" stays). Drop a
    # final single "a" after a consonant in words of 4+ letters.
    # Verb-ending schwa: vikhurato/banavate -> vikhurto/banavte.
    roman = re.sub(r"([bcdfghjklmnpqrstvwxz])a(to|te|ti|tan|tat)\b",
                   r"\1\2", roman)
    roman = re.sub(r"\b([A-Za-z]{3,})a\b",
                   lambda m: m.group(1)
                   if not m.group(1).endswith("a") else m.group(0),
                   roman)
    return roman


def clean_display_text(answer: str, *, detail: bool = False) -> str:
    """Concise display form: spoken-style answers carry no
    markdown scaffolding. Detail answers keep their structure.
    Spoken form is rendered separately by the voice layer
    (verbalize_for_speech); display text stays readable."""
    text = (answer or "").strip()
    if detail or not text:
        return text
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text)
    text = re.sub(r"(?m)^\s*[-*+]\s+", "", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()
