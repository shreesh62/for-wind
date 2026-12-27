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

import math
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

_STOP = frozenset(
    "the a an and or to of in on at when every each all keep "
    "with for from into press click catch collect hit avoid "
    "dodge steer move go get reach win play".split())
_HAZARD_WORDS = ("hazard", "danger", "enemy", "obstacle",
                 "spike", "bomb", "trap", "threat")
_AVOID_RE = re.compile(
    r"\b(?:avoid|dodge|escape|stay away from)\b([^.;]*)", re.I)


def _tokens(text) -> List[str]:
    if not isinstance(text, str):
        return []
    return [t for t in re.findall(r"[a-z0-9]+", text.lower())
            if t not in _STOP and len(t) > 2]


def _finite(v, default=0.0):
    return float(v) if isinstance(v, (int, float)) \
        and not isinstance(v, bool) and math.isfinite(float(v)) \
        else default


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

    def __init__(self, goal: str, *, frame_dt: float = 1 / 30):
        self.goal = goal if isinstance(goal, str) else ""
        avoid_text = " ".join(_AVOID_RE.findall(self.goal))
        self.avoid_tokens = set(_tokens(avoid_text))
        self.target_tokens = set(_tokens(self.goal)) \
            - self.avoid_tokens
        self.frame_dt = frame_dt if 0 < frame_dt <= 1 else 1 / 30
        self._press_cooldown = 0.0

    # -- classification -------------------------------------------------
    def _matches(self, ent, tokens) -> bool:
        words = set(_tokens(
            f"{ent.get('kind', '')} {ent.get('label', '')}"))
        return bool(words & tokens)

    def _is_hazard(self, ent) -> bool:
        words = set(_tokens(
            f"{ent.get('kind', '')} {ent.get('label', '')}"))
        return bool(words & self.avoid_tokens) or any(
            w in words for w in _HAZARD_WORDS)

    def _is_target(self, ent) -> bool:
        if self._is_hazard(ent):
            return False
        if self.target_tokens:
            return self._matches(ent, self.target_tokens)
        return True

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

        # Timing press: a moving marker and a static zone.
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
                + _finite(marker.get("vx")) * self.frame_dt
            py = _finite(marker.get("y")) \
                + _finite(marker.get("vy")) * self.frame_dt
            zw = max(1.0, _finite(zone.get("w"), 10)) / 2
            zh = max(1.0, _finite(zone.get("h"), 10)) / 2
            # Aim at the zone centre, not its edge: pressing at
            # first entry spends the cooldown before the marker
            # is actually in the zone when the press lands.
            _cx = min(zw, abs(_finite(marker.get("vx")))
                      * self.frame_dt + 0.5)
            _cy = min(zh, abs(_finite(marker.get("vy")))
                      * self.frame_dt + 0.5)
            if abs(px - _finite(zone.get("x"))) <= _cx \
                    and abs(py - _finite(zone.get("y"))) <= _cy \
                    and self._press_cooldown <= 0:
                self._press_cooldown = 0.4
                key = controls.get("action") or "space"
                if isinstance(key, str) and key.strip():
                    return Intent(keys=frozenset({key.strip()}))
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
        vy = _finite(ent.get("vy"))
        dy = _finite(body.get("y")) - _finite(ent.get("y"))
        if vy > 1 and dy > 0:
            t = dy / vy
        elif vy < -1 and dy < 0:
            t = dy / vy
        else:
            t = 0.0
        return _finite(ent.get("x")) + _finite(ent.get("vx")) * t, t

    def _steer(self, body, targets, hazards, controls) -> Intent:
        bx, by = _finite(body.get("x")), _finite(body.get("y"))
        bw = max(4.0, _finite(body.get("w"), 10))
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
            if abs(_finite(targets[0].get("vy"))) <= 1 \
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
        best = None
        for ent in targets:
            ex, ey = _finite(ent.get("x")), _finite(ent.get("y"))
            dist = math.hypot(ex - cx, ey - cy)
            lead = min(0.5, dist / 400.0) + self.frame_dt
            px = ex + _finite(ent.get("vx")) * lead
            py = ey + _finite(ent.get("vy")) * lead
            if best is None or dist < best[0]:
                best = (dist, px, py, ent)
        _dist, px, py, ent = best
        radius = max(3.0, _finite(ent.get("w"), 10) / 2)
        # Click timing: only when the pointer, once moved to the
        # intercept, will be inside the target next frame.
        nx = _finite(ent.get("x")) \
            + _finite(ent.get("vx")) * self.frame_dt
        ny = _finite(ent.get("y")) \
            + _finite(ent.get("vy")) * self.frame_dt
        click = math.hypot(nx - px, ny - py) <= radius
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

    def evidence(self) -> str:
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
        self.fps = min(120.0, max(1.0, float(fps)))
        self.deadline_s = min(3600.0, max(0.1, float(deadline_s)))
        self.clock = clock
        self.sleep = sleep
        self.user_active = user_active
        self.killed = killed
        self.max_frames = max(1, int(max_frames))
        self.stale_after = max(3, int(stale_after))
        if hasattr(policy, "frame_dt"):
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
        try:
            while frames < self.max_frames:
                if self.clock() - start > self.deadline_s:
                    break
                if self.killed is not None and self.killed():
                    detail = "kill switch tripped"
                    break
                if self.user_active is not None \
                        and self.user_active():
                    detail = ("yielded to the user's own input; "
                              "realtime control handed back")
                    yielded = True
                    break
                t0 = time.monotonic()
                frame = self.perceive()
                frames += 1
                if not isinstance(frame, dict):
                    detail = "perception returned no frame"
                    break
                score = _finite(frame.get("score"), score)
                ft = frame.get("t")
                if isinstance(ft, (int, float)) \
                        and not isinstance(ft, bool):
                    if last_t is not None and ft <= last_t:
                        stale += 1
                        if stale >= self.stale_after:
                            detail = ("screen stopped changing "
                                      "(stale frame); refusing "
                                      "to act blind")
                            break
                    else:
                        stale = 0
                    last_t = ft
                if frame.get("won") is True or \
                        frame.get("goal_reached") is True:
                    ok = True
                    detail = "goal reached"
                    break
                if frame.get("done") is True:
                    detail = "screen reports done without the goal"
                    break
                intent = self.policy.decide(frame)
                if not isinstance(intent, Intent):
                    intent = Intent()
                # Held-key diffing: press once, release when the
                # policy no longer wants the key held.
                for key in sorted(held - set(intent.keys)):
                    self.backend.key_up(key)
                    held.discard(key)
                for key in sorted(set(intent.keys) - held):
                    self.backend.key_down(key)
                    held.add(key)
                if intent.mouse is not None:
                    self.backend.move(intent.mouse[0],
                                      intent.mouse[1])
                    if intent.click:
                        self.backend.button_down(intent.button)
                        buttons.add(intent.button)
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
        return RealtimeResult(ok=ok, detail=detail,
                              frames=frames, score=score,
                              p95_latency_ms=p95,
                              yielded=yielded)
