"""Command execution schemas."""

from __future__ import annotations

import math
from typing import Any, Dict, Optional

from pydantic import (BaseModel, Field, StrictBool,
                      field_validator, model_validator)

MAX_COMMAND_CHARS = 4000


class CommandRequest(BaseModel):
    """Request to execute a command via JARVIS/FRIDAY routing.

    Strict and bounded like the WebSocket lane (4000 chars):
    "false"/1 are not booleans, unknown fields are refused
    instead of silently ignored (a typo'd field must not look
    applied), and metadata is size/depth/finiteness bounded so
    it cannot smuggle NaN or a megabyte of nesting downstream.
    """

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    text: str = Field(..., description="The command or question text",
                      min_length=1, max_length=MAX_COMMAND_CHARS)
    wake_word: Optional[str] = Field(
        None, max_length=64,
        description="Detected wake word: 'jarvis' (assistant) or 'friday' (agent)")
    speak: StrictBool = Field(
        False, description="Whether to speak the response via TTS")
    metadata: Dict[str, Any] = Field(
        default_factory=dict, description="Optional context metadata")

    @field_validator("metadata")
    @classmethod
    def _metadata_bounded(cls, value):
        # Plain JSON shapes only: tuple/set/bytes/custom
        # objects slipped past Any and smuggled NaN/huge
        # ints into JSON serialisation downstream. The node
        # budget bounds aggregate size, not just each level.
        nodes = [0]

        def check(item, depth):
            nodes[0] += 1
            if nodes[0] > 512:
                raise ValueError("metadata too large")
            if depth > 5:
                raise ValueError("metadata nested too deeply")
            if isinstance(item, dict):
                if len(item) > 32:
                    raise ValueError("metadata has too many keys")
                for key, sub in item.items():
                    if not isinstance(key, str) or len(key) > 100:
                        raise ValueError("metadata key too long")
                    check(sub, depth + 1)
            elif isinstance(item, list):
                if len(item) > 64:
                    raise ValueError("metadata list too long")
                for sub in item:
                    check(sub, depth + 1)
            elif isinstance(item, bool) or item is None:
                pass
            elif isinstance(item, int):
                if abs(item) > 2 ** 53:
                    raise ValueError("metadata int out of range")
            elif isinstance(item, float):
                if not math.isfinite(item):
                    raise ValueError("metadata number not finite")
            elif isinstance(item, str):
                if len(item) > 2000:
                    raise ValueError("metadata string too long")
            else:
                raise ValueError(
                    "metadata values must be plain JSON")
        check(value, 0)
        return value


class CommandResponse(BaseModel):
    """Response from command execution.

    ok is True only for a completed ("done") command; queued /
    clarify / confirm / failed etc. carry their real status in
    ``status`` with ok=False, never a fabricated success.
    """

    ok: StrictBool = Field(..., description="Whether the command completed without error")
    text: str = Field("", max_length=20000, description="The response text to show/speak to the user")
    mode: str = Field("jarvis", max_length=64, description="Which mode handled it: 'jarvis' or 'friday'")
    complexity: int = Field(0, ge=0, le=3, description="Complexity level 0-3 (0=question, 3=complex goal)")
    handled: StrictBool = Field(True, description="Whether the request produced a response")
    verified: Optional[StrictBool] = Field(
        None, description="For FRIDAY actions: whether the outcome was verified by evidence")
    duration_ms: float = Field(
        0.0, ge=0.0, allow_inf_nan=False,
        description="Processing time in milliseconds")
    error: Optional[str] = Field(None, max_length=4000, description="Error message if ok is false")
    status: Optional[str] = Field(
        None, max_length=64, description="Typed outcome: done/queued/clarify/failed/... or null when unknown")

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    @model_validator(mode="after")
    def _contradictory_not_ok(self):
        # ok beside a non-done status / unhandled / unverified
        # is a fabricated success. (ok beside a non-fatal
        # error note alone is the pinned speak-note shape and
        # stays.) Assignment re-runs this validator.
        status = (self.status or "").strip().lower()
        if self.ok and (
                (status and status not in (
                    "done", "completed", "complete",
                    "success", "ok"))
                or self.handled is not True
                or self.verified is False):
            object.__setattr__(self, "ok", False)
        return self
