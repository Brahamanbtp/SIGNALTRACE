"""Unit and integration tests for the sealed-truth evaluation harness (EVALUATION.md)."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    DatasetItem,
    EngineResult,
    EngineStatus,
    GridSpec,
    Likelihood,
    LikelihoodCell,
    Place,
    Quality,
    Role,
    TimeRange,
    TruthLabel,
    Uncertainty,
)
from signaltrace.eval.controls import run_dependence_sweep
from signaltrace.eval.metrics import (
    cluster_bootstrap_ci,
    confident_error_rate,
    export_eval_outputs,
)
from signaltrace.eval.registry import (
    GroupLeakageError,
    assign_group_disjoint_splits,
    register_dataset_items,
    verify_no_group_leakage,
)
from signaltrace.eval.runner import EvalItemInput, run_eval_system
from signaltrace.eval.sealing import SealTamperError, seal_labels, unseal_labels
from signaltrace.policy.auth import Principal
from signaltrace.store.db import create_db_engine, get_session_factory, init_db
from signaltrace.store.models import ConsentRecordRow


def test_group_disjoint_splits_and_leakage_detection() -> None:
    """No volunteer_id, device_id, or site_id appears in more than one split."""
    items = [
        DatasetItem(
            id=f"item-{i}",
            media_sha256=f"{i:064x}",
            volunteer_id=f"v{i // 2}",
            device_id=f"d{i // 2}",
            site_id=f"s{i // 3}",
            split="train",
            consent_id="c1",
            label_ref="labels.json",
        )
        for i in range(12)
    ]
    split_items = assign_group_disjoint_splits(items, seed=42)
    verify_no_group_leakage(split_items)

    # Deliberately introduce leakage on volunteer_id across two splits
    leaked = list(split_items)
    leaked[0] = leaked[0].model_copy(update={"split": "test"})
    leaked[1] = leaked[1].model_copy(update={"split": "val"})
    with pytest.raises(GroupLeakageError):
        verify_no_group_leakage(leaked)


def test_sealing_and_tamper_detection(tmp_path: Path) -> None:
    """Sealing records SHA-256; modifying labels.json is detected on unsealing."""
    db_url = f"sqlite:///{tmp_path / 'seal.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)
    principal = Principal(actor="researcher-1", role=Role.researcher)

    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    labels = [
        TruthLabel(
            item_id="item-1",
            true_place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=500.0),
            true_time=TimeRange(start_utc=now, end_utc=now + timedelta(minutes=10)),
            mains_log_ref=None,
            claims=[{"id": "claim-1", "is_true": True}],
        )
    ]
    labels_path = tmp_path / "sealed_labels.json"

    try:
        with sf() as session:
            sealed = seal_labels(
                session=session,
                principal=principal,
                labels=labels,
                dataset_version="v0.1",
                labels_path=labels_path,
            )
            session.commit()

            # Valid unseal succeeds
            unsealed = unseal_labels(
                session=session,
                principal=principal,
                seal_id=sealed.id,
                labels_path=labels_path,
            )
            session.commit()
            assert len(unsealed) == 1
            assert unsealed[0].item_id == "item-1"

            # Tamper with the sealed labels file
            raw = json.loads(labels_path.read_text(encoding="utf-8"))
            raw[0]["claims"][0]["is_true"] = False
            labels_path.write_text(json.dumps(raw), encoding="utf-8")

            with pytest.raises(SealTamperError):
                unseal_labels(
                    session=session,
                    principal=principal,
                    seal_id=sealed.id,
                    labels_path=labels_path,
                )
    finally:
        engine.dispose()


def test_only_sealing_module_reads_sealed_labels() -> None:
    """No non-test source module outside eval/sealing.py references SealedLabelsRow."""
    src_root = Path(__file__).resolve().parents[2] / "src" / "signaltrace"
    offenders: list[str] = []
    for py_file in src_root.rglob("*.py"):
        rel = py_file.relative_to(src_root).as_posix()
        if rel in ("eval/sealing.py", "store/models.py") or rel.startswith("store/migrations/"):
            continue
        text = py_file.read_text(encoding="utf-8")
        if "SealedLabelsRow" in text or "sealed_labels" in text:
            offenders.append(rel)
    assert offenders == []


def test_synthetic_end_to_end_benchmark_and_exports(tmp_path: Path) -> None:
    """Synthetic benchmark runs sig.*, null control, sweep, cluster bootstrap, and exports."""
    db_url = f"sqlite:///{tmp_path / 'bench.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)
    principal = Principal(actor="researcher-1", role=Role.researcher)
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)

    # Register 4 consented items across 2 volunteers
    items = [
        DatasetItem(
            id=f"item-{i}",
            media_sha256=f"{i + 1:064x}",
            volunteer_id=f"vol-{i // 2}",
            device_id=f"dev-{i // 2}",
            site_id=f"site-{i // 2}",
            split="test",
            consent_id="consent-1",
            label_ref="labels.json",
        )
        for i in range(4)
    ]

    grid = GridSpec(scheme="latlon", resolution=1000, time_bin_seconds=3600, region=None)
    domain: list[tuple[str, int | None]] = [("c1", 0), ("c2", 0), ("c3", 0), ("c4", 0)]
    claimed: list[tuple[str, int | None]] = [("c1", 0)]

    eval_inputs: list[EvalItemInput] = []
    truth_map: dict[str, bool] = {}
    for idx, item in enumerate(items):
        is_true = idx % 2 == 0
        truth_map[f"claim-{idx}"] = is_true
        claim = Claim(
            id=f"claim-{idx}",
            case_id=f"case-{idx}",
            type=ClaimType.place,
            place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=500.0),
            time=TimeRange(start_utc=now, end_utc=now),
            statement="Synthetic benchmark claim",
            is_known_false=None,
            created_by="researcher-1",
            created_at=now,
        )
        peak_cell = "c1" if is_true else "c2"
        vals = {c: (0.85 if c == peak_cell else 0.05) for c, _ in domain}
        lik = Likelihood(
            grid=grid,
            cells=[LikelihoodCell(cell_id=c, t_bin=0, value=v) for c, v in vals.items()],
            support_cells=[c for c, _ in domain],
            support_time=claim.time,
            normalised=False,
        )
        r1 = EngineResult(
            id=f"er1-{idx}",
            engine_name="sun",
            engine_version="0.1.0",
            config={},
            config_hash="h1",
            seed=0,
            media_sha256s=[item.media_sha256],
            claim_id=claim.id,
            status=EngineStatus.ok,
            quality=Quality.reliable,
            quality_score=0.9,
            reasons=[],
            likelihood=lik,
            summary={},
            uncertainty=Uncertainty(kind="none", low=None, high=None, level=None, note="none"),
            source_tags=["image.pixels"],
            runtime_seconds=0.01,
            created_at=now,
            output_hash=f"out1-{idx}",
        )
        r2 = r1.model_copy(
            update={"id": f"er2-{idx}", "engine_name": "enf", "source_tags": ["audio.stream"]}
        )
        eval_inputs.append(
            EvalItemInput(
                item=item,
                claim=claim,
                results=[r1, r2],
                domain_keys=domain,
                claimed_keys=claimed,
            )
        )

    try:
        with sf() as session:
            session.add(
                ConsentRecordRow(
                    id="consent-1",
                    participant_code="P001",
                    scope=["evaluation"],
                    document_ref="consent/P001.pdf",
                    given_at=now,
                    withdrawn_at=None,
                )
            )
            session.flush()
            register_dataset_items(session=session, items=items)
            session.commit()

            run_out = run_eval_system(
                session=session,
                principal=principal,
                system="sig.dependency_aware",
                dataset_version="v0.1",
                items=eval_inputs,
                seed=42,
                null_control=None,
                output_dir=tmp_path / "runs",
            )
            ctrl_out = run_eval_system(
                session=session,
                principal=principal,
                system="sig.dependency_aware",
                dataset_version="v0.1",
                items=eval_inputs,
                seed=42,
                null_control="scrambled_claim",
                output_dir=tmp_path / "runs",
            )
            session.commit()

            assert len(run_out.records) == 4
            assert len(ctrl_out.records) == 4

            # Dependence sweep
            sweep = run_dependence_sweep(eval_inputs[0])
            assert set(sweep.keys()) == {0.0, 0.25, 0.5, 0.75, 1.0}

            # Metrics & cluster bootstrap
            cer, cov = confident_error_rate(run_out.records, truth_map)
            assert 0.0 <= cer <= 1.0
            assert 0.0 <= cov <= 1.0

            ci_lo, ci_hi = cluster_bootstrap_ci(
                records=run_out.records,
                truth_map=truth_map,
                metric_fn=lambda recs, tm: confident_error_rate(recs, tm)[0],
                n_boot=50,
                seed=42,
            )
            assert ci_lo <= ci_hi

            exported = export_eval_outputs(
                report_dir=tmp_path / "reports" / run_out.run.id,
                records=run_out.records,
                truth_map=truth_map,
                metric_rows=[
                    {
                        "metric": "confident_error_rate",
                        "value": cer,
                        "ci_low": ci_lo,
                        "ci_high": ci_hi,
                        "n": len(run_out.records),
                        "coverage": cov,
                    }
                ],
            )
            assert exported["results_csv"].is_file()
            assert exported["metrics_csv"].is_file()
            assert exported["table_md"].is_file()
            assert exported["table_tex"].is_file()
            assert exported["error_analysis_csv"].is_file()
    finally:
        engine.dispose()
