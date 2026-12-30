# SIGNALTRACE: Data Model

Version 0.1 | 2026-12-20 | Read `PRD.md` and `ARCHITECTURE.md` first.

This file is the contract between the engines, the fusion layer, the storage layer, the API and the evaluation harness. Implement it as Pydantic v2 models in `src/signaltrace/core/schemas.py` and export JSON Schema files to `docs/schema/`. If you change a field, update this file in the same commit.

## 1. Conventions

- **Identifiers:** UUID v4 strings, except media objects, which are identified by their SHA-256 (lowercase hex).
- **Time:** UTC, ISO 8601 with a `Z` suffix. Durations in seconds.
- **Coordinates:** WGS84. Order is `lat`, `lon` everywhere. Distances in metres. Frequencies in hertz.
- **Hashing JSON:** canonical form = UTF-8, keys sorted, no insignificant whitespace, floats written with `repr`. The SHA-256 of that text is the object's `content_hash`.
- **Immutability:** records are append-only. A correction creates a new record that references the old one.
- **Uncertainty:** every numeric estimate that matters carries an uncertainty, or a reason why none is available.

## 2. Enumerations

```python
class MediaKind(str, Enum):      image = "image"; video = "video"; audio = "audio"
class ClaimType(str, Enum):      place = "place"; time = "time"; authenticity = "authenticity"
class Mode(str, Enum):           analysis = "analysis"; evaluation = "evaluation"
class EngineStatus(str, Enum):   ok = "ok"; degraded = "degraded"; failed = "failed"; not_applicable = "not_applicable"
class Quality(str, Enum):        reliable = "reliable"; ambiguous = "ambiguous"; unusable = "unusable"; unknown = "unknown"
class Relation(str, Enum):       supports = "supports"; contradicts = "contradicts"; inconclusive = "inconclusive"; info = "info"
class VerdictState(str, Enum):   supported = "supported"; contradicted = "contradicted"; inconclusive = "inconclusive"; abstain = "abstain"
class Trust(str, Enum):          untrusted = "untrusted"; unverified = "unverified"; verified = "verified"
class Decision(str, Enum):       allow = "allow"; refuse = "refuse"; escalate = "escalate"
class Role(str, Enum):           analyst = "analyst"; researcher = "researcher"; admin = "admin"
```

The system must never produce a verdict state such as `genuine` or `fake`.

## 3. Media and observations

```python
class MediaObject(BaseModel):
    sha256: str                      # primary key
    kind: MediaKind
    mime: str
    size_bytes: int
    storage_uri: str                 # content-addressed path, read-only
    parent_sha256: str | None        # set for derived files (frames, audio extracts)
    derivation: dict | None          # tool, version, parameters used to derive it
    consent_id: str | None           # required in evaluation mode
    created_at: datetime

class Observation(BaseModel):
    id: str
    media_sha256: str
    name: str                        # e.g. "exif.DateTimeOriginal", "ffprobe.codec"
    value: Any
    source: Literal["exif", "ffprobe", "user", "engine"]
    trust: Trust                     # metadata defaults to "untrusted"
    created_at: datetime
```

## 4. Cases and claims

```python
class Place(BaseModel):
    kind: Literal["point", "region"]
    lat: float | None; lon: float | None; radius_m: float | None       # for point
    geojson: dict | None                                                # for region

class TimeRange(BaseModel):
    start_utc: datetime
    end_utc: datetime                # equal values mean an instant

class Claim(BaseModel):
    id: str
    case_id: str
    type: ClaimType
    place: Place | None
    time: TimeRange | None
    statement: str | None            # free text for authenticity claims
    is_known_false: bool | None      # evaluation mode only, never shown to engines
    created_by: str
    created_at: datetime

class Case(BaseModel):
    id: str
    mode: Mode
    media_sha256s: list[str]
    claim_ids: list[str]
    created_by: str
    created_at: datetime
```

Engines must never receive `is_known_false` or any ground truth.

## 5. Grid and likelihood

```python
class GridSpec(BaseModel):
    scheme: Literal["h3", "latlon"]
    resolution: int                  # H3 resolution or degrees x 1000 for latlon
    time_bin_seconds: int
    region: Place | None             # bounding area; None means global (coarse only)

class LikelihoodCell(BaseModel):
    cell_id: str                     # H3 index or "lat_idx:lon_idx"
    t_bin: int | None                # index on the time axis, None if time-agnostic
    value: float                     # >= 0

class Likelihood(BaseModel):
    grid: GridSpec
    cells: list[LikelihoodCell]      # sparse
    support_cells: list[str] | None  # cells actually evaluated; None means "all cells in grid.region"
    support_time: TimeRange | None   # times actually evaluated
    normalised: bool                 # True if values sum to 1 over the support
```

Cells outside the declared support are treated as unknown, never as zero. An engine that cannot say anything about place or time returns `likelihood = None` and uses `summary` only.

## 6. Engine results and evidence records

```python
class Uncertainty(BaseModel):
    kind: Literal["interval", "distribution", "none"]
    low: float | None; high: float | None; level: float | None    # e.g. 0.95
    note: str | None                                               # why none is available

class EngineResult(BaseModel):
    id: str
    engine_name: str
    engine_version: str
    config: dict
    config_hash: str
    seed: int | None
    media_sha256s: list[str]
    claim_id: str | None
    status: EngineStatus
    quality: Quality
    quality_score: float | None       # 0 to 1, higher is better
    reasons: list[str]                # why degraded, failed, not applicable or unusable
    likelihood: Likelihood | None
    summary: dict                     # engine-specific outputs, e.g. {"sun_azimuth_deg": 231.2}
    uncertainty: Uncertainty
    source_tags: list[str]            # e.g. ["video.pixels"], ["audio.stream", "reference.mains_log"]
    runtime_seconds: float
    created_at: datetime
    output_hash: str                  # content_hash of this object without this field

class EvidenceRecord(BaseModel):
    id: str
    engine_result_id: str
    media_sha256s: list[str]
    claim_id: str | None
    relation: Relation                # computed by fusion helpers, never by the engine
    log_lr: float | None              # log likelihood ratio versus the stated alternative, if defined
    strength_note: str | None
    limits: list[str]                 # known limits shown in every report
    derived_from: list[str]           # other evidence record ids
    dependency_group: str | None      # assigned from source_tags, see FUSION.md
    created_at: datetime
```

## 7. Verdicts

```python
class Contribution(BaseModel):
    evidence_id: str
    weight: float
    dependency_group: str | None

class InfoGain(BaseModel):
    n0: int                           # candidate cells under the prior
    n1: int                           # candidate cells after evidence
    bits: float                       # log2(n0 / n1)
    kl_divergence: float | None
    control_bits: float | None        # same quantity under the null control

class Verdict(BaseModel):
    id: str
    claim_id: str
    method: Literal["average", "product", "corroboration", "dependency_aware"]
    state: VerdictState
    probability: float | None         # calibrated probability that the claim holds, if produced
    abstain_reasons: list[str]
    contributions: list[Contribution]
    info_gain: InfoGain | None
    config: dict; config_hash: str
    created_at: datetime
```

A verdict must list every contributing evidence record. If `state == abstain`, `abstain_reasons` must be non-empty.

## 8. Governance and audit

```python
class PolicyDecision(BaseModel):
    id: str
    stage: Literal["pre", "post"]
    request_summary: str              # no raw media, no personal data
    decision: Decision
    rule_ids: list[str]               # see POLICY.md
    created_at: datetime

class ConsentRecord(BaseModel):
    id: str
    participant_code: str             # pseudonymous code, never a name
    scope: list[str]                  # what the participant agreed to
    document_ref: str                 # location of the signed form, not stored in the database
    given_at: datetime
    withdrawn_at: datetime | None

class AuditEntry(BaseModel):
    seq: int                          # monotonically increasing
    ts: datetime
    actor: str
    role: Role
    action: str                       # e.g. "case.create", "engine.run", "policy.refuse"
    object_type: str
    object_id: str
    payload_hash: str
    prev_hash: str
    entry_hash: str                   # hash of (seq, ts, actor, action, object, payload_hash, prev_hash)
```

The audit table has no update or delete path in application code. Verification walks the chain and reports the first break.

## 9. Evaluation objects

```python
class DatasetItem(BaseModel):
    id: str
    media_sha256: str
    volunteer_id: str
    device_id: str
    site_id: str
    split: Literal["train", "val", "test"]
    consent_id: str
    label_ref: str                    # points to sealed labels, not to the labels themselves

class SealedLabels(BaseModel):
    id: str
    dataset_version: str
    seal_hash: str                    # SHA-256 of canonical labels JSON, recorded before any run
    labels_uri: str                   # stored separately with restricted access
    sealed_at: datetime
    unsealed_at: datetime | None

class TruthLabel(BaseModel):          # inside the sealed file
    item_id: str
    true_place: Place
    true_time: TimeRange
    mains_log_ref: str | None
    claims: list[dict]                # claim content plus is_true flag

class EvalRun(BaseModel):
    id: str
    system: str                       # "signaltrace", "baseline.average", "baseline.nguyen", ...
    config_hash: str
    dataset_version: str
    seed: int
    null_control: str | None          # e.g. "time_shift_30min", "scrambled_claim", None for the real run
    started_at: datetime; finished_at: datetime | None
    results_uri: str

class MetricResult(BaseModel):
    run_id: str
    metric: str                       # "confident_error_rate", "ece", "cllr", "d_prime", ...
    value: float
    ci_low: float | None; ci_high: float | None
    n: int
    coverage: float | None            # share of items the system answered
```

Rules: a split is assigned to a whole `volunteer_id`, `device_id` or `site_id` group, never to individual clips. Labels may not be read by any code path other than the unsealing step.

## 10. Example: an EngineResult for the ENF engine

```json
{
  "id": "5f1c2a7e-3b8c-4d3e-9a0e-0c1d2e3f4a5b",
  "engine_name": "enf",
  "engine_version": "0.1.0",
  "config": {"nominal_hz": 50, "harmonics": [1, 2, 3], "window_s": 8},
  "config_hash": "9b1d...e4",
  "seed": 0,
  "media_sha256s": ["3a7b...c1"],
  "claim_id": "c0a8...77",
  "status": "ok",
  "quality": "ambiguous",
  "quality_score": 0.41,
  "reasons": ["trace_snr_below_reliable_threshold", "recording_shorter_than_recommended"],
  "likelihood": null,
  "summary": {"trace_hz_mean": 49.98, "trace_hz_std": 0.021, "duration_s": 94.0},
  "uncertainty": {"kind": "interval", "low": 49.94, "high": 50.02, "level": 0.95, "note": null},
  "source_tags": ["audio.stream", "reference.mains_log"],
  "runtime_seconds": 3.2,
  "created_at": "2026-12-20T10:15:00Z",
  "output_hash": "e77d...09"
}
```

An `ambiguous` or `unusable` ENF result must not contribute a likelihood to fusion; it contributes only a note that the engine could not help.

## 11. Example: a Verdict that abstains

```json
{
  "id": "a2c4...10",
  "claim_id": "c0a8...77",
  "method": "dependency_aware",
  "state": "abstain",
  "probability": null,
  "abstain_reasons": ["only_one_usable_engine", "candidate_set_too_large"],
  "contributions": [{"evidence_id": "7d90...3c", "weight": 1.0, "dependency_group": "video.pixels"}],
  "info_gain": {"n0": 5120, "n1": 4890, "bits": 0.07, "kl_divergence": null, "control_bits": 0.05},
  "config": {"threshold": 0.7},
  "config_hash": "44ae...b2",
  "created_at": "2026-12-20T10:15:04Z"
}
```

## 12. Database tables

`media`, `observations`, `cases`, `claims`, `engine_runs` (stores `EngineResult`), `evidence_records`, `verdicts`, `policy_decisions`, `consent_records`, `audit_log`, `dataset_items`, `sealed_labels`, `eval_runs`, `metric_results`. Store large payloads (likelihood cells) as compressed files referenced by URI, not inside the row.

## 13. Open items

- Whether `log_lr` is defined for every engine or only those with a clear alternative hypothesis.
- Time-bin width defaults for the time axis.
- Whether likelihood files use Parquet or compressed JSON.
