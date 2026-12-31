"""Evaluation runner for sig.* systems, chance baseline, and validation calibration."""

import json
import random
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

from sqlalchemy.orm import Session

from signaltrace.audit.log import append_audit_entry
from signaltrace.calibration.metrics import CalibrationParams, fit_platt_scaling
from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import (
    Claim,
    DatasetItem,
    EngineResult,
    EvalRun,
    Role,
    VerdictState,
)
from signaltrace.core.time import utc_now
from signaltrace.engines.base import sanitize_claim_for_engine
from signaltrace.eval.controls import scramble_claimed_keys
from signaltrace.eval.metrics import EvalRecord
from signaltrace.fusion.methods import FusionConfig, fuse
from signaltrace.grid.likelihood import CellTimeKey
from signaltrace.policy.auth import Principal, require_role
from signaltrace.store.models import EvalRunRow


@dataclass(frozen=True)
class EvalItemInput:
    """Inputs for evaluating one dataset item + claim without ground-truth labels."""

    item: DatasetItem
    claim: Claim
    results: list[EngineResult]
    domain_keys: list[CellTimeKey]
    claimed_keys: list[CellTimeKey]


@dataclass(frozen=True)
class EvalRunOutput:
    """Persisted EvalRun metadata and per-item EvalRecords."""

    run: EvalRun
    records: list[EvalRecord]


def _fusion_config_for_system(
    system: str,
    *,
    cal_params: CalibrationParams | None = None,
) -> FusionConfig:
    cal = cal_params or CalibrationParams()
    mapping = {
        "sig.average": "average",
        "sig.product": "product",
        "sig.corroboration": "corroboration",
        "sig.dependency_aware": "dependency_aware",
    }
    if system not in mapping:
        raise ValueError(f"Unsupported sig.* system: {system}")
    method = mapping[system]
    return FusionConfig(
        method=method,  # type: ignore[arg-type]
        n_min=1,
        delta_bits=0.0,
        tau_conf=0.5,
        calibration_a=cal.a,
        calibration_b=cal.b,
    )


def run_eval_system(
    *,
    session: Session,
    principal: Principal,
    system: str,
    dataset_version: str,
    items: list[EvalItemInput],
    seed: int = 0,
    null_control: str | None = None,
    output_dir: Path | None = None,
    cal_params: CalibrationParams | None = None,
) -> EvalRunOutput:
    """Run a sig.* system or chance baseline across items with optional null control."""
    require_role(principal, {Role.researcher, Role.admin})
    started = utc_now()
    run_id = str(uuid.uuid4())
    rng = random.Random(seed)

    cfg_dict: dict[str, object]
    if system == "chance":
        cfg_dict = {"system": "chance", "seed": seed}
    else:
        f_cfg = _fusion_config_for_system(system, cal_params=cal_params)
        cfg_dict = f_cfg.model_dump(mode="json")
    cfg_hash = content_hash(cfg_dict)

    records: list[EvalRecord] = []
    for idx, entry in enumerate(items):
        safe_claim = sanitize_claim_for_engine(entry.claim)
        assert safe_claim is not None

        claimed_keys = entry.claimed_keys
        if null_control == "scrambled_claim":
            claimed_keys = scramble_claimed_keys(
                domain_keys=entry.domain_keys,
                n_claimed=len(entry.claimed_keys),
                seed=seed + idx,
            )

        if system == "chance":
            p_rand = rng.random()
            state = VerdictState.supported if p_rand >= 0.5 else VerdictState.contradicted
            records.append(
                EvalRecord(
                    item_id=entry.item.id,
                    claim_id=safe_claim.id,
                    volunteer_id=entry.item.volunteer_id,
                    device_id=entry.item.device_id,
                    site_id=entry.item.site_id,
                    system=system,
                    state=state,
                    probability=p_rand,
                    info_bits=0.0,
                    abstain_reasons=[],
                )
            )
            continue

        f_cfg = _fusion_config_for_system(system, cal_params=cal_params)
        verdict, _ = fuse(
            claim=safe_claim,
            results=entry.results,
            domain_keys=entry.domain_keys,
            claimed_keys=claimed_keys,
            cfg=f_cfg,
        )
        records.append(
            EvalRecord(
                item_id=entry.item.id,
                claim_id=safe_claim.id,
                volunteer_id=entry.item.volunteer_id,
                device_id=entry.item.device_id,
                site_id=entry.item.site_id,
                system=system,
                state=verdict.state,
                probability=verdict.probability,
                info_bits=verdict.info_gain.bits if verdict.info_gain else None,
                abstain_reasons=verdict.abstain_reasons,
            )
        )

    finished = utc_now()
    results_uri = ""
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        out_file = output_dir / f"{run_id}.json"
        out_file.write_text(
            json.dumps([asdict(r) for r in records], default=str, indent=2),
            encoding="utf-8",
        )
        results_uri = str(out_file)

    session.add(
        EvalRunRow(
            id=run_id,
            system=system,
            config_hash=cfg_hash,
            dataset_version=dataset_version,
            seed=seed,
            null_control=null_control,
            started_at=started,
            finished_at=finished,
            results_uri=results_uri,
        )
    )
    session.flush()

    append_audit_entry(
        session,
        actor=principal.actor,
        role=principal.role,
        action="eval.run",
        object_type="eval_run",
        object_id=run_id,
        payload={
            "system": system,
            "dataset_version": dataset_version,
            "null_control": null_control,
            "n_items": len(records),
        },
        ts=finished,
    )

    eval_run = EvalRun(
        id=run_id,
        system=system,
        config_hash=cfg_hash,
        dataset_version=dataset_version,
        seed=seed,
        null_control=null_control,
        started_at=started,
        finished_at=finished,
        results_uri=results_uri,
    )
    return EvalRunOutput(run=eval_run, records=records)


def calibrate_on_val(
    *,
    val_logits: list[float],
    val_labels: list[int],
    splits: list[str],
) -> CalibrationParams:
    """Fit Platt scaling strictly on validation split items (never test)."""
    if any(sp == "test" for sp in splits):
        raise ValueError("Calibration must never use test split data.")
    return fit_platt_scaling(val_logits, val_labels)
