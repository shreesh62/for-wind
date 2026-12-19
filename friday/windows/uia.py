"""UIA / MSAA adapter: structured tree before pixels, always.

Lazy bindings (pywinauto BSD-3, uiautomation Apache-2.0, comtypes
MIT). Pattern allowlist only; password fields refuse Value by
design and JARVIS never works around that. Fake backend for tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from friday.windows.probes import is_windows
from friday.windows.sta import StaPool

PATTERNS = ("Invoke", "Value", "Toggle", "Selection", "ExpandCollapse",
            "RangeValue", "Scroll", "Text", "Grid", "Window",
            "Transform")


class SurfaceUnavailable(RuntimeError):
    pass


@dataclass
class UiaElement:
    name: str
    role: str
    hwnd: int = 0
    runtime_id: tuple = ()
    bounds: tuple = ()          # physical px, one coordinate space
    patterns: tuple = ()
    value: Optional[str] = None
    is_password: bool = False

    def fingerprint(self) -> str:
        return f"{self.hwnd}:{self.runtime_id}:{self.name}:{self.role}"


class FakeUiaBackend:
    def __init__(self, elements: Optional[List[UiaElement]] = None):
        self.elements = elements or []
        self.actions: List[str] = []

    def tree(self, hwnd: int = 0) -> List[UiaElement]:
        return list(self.elements)

    def invoke(self, element: UiaElement, pattern: str,
               value: Any = None) -> str:
        if pattern not in PATTERNS:
            raise ValueError(f"pattern not allowlisted: {pattern}")
        if element.is_password and pattern == "Value":
            raise SurfaceUnavailable(
                "password field refuses Value pattern by design")
        self.actions.append(f"{pattern}:{element.name}:{value}")
        if pattern == "Value":
            element.value = str(value)
            return f"value read-back: {element.value}"
        return f"{pattern} on {element.name} verified"


class UiaAdapter:
    def __init__(self, backend: Any = None,
                 sta: Optional[StaPool] = None, timeout: float = 10.0):
        self._backend = backend
        self._sta = sta or StaPool()
        self.timeout = timeout

    def _real_backend(self) -> Any:
        if self._backend is not None:
            return self._backend
        if not is_windows():
            raise SurfaceUnavailable("UIA requires Windows")
        try:
            import pywinauto  # noqa: F401  lazy, BSD-3
        except ImportError as exc:
            raise SurfaceUnavailable(
                "pywinauto not installed; GUI/OCR fallback") from exc
        raise SurfaceUnavailable(
            "real UIA backend binds on PC install; fake in VM tests")

    def tree(self, hwnd: int = 0) -> List[UiaElement]:
        backend = self._real_backend()
        return self._sta.call("uia", lambda: backend.tree(hwnd),
                              timeout=self.timeout)

    def act(self, element: UiaElement, pattern: str,
            value: Any = None, *, observed_fingerprint: str = "") -> str:
        """Observation-bound: refuse to act on a stale element."""
        if observed_fingerprint and \
                observed_fingerprint != element.fingerprint():
            raise SurfaceUnavailable(
                "stale observation; re-observe before acting")
        backend = self._real_backend()
        return self._sta.call(
            "uia", lambda: backend.invoke(element, pattern, value),
            timeout=self.timeout)

    def find(self, name: str, hwnd: int = 0) -> Optional[UiaElement]:
        needle = name.lower()
        for el in self.tree(hwnd):
            if needle in el.name.lower():
                return el
        return None
