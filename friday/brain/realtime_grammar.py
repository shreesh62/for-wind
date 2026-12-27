"""Deterministic grammar for continuous dynamic-screen goals.

General capability, not a feature for any one app: some commands
describe keeping up with a screen that changes while you act --
keep X centred, dodge Y, catch/intercept a moving Z, press when
a marker is in a zone, follow a moving target, keep reacting
until a condition. Those compile to ONE realtime Step IR step
whose target is the goal text and whose spec carries the
targets/hazards/timing/duration derived from the command itself
(never hardcoded labels), bounded, foreground, won-only ok.

Fences, in order:
- Static work never becomes realtime: a clause that is not a
  dynamic family (open/type/send/search/...) returns None and
  the ordinary grammar/model owns the goal.
- A dynamic verb with no usable object, a pronoun object, or no
  continuity signal where one is needed is ambiguous: decline
  with needs_model instead of fabricating a realtime step.
- Negated/question/other-task goals return None; prohibitions
  and questions are not instructions to act.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from friday.human.realtime import (
    DEFAULT_DEADLINE_S, MAX_DEADLINE_S, build_realtime_spec)

# Dynamic adjectives: the object itself is moving, in the
# languages the planner grammar already speaks.
_MOVING = (
    r"(?:moving|falling|approaching|incoming|coming|dropping|"
    r"flying|rolling|sliding|hilta|hilti|hilte|girta|girti|"
    r"girte|padta|padti|aata|aati|हिलता|हिलती|हिलते|गिरता|गिरती|"
    r"गिरते|पडणारे|पडणारा|हलणारे|हलणारा|येणारे)")
_CATCH = (r"(?:catch|intercept|collect|grab|pakdo|pakad\w*|"
          r"पकड़ो|पकडा|पकड)")
_DODGE = (r"(?:dodge|avoid|escape|steer\s+clear\s+of|"
          r"stay\s+away\s+from)")
_FOLLOW = (r"(?:follow|track|chase|keep\s+up\s+with|"
           r"keep\s+(?:the\s+)?(?:cursor|pointer|mouse)\s+on)")
_PRESS = r"(?:press|hit|tap|dabao|दबाओ|दाबा)"
_KEEP_CENTRED = (
    r"(?:centred|centered|in\s+the\s+middle|aligned|steady|"
    r"on\s+target|beech\s+me(?:in)?|बीच\s+में|मध्ये|मध्यभागी)")
_PRONOUNS = frozenset((
    "it", "them", "that", "this", "those", "these", "usko",
    "isko", "tyala", "tyanna", "use", "ise", "त्याला", "उसे",
    "इसे", "me", "us", "him", "her"))
# Static contexts: same verbs, ordinary work. A dynamic reading
# of "avoid spam emails" or "keep the heading centred in the
# document" would seize the foreground for a static task.
_STATIC_CONTEXT = re.compile(
    r"\b(?:e-?mails?|spam|inbox|files?|folders?|documents?|"
    r"docs?|pages?|websites?|sites?|routes?|traffic|people|"
    r"crowds?|mistakes?|errors?|headings?|titles?|paragraphs?|"
    r"images?|photos?|bus|train|flight|package|parcel|order|"
    r"instagram|whatsapp|youtube|gmail|messages?|calls?)\b",
    re.I)
_OTHER_TASK = re.compile(
    r"^(?:open|launch|start|type|write|send|search|find|play|"
    r"save|download|install|buy|order|pay|book|call|message|"
    r"email|click|scroll|close|delete|rename|copy|move|"
    r"kholo|khul\w*|ughad\w*|likho|bhejo|dhund\w*|bajao|"
    r"खोलो|उघडा|लिहा|पाठवा|शोधा)\b", re.I)
_NEGATED = re.compile(
    r"\b(?:do\s+not|don't|dont|never|mat\s+(?:karo|karna|kar)|"
    r"karu\s+nako|nako)\b|मत\s+करो|करू\s+नको", re.I)
_QUESTION = re.compile(
    r"^(?:how|what|why|when\s+should|kaise|kyun|kasa|kase|"
    r"कैसे|कसा|कसे)\b", re.I)
_DURATION = re.compile(
    r"\b(?:for\s+)?(\d{1,4})\s*"
    r"(seconds?|secs?|minutes?|mins?|second|minute)\b"
    r"(?:\s+(?:tak|ke\s+liye|sathi|साठी|तक))?", re.I)
_UNTIL = re.compile(
    r"\b(?:until|till|jab\s+tak|jevha\s+paryant|"
    r"जब\s+तक|जेव्हा\s+पर्यंत)\b\s*(.+)$", re.I)
_CLAUSE_SPLIT = re.compile(
    r"\s*(?:,|;|\band\s+then\b|\bthen\b|\band\b|\baur\b|"
    r"\bani\b|\baani\b|\bphir\b|\bmag\b|आणि|और)\s*", re.I)
_TRAILING = re.compile(
    r"\s+(?:please|pls|karo|kar|kara|do|na|yaar|bhai)$", re.I)
_LEADING = re.compile(
    r"^(?:the|a|an|every|all|yeh|ye|woh|wo|ha|hi|हे|हा|ही|यह|वह)\s+",
    re.I)


@dataclass
class RealtimeGoal:
    targets: List[str] = field(default_factory=list)
    hazards: List[str] = field(default_factory=list)
    self_label: str = ""
    timing: Optional[dict] = None
    deadline_s: float = DEFAULT_DEADLINE_S
    expect: str = ""
    until: str = ""
    rationale: str = ""


@dataclass
class AmbiguousRealtime:
    reason: str


def _clean_object(raw: str) -> str:
    text = " ".join(str(raw or "").split()).strip(" .!?")
    # Duration/until tails are modifiers, not part of a label.
    text = _DURATION.sub("", text)
    text = re.sub(r"\b(?:for|tak|sathi|साठी)\s*$", "", text)
    text = _TRAILING.sub("", text.strip())
    text = _LEADING.sub("", text.strip())
    return text.strip(" .!?")


def _object_verdict(obj: str) -> str:
    """ok | ambiguous (dynamic verb, no usable object) |
    static (ordinary-work context; normal grammar owns it)."""
    if _STATIC_CONTEXT.search(obj or ""):
        return "static"
    if not obj or len(obj) > 80:
        return "ambiguous"
    words = obj.lower().split()
    if not words or all(w in _PRONOUNS for w in words):
        return "ambiguous"
    return "ok" if any(c.isalnum() for c in obj) \
        else "ambiguous"



def _has_moving(text: str) -> bool:
    return bool(re.search(r"\b" + _MOVING + r"\b", text, re.I)
                or re.search(_MOVING, text))


def _plural(obj: str) -> bool:
    words = obj.lower().split()
    return bool(words) and words[-1].endswith("s") \
        and len(words[-1]) > 3


def _parse_clause(clause: str, goal: RealtimeGoal,
                  signals: set) -> Optional[str]:
    """One clause -> 'ok' | 'ambiguous' | None (not dynamic)."""
    low = clause.lower().strip()
    if not low:
        return "ok"
    if _OTHER_TASK.search(low):
        return None

    # Timing press: press [key] when <marker> is in <zone>.
    m = re.match(
        r"(?:" + _PRESS + r")\s+"
        r"(?:(space|enter|tab|shift|ctrl|alt|[a-z0-9])\s+)?"
        r"(?:when|jab|जेव्हा|जब)\s+(.+?)\s+"
        r"(?:is\s+)?(?:in|inside|enters?|reaches?|"
        r"me(?:in)?\s+(?:aaye|aaye\s+to|ho)|मध्ये\s+"
        r"(?:आला|आली|असेल)|में\s+(?:आए|हो))\s+"
        r"(?:the\s+)?(.+)$", low)
    if m:
        marker = _clean_object(m.group(2))
        zone = _clean_object(m.group(3))
        verdicts = (_object_verdict(marker),
                    _object_verdict(zone))
        if "static" in verdicts:
            return None
        if "ambiguous" in verdicts:
            return "ambiguous"
        goal.timing = {"marker": marker, "zone": zone,
                       "key": m.group(1) or ""}
        signals.add("timing")
        return "ok"
    # SOV timing: "<marker> <zone> me aaye to space dabao".
    m = re.match(
        r"(.+?)\s+(.+?)\s+(?:me(?:in)?|मध्ये|में)\s+"
        r"(?:aaye|आला|आली|आए)\s+(?:to|तर|तो)\s+"
        r"(?:(space|enter|tab|[a-z0-9])\s+)?"
        r"(?:dabao|दबाओ|दाबा)$", low)
    if m:
        marker = _clean_object(m.group(1))
        zone = _clean_object(m.group(2))
        verdicts = (_object_verdict(marker),
                    _object_verdict(zone))
        if "static" in verdicts:
            return None
        if "ambiguous" in verdicts:
            return "ambiguous"
        goal.timing = {"marker": marker, "zone": zone,
                       "key": m.group(3) or ""}
        signals.add("timing")
        return "ok"
    if re.match(_PRESS + r"\b", low) and re.search(
            r"\b(?:when|jab|zone|band)\b|जेव्हा|जब", low):
        # Press-when phrasing without a marker/zone pair is
        # ambiguous, never a fabricated timing step; a plain
        # static press ("press enter when done") has no zone
        # word and stays ordinary work below.
        if re.search(r"\b(?:zone|band|area|region)\b", low):
            return "ambiguous"
        return None

    # Keep X centred/aligned (self body), EN + SOV orders.
    m = re.match(
        r"keep\s+(?:the\s+)?(.+?)\s+" + _KEEP_CENTRED + r"$",
        low)
    if m is None:
        m = re.match(
            r"(.+?)\s+(?:ko\s+)?" + _KEEP_CENTRED +
            r"\s+(?:rakho|rakha|theva|thev|रखो|ठेवा)$", low)
    if m:
        obj = _clean_object(m.group(1))
        verdict = _object_verdict(obj)
        if verdict == "static":
            return None
        if verdict == "ambiguous":
            return "ambiguous"
        goal.self_label = obj
        signals.add("keep")
        return "ok"

    # Keep reacting/playing/steering/... (continuity itself;
    # needs a target/hazard/self from another clause or an
    # until/duration modifier, judged by the caller).
    if re.fullmatch(
            r"keep\s+(?:reacting|playing|steering|responding|"
            r"going|dodging|catching|moving|it\s+up|up)"
            r"(?:\s+with\s+(?:the\s+)?(.+))?", low):
        m = re.fullmatch(
            r"keep\s+(?:reacting|playing|steering|responding|"
            r"going|dodging|catching|moving|it\s+up|up)"
            r"(?:\s+with\s+(?:the\s+)?(.+))?", low)
        if m and m.group(1):
            obj = _clean_object(m.group(1))
            verdict = _object_verdict(obj)
            if verdict == "static":
                return None
            if verdict == "ambiguous":
                return "ambiguous"
            goal.targets.append(obj)
        signals.add("keep")
        return "ok"

    # Catch/intercept/collect, EN verb-first and SOV verb-last.
    m = re.match(_CATCH + r"\s+(?:the\s+|all\s+(?:the\s+)?)?"
                 r"(.+)$", low)
    if m is None:
        m = re.match(r"(.+?)\s+(?:ko\s+)?" + _CATCH + r"$", low)
        if m and not _has_moving(m.group(1)) \
                and not re.search(
                    r"\b(?:ko|गोले|तारे)\b", low):
            m = None  # bare SOV shape is too weak alone
    if m:
        obj = _clean_object(m.group(1))
        verdict = _object_verdict(obj)
        if verdict == "static":
            return None
        if verdict == "ambiguous":
            return "ambiguous"
        goal.targets.append(obj)
        if _has_moving(clause):
            signals.add("moving")
        if _plural(obj):
            signals.add("plural")
        return "ok"

    # Dodge/avoid, EN verb-first and SOV "<hazard> se bacho".
    m = re.match(_DODGE + r"\s+(?:the\s+|all\s+(?:the\s+)?)?"
                 r"(.+)$", low)
    if m is None:
        m = re.match(
            r"(.+?)\s+(?:se\s+bacho|bachke\s+raho|"
            r"से\s+बचो|पासून\s+वाचा|pasun\s+vacha)$", low)
    if m:
        obj = _clean_object(m.group(1))
        verdict = _object_verdict(obj)
        if verdict == "static":
            return None
        if verdict == "ambiguous":
            return "ambiguous"
        goal.hazards.append(obj)
        signals.add("dodge")
        if _has_moving(clause):
            signals.add("moving")
        if _plural(obj):
            signals.add("plural")
        return "ok"

    # Follow/track a moving target, EN and SOV.
    m = re.match(_FOLLOW + r"\s+(?:the\s+)?(.+)$", low)
    if m is None:
        m = re.match(
            r"(.+?)\s+(?:ka\s+peecha\s+karo|peecha\s+karo|"
            r"cha\s+pathlag\s+kara|pathlag\s+kara|"
            r"चा\s+पाठलाग\s+करा|पाठलाग\s+करा|"
            r"का\s+पीछा\s+करो|पीछा\s+करो)$", low)
    if m:
        obj = _clean_object(m.group(1))
        verdict = _object_verdict(obj)
        if verdict == "static":
            return None
        if verdict == "ambiguous":
            return "ambiguous"
        goal.targets.append(obj)
        signals.add("follow")
        if _has_moving(clause):
            signals.add("moving")
        return "ok"

    return None


def parse_realtime_goal(text: str):
    """RealtimeGoal | AmbiguousRealtime | None for a whole goal.

    None means the ordinary grammar/model owns it (static,
    compound with other work, negated, question). Ambiguous
    means it reads as a dynamic-screen goal but lacks the
    target/hazard/timing/continuity a realtime step needs --
    the caller declines with needs_model, never fabricates.
    """
    if not isinstance(text, str):
        return None
    goal_text = " ".join(text.split()).strip(" .!?")
    if not goal_text or len(goal_text) > 500:
        return None
    if _NEGATED.search(goal_text) or _QUESTION.search(goal_text):
        return None

    goal = RealtimeGoal()
    body = goal_text

    # Until-condition: modifier on the whole goal. Expect text
    # is derived only from an explicit observable (quoted text
    # or a score number the command names); a win phrase alone
    # never invents screen text to claim success on.
    m = _UNTIL.search(body)
    if m:
        goal.until = _clean_object(m.group(1))[:200]
        body = body[:m.start()].strip(" ,")
        quoted = re.search(r"['\"]([^'\"]{2,80})['\"]",
                           m.group(1))
        score = re.search(
            r"\b(?:score|points?)\b[^0-9]{0,20}(\d{1,9})\b",
            m.group(1), re.I)
        if quoted:
            goal.expect = quoted.group(1).strip()
        elif score:
            goal.expect = score.group(1)
    # Duration modifier anywhere in the goal.
    m = _DURATION.search(body)
    if m:
        amount = int(m.group(1))
        seconds = amount * 60 if m.group(2).lower().startswith(
            ("minute", "min")) else amount
        if seconds < 1 or seconds > MAX_DEADLINE_S:
            return AmbiguousRealtime(
                "realtime duration must be bounded from 1 to "
                f"{MAX_DEADLINE_S:g} seconds; not planning an "
                "unbounded dynamic-screen step")
        goal.deadline_s = float(seconds)
        body = _DURATION.sub("", body).strip(" ,")
        body = re.sub(r"\bfor\s*$", "", body).strip(" ,")

    signals = set()
    if goal.until:
        signals.add("until")
    if m:
        signals.add("duration")
    clauses = [c.strip() for c in _CLAUSE_SPLIT.split(body)
               if c and c.strip()]
    if not clauses:
        return AmbiguousRealtime(
            "dynamic-screen goal names no target, hazard or "
            "timing to react to")
    saw_dynamic = False
    for clause in clauses:
        verdict = _parse_clause(clause, goal, signals)
        if verdict is None:
            # One non-dynamic clause makes it compound/static
            # work; the ordinary grammar owns the whole goal.
            return None
        if verdict == "ambiguous":
            return AmbiguousRealtime(
                "dynamic-screen goal is missing the target, "
                "hazard or timing it needs; not fabricating "
                "a realtime step")
        saw_dynamic = True
    if not saw_dynamic:
        return None

    has_object = bool(goal.targets or goal.hazards
                      or goal.self_label or goal.timing)
    if not has_object:
        return AmbiguousRealtime(
            "keep reacting to what? the goal names no target, "
            "hazard, body or timing to react to")
    # Continuity fence: a lone catch/follow with no moving
    # object, duration, until or paired dodge/keep could be a
    # static click; a lone dodge of a singular thing could be
    # route planning. Those are ambiguous, not realtime.
    strong = signals & {"moving", "duration", "until",
                        "timing", "keep"}
    if not strong:
        if "dodge" in signals and "plural" in signals:
            pass  # dodging many incoming things is dynamic
        elif goal.targets and goal.hazards:
            pass  # catch-and-avoid pairing is dynamic
        else:
            return AmbiguousRealtime(
                "goal could be a static task; it names no "
                "moving target, duration or until-condition "
                "for a realtime step")
    goal.rationale = (
        "continuous dynamic-screen goal: one realtime step, "
        "foreground, bounded "
        f"{goal.deadline_s:g}s, ok only on observed "
        "goal-reached evidence")
    return goal


def realtime_step(text: str, goal: RealtimeGoal):
    """RoutineStep for a parsed goal, or None if the spec does
    not validate (caller declines instead of emitting it)."""
    from friday.human.routines import RoutineStep
    spec = build_realtime_spec(
        deadline_s=goal.deadline_s, expect=goal.expect,
        self_label=goal.self_label, targets=goal.targets,
        hazards=goal.hazards, timing=goal.timing,
        until=goal.until)
    if not spec:
        return None
    return RoutineStep(
        "realtime", " ".join(text.split()).strip()[:500],
        text=spec, expect=goal.expect or goal.until)
