"""Memory access schemas."""

from __future__ import annotations

import math
from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import (BaseModel, Field, StrictBool, StrictInt,
                      field_validator)

# Response models are a trust boundary too: stored rows are
# untrusted shapes, and post-construction mutation must not
# smuggle NaN/huge/secret values past construction checks
# into a JSON response (validate_assignment).
_CONFIG = {"extra": "forbid", "validate_assignment": True}


def _clean_metadata(value: Any, depth: int = 0) -> Any:
    """Bounded, finite, secret-redacted metadata copy."""
    if depth > 6:
        return "[withheld: too deeply nested]"
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (OverflowError, ValueError):
            return None
        return number if math.isfinite(number) \
            and abs(number) <= 1e15 else None
    if isinstance(value, str):
        from friday.secrets_text import contains_secret
        if contains_secret(value[:8096]):
            try:
                from friday.escalation.core import redact
                value = redact(value[:8096])
            except Exception:
                return "[redacted]"
        from friday.api.dependencies import mask_glued_secrets
        value = mask_glued_secrets(value)
        if len(value) > 4000:
            return value[:3985] + "...[truncated]"
        return value
    if isinstance(value, (list, tuple)):
        from itertools import islice
        out_list = [_clean_metadata(v, depth + 1)
                    for v in islice(value, 64)]
        if len(value) > 64:
            out_list.append(
                f"...[{len(value) - 64} more truncated]")
        return out_list
    if isinstance(value, dict):
        from itertools import islice
        from friday.api.dependencies import secret_key_name
        out: Dict[str, Any] = {}
        for key, item in islice(value.items(), 64):
            if isinstance(key, str):
                from friday.secrets_text import contains_secret
                secret_key = secret_key_name(key)
                # A secret-shaped key *name* must not echo
                # either (json_safe/panel evidence already
                # withhold it; metadata kept it verbatim).
                name = "<redacted key>" \
                    if contains_secret(key) else key[:100]
            elif isinstance(key, bool):
                secret_key, name = False, f"<bool key {key}>"
            elif isinstance(key, int) and abs(key) <= 10 ** 18:
                secret_key, name = False, str(key)
            else:
                secret_key = False
                name = f"<{type(key).__name__} key>"
            base, suffix = name, 2
            while name in out:
                name = f"{base}#{suffix}"
                suffix += 1
            out[name] = ("[redacted]" if secret_key
                         else _clean_metadata(item, depth + 1))
        if len(value) > 64:
            marker, suffix = "...", 2
            while marker in out:
                marker = f"...#{suffix}"
                suffix += 1
            out[marker] = f"{len(value) - 64} more keys truncated"
        return out
    return f"<{type(value).__name__} withheld>"


class MemorySearchRequest(BaseModel):
    """Request to search memory."""

    model_config = _CONFIG

    query: str = Field(..., description="Search query",
                       min_length=1, max_length=1000)
    top_k: StrictInt = Field(5, ge=1, le=50,
                             description="Max results to return")
    tier: Optional[Literal["episodic", "semantic",
                           "procedural"]] = Field(
        None, description="Limit to a tier, or null for all")

    @field_validator("query")
    @classmethod
    def _query_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be blank")
        return value


class MemoryEntrySchema(BaseModel):
    """A memory entry in search results."""

    model_config = _CONFIG

    content: str = Field(max_length=20000)
    tier: str = Field(max_length=64)
    timestamp: float = Field(allow_inf_nan=False, ge=0)
    tags: List[Annotated[str, Field(max_length=500)]] = Field(
        default_factory=list, max_length=32)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("metadata", mode="before")
    @classmethod
    def _bound_metadata(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return {}
        return _clean_metadata(value)


class MemorySearchResponse(BaseModel):
    """Memory search results."""

    model_config = _CONFIG

    results: List[MemoryEntrySchema] = Field(
        default_factory=list, max_length=50)


class MemoryEpisodeSchema(BaseModel):
    """An interaction episode."""

    model_config = _CONFIG

    user: str = Field(max_length=20000)
    assistant: str = Field(max_length=20000)
    mode: str = Field(max_length=64)
    timestamp: float = Field(allow_inf_nan=False, ge=0)
    success: Optional[StrictBool] = None


class RecentMemoryResponse(BaseModel):
    """Recent interaction history."""

    model_config = _CONFIG

    episodes: List[MemoryEpisodeSchema] = Field(
        default_factory=list, max_length=100)


class RememberFactRequest(BaseModel):
    """Request to store a durable fact in semantic memory."""

    model_config = _CONFIG

    content: str = Field(..., description="The fact to remember",
                         min_length=1, max_length=4000)
    category: str = Field(
        "general", max_length=64, pattern=r"^[A-Za-z0-9_-]+$",
        description="Category: general, user, app, site, preference")

    @field_validator("content")
    @classmethod
    def _content_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("content must not be blank")
        return value
