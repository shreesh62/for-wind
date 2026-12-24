"""JARVIS public package.

One singular JARVIS. The implementation package keeps its
historical name ``friday`` for migration safety (existing imports,
profiles and env vars keep working); ``jarvis`` is the public name
and entrypoint. JARVIS_* env vars mirror legacy FRIDAY_* names.
"""
from friday import __version__
from friday.self_awareness import (
    CAPABILITIES, LIMITS, capability_registry, decide)

__all__ = ["__version__", "CAPABILITIES", "LIMITS",
           "capability_registry", "decide"]
