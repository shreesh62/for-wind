"""Task Decomposer — breaks Goals into executable task sequences.

The decomposer takes a parsed Goal and produces an ordered list of
TaskSteps that the action layer can execute sequentially. Each step
has a clear action type, target, and expected postcondition.

The planner NEVER directly controls devices. It outputs task graphs
that the engine executes and verifies.
"""

from __future__ import annotations

from enum import Enum

from friday.planner.goal_parser import Goal


class TaskStatus(str, Enum):
    """Execution status of a task step."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


