from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass, field
from typing import Optional, Tuple


@dataclass(frozen=True)
class Target:
    """Semantic description of what a primitive acts on."""

    text: str = field(default="", repr=False)
    role: str = ""
    selector: str = field(default="", repr=False)
    automation_id: str = field(default="", repr=False)
    window_title: str = field(default="", repr=False)
    coordinates: Optional[Tuple[int, int]] = None
    index: int = 0

    def __post_init__(self):
        for f in ("text", "role", "selector", "automation_id",
                  "window_title"):
            v = getattr(self, f)
            if not isinstance(v, str) or len(v) > 2000 \
                    or any(0xD800 <= ord(c) <= 0xDFFF
                           or ord(c) < 0x20 or ord(c) == 0x7f
                           for c in v):
                raise ValueError(f"Target.{f} must be short text")
            # Invisible-only text (zero-width/BOM) identifies
            # nothing; it must not count as a semantic hint.
            visible = "".join(
                c for c in v
                if unicodedata.category(c) != "Cf").strip()
            object.__setattr__(
                self, f, v.strip() if visible else "")
        if isinstance(self.index, bool) or not isinstance(
                self.index, int) or not (0 <= self.index <= 10000):
            raise ValueError("Target.index must be an int in [0, 10000]")
        if self.coordinates is not None:
            c = self.coordinates
            if not isinstance(c, (tuple, list)) or len(c) != 2 or any(
                    isinstance(v, bool) or not isinstance(v, (int, float))
                    or abs(v) > 100_000
                    or (isinstance(v, float)
                        and (not math.isfinite(v)
                             or v != int(v))) for v in c):
                raise ValueError("Target.coordinates must be finite (x, y)")
            object.__setattr__(
                self, "coordinates", (int(c[0]), int(c[1])))
        if not any([self.text, self.role, self.selector,
                    self.automation_id, self.window_title,
                    self.coordinates is not None]):
            raise ValueError(
                "Target must have at least one identifying field")

    @property
    def has_semantic_hint(self) -> bool:
        # Mutation-corrupt fields are not a semantic hint.
        return any(isinstance(v, str) and v.strip() for v in (
            self.text, self.role, self.selector,
            self.automation_id))
