"""Unit tests for Pydantic v2 schemas in signaltrace.core.schemas."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from signaltrace.core.schema_export import export_all_schemas
from signaltrace.core.schemas import (
    AuditEntry,
    Case,
    Claim,
    ClaimType,
    ConsentRecord,
    Contribution,
    DatasetItem,
    Decision,
    EngineResult,
    EngineStatus,
    EvalRun,
    EvidenceRecord,
    GridSpec,
    InfoGain,
    Likelihood,
    LikelihoodCell,
    MediaKind,
    MediaObject,
    MetricResult,
    Mode,
    Observation,
    Place,
    PolicyDecision,
    Quality,
    Relation,
    Role,
    SealedLabels,
    TimeRange,
    Trust,
    TruthLabel,
    Uncertainty,
    Verdict,
    VerdictState,
)


def test_verdict_state_never_allows_genuine_or_fake() -> None:
    """VerdictState only permits supported, contradicted, inconclusive, abstain."""
    allowed = {s.value for s in VerdictState}
    assert allowed == {"supported", "contradicted", "inconclusive", "abstain"}
    assert "genuine" not in allowed
    assert "fake" not in allowed


def test_verdict_abstain_requires_reasons() -> None:
    """If state == abstain, abstain_reasons must be non-empty."""
    now = datetime(2026, 12, 20, 10, 15, 4, tzinfo=UTC)
    with pytest.raises(ValidationError):
        Verdict(
            id="a2c40000-0000-4000-8000-000000000010",
            claim_id="c0a80000-0000-4000-8000-000000000077",
            method="dependency_aware",
            state=VerdictState.abstain,
            probability=None,
            abstain_reasons=[],
            contributions=[
                Contribution(
                    evidence_id="7d900000-0000-4000-8000-00000000003c",
                    weight=1.0,
                    dependency_group="video.pixels",
                )
            ],
            info_gain=InfoGain(n0=5120, n1=4890, bits=0.07, kl_divergence=None, control_bits=0.05),
            config={"threshold": 0.7},
            config_hash="44aeb2",
            created_at=now,
        )


def test_engine_result_and_evidence_record_roundtrip() -> None:
    """EngineResult and EvidenceRecord serialize and validate cleanly."""
    now = datetime(2026, 12, 20, 10, 15, 0, tzinfo=UTC)
    grid = GridSpec(scheme="h3", resolution=7, time_bin_seconds=3600, region=None)
    lik = Likelihood(
        grid=grid,
        cells=[LikelihoodCell(cell_id="872830828ffffff", t_bin=0, value=0.5)],
        support_cells=["872830828ffffff"],
        support_time=TimeRange(start_utc=now, end_utc=now),
        normalised=False,
    )
    res = EngineResult(
        id="5f1c2a7e-3b8c-4d3e-9a0e-0c1d2e3f4a5b",
        engine_name="enf",
        engine_version="0.1.0",
        config={"nominal_hz": 50},
        config_hash="9b1de4",
        seed=0,
        media_sha256s=["a" * 64],
        claim_id="c0a80000-0000-4000-8000-000000000077",
        status=EngineStatus.ok,
        quality=Quality.ambiguous,
        quality_score=0.41,
        reasons=["trace_snr_below_reliable_threshold"],
        likelihood=lik,
        summary={"trace_hz_mean": 49.98},
        uncertainty=Uncertainty(kind="interval", low=49.94, high=50.02, level=0.95, note=None),
        source_tags=["audio.stream", "reference.mains_log"],
        runtime_seconds=3.2,
        created_at=now,
        output_hash="b" * 64,
    )
    raw = res.model_dump_json()
    parsed = EngineResult.model_validate_json(raw)
    assert parsed.engine_name == "enf"
    assert parsed.quality == Quality.ambiguous

    ev = EvidenceRecord(
        id="7d900000-0000-4000-8000-00000000003c",
        engine_result_id=res.id,
        media_sha256s=["a" * 64],
        claim_id=res.claim_id,
        relation=Relation.inconclusive,
        log_lr=None,
        strength_note=None,
        limits=["short_recording"],
        derived_from=[],
        dependency_group="audio.stream+reference.mains_log",
        created_at=now,
    )
    assert ev.relation == Relation.inconclusive


def test_all_other_models_instantiate() -> None:
    """Smoke-test remaining models from DATA_MODEL.md."""
    now = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    media = MediaObject(
        sha256="a" * 64,
        kind=MediaKind.image,
        mime="image/jpeg",
        size_bytes=1234,
        storage_uri="data/objects/" + "a" * 64,
        parent_sha256=None,
        derivation=None,
        consent_id=None,
        created_at=now,
    )
    obs = Observation(
        id="1",
        media_sha256=media.sha256,
        name="exif.DateTimeOriginal",
        value="2026:12:20 10:00:00",
        source="exif",
        trust=Trust.untrusted,
        created_at=now,
    )
    place = Place(kind="point", lat=51.5, lon=-0.1, radius_m=500.0, geojson=None)
    claim = Claim(
        id="c1",
        case_id="case1",
        type=ClaimType.place,
        place=place,
        time=TimeRange(start_utc=now, end_utc=now),
        statement=None,
        is_known_false=None,
        created_by="analyst1",
        created_at=now,
    )
    case = Case(
        id="case1",
        mode=Mode.analysis,
        media_sha256s=[media.sha256],
        claim_ids=[claim.id],
        created_by="analyst1",
        created_at=now,
    )
    policy_decision = PolicyDecision(
        id="p1",
        stage="pre",
        request_summary="place claim in public park",
        decision=Decision.allow,
        rule_ids=["R1"],
        created_at=now,
    )
    consent = ConsentRecord(
        id="con1",
        participant_code="P001",
        scope=["research"],
        document_ref="consent/P001.pdf",
        given_at=now,
        withdrawn_at=None,
    )
    audit = AuditEntry(
        seq=1,
        ts=now,
        actor="analyst1",
        role=Role.analyst,
        action="case.create",
        object_type="case",
        object_id=case.id,
        payload_hash="c" * 64,
        prev_hash="0" * 64,
        entry_hash="d" * 64,
    )
    item = DatasetItem(
        id="item1",
        media_sha256=media.sha256,
        volunteer_id="v1",
        device_id="d1",
        site_id="s1",
        split="train",
        consent_id=consent.id,
        label_ref="labels/v1.json",
    )
    sealed = SealedLabels(
        id="seal1",
        dataset_version="v0.1",
        seal_hash="e" * 64,
        labels_uri="sealed/v0.1.json",
        sealed_at=now,
        unsealed_at=None,
    )
    truth = TruthLabel(
        item_id=item.id,
        true_place=place,
        true_time=TimeRange(start_utc=now, end_utc=now),
        mains_log_ref=None,
        claims=[{"type": "place", "is_true": True}],
    )
    eval_run = EvalRun(
        id="run1",
        system="signaltrace",
        config_hash="f" * 64,
        dataset_version="v0.1",
        seed=42,
        null_control=None,
        started_at=now,
        finished_at=None,
        results_uri="results/run1.json",
    )
    metric = MetricResult(
        run_id=eval_run.id,
        metric="ece",
        value=0.05,
        ci_low=0.02,
        ci_high=0.08,
        n=100,
        coverage=0.9,
    )
    assert obs.trust == Trust.untrusted
    assert policy_decision.decision == Decision.allow
    assert audit.seq == 1
    assert truth.item_id == item.id
    assert sealed.unsealed_at is None
    assert metric.value == 0.05


def test_export_all_schemas(tmp_path: Path) -> None:
    """Exporting JSON Schemas creates valid JSON Schema files for all models."""
    written = export_all_schemas(tmp_path)
    assert len(written) >= 18
    for path in written:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert "properties" in data or "$defs" in data
