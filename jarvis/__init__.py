"""JARVIS public package.

One singular JARVIS. The implementation package keeps its
historical name ``friday`` for migration safety (existing imports,
profiles and env vars keep working); ``jarvis`` is the public name
and entrypoint. JARVIS_* env vars mirror legacy FRIDAY_* names.
"""
import friday as _friday
from friday import __version__  # noqa: F401
from friday.self_awareness import (  # noqa: F401
    CAPABILITIES, LIMITS, capability_registry, decide)

__all__ = ["__version__", "CAPABILITIES", "LIMITS",
           "capability_registry", "decide"]
