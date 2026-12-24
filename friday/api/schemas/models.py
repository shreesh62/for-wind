"""Model router schemas."""

from __future__ import annotations

from typing import Annotated, Any, Dict, List

from pydantic import (BaseModel, Field, StrictBool,
                      field_validator)


class ModelInfoSchema(BaseModel):
    """Information about an available model."""

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    provider: str = Field(max_length=128)
    model_id: str = Field(max_length=256)
    capabilities: List[Annotated[str, Field(
        max_length=100)]] = Field(max_length=64)
    priority: int = Field(ge=-1000000, le=1000000)


class ModelsResponse(BaseModel):
    """Available models and usage stats.

    usage carries {"available": false, "reason": ...} when no
    router/stats are wired, instead of an empty dict that
    reads as "no usage".
    """

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    providers: List[Annotated[str, Field(max_length=128)]] = \
        Field(default_factory=list, max_length=128)
    models: List[ModelInfoSchema] = Field(
        default_factory=list, max_length=512)
    usage: Dict[str, Any] = Field(default_factory=dict)
    # True when provider/model lists were capped: a truncated
    # catalogue must not read as the complete clean list.
    truncated: StrictBool = False

    @field_validator("usage", mode="before")
    @classmethod
    def _bound_usage(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return {"available": False,
                    "reason": "usage stats not a mapping"}
        from friday.api.schemas.memory import _clean_metadata
        return _clean_metadata(value)
