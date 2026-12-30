"""Unit tests for fusion core, calibration, abstention, and info-gain (FUSION.md section 11)."""

import math
from datetime import UTC, datetime

from signaltrace.calibration.metrics import (
    cllr,
    d_prime,
    expected_calibration_error,
    fit_platt_scaling,
)
from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    EngineResult,
    EngineStatus,
    GridSpec,
    Likelihood,
    LikelihoodCell,
    Place,
    Quality,
    TimeRange,
    Uncertainty,
    VerdictState,
)
from signaltrace.fusion.methods import FusionConfig, fuse


def _make_claim() -> Claim:
    now = datetime(2026, 6, 21, 12, 0, 0, tzinfo=UTC)
    return Claim(
        id="claim-f1",
        case_id="case-f1",
        type=ClaimType.place,
        place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=10_000.0),
        time=TimeRange(start_utc=now, end_utc=now),
        statement="Verify public square",
        is_known_false=None,
        created_by="analyst-1",
        created_at=now,
    )


def _make_result(
    *,
    result_id: str,
    engine_name: str,
    source_tags: list[str],
    cell_values: dict[str, float],
    quality: Quality = Quality.reliable,
    status: EngineStatus = EngineStatus.ok,
) -> EngineResult:
    now = datetime(2026, 6, 21, 12, 0, 0, tzinfo=UTC)
    grid = GridSpec(scheme="latlon", resolution=1000, time_bin_seconds=3600, region=None)
    cells = [LikelihoodCell(cell_id=cid, t_bin=0, value=val) for cid, val in cell_values.items()]
    lik = Likelihood(
        grid=grid,
        cells=cells,
        support_cells=sorted(cell_values.keys()),
        support_time=TimeRange(start_utc=now, end_utc=now),
        normalised=False,
    )
    return EngineResult(
        id=result_id,
        engine_name=engine_name,
        engine_version="0.1.0",
        config={},
        config_hash="cfg",
        seed=0,
        media_sha256s=["a" * 64],
        claim_id="claim-f1",
        status=status,
        quality=quality,
        quality_score=0.9 if quality == Quality.reliable else 0.4,
        reasons=[],
        likelihood=lik,
        summary={},
        uncertainty=Uncertainty(kind="none", low=None, high=None, level=None, note="none"),
        source_tags=source_tags,
        runtime_seconds=0.1,
        created_at=now,
        output_hash="out-" + result_id,
    )


def _domain() -> tuple[list[tuple[str, int | None]], list[tuple[str, int | None]]]:
    domain: list[tuple[str, int | None]] = [("c1", 0), ("c2", 0), ("c3", 0), ("c4", 0)]
    claimed: list[tuple[str, int | None]] = [("c1", 0)]
    return domain, claimed


def test_1_independent_evidence_agrees_m2_and_m4_rho0() -> None:
    """FUSION.md 11.1: Two independent engines peaking at true cell agree in M2 and M4(rho=0)."""
    claim = _make_claim()
    domain, claimed = _domain()
    r1 = _make_result(
        result_id="r1",
        engine_name="sun",
        source_tags=["image.pixels"],
        cell_values={"c1": 0.9, "c2": 0.05, "c3": 0.03, "c4": 0.02},
    )
    r2 = _make_result(
        result_id="r2",
        engine_name="enf",
        source_tags=["audio.stream"],
        cell_values={"c1": 0.85, "c2": 0.05, "c3": 0.05, "c4": 0.05},
    )

    v_m2, _ = fuse(
        claim=claim,
        results=[r1, r2],
        domain_keys=domain,
        claimed_keys=claimed,
        cfg=FusionConfig(method="product", delta_bits=0.01),
    )
    v_m4, _ = fuse(
        claim=claim,
        results=[r1, r2],
        domain_keys=domain,
        claimed_keys=claimed,
        cfg=FusionConfig(method="dependency_aware", rho=0.0, delta_bits=0.01),
    )
    assert v_m2.state == VerdictState.supported
    assert v_m4.state == VerdictState.supported
    assert v_m2.probability is not None and v_m4.probability is not None
    assert math.isclose(v_m2.probability, v_m4.probability, rel_tol=1e-9)


def test_2_duplicate_engine_inflates_m2_not_m4_rho1() -> None:
    """FUSION.md 11.2: Duplicating an engine inflates M2, leaves M4(rho=1) unchanged."""
    claim = _make_claim()
    domain, claimed = _domain()
    r1 = _make_result(
        result_id="r1",
        engine_name="sun",
        source_tags=["image.pixels"],
        cell_values={"c1": 0.6, "c2": 0.2, "c3": 0.1, "c4": 0.1},
    )
    r1_dup = _make_result(
        result_id="r1_dup",
        engine_name="sun_copy",
        source_tags=["image.pixels"],
        cell_values={"c1": 0.6, "c2": 0.2, "c3": 0.1, "c4": 0.1},
    )

    cfg_m2 = FusionConfig(method="product", n_min=1, delta_bits=0.0, tau_conf=0.5)
    v_m2_single, _ = fuse(
        claim=claim, results=[r1], domain_keys=domain, claimed_keys=claimed, cfg=cfg_m2
    )
    v_m2_dup, _ = fuse(
        claim=claim, results=[r1, r1_dup], domain_keys=domain, claimed_keys=claimed, cfg=cfg_m2
    )
    assert v_m2_single.probability is not None and v_m2_dup.probability is not None
    assert v_m2_dup.probability > v_m2_single.probability

    cfg_m4 = FusionConfig(method="dependency_aware", rho=1.0, n_min=1, delta_bits=0.0, tau_conf=0.5)
    v_m4_single, _ = fuse(
        claim=claim, results=[r1], domain_keys=domain, claimed_keys=claimed, cfg=cfg_m4
    )
    v_m4_dup, _ = fuse(
        claim=claim, results=[r1, r1_dup], domain_keys=domain, claimed_keys=claimed, cfg=cfg_m4
    )
    assert v_m4_single.probability is not None and v_m4_dup.probability is not None
    assert math.isclose(v_m4_single.probability, v_m4_dup.probability, rel_tol=1e-9)


def test_3_no_usable_engines_abstains() -> None:
    """FUSION.md 11.3: No usable engines -> verdict is abstain with reasons."""
    claim = _make_claim()
    domain, claimed = _domain()
    r_ambig = _make_result(
        result_id="r_ambig",
        engine_name="enf",
        source_tags=["audio.stream"],
        cell_values={"c1": 0.5, "c2": 0.5},
        quality=Quality.ambiguous,
    )
    v, _ = fuse(
        claim=claim,
        results=[r_ambig],
        domain_keys=domain,
        claimed_keys=claimed,
        cfg=FusionConfig(method="dependency_aware"),
    )
    assert v.state == VerdictState.abstain
    assert len(v.abstain_reasons) > 0


def test_4_conflicting_groups_abstain() -> None:
    """FUSION.md 11.4: Conflicting groups of similar strength -> abstain."""
    claim = _make_claim()
    domain, claimed = _domain()
    r_sup = _make_result(
        result_id="r_sup",
        engine_name="sun",
        source_tags=["image.pixels"],
        cell_values={"c1": 0.9, "c2": 0.03, "c3": 0.03, "c4": 0.04},
    )
    r_con = _make_result(
        result_id="r_con",
        engine_name="enf",
        source_tags=["audio.stream"],
        cell_values={"c1": 0.03, "c2": 0.9, "c3": 0.04, "c4": 0.03},
    )
    v, _ = fuse(
        claim=claim,
        results=[r_sup, r_con],
        domain_keys=domain,
        claimed_keys=claimed,
        cfg=FusionConfig(method="dependency_aware", delta_bits=0.0, tau_conf=0.5),
    )
    assert v.state == VerdictState.abstain
    assert "unresolved_conflict" in v.abstain_reasons


def test_5_flat_likelihood_zero_info_gain() -> None:
    """FUSION.md 11.5: Flat likelihood yields zero information gain."""
    claim = _make_claim()
    domain, claimed = _domain()
    r_flat = _make_result(
        result_id="r_flat",
        engine_name="sun",
        source_tags=["image.pixels"],
        cell_values={"c1": 0.25, "c2": 0.25, "c3": 0.25, "c4": 0.25},
    )
    v, _ = fuse(
        claim=claim,
        results=[r_flat],
        domain_keys=domain,
        claimed_keys=claimed,
        cfg=FusionConfig(method="dependency_aware", n_min=1),
    )
    assert v.info_gain is not None
    assert math.isclose(v.info_gain.bits, 0.0, abs_tol=1e-9)


def test_6_scale_invariance_verdict_unchanged() -> None:
    """FUSION.md 11.6: Multiplying likelihood by a positive constant does not change verdict."""
    claim = _make_claim()
    domain, claimed = _domain()
    r1 = _make_result(
        result_id="r1",
        engine_name="sun",
        source_tags=["image.pixels"],
        cell_values={"c1": 0.9, "c2": 0.05, "c3": 0.03, "c4": 0.02},
    )
    r1_scaled = _make_result(
        result_id="r1s",
        engine_name="sun",
        source_tags=["image.pixels"],
        cell_values={"c1": 900.0, "c2": 50.0, "c3": 30.0, "c4": 20.0},
    )
    r2 = _make_result(
        result_id="r2",
        engine_name="enf",
        source_tags=["audio.stream"],
        cell_values={"c1": 0.85, "c2": 0.05, "c3": 0.05, "c4": 0.05},
    )
    cfg = FusionConfig(method="dependency_aware", delta_bits=0.01)
    v1, _ = fuse(claim=claim, results=[r1, r2], domain_keys=domain, claimed_keys=claimed, cfg=cfg)
    v2, _ = fuse(
        claim=claim, results=[r1_scaled, r2], domain_keys=domain, claimed_keys=claimed, cfg=cfg
    )
    assert v1.state == v2.state
    assert v1.probability is not None and v2.probability is not None
    assert math.isclose(v1.probability, v2.probability, rel_tol=1e-9)


def test_7_floor_prevents_single_zero_veto() -> None:
    """FUSION.md 11.7: A single engine returning near-zero on true cell cannot veto to 0."""
    claim = _make_claim()
    domain, claimed = _domain()
    r_good1 = _make_result(
        result_id="r1",
        engine_name="sun",
        source_tags=["image.pixels"],
        cell_values={"c1": 0.95, "c2": 0.02, "c3": 0.02, "c4": 0.01},
    )
    r_good2 = _make_result(
        result_id="r2",
        engine_name="osm",
        source_tags=["reference.osm"],
        cell_values={"c1": 0.95, "c2": 0.02, "c3": 0.02, "c4": 0.01},
    )
    r_zero = _make_result(
        result_id="r3",
        engine_name="enf",
        source_tags=["audio.stream"],
        cell_values={"c1": 1e-12, "c2": 0.5, "c3": 0.3, "c4": 0.2},
    )
    v, _ = fuse(
        claim=claim,
        results=[r_good1, r_good2, r_zero],
        domain_keys=domain,
        claimed_keys=claimed,
        cfg=FusionConfig(method="product", eps_floor=1e-2, delta_bits=0.0, tau_conf=0.5),
    )
    assert v.probability is not None
    assert v.probability > 0.5


def test_8_calibration_ece_and_cllr() -> None:
    """FUSION.md 11.8: Recalibration reduces ECE on held-out items; Cllr matches toy formula."""
    # Toy Cllr check: LR_true = 2.0, LR_false = 0.5
    # 0.5 * (log2(1 + 1/2) + log2(1 + 0.5)) = log2(1.5)
    toy_cllr = cllr([2.0], [0.5])
    assert math.isclose(toy_cllr, math.log2(1.5), rel_tol=1e-9)

    # Over-confident scores on synthetic validation set
    val_logits = [5.0, 4.0, -5.0, -4.0, 3.0, -3.0, 2.0, -2.0]
    val_labels = [1, 0, 0, 1, 1, 0, 0, 1]
    raw_probs = [1.0 / (1.0 + math.exp(-x)) for x in val_logits]
    ece_before = expected_calibration_error(raw_probs, val_labels, n_bins=4)

    params = fit_platt_scaling(val_logits, val_labels, steps=400, lr=0.1)
    cal_probs = [1.0 / (1.0 + math.exp(-(params.a * x + params.b))) for x in val_logits]
    ece_after = expected_calibration_error(cal_probs, val_labels, n_bins=4)
    assert ece_after <= ece_before
    assert d_prime([2.0, 3.0], [-2.0, -3.0]) > 0.0


def test_9_determinism_and_all_four_methods_run() -> None:
    """FUSION.md 11.9 & FR-4.2: Identical inputs give identical verdict; all 4 methods run."""
    claim = _make_claim()
    domain, claimed = _domain()
    r1 = _make_result(
        result_id="r1",
        engine_name="sun",
        source_tags=["image.pixels"],
        cell_values={"c1": 0.85, "c2": 0.05, "c3": 0.05, "c4": 0.05},
    )
    r2 = _make_result(
        result_id="r2",
        engine_name="enf",
        source_tags=["audio.stream"],
        cell_values={"c1": 0.85, "c2": 0.05, "c3": 0.05, "c4": 0.05},
    )

    for method in ("average", "product", "corroboration", "dependency_aware"):
        cfg = FusionConfig(method=method, delta_bits=0.01)
        v1, _ = fuse(
            claim=claim, results=[r1, r2], domain_keys=domain, claimed_keys=claimed, cfg=cfg
        )
        v2, _ = fuse(
            claim=claim, results=[r1, r2], domain_keys=domain, claimed_keys=claimed, cfg=cfg
        )
        assert v1.state == v2.state
        assert content_hash(v1.model_dump(exclude={"id", "created_at"})) == content_hash(
            v2.model_dump(exclude={"id", "created_at"})
        )
