"""Lazy pyautogui proxy.

Importing pyautogui at module top crashes headless Linux
(KeyError: 'DISPLAY') and slows every import; the real module
is only needed when a desktop action actually runs (Windows
PC). Attribute access loads it once; attribute assignment
(e.g. PAUSE) is remembered and applied on load.
"""
from __future__ import annotations

import threading


class _LazyPyAutoGUI:
    def __init__(self):
        object.__setattr__(self, "_mod", None)
        object.__setattr__(self, "_pending", {})
        object.__setattr__(self, "_lock", threading.Lock())

    def _load(self):
        mod = object.__getattribute__(self, "_mod")
        if mod is not None:
            return mod
        with object.__getattribute__(self, "_lock"):
            mod = object.__getattribute__(self, "_mod")
            if mod is None:
                import pyautogui as mod
                pending = object.__getattribute__(self, "_pending")
                for key, value in pending.items():
                    setattr(mod, key, value)
                pending.clear()
                object.__setattr__(self, "_mod", mod)
            return mod

    def __getattr__(self, name):
        # Private/dunder probes (mock/inspect hasattr checks)
        # must not load the real module: that crashes headless
        # Linux. pyautogui's public API has no _-prefixed names.
        if name.startswith("_"):
            # A private value explicitly set on the proxy
            # reads back; unset private/dunder probes still
            # never load the real module.
            stored = object.__getattribute__(self, "__dict__")
            if name in stored:
                return stored[name]
            raise AttributeError(name)
        pending = object.__getattribute__(self, "_pending")
        if name in pending:
            # A value we were handed reads back without loading
            # the real module (headless import crash).
            return pending[name]
        return getattr(self._load(), name)

    def __setattr__(self, name, value):
        if name in ("_mod", "_pending", "_lock"):
            raise AttributeError(f"{name} is proxy-internal")
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        with object.__getattribute__(self, "_lock"):
            mod = object.__getattribute__(self, "_mod")
            if mod is None:
                pending = object.__getattribute__(self, "_pending")
                if len(pending) >= 256 and name not in pending:
                    raise AttributeError(
                        "too many pending pyautogui attributes")
                pending[name] = value
            else:
                setattr(mod, name, value)


pyautogui = _LazyPyAutoGUI()
