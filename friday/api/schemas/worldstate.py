"""WorldState schema for the perception API."""

from __future__ import annotations

from typing import Annotated, Dict, List, Optional

from pydantic import BaseModel, Field, StrictBool


class WorldStateSchema(BaseModel):
    """Serialized WorldState — the perception snapshot.

    Mirrors WorldState.to_summary(). The planner reasons on this,
    never on raw pixels (ADR-014).
    """

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    timestamp: float = Field(ge=0.0, allow_inf_nan=False)
    window: Optional[str] = Field(None, max_length=500, description="Active window title")
    app: Optional[str] = Field(None, max_length=200, description="Active process name")
    cursor: List[Annotated[int, Field(ge=-100000, le=100000)]] = Field(
        default_factory=lambda: [0, 0], min_length=2, max_length=2)
    focused: Optional[str] = Field(None, max_length=500, description="Focused element text")
    ui_elements: int = Field(0, ge=0, le=1000000, description="Count of UIA elements detected")
    ocr_regions: int = Field(0, ge=0, le=1000000, description="Count of OCR text regions")
    browser_url: Optional[str] = Field(None, max_length=2000)
    browser_title: Optional[str] = Field(None, max_length=500)
    browser_elements: int = Field(0, ge=0, le=1000000, description="Count of DOM elements")
    derived: Dict[str, StrictBool] = Field(
        default_factory=dict, max_length=32, description="Derived facts (login, error, loading, modal)")
    state_hash: str = Field("", max_length=256, description="Hash for change detection")
    sources: List[Annotated[str, Field(max_length=100)]] = Field(
        default_factory=list, max_length=32,
        description="Perception sources used (process/uia/ocr/browser/screen)")
    semantic_coverage: float = Field(
        0.0, ge=0.0, le=1.0, allow_inf_nan=False,
        description="Fraction of perception that is semantic vs visual (0-1)")
