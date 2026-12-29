"""Per-requirement repair — diagnose WHY a requirement is unmet and fix only it.

Before M4, the operator either re-ran the WHOLE plan or accepted partial
success. That wastes work (re-doing satisfied requirements) and rarely helps.

This module diagnoses each UNMET requirement against the execution evidence
and proposes a TARGETED repair: a small plan that addresses only that one
requirement, choosing a different approach than what already failed.

It is requirement-centric, not workflow-centric:
- GATHER unmet + no sources read  -> diagnose "no real sources" -> retry search
  with a different engine / open more links
- FILE unmet + content exists     -> diagnose "file not written" -> just write
  the file from existing content (don't re-gather)
- PRODUCE unmet + info gathered    -> diagnose "not synthesized" -> generate from
  gathered info
- NAVIGATE/DELIVER unmet           -> diagnose access/confirmation gap

The diagnosis drives a minimal repair plan so the operator fixes the gap
without redoing everything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List

from friday.verification.evidence_law import (
    EvidenceKind,
    ExecutionEvidence,
    RequirementKind,
    classify_requirement,
)
from friday.tools.registry import ToolCapability


class RepairCause(str, Enum):
    """Why a requirement is unmet (diagnosed from evidence)."""

    NO_SOURCES = "no_sources"             # gather: nothing was read
    NO_CONTENT = "no_content"             # produce: nothing synthesized
    FILE_NOT_WRITTEN = "file_not_written" # file: content exists but no file
    NOT_NAVIGATED = "not_navigated"       # navigate: never reached
    DELIVERY_UNCONFIRMED = "delivery_unconfirmed"  # deliver: no confirmation
    BLOCKED = "blocked"                   # captcha/verification wall
    UNKNOWN = "unknown"


@dataclass
class RepairAction:
    """A targeted action to repair one requirement."""

    capability: ToolCapability
    target: str
    description: str

    def __post_init__(self):
        if isinstance(self.capability, str) and not isinstance(
                self.capability, ToolCapability):
            try:
                self.capability = ToolCapability(self.capability)
            except ValueError:
                pass
        from friday.planner._constraints import redacted_bounded
        for attr in ("target", "description"):
            value = getattr(self, attr)
            setattr(self, attr, redacted_bounded(value, 2000))


@dataclass
class RepairDiagnosis:
    """Diagnosis + targeted repair plan for a single unmet requirement."""

    requirement: str
    kind: RequirementKind
    cause: RepairCause
    actions: List[RepairAction] = field(default_factory=list)
    repairable: bool = True
    note: str = ""

    def __post_init__(self):
        from friday.planner._constraints import redacted_bounded
        self.requirement = redacted_bounded(self.requirement, 500)
        _raw_actions = self.actions if isinstance(
            self.actions, (list, tuple)) else None
        _valid_actions = [a for a in _raw_actions
                          if isinstance(a, RepairAction)
                          and isinstance(a.capability, ToolCapability)] \
            if _raw_actions is not None else []
        # Identical repair actions run once, never twice.
        _seen = set()
        self.actions = []
        for a in _valid_actions:
            _key = (a.capability, a.target, a.description)
            if _key not in _seen:
                _seen.add(_key)
                self.actions.append(a)
        self.actions = self.actions[:20]
        # A truncated/invalid repair plan is not the plan that
        # was diagnosed: dropping actions (or a corrupt
        # kind/cause/capability) must not dispatch a partial repair.
        _complete = _raw_actions is not None and \
            len(_raw_actions) <= 20 and \
            len(_valid_actions) == len(_raw_actions) and \
            len(self.actions) == len(_seen) and \
            isinstance(self.kind, RequirementKind) and \
            isinstance(self.cause, RepairCause)
        # Only exact True is repairable; corrupt values must not
        # dispatch repair side effects.
        self.repairable = self.repairable is True and \
            bool(self.actions) and _complete
        self.note = redacted_bounded(self.note, 1000)


class RepairDiagnoser:
    """Diagnoses unmet requirements and proposes minimal, targeted repairs."""

    def diagnose(
        self,
        requirement_description: str,
        evidence: ExecutionEvidence,
        *,
        blocked: bool = False,
    ) -> RepairDiagnosis:
        if not isinstance(requirement_description, str):
            requirement_description = ""
        # Requirement text becomes search/file targets and log
        # lines: bound it and never carry a secret into a target.
        from friday.planner._constraints import redacted_bounded
        requirement_description = redacted_bounded(
            requirement_description, 500)
        if evidence is None or not hasattr(evidence, "has"):
            evidence = ExecutionEvidence()
        kind = classify_requirement(requirement_description)

        # Unknown blocked state never reads as a clean surface.
        if blocked is not False:
            return RepairDiagnosis(
                requirement=requirement_description, kind=kind,
                cause=RepairCause.BLOCKED, repairable=False,
                note="Blocked by captcha/verification — needs human or session change",
            )

        # Only exact True/False is evidence; "false"/1/a raising
        # evidence store is UNKNOWN, and unknown must not dispatch
        # a repair that duplicates possibly-finished work.
        def _has(kind):
            try:
                value = evidence.has(kind)
            except Exception:  # noqa: BLE001 - unknown evidence
                return None
            return value if value is True or value is False else None
        _evidence = {kind: _has(kind) for kind in (
            EvidenceKind.GATHERED_INFO,
            EvidenceKind.GENERATED_CONTENT,
            EvidenceKind.FILE_ARTIFACT,
            EvidenceKind.NAVIGATION,
            EvidenceKind.DELIVERY_CONFIRMATION)}
        if any(value is None for value in _evidence.values()):
            return RepairDiagnosis(
                requirement=requirement_description, kind=kind,
                cause=RepairCause.UNKNOWN, repairable=False,
                note="Evidence state is unknown/corrupt; refusing "
                     "to dispatch a repair that might duplicate "
                     "finished work")
        has_info = _evidence[EvidenceKind.GATHERED_INFO]
        has_content = _evidence[EvidenceKind.GENERATED_CONTENT]

        # Evidence already proves this kind: re-running gather/
        # produce/file/navigate would duplicate finished work.
        proven = {
            RequirementKind.GATHER: has_info,
            RequirementKind.PRODUCE: has_content,
            RequirementKind.FILE: _evidence[EvidenceKind.FILE_ARTIFACT],
            RequirementKind.NAVIGATE: _evidence[EvidenceKind.NAVIGATION],
            RequirementKind.DELIVER:
                _evidence[EvidenceKind.DELIVERY_CONFIRMATION],
        }
        if proven.get(kind):
            return RepairDiagnosis(
                requirement=requirement_description, kind=kind,
                cause=RepairCause.UNKNOWN, repairable=False,
                note="Evidence already proves this requirement kind; "
                     "no repair action would add anything")

        if kind == RequirementKind.GATHER:
            # Nothing real was gathered → try searching/reading again.
            return RepairDiagnosis(
                requirement=requirement_description, kind=kind,
                cause=RepairCause.NO_SOURCES,
                actions=[
                    RepairAction(ToolCapability.SEARCH_WEB, requirement_description,
                                 "Retry research: search + open + read real sources"),
                    RepairAction(ToolCapability.EXTRACT_WEB_CONTENT, "results",
                                 "Extract content from opened pages"),
                ],
                note="No real sources were read; retry gathering",
            )

        if kind == RequirementKind.PRODUCE:
            if has_info:
                # Info exists but wasn't synthesized → just generate.
                return RepairDiagnosis(
                    requirement=requirement_description, kind=kind,
                    cause=RepairCause.NO_CONTENT,
                    actions=[RepairAction(ToolCapability.GENERATE_TEXT,
                                          requirement_description,
                                          "Synthesize content from gathered info")],
                    note="Gathered info present; synthesize it",
                )
            # No info to synthesize from → gather first, then produce.
            return RepairDiagnosis(
                requirement=requirement_description, kind=kind,
                cause=RepairCause.NO_CONTENT,
                actions=[
                    RepairAction(ToolCapability.SEARCH_WEB, requirement_description,
                                 "Gather info to synthesize from"),
                    RepairAction(ToolCapability.GENERATE_TEXT, requirement_description,
                                 "Synthesize content"),
                ],
                note="No content and no info; gather then synthesize",
            )

        if kind == RequirementKind.FILE:
            if has_content or has_info:
                # We have material — just write the file (don't re-gather!).
                return RepairDiagnosis(
                    requirement=requirement_description, kind=kind,
                    cause=RepairCause.FILE_NOT_WRITTEN,
                    actions=[RepairAction(ToolCapability.CREATE_FILE,
                                          requirement_description,
                                          "Write existing content to a file")],
                    note="Content exists; only the file write is missing",
                )
            # No content to write → produce first, then write.
            return RepairDiagnosis(
                requirement=requirement_description, kind=kind,
                cause=RepairCause.FILE_NOT_WRITTEN,
                actions=[
                    RepairAction(ToolCapability.GENERATE_TEXT, requirement_description,
                                 "Produce content for the file"),
                    RepairAction(ToolCapability.CREATE_FILE, requirement_description,
                                 "Write the file"),
                ],
                note="No content yet; produce then write",
            )

        if kind == RequirementKind.NAVIGATE:
            return RepairDiagnosis(
                requirement=requirement_description, kind=kind,
                cause=RepairCause.NOT_NAVIGATED,
                actions=[RepairAction(ToolCapability.NAVIGATE_URL,
                                      requirement_description,
                                      "Navigate to the required destination")],
                note="Navigation not confirmed; retry",
            )

        if kind == RequirementKind.DELIVER:
            return RepairDiagnosis(
                requirement=requirement_description, kind=kind,
                cause=RepairCause.DELIVERY_UNCONFIRMED, repairable=False,
                note="Delivery is safety-gated; needs verified interaction",
            )

        return RepairDiagnosis(
            requirement=requirement_description, kind=kind,
            cause=RepairCause.UNKNOWN, repairable=False,
            note="No targeted repair available",
        )
