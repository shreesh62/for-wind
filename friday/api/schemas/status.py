"""System status and health schemas."""

from __future__ import annotations

from typing import Any, Dict, Optional

from pydantic import (BaseModel, Field, StrictBool,
                      field_validator)


class HealthResponse(BaseModel):
    """Health check response (no auth required)."""

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    status: str = Field("ok", max_length=64,
                        description="Service status: ok only "
                                    "when actually healthy; "
                                    "degraded/paused/killed/"
                                    "unknown otherwise")
    degraded: StrictBool = Field(
        False, description="True when a subsystem is "
                           "degraded or state is unknown")
    version: str = Field(..., max_length=64,
                         description="FRIDAY version")
    uptime: float = Field(..., ge=0.0, allow_inf_nan=False,
                          description="Uptime in seconds")


class StatusResponse(BaseModel):
    """Full system status (requires auth)."""

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    online: StrictBool = Field(True, description="Whether the system is operational")
    mode: str = Field("idle", max_length=64, description="Current mode: idle/active/killed/paused")
    active_goal: Optional[str] = Field(None, max_length=1000, description="Current goal text if FRIDAY is executing")
    uptime_seconds: float = Field(
        0.0, ge=0.0, allow_inf_nan=False,
        description="Uptime in seconds")
    memory_stats: Dict[str, Any] = Field(
        default_factory=dict, description="Memory tier statistics (working/episodic/procedural/semantic)")
    model_stats: Dict[str, Any] = Field(
        default_factory=dict, description="Model router usage statistics")

    @field_validator("memory_stats", "model_stats",
                     mode="before")
    @classmethod
    def _bound_stats(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return {"available": False,
                    "reason": "stats not a mapping"}
        from friday.api.schemas.memory import _clean_metadata
        return _clean_metadata(value)
