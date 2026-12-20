"""Lazy pyautogui proxy.

Importing pyautogui at module top crashes headless Linux
(KeyError: 'DISPLAY') and slows every import; the real module
is only needed when a desktop action actually runs (Windows
PC). Attribute access loads it once; attribute assignment
(e.g. PAUSE) is remembered and applied on load.
"""
from __future__ import annotations


class _LazyPyAutoGUI:
    def __init__(self):
        object.__setattr__(self, "_mod", None)
        object.__setattr__(self, "_pending", {})

    def _load(self):
        mod = object.__getattribute__(self, "_mod")
        if mod is None:
            import pyautogui as mod
            for key, value in object.__getattribute__(
                    self, "_pending").items():
                setattr(mod, key, value)
            object.__setattr__(self, "_mod", mod)
        return mod

    def __getattr__(self, name):
        return getattr(self._load(), name)

    def __setattr__(self, name, value):
        mod = object.__getattribute__(self, "_mod")
        if mod is None:
            object.__getattribute__(self, "_pending")[name] = value
        else:
            setattr(mod, name, value)


pyautogui = _LazyPyAutoGUI()
