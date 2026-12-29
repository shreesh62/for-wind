"""Suite30 lane B holdouts: secret-shaped competence keys."""
import os
os.environ.setdefault("FRIDAY_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DRY_RUN", "1")
os.environ.setdefault("JARVIS_DISABLE_VOICE_AUTOSTART", "1")
from friday.events.event import make_event
from friday.learning.engine import LearningEngine


class _Kernel:
    def __init__(self):
        self.handlers = {}
        self._t = 0
    def subscribe(self, event_type, handler):
        self.handlers[event_type] = handler
    def publish_event(self, event):
        self.handlers[event.event_type](event)
    def next_logical(self):
        self._t += 1
        return self._t


def _feed(engine, kernel, cap, env, conf):
    kernel.publish_event(make_event(
        event_type="competence.updated", source="test",
        logical_time=kernel.next_logical(),
        payload={"capability": cap, "environment": env,
                 "confidence": conf}))


def test_secret_shaped_environment_improvement_found():
    kernel, engine = _Kernel(), LearningEngine()
    engine.attach(kernel)
    _feed(engine, kernel, "0", "PASSW0RD#000", 0.0)
    _feed(engine, kernel, "0", "PASSW0RD#000", 1.0)
    assert engine.improvement(("0", "PASSW0RD#000")) == 1.0
    # Raw secret never stored as a key.
    assert all("PASSW0RD" not in part
               for key in engine._competence_history for part in key)


def test_overlong_capability_refused_not_aliased():
    kernel, engine = _Kernel(), LearningEngine()
    engine.attach(kernel)
    cap = "x" * 300
    _feed(engine, kernel, cap, "env", 0.25)
    _feed(engine, kernel, cap, "env", 0.75)
    assert engine.improvement((cap, "env")) == 0.0  # handler refuses >256 raw ids


def test_unseen_and_malformed_keys_stay_zero():
    engine = LearningEngine()
    assert engine.improvement(("nope", "env")) == 0.0
    assert engine.improvement(None) == 0.0
    assert engine.improvement(("only",)) == 0.0
