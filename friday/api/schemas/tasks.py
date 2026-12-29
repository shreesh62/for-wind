"""Task monitoring schemas."""

from __future__ import annotations

from typing import List, Optional

from pydantic import (BaseModel, Field, StrictBool,
                      model_validator)


class TaskStepSchema(BaseModel):
    """A single step in a task plan."""

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    order: int = Field(ge=0, le=1000000)
    action_type: str = Field(max_length=100)
    target: str = Field(max_length=2000)
    description: str = Field(max_length=2000)
    status: str = Field(..., max_length=64, description="pending, running, completed, failed, skipped")
    result: Optional[str] = Field(None, max_length=4000)


class TaskStatusSchema(BaseModel):
    """Status of an executing task plan."""

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    goal: str = Field(max_length=2000)
    # None = unknown (no declared plan total); never fabricated 0.
    total_steps: Optional[int] = Field(None, ge=0)
    completed_steps: Optional[int] = Field(None, ge=0)
    progress: Optional[float] = Field(
        None, ge=0.0, le=1.0, allow_inf_nan=False,
        description="0.0 to 1.0, or null when unknown")
    is_complete: StrictBool
    current_step: Optional[int] = Field(None, ge=0)
    steps: List[TaskStepSchema] = Field(
        default_factory=list, max_length=256)

    @model_validator(mode="after")
    def _progress_honest(self):
        # Over-total counts are corrupt, not clamped into a
        # fabricated 100%; a fraction disagreeing with the
        # declared counts is unknown; complete beside
        # incomplete counts or a failed step is not complete.
        total, done = self.total_steps, self.completed_steps
        if total is not None and done is not None \
                and done > total:
            object.__setattr__(self, "completed_steps", None)
            object.__setattr__(self, "progress", None)
            object.__setattr__(self, "is_complete", False)
            done = None
        if total and done is not None \
                and self.progress is not None and abs(
                    self.progress - done / total) > 0.01:
            object.__setattr__(self, "progress", None)
        if total == 0:
            # No declared plan: a fraction/complete claim
            # beside zero total is fabricated, not 100%.
            object.__setattr__(self, "progress", None)
            object.__setattr__(self, "is_complete", False)
        if self.is_complete and (
                (total is not None and done is not None
                 and done < total)
                or any(step.status.strip().lower() in (
                    "failed", "error", "denied", "killed",
                    "pending", "running", "queued", "waiting",
                    "waiting_approval", "unknown")
                    for step in self.steps)):
            object.__setattr__(self, "is_complete", False)
        if total is not None and self.current_step is not None \
                and self.current_step >= total:
            object.__setattr__(self, "current_step", None)
        return self


class TaskMonitorResponse(BaseModel):
    """Response for task monitoring endpoint."""

    model_config = {"extra": "forbid",
                    "validate_assignment": True}

    active: StrictBool = Field(..., description="Whether a task is currently executing")
    task: Optional[TaskStatusSchema] = None
