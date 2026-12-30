"""Pydantic v2 schemas and enumerations for SIGNALTRACE (contract: docs/DATA_MODEL.md)."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from signaltrace.core.time import ensure_utc


class MediaKind(StrEnum):
    image = "image"
    video = "video"
    audio = "audio"


class ClaimType(StrEnum):
    place = "place"
    time = "time"
    authenticity = "authenticity"


class Mode(StrEnum):
    analysis = "analysis"
    evaluation = "evaluation"


class EngineStatus(StrEnum):
    ok = "ok"
    degraded = "degraded"
    failed = "failed"
    not_applicable = "not_applicable"


class Quality(StrEnum):
    reliable = "reliable"
    ambiguous = "ambiguous"
    unusable = "unusable"
    unknown = "unknown"


class Relation(StrEnum):
    supports = "supports"
    contradicts = "contradicts"
    inconclusive = "inconclusive"
    info = "info"


class VerdictState(StrEnum):
    supported = "supported"
    contradicted = "contradicted"
    inconclusive = "inconclusive"
    abstain = "abstain"


class Trust(StrEnum):
    untrusted = "untrusted"
    unverified = "unverified"
    verified = "verified"


class Decision(StrEnum):
    allow = "allow"
    refuse = "refuse"
    escalate = "escalate"


class Role(StrEnum):
    analyst = "analyst"
    researcher = "researcher"
    admin = "admin"


class SignalTraceModel(BaseModel):
    """Base model enforcing strict field validation and UTC normalization."""

    model_config = ConfigDict(extra="forbid")


class MediaObject(SignalTraceModel):
    sha256: str
    kind: MediaKind
    mime: str
    size_bytes: int = Field(ge=0)
    storage_uri: str
    parent_sha256: str | None = None
    derivation: dict[str, Any] | None = None
    consent_id: str | None = None
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class Observation(SignalTraceModel):
    id: str
    media_sha256: str
    name: str
    value: Any
    source: Literal["exif", "ffprobe", "user", "engine"]
    trust: Trust = Trust.untrusted
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class Place(SignalTraceModel):
    kind: Literal["point", "region"]
    lat: float | None = None
    lon: float | None = None
    radius_m: float | None = Field(default=None, ge=0.0)
    geojson: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _validate_place_fields(self) -> "Place":
        if self.kind == "point" and (self.lat is None or self.lon is None):
            raise ValueError("Place with kind='point' requires lat and lon.")
        if self.kind == "region" and self.geojson is None:
            raise ValueError("Place with kind='region' requires geojson.")
        return self


class TimeRange(SignalTraceModel):
    start_utc: datetime
    end_utc: datetime

    @field_validator("start_utc", "end_utc")
    @classmethod
    def _normalize_times(cls, value: datetime) -> datetime:
        return ensure_utc(value)

    @model_validator(mode="after")
    def _validate_order(self) -> "TimeRange":
        if self.end_utc < self.start_utc:
            raise ValueError("end_utc must be greater than or equal to start_utc.")
        return self


class Claim(SignalTraceModel):
    id: str
    case_id: str
    type: ClaimType
    place: Place | None = None
    time: TimeRange | None = None
    statement: str | None = None
    is_known_false: bool | None = None
    created_by: str
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class Case(SignalTraceModel):
    id: str
    mode: Mode
    media_sha256s: list[str]
    claim_ids: list[str]
    created_by: str
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class GridSpec(SignalTraceModel):
    scheme: Literal["h3", "latlon"]
    resolution: int = Field(gt=0)
    time_bin_seconds: int = Field(gt=0)
    region: Place | None = None


class LikelihoodCell(SignalTraceModel):
    cell_id: str
    t_bin: int | None = None
    value: float = Field(ge=0.0)


class Likelihood(SignalTraceModel):
    grid: GridSpec
    cells: list[LikelihoodCell]
    support_cells: list[str] | None = None
    support_time: TimeRange | None = None
    normalised: bool


class Uncertainty(SignalTraceModel):
    kind: Literal["interval", "distribution", "none"]
    low: float | None = None
    high: float | None = None
    level: float | None = Field(default=None, gt=0.0, le=1.0)
    note: str | None = None


class EngineResult(SignalTraceModel):
    id: str
    engine_name: str
    engine_version: str
    config: dict[str, Any]
    config_hash: str
    seed: int | None = None
    media_sha256s: list[str]
    claim_id: str | None = None
    status: EngineStatus
    quality: Quality
    quality_score: float | None = Field(default=None, ge=0.0, le=1.0)
    reasons: list[str]
    likelihood: Likelihood | None = None
    summary: dict[str, Any]
    uncertainty: Uncertainty
    source_tags: list[str]
    runtime_seconds: float = Field(ge=0.0)
    created_at: datetime
    output_hash: str

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class EvidenceRecord(SignalTraceModel):
    id: str
    engine_result_id: str
    media_sha256s: list[str]
    claim_id: str | None = None
    relation: Relation
    log_lr: float | None = None
    strength_note: str | None = None
    limits: list[str]
    derived_from: list[str]
    dependency_group: str | None = None
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class Contribution(SignalTraceModel):
    evidence_id: str
    weight: float
    dependency_group: str | None = None


class InfoGain(SignalTraceModel):
    n0: int = Field(ge=0)
    n1: int = Field(ge=0)
    bits: float
    kl_divergence: float | None = None
    control_bits: float | None = None


class Verdict(SignalTraceModel):
    id: str
    claim_id: str
    method: Literal["average", "product", "corroboration", "dependency_aware"]
    state: VerdictState
    probability: float | None = Field(default=None, ge=0.0, le=1.0)
    abstain_reasons: list[str]
    contributions: list[Contribution]
    info_gain: InfoGain | None = None
    config: dict[str, Any]
    config_hash: str
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc(value)

    @model_validator(mode="after")
    def _validate_abstain_reasons(self) -> "Verdict":
        if self.state == VerdictState.abstain and not self.abstain_reasons:
            raise ValueError("abstain_reasons must be non-empty when state is 'abstain'.")
        return self


class PolicyDecision(SignalTraceModel):
    id: str
    stage: Literal["pre", "post"]
    request_summary: str
    decision: Decision
    rule_ids: list[str]
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def _normalize_created_at(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class ConsentRecord(SignalTraceModel):
    id: str
    participant_code: str
    scope: list[str]
    document_ref: str
    given_at: datetime
    withdrawn_at: datetime | None = None

    @field_validator("given_at", "withdrawn_at")
    @classmethod
    def _normalize_times(cls, value: datetime | None) -> datetime | None:
        return ensure_utc(value) if value is not None else None


class AuditEntry(SignalTraceModel):
    seq: int = Field(ge=1)
    ts: datetime
    actor: str
    role: Role
    action: str
    object_type: str
    object_id: str
    payload_hash: str
    prev_hash: str
    entry_hash: str

    @field_validator("ts")
    @classmethod
    def _normalize_ts(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class DatasetItem(SignalTraceModel):
    id: str
    media_sha256: str
    volunteer_id: str
    device_id: str
    site_id: str
    split: Literal["train", "val", "test"]
    consent_id: str
    label_ref: str


class SealedLabels(SignalTraceModel):
    id: str
    dataset_version: str
    seal_hash: str
    labels_uri: str
    sealed_at: datetime
    unsealed_at: datetime | None = None

    @field_validator("sealed_at", "unsealed_at")
    @classmethod
    def _normalize_times(cls, value: datetime | None) -> datetime | None:
        return ensure_utc(value) if value is not None else None


class TruthLabel(SignalTraceModel):
    item_id: str
    true_place: Place
    true_time: TimeRange
    mains_log_ref: str | None = None
    claims: list[dict[str, Any]]


class EvalRun(SignalTraceModel):
    id: str
    system: str
    config_hash: str
    dataset_version: str
    seed: int
    null_control: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    results_uri: str

    @field_validator("started_at", "finished_at")
    @classmethod
    def _normalize_times(cls, value: datetime | None) -> datetime | None:
        return ensure_utc(value) if value is not None else None


class MetricResult(SignalTraceModel):
    run_id: str
    metric: str
    value: float
    ci_low: float | None = None
    ci_high: float | None = None
    n: int = Field(ge=0)
    coverage: float | None = Field(default=None, ge=0.0, le=1.0)


ALL_SCHEMA_MODELS: tuple[type[BaseModel], ...] = (
    MediaObject,
    Observation,
    Place,
    TimeRange,
    Claim,
    Case,
    GridSpec,
    LikelihoodCell,
    Likelihood,
    Uncertainty,
    EngineResult,
    EvidenceRecord,
    Contribution,
    InfoGain,
    Verdict,
    PolicyDecision,
    ConsentRecord,
    AuditEntry,
    DatasetItem,
    SealedLabels,
    TruthLabel,
    EvalRun,
    MetricResult,
)
