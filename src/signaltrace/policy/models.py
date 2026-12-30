"""Models for policy gate declarations, evaluations, and escalations."""

from enum import StrEnum
from typing import Any

from pydantic import Field

from signaltrace.core.schemas import Claim, Decision, SignalTraceModel, VerdictState


class Purpose(StrEnum):
    claim_verification = "claim_verification"
    evaluation = "evaluation"
    research = "research"


class SubjectType(StrEnum):
    public_place = "public_place"
    public_event = "public_event"
    consented_volunteer = "consented_volunteer"
    synthetic = "synthetic"
    other = "other"


class RequestDeclaration(SignalTraceModel):
    """Mandatory pre-analysis declaration (docs/POLICY.md section 5)."""

    purpose: Purpose
    subject_type: SubjectType
    consent_id: str | None = None
    claim: Claim | None = None
    notes: str | None = None
    target_key: str | None = None
    contains_minor: bool = False
    media_signals: list[str] = Field(default_factory=list)


class GateOutcome(SignalTraceModel):
    """Outcome of a pre-analysis policy gate check."""

    decision_id: str
    decision: Decision
    rule_ids: list[str]
    message: str


class PostAnalysisInput(SignalTraceModel):
    """Payload inspected by the post-analysis policy gate."""

    is_consented_or_claimed: bool
    verdict_state: VerdictState
    report_text: str
    clues: list[dict[str, Any]] = Field(default_factory=list)
    grid_resolution_m: float = Field(gt=0.0)


class PostAnalysisOutcome(SignalTraceModel):
    """Sanitized output returned by the post-analysis policy gate."""

    decision_id: str
    decision: Decision
    rule_ids: list[str]
    sanitized_report_text: str
    sanitized_clues: list[dict[str, Any]]
    effective_resolution_m: float


class EscalationApproval(SignalTraceModel):
    """Single-use administrator approval for an escalated request."""

    decision_id: str
    approved_by: str
    reason: str
    used: bool = False
