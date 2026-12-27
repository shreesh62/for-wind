"""Self-repair: test-gated patch pipeline (slice 7)."""
from .core import (AuditTrail, Diagnosis, PatchProposal, RepairOutcome,
                   RepairPipeline, TestResult, default_test_runner,
                   diagnose, targeted_tests_for)
from .model_lane import (ModelLaneOutcome, propose_model_patch,
                         run_model_repair)

__all__ = ["AuditTrail", "Diagnosis", "PatchProposal", "RepairOutcome",
           "RepairPipeline", "TestResult", "default_test_runner",
           "diagnose", "targeted_tests_for",
           "ModelLaneOutcome", "propose_model_patch",
           "run_model_repair"]
