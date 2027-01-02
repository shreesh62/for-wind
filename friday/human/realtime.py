"""Realtime perceive-decide-act loop for dynamic screens.

General human-level computer capability, not a feature for any
one app: some screens change while you act on them (live
dashboards, auctions, simulations, media timelines, games as a
consequence).  A plan-then-click step is too slow there; a human
watches, predicts where things will be, holds/releases keys,
times clicks, and yields instantly when the user grabs control.

Contract:
- perceive() -> frame dict {t, self, entities, score, done, won,
  controls, cursor}.  Entities carry id/kind/label/x/y/vx/vy/w/h
  from whatever perception produced them (UIA tree, OCR, vision);
  this module never knows which app it is looking at.
- GoalPolicy(goal) decides from the goal text alone: entities
  named in the goal are targets, entities named after avoid/
  dodge are hazards, a marker+zone pair is a timing press.
  No app names, no coordinates, no per-title strategy tables.
- Backend delivers held keys (diffed: press once, release when
  no longer wanted), pointer moves and clicks.  Everything held
  is released on exit, abort, yield, stale frame or exception --
  a stuck key/button is the worst failure this layer can make.
- Foreground only, labelled foreground.  Realtime synthetic
  input in the background lane is refused by the executor; this
  loop yields to the user's own input instead of fighting it.
- Honest result: ok only when the frame itself reports the goal
  reached (won/goal_reached).  Deadline, stale frames and yield
  are failures with reasons, never a fabricated win.
"""
from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

_STOP = frozenset(
    "the a an and or to of in on at when every each all keep "
    "with for from into press click catch collect hit avoid "
    "dodge steer move go get reach win play "
    # Hinglish/Hindi/Marathi function words: grammar, not labels.
    "ko se aur ani aani me mein madhye madhe jab tak ho na "
    "karo kar kara rakho rakha theva thev dabao bacho pakdo "
    "को से और आणि मध्ये जेव्हा जब तक हो ना करो करा ठेवा "
    "दाबा दबाओ बचो पकड़ो पकडा".split())
_HAZARD_WORDS = ("hazard", "danger", "enemy", "obstacle",
                 "spike", "bomb", "trap", "threat")
_AVOID_RE = re.compile(
    r"\b(?:avoid|dodge|escape|stay away from)\b([^.;]*)", re.I)
# SOV avoid order: "<hazard> se bacho" / "<hazard> से बचो" names
# the hazard before the verb, unlike English avoid/dodge.
_AVOID_SOV_RE = re.compile(
    r"([^.;,]*?)(?:^|\s)(?:se\s+bacho|bachke\s+raho|से\s+बचो|"
    r"पासून\s+वाचा|pasun\s+vacha)(?=\s|$|[.;,])", re.I)


def _tokens(text) -> List[str]:
    if not isinstance(text, str):
        return []
    out = []
    # Latin/digit runs and Devanagari runs: combining vowel
    # signs are not \w in Python, so a plain word regex
    # shatters Hindi/Marathi labels into single letters.
    for tok in re.findall(r"[a-z0-9]+|[\u0900-\u097f]+",
                          text.lower()):
        tok = tok.strip("\u0964\u0965")
        if tok in _STOP:
            continue
        if tok.isascii() and len(tok) <= 2:
            continue
        if not tok.isascii() and len(tok) < 2:
            continue
        # Plural fold so a goal naming "stars" matches an
        # entity labelled "star" (and vice versa).
        if tok.isascii() and len(tok) > 3 \
                and tok.endswith("s") \
                and not tok.endswith("ss"):
            tok = tok[:-1]
        out.append(tok)
    return out


# -- Step IR spec -----------------------------------------------------
# A realtime step is target=goal text (what to keep up with, in the
# user's words) and text=JSON spec. One validator owns the spec
# shape for every lane -- deterministic grammar, model planner,
# executor-core Step IR validation and the desktop surface -- so a
# spec one lane emits is never a spec another lane silently
# reinterprets (clamped deadline, coerced expect, ignored unknown
# keys). Unknown keys refuse: a caller asserting approval/evidence
# or a background lane inside the spec is a bypass claim, not data.
SPEC_KEYS = frozenset((
    "deadline_s", "expect", "self_label", "targets", "hazards",
    "timing", "until", "lane"))
MAX_DEADLINE_S = 600.0
MIN_DEADLINE_S = 1.0
DEFAULT_DEADLINE_S = 60.0


def validate_realtime_spec(target, text):
    """(cfg|None, error): strict realtime Step IR spec.

    cfg is normalised with defaults filled; nothing is clamped or
    coerced -- an out-of-bound deadline or a non-text label is a
    refused spec, whoever submitted it. ``lane`` may only ever
    say foreground: realtime synthetic input in the background
    lane is refused by the executor, and a spec asking for it is
    refused here first.
    """
    if not isinstance(target, str) or not target.strip() \
            or len(target) > 500 \
            or not any(c.isalnum() for c in target):
        return None, "realtime target must be goal text " \
            "naming what to keep up with"
    if not isinstance(text, str) or len(text) > 4000:
        return None, "realtime spec must be JSON text"
    if not text.strip():
        raw = {}
    else:
        def _no_dupes(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("duplicate spec key")
                obj[key] = value
            return obj
        try:
            raw = json.loads(text, object_pairs_hook=_no_dupes)
        except ValueError:
            return None, "realtime spec is not valid JSON"
    if not isinstance(raw, dict):
        return None, "realtime spec is not an object"
    unknown = set(raw) - SPEC_KEYS
    if unknown:
        return None, "realtime spec carries unknown keys: " \
            + ", ".join(sorted(str(k) for k in unknown)[:5])
    lane = raw.get("lane", "foreground")
    if lane != "foreground":
        return None, "realtime is foreground only; " \
            "background realtime is refused"
    deadline = raw.get("deadline_s", DEFAULT_DEADLINE_S)
    if isinstance(deadline, bool) \
            or not isinstance(deadline, (int, float)) \
            or not math.isfinite(float(deadline)) \
            or not MIN_DEADLINE_S <= float(deadline) \
            <= MAX_DEADLINE_S:
        return None, "realtime deadline_s must be a number " \
            f"from {MIN_DEADLINE_S:g} to {MAX_DEADLINE_S:g}"
    cfg = {"deadline_s": float(deadline), "lane": "foreground"}
    for name, cap in (("expect", 200), ("self_label", 120),
                      ("until", 200)):
        value = raw.get(name, "")
        if not isinstance(value, str) or len(value) > cap:
            return None, f"realtime {name} must be text"
        cfg[name] = " ".join(value.split())
    for name in ("targets", "hazards"):
        value = raw.get(name, [])
        if not isinstance(value, list) or len(value) > 8 or any(
                not isinstance(v, str) or not v.strip()
                or len(v) > 80 for v in value):
            return None, f"realtime {name} must be a list of " \
                "short label phrases from the goal"
        seen = []
        for item in value:
            cleaned = " ".join(item.split())
            if cleaned.lower() not in [s.lower() for s in seen]:
                seen.append(cleaned)
        cfg[name] = seen
    timing = raw.get("timing")
    if timing is None:
        cfg["timing"] = None
    else:
        if not isinstance(timing, dict) \
                or set(timing) - {"marker", "zone", "key"}:
            return None, "realtime timing must name marker/zone"
        marker = timing.get("marker", "")
        zone = timing.get("zone", "")
        key = timing.get("key", "")
        if not isinstance(marker, str) or not marker.strip() \
                or len(marker) > 80 \
                or not isinstance(zone, str) \
                or not zone.strip() or len(zone) > 80 \
                or not isinstance(key, str) or len(key) > 32 \
                or (key and not re.fullmatch(
                    r"[a-z0-9+_ -]+", key.strip().lower())):
            return None, "realtime timing needs a marker and " \
                "a zone from the goal"
        cfg["timing"] = {
            "marker": " ".join(marker.split()),
            "zone": " ".join(zone.split()),
            "key": key.strip().lower()}
    return cfg, ""


def build_realtime_spec(*, deadline_s=DEFAULT_DEADLINE_S,
                        expect="", self_label="", targets=(),
                        hazards=(), timing=None, until=""):
    """Canonical spec JSON for a realtime step, or "" if the
    fields do not validate (the caller then declines honestly
    instead of emitting a step another lane would refuse)."""
    raw = {"deadline_s": deadline_s, "lane": "foreground",
           "targets": list(targets), "hazards": list(hazards)}
    if expect:
        raw["expect"] = expect
    if self_label:
        raw["self_label"] = self_label
    if timing:
        raw["timing"] = timing
    if until:
        raw["until"] = until
    cfg, err = validate_realtime_spec("realtime goal",
                                      json.dumps(raw))
    if err:
        return ""
    return json.dumps(cfg, ensure_ascii=False, sort_keys=True)


def _finite(v, default=0.0):
    return float(v) if isinstance(v, (int, float)) \
        and not isinstance(v, bool) and math.isfinite(float(v)) \
        else default


# Perception is untrusted-shaped: a velocity/size claim orders
# of magnitude past any screen must not fling the pointer or
# inflate a click radius into "always inside".  Bounds are
# generous (fast motion, large windows) but finite.
_MAX_VELOCITY = 20000.0
_MAX_SIZE = 20000.0


def _bounded(v, default=0.0, limit=_MAX_VELOCITY):
    return max(-limit, min(limit, _finite(v, default)))


def _size(v, default=10.0):
    return max(0.0, min(_MAX_SIZE, _finite(v, default)))


def _typed_number(value, name):
    """Finite numeric or a typed refusal (never a bare
    comparison/float() crash, never a silent default for a
    corrupt rate the caller actually supplied)."""
    if isinstance(value, bool) or not isinstance(
            value, (int, float)):
        raise TypeError(f"{name} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, ValueError):
        raise ValueError(f"{name} must be a finite number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


@dataclass(frozen=True)
class Intent:
    keys: FrozenSet[str] = frozenset()
    mouse: Optional[Tuple[float, float]] = None
    click: bool = False
    button: str = "left"


class GoalPolicy:
    """Goal-text policy over perceived entities.

    Strategy, generally: pick the target with the shortest
    predicted intercept that does not cross a hazard; steer the
    controlled body (self) toward the intercept point with held
    direction keys, dodging hazards on a collision course; with
    no body, move the pointer to the intercept and click only
    when the predicted position is inside the click radius
    (timing, not spraying); a marker crossing a zone is a timed
    action-key press, predicted one frame ahead so latency does
    not turn a hit into a miss.
    """

    def __init__(self, goal: str, *, frame_dt: float = 1 / 30,
                 targets=None, hazards=None, timing=None):
        self.goal = goal if isinstance(goal, str) else ""
        avoid_text = " ".join(_AVOID_RE.findall(self.goal))
        # SOV capture is the clause before "se bacho"; the
        # hazard is its trailing noun phrase, not the whole
        # clause (which may name the target first).
        for clause in _AVOID_SOV_RE.findall(self.goal):
            avoid_text += " " + " ".join(
                _tokens(clause)[-3:])
        self.avoid_tokens = set(_tokens(avoid_text))
        self.target_tokens = set(_tokens(self.goal)) \
            - self.avoid_tokens
        # Spec labels (derived from the command by the planner
        # grammar/model, never hardcoded here) are authoritative
        # when present: they survive word orders and languages
        # the goal-text heuristics above cannot parse.
        # A spec hazard list that tokenises to nothing
        # (["the"], [123], ["!!"]) names no hazard: it must
        # not disable the generic hazard words or the
        # goal-text avoid clause and steer into a bomb.
        _spec_tokens = set()
        if isinstance(hazards, (list, tuple)):
            for phrase in hazards:
                _spec_tokens.update(_tokens(phrase))
        self._spec_hazards = bool(_spec_tokens)
        if self._spec_hazards:
            self.avoid_tokens = _spec_tokens
        if isinstance(targets, (list, tuple)) and targets:
            self.target_tokens = set()
            for phrase in targets:
                self.target_tokens.update(_tokens(phrase))
            self.target_tokens -= self.avoid_tokens
        self.timing = timing if isinstance(timing, dict) \
            and timing.get("marker") and timing.get("zone") \
            else None
        frame_dt = _typed_number(frame_dt, "frame_dt")
        if not 0 < frame_dt <= 1:
            raise ValueError("frame_dt must be in (0, 1] seconds")
        self.frame_dt = frame_dt
        self._press_cooldown = 0.0
        self._click_cooldown = 0.0
        self._last_click_t = None

    # -- classification -------------------------------------------------
    def _matches(self, ent, tokens) -> bool:
        words = set(_tokens(
            f"{ent.get('kind', '')} {ent.get('label', '')}"))
        return bool(words & tokens)

    def _is_hazard(self, ent) -> bool:
        words = set(_tokens(
            f"{ent.get('kind', '')} {ent.get('label', '')}"))
        if bool(words & self.avoid_tokens):
            return True
        # Generic hazard class words only when the command did
        # not name its hazards: a spec that says catch the
        # falling bombs must not dodge its own targets.
        return not self._spec_hazards and any(
            w in words for w in _HAZARD_WORDS)

    def _is_target(self, ent) -> bool:
        if self._is_hazard(ent):
            return False
        # No target tokens = the goal named nothing to act on;
        # every entity is not a target by default.
        return bool(self.target_tokens) and self._matches(
            ent, self.target_tokens)

    # -- decision -------------------------------------------------------
    def decide(self, frame: dict) -> Intent:
        if not isinstance(frame, dict):
            return Intent()
        entities = [e for e in frame.get("entities") or []
                    if isinstance(e, dict)
                    and abs(_finite(e.get("x"), 1e18)) < 1e12
                    and abs(_finite(e.get("y"), 1e18)) < 1e12]
        controls = frame.get("controls") \
            if isinstance(frame.get("controls"), dict) else {}
        self._press_cooldown = max(
            0.0, self._press_cooldown - self.frame_dt)
        self._click_cooldown = max(
            0.0, self._click_cooldown - self.frame_dt)

        # Timing press: a moving marker and a static zone.
        # Labels come from the spec when the planner derived
        # them from the command ("needle" in the "green band");
        # the literal marker/zone words are only the fallback
        # for a goal that named them that way.
        if self.timing:
            marker_tokens = set(_tokens(self.timing["marker"]))
            zone_tokens = set(_tokens(self.timing["zone"]))
            marker = next((e for e in entities
                           if self._matches(e, marker_tokens)),
                          None)
            zone = next((e for e in entities
                         if e is not marker
                         and self._matches(e, zone_tokens)), None)
        else:
            marker = next((e for e in entities
                           if "marker" in _tokens(
                               f"{e.get('kind', '')} "
                               f"{e.get('label', '')}")), None)
            zone = next((e for e in entities
                         if "zone" in _tokens(
                             f"{e.get('kind', '')} "
                             f"{e.get('label', '')}")), None)
        if marker is not None and zone is not None:
            # Predict where the marker will be when the press
            # lands (one frame of latency), press only inside.
            px = _finite(marker.get("x")) \
                + _bounded(marker.get("vx")) * self.frame_dt
            py = _finite(marker.get("y")) \
                + _bounded(marker.get("vy")) * self.frame_dt
            zw = max(1.0, _size(zone.get("w"))) / 2
            zh = max(1.0, _size(zone.get("h"))) / 2
            # Aim at the zone centre, not its edge: pressing at
            # first entry spends the cooldown before the marker
            # is actually in the zone when the press lands.
            _cx = min(zw, abs(_bounded(marker.get("vx")))
                      * self.frame_dt + 0.5)
            _cy = min(zh, abs(_bounded(marker.get("vy")))
                      * self.frame_dt + 0.5)
            if abs(px - _finite(zone.get("x"))) <= _cx \
                    and abs(py - _finite(zone.get("y"))) <= _cy \
                    and self._press_cooldown <= 0:
                key = (self.timing or {}).get("key") \
                    or controls.get("action") or "space"
                if isinstance(key, str) and key.strip():
                    # Only a delivered press spends the
                    # cooldown; an unusable key claim must
                    # not swallow the timing window.
                    self._press_cooldown = 0.4
                    return Intent(keys=frozenset({key.strip()}))
            return Intent()

        if not self.target_tokens:
            return Intent()
        targets = [e for e in entities if self._is_target(e)]
        hazards = [e for e in entities if self._is_hazard(e)]
        body = frame.get("self") \
            if isinstance(frame.get("self"), dict) else None

        if body is not None:
            return self._steer(body, targets, hazards, controls)
        return self._point(frame, targets, hazards)

    def _intercept_x(self, body, ent) -> Tuple[float, float]:
        """(x where ent crosses body's row, seconds until then)."""
        vy = _bounded(ent.get("vy"))
        dy = _finite(body.get("y")) - _finite(ent.get("y"))
        if vy > 1 and dy > 0:
            t = dy / vy
        elif vy < -1 and dy < 0:
            t = dy / vy
        else:
            t = 0.0
        # A far-future intercept is not a steering target now;
        # bounding t also bounds the predicted x.
        t = max(0.0, min(10.0, t))
        return _finite(ent.get("x")) + _bounded(
            ent.get("vx")) * t, t

    def _steer(self, body, targets, hazards, controls) -> Intent:
        bx, by = _finite(body.get("x")), _finite(body.get("y"))
        bw = max(4.0, _size(body.get("w")))
        # Dodge first: a hazard arriving at the body row soon
        # and aligned with the body overrides chasing a target.
        dodge_to = None
        for hz in hazards:
            hx, t = self._intercept_x(body, hz)
            if 0 <= t <= 1.2 and abs(hx - bx) <= bw * 0.75:
                dodge_to = hx + (bw if hx <= bx else -bw)
                break
        if dodge_to is not None:
            want = dodge_to
        elif targets:
            # Soonest intercept first; a target whose intercept
            # point sits on a hazard arriving at the same time
            # is skipped for the next one.
            ranked = []
            for ent in targets:
                ix, t = self._intercept_x(body, ent)
                if t < 0:
                    continue
                blocked = any(
                    abs(self._intercept_x(body, hz)[0] - ix)
                    <= bw * 0.75
                    and abs(self._intercept_x(body, hz)[1] - t)
                    <= 0.35
                    for hz in hazards)
                ranked.append((blocked, t, ix))
            if not ranked:
                return Intent()
            ranked.sort(key=lambda r: (r[0], r[1]))
            want = ranked[0][2]
        else:
            return Intent()
        dead = max(1.5, bw * 0.08)
        if abs(want - bx) <= dead:
            return Intent()
        left = controls.get("left") or "left"
        right = controls.get("right") or "right"
        up = controls.get("up") or "up"
        down = controls.get("down") or "down"
        keys = set()
        if want < bx - dead:
            keys.add(left if isinstance(left, str) else "left")
        elif want > bx + dead:
            keys.add(right if isinstance(right, str) else "right")
        # Vertical chase only when the target is not falling to
        # the body row (free-moving body, e.g. a cursor avatar).
        if targets and dodge_to is None:
            ty = _finite(targets[0].get("y"))
            if abs(_bounded(targets[0].get("vy"))) <= 1 \
                    and abs(ty - by) > dead * 2:
                keys.add(up if ty < by else down)
        return Intent(keys=frozenset(
            k for k in keys if isinstance(k, str) and k.strip()))

    def _point(self, frame, targets, hazards) -> Intent:
        if not targets:
            return Intent()
        cursor = frame.get("cursor")
        cx, cy = (cursor if isinstance(cursor, (list, tuple))
                  and len(cursor) == 2 else (0.0, 0.0))
        cx, cy = _finite(cx), _finite(cy)
        # Nearest predicted intercept: lead the target by the
        # pointer's travel time so the click lands where it
        # will be, not where it was.
        # A hazard sitting on the intercept blocks the click
        # (the pointer would land on the hazard, not the
        # target): prefer the nearest unblocked target; if
        # every target is blocked, move but never click.
        def _blocked(px, py):
            for hz in hazards:
                hx = _finite(hz.get("x")) + _bounded(
                    hz.get("vx")) * self.frame_dt
                hy = _finite(hz.get("y")) + _bounded(
                    hz.get("vy")) * self.frame_dt
                hr = max(3.0, _size(hz.get("w")) / 2)
                if math.hypot(px - hx, py - hy) <= hr:
                    return True
            return False

        best = None
        for ent in targets:
            ex, ey = _finite(ent.get("x")), _finite(ent.get("y"))
            dist = math.hypot(ex - cx, ey - cy)
            lead = min(0.5, dist / 400.0) + self.frame_dt
            px = ex + _bounded(ent.get("vx")) * lead
            py = ey + _bounded(ent.get("vy")) * lead
            cand = (_blocked(px, py), dist, px, py, ent)
            if best is None or cand[:2] < best[:2]:
                best = cand
        _is_blocked, _dist, px, py, ent = best
        radius = max(3.0, _size(ent.get("w")) / 2)
        # Click timing: only when the pointer, once moved to the
        # intercept, will be inside the target next frame.
        nx = _finite(ent.get("x")) \
            + _bounded(ent.get("vx")) * self.frame_dt
        ny = _finite(ent.get("y")) \
            + _bounded(ent.get("vy")) * self.frame_dt
        click = not _is_blocked and \
            math.hypot(nx - px, ny - py) <= radius
        if click:
            # No spray: a click needs both the cooldown elapsed
            # and a frame that advanced since the last click.
            # Repeated decide() on one frozen frame (or a burst
            # of frames inside the cooldown) moves the pointer
            # only.
            ft = frame.get("t")
            ft = float(ft) if isinstance(ft, (int, float)) \
                and not isinstance(ft, bool) \
                and math.isfinite(float(ft)) else None
            if self._click_cooldown > 0 or (
                    ft is not None
                    and self._last_click_t is not None
                    and ft <= self._last_click_t):
                click = False
            else:
                self._click_cooldown = 0.25
                if ft is not None:
                    self._last_click_t = ft
        return Intent(mouse=(px, py), click=click)


class RecordingBackend:
    """In-memory backend: proof/simulation delivery."""

    def __init__(self, *, held_sink=None, on_move=None,
                 on_click=None, on_key_down=None):
        self.held_keys = set()
        self.buttons_held = set()
        self.events = []
        self._held_sink = held_sink
        self._on_move = on_move
        self._on_click = on_click
        self._on_key_down = on_key_down

    def key_down(self, key):
        self.held_keys.add(key)
        if self._held_sink is not None:
            self._held_sink.add(key)
        self.events.append(("key_down", key))
        if self._on_key_down:
            self._on_key_down(key)

    def key_up(self, key):
        self.held_keys.discard(key)
        if self._held_sink is not None:
            self._held_sink.discard(key)
        self.events.append(("key_up", key))

    def move(self, x, y):
        self.events.append(("move", x, y))
        if self._on_move:
            self._on_move(x, y)

    def button_down(self, button="left"):
        self.buttons_held.add(button)
        self.events.append(("button_down", button))

    def button_up(self, button="left"):
        self.buttons_held.discard(button)
        self.events.append(("button_up", button))
        if self._on_click and self.events:
            moves = [e for e in self.events if e[0] == "move"]
            if moves:
                self._on_click(moves[-1][1], moves[-1][2])


@dataclass
class RealtimeResult:
    ok: bool
    detail: str
    frames: int = 0
    score: float = 0.0
    p95_latency_ms: float = 0.0
    yielded: bool = False
    release_errors: Tuple[str, ...] = ()

    def __post_init__(self):
        # A failed release (possibly-stuck key/button) voids
        # any goal claim, however the result was constructed.
        errors = tuple(e[:300] for e in self.release_errors
                       if isinstance(e, str) and e.strip()) \
            if isinstance(self.release_errors,
                          (list, tuple)) else ()
        self.release_errors = errors
        if errors:
            self.ok = False
            note = "release failed: " + "; ".join(errors)
            if note not in self.detail:
                self.detail = (f"{self.detail}; {note}"
                               if self.detail else note)

    def evidence(self) -> str:
        if self.release_errors:
            note = "release failed: " + "; ".join(
                e for e in self.release_errors
                if isinstance(e, str) and e.strip())
            return ("realtime goal not reached: "
                    + self.detail
                    + ("" if note in self.detail
                       else "; " + note))
        if self.ok:
            return (f"evidence: realtime goal reached "
                    f"frames={self.frames} "
                    f"score={self.score:g} "
                    f"p95_latency_ms={self.p95_latency_ms:.1f}")
        return f"realtime goal not reached: {self.detail}"


class RealtimeLoop:
    """Perceive-decide-act at a bounded frame rate.

    Yields to the user (user_active) and to the kill switch
    between frames; a frame timestamp that stops advancing is a
    stale screen, not a reason to keep pressing keys blind.
    """

    def __init__(self, *, perceive: Callable[[], dict], backend,
                 policy, fps: float = 30, deadline_s: float = 60,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 user_active: Optional[Callable[[], bool]] = None,
                 killed: Optional[Callable[[], bool]] = None,
                 max_frames: int = 100_000,
                 stale_after: int = 90):
        self.perceive = perceive
        self.backend = backend
        self.policy = policy
        fps = _typed_number(fps, "fps")
        if fps <= 0:
            raise ValueError("fps must be a positive finite number")
        self.fps = min(120.0, max(1.0, fps))
        deadline_s = _typed_number(deadline_s, "deadline_s")
        self.deadline_s = min(3600.0, max(0.1, deadline_s))
        self.clock = clock
        self.sleep = sleep
        self.user_active = user_active
        self.killed = killed
        self.max_frames = max(1, int(max_frames))
        self.stale_after = max(3, int(stale_after))
        if hasattr(policy, "frame_dt"):
            _typed_number(policy.frame_dt, "frame_dt")
            policy.frame_dt = 1.0 / self.fps

    def _release_all(self, held, buttons):
        # Release is best-effort per key/button, but a failed
        # release is recorded: a possibly-stuck key must never
        # read as cleanly released.
        from friday.exc_note import exc_note
        self.release_errors = []
        for key in sorted(held):
            try:
                self.backend.key_up(key)
            except Exception as exc:
                self.release_errors.append(
                    f"key {key} release failed: "
                    + exc_note(exc, limit=200))
        for button in sorted(buttons):
            try:
                self.backend.button_up(button)
            except Exception as exc:
                self.release_errors.append(
                    f"button {button} release failed: "
                    + exc_note(exc, limit=200))
        held.clear()
        buttons.clear()

    def run(self) -> RealtimeResult:
        held, buttons = set(), set()
        latencies: List[float] = []
        frames = 0
        score = 0.0
        last_t = None
        stale = 0
        start = self.clock()
        detail = "deadline reached without the goal"
        ok = False
        yielded = False

        def _stop():
            """(detail, yielded) when delivery/claim must
            stop now: deadline, kill, or user takeover.
            Checked at frame top, after perceive (a won
            frame landing after a takeover/deadline is
            not this loop's win, prod28-d), after decide,
            and between delivery steps (a grab during a
            key_down/move must not let the click land)."""
            if self.clock() - start > self.deadline_s:
                return ("deadline reached during a slow "
                        "frame; stale input not delivered",
                        False)
            # A raising kill/takeover check is unknown
            # state, never "clear" (prod29-d): delivery
            # and any win claim stop exactly like a
            # tripped kill / a user grab.
            try:
                if self.killed is not None \
                        and self.killed() is not False:
                    # Only an exact False is clear
                    # (prod30-d): a corrupt
                    # None/0/""/[] kill verdict is
                    # unknown state, never clear,
                    # exactly like a raising check.
                    return ("kill switch tripped", False)
            except Exception as exc:
                return ("kill state unknown ("
                        + type(exc).__name__
                        + "); realtime control "
                        "handed back", False)
            try:
                if self.user_active is not None \
                        and self.user_active() is not False:
                    # Only an exact False is clear
                    # (prod30-d): a corrupt
                    # None/0/""/[] takeover verdict
                    # yields exactly like a grab.
                    return ("yielded to the user's own "
                            "input; realtime control "
                            "handed back", True)
            except Exception as exc:
                return ("yielded: takeover state "
                        "unknown ("
                        + type(exc).__name__
                        + "); realtime control "
                        "handed back", True)
            return None

        try:
            while frames < self.max_frames:
                if self.clock() - start > self.deadline_s:
                    break
                _s = _stop()
                if _s is not None:
                    detail, yielded = _s
                    break
                t0 = time.monotonic()
                frame = self.perceive()
                frames += 1
                if not isinstance(frame, dict):
                    detail = "perception returned no frame"
                    break
                score = _finite(frame.get("score"), score)
                ft = frame.get("t")
                # Missing / non-numeric / non-finite /
                # non-advancing timestamps are all stale: a
                # frame with no trustworthy clock cannot prove
                # the screen is live, so acting on it forever
                # is acting blind.
                _fresh = isinstance(ft, (int, float)) \
                    and not isinstance(ft, bool) \
                    and math.isfinite(float(ft)) \
                    and (last_t is None or ft > last_t)
                if _fresh:
                    stale = 0
                    last_t = float(ft)
                else:
                    stale += 1
                    if stale >= self.stale_after:
                        detail = ("screen stopped changing "
                                  "(stale frame); refusing "
                                  "to act blind")
                        break
                _s = _stop()
                if _s is not None:
                    # Takeover/kill/deadline during a
                    # slow perceive wins over the frame's
                    # own won claim: the user (or nobody)
                    # reached it, not this loop.
                    detail, yielded = _s
                    break
                if _fresh and (
                        frame.get("won") is True or
                        frame.get("goal_reached") is True):
                    # A won claim on a stale/missing-
                    # timestamp frame (prod29-d) proves
                    # nothing about the live screen: it
                    # is judged stale below, never ok.
                    ok = True
                    detail = "goal reached"
                    break
                if frame.get("done") is True:
                    detail = "screen reports done without the goal"
                    break
                intent = self.policy.decide(frame)
                if not isinstance(intent, Intent):
                    intent = Intent()
                # Slow perceive/decide (CPU saturation) must
                # not deliver stale input: kill, takeover and
                # the deadline are re-checked at delivery
                # time, not only at the top of the frame,
                # and between delivery steps (prod28-d): a
                # grab landing during a key_down or move
                # stops the remaining keys/click this frame.
                _s = _stop()
                if _s is not None:
                    detail, yielded = _s
                    break
                # Held-key diffing: press once, release when the
                # policy no longer wants the key held.
                # Releases always land, even after a grab.
                for key in sorted(held - set(intent.keys)):
                    self.backend.key_up(key)
                    held.discard(key)
                _stopped = False
                for key in sorted(set(intent.keys) - held):
                    _s = _stop()
                    if _s is not None:
                        detail, yielded = _s
                        _stopped = True
                        break
                    # Track BEFORE delivery: a press-then-raise
                    # backend may have the key physically down,
                    # and finally-release must still attempt it.
                    held.add(key)
                    self.backend.key_down(key)
                if _stopped:
                    break
                if intent.mouse is not None:
                    _s = _stop()
                    if _s is not None:
                        detail, yielded = _s
                        break
                    self.backend.move(intent.mouse[0],
                                      intent.mouse[1])
                    if intent.click:
                        _s = _stop()
                        if _s is not None:
                            detail, yielded = _s
                            break
                        buttons.add(intent.button)
                        self.backend.button_down(intent.button)
                        self.backend.button_up(intent.button)
                        buttons.discard(intent.button)
                latencies.append(
                    (time.monotonic() - t0) * 1000.0)
                # Pace to the frame budget; a slow frame never
                # queues catch-up bursts of stale input.
                spent = self.clock() - start
                due = frames / self.fps
                if due > spent:
                    self.sleep(min(due - spent, 1.0 / self.fps))
            else:
                detail = "frame budget exhausted"
        except Exception as exc:  # release in finally, report
            from friday.exc_note import exc_note
            detail = "realtime loop failed: " + exc_note(exc)
            ok = False
        finally:
            self._release_all(held, buttons)
        latencies.sort()
        p95 = latencies[min(len(latencies) - 1,
                            int(len(latencies) * 0.95))] \
            if latencies else 0.0
        return RealtimeResult(
            ok=ok, detail=detail, frames=frames, score=score,
            p95_latency_ms=p95, yielded=yielded,
            release_errors=tuple(
                getattr(self, "release_errors", ()) or ()))
