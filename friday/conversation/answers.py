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
from typing import Optional, Tuple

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
        if re.search(r"\b(how (do|can|to)|kaise|kasa|kashi|"
                     r"prepare|study|write|fix|repair|theek kar)\b", low) \
                and not re.search(rf"\b{_WH}\b[^.?!]{{0,30}}\b(?:hai|hain|ahe)\b", low):
            return False
        return True
    if re.search(rf"{_POSSESSIVE_DEV}[^.?!]{{0,40}}(?:{_PERSONAL_NOUNS_DEV})", low):
        if re.search(r"(कैसे|कसे|कशी|तैयारी|दुरुस्त)", low):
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

_DETAIL = re.compile(
    r"\b(detail|detailed|in depth|deep dive|step by step|"
    r"long|essay|full explanation|samjhao detail|detail mein|"
    r"vistaar|vistar|savistar|सविस्तर|विस्तार)\b", re.IGNORECASE)


def wants_detail(text: str) -> bool:
    return bool(_DETAIL.search(text or "")) or len(text or "") > 400


def answer_system_prompt(language: str = "en", *,
                         detail: bool = False,
                         assistant_name: str = "JARVIS") -> str:
    label = _LANGUAGE_LABELS.get(language or "en", "the user's language")
    brevity = (
        "Give a thorough, well-structured answer; short headings or "
        "a list are fine when they help. Still no filler."
        if detail else
        "Two or three short plain sentences, no markdown, no "
        "headings, bullets, tables or citations.")
    return (
        f"You are {assistant_name}, the user's personal assistant. "
        f"The user wrote in {label}. Answer only in {label}, "
        "directly, answering the actual question asked. "
        f"{brevity} Never claim to be another model or company, "
        "and never introduce yourself unless asked who you are. "
        "If the question needs live data (news, weather, prices, "
        "scores) that you cannot check, say so plainly instead of "
        "inventing it, and offer to look it up.")


def build_answer_prompt(text: str, *, language: str = "en",
                        memory_context: str = "",
                        assistant_name: str = "JARVIS"
                        ) -> Tuple[str, str]:
    """(prompt, sensitivity). Personal questions carry memory
    context and stay personal; public questions carry none."""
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
    r"(nemotron|trained by nvidia|developed by nvidia|"
    r"i am an? (ai )?(language )?model (developed|created|trained)|"
    r"मेरा नाम नेमोट्रॉन|नेमोट्रॉन के रूप में प्रशिक्षित|"
    r"as an ai language model)", re.IGNORECASE)


def is_identity_claim(answer: str) -> bool:
    """Model answering as itself instead of JARVIS / the topic.
    Detected generally so the caller can retry once with a
    correction, never by hardcoding the real answer."""
    return bool(_IDENTITY_CLAIM.search(answer or ""))
