"""Reproduce a stored case from recorded engine runs and verdict configurations (FR-5.3)."""

import math
import random
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from signaltrace.core.logging import get_logger
from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    EngineResult,
    Place,
    Role,
    TimeRange,
    VerdictState,
)
from signaltrace.engines.base import (
    EngineContext,
    EngineInputs,
    EngineRegistry,
    sanitize_claim_for_engine,
)
from signaltrace.fusion.methods import FusionConfig, fuse
from signaltrace.grid.likelihood import CellTimeKey
from signaltrace.policy.auth import Principal, require_role
from signaltrace.policy.gate import PolicyGate
from signaltrace.store.models import ClaimRow, EngineRunRow, VerdictRow


@dataclass(frozen=True)
class ReproduceReport:
    """Comparison between stored results and reproduced execution."""

    identical: bool
    matched_engines: int
    matched_verdicts: int
    mismatches: list[str]


def reproduce_case(
    *,
    session: Session,
    registry: EngineRegistry,
    gate: PolicyGate,
    principal: Principal,
    case_id: str,
    inputs_by_engine: dict[str, EngineInputs],
    domain_keys: list[CellTimeKey],
    claimed_keys: list[CellTimeKey],
) -> ReproduceReport:
    """Re-execute deterministic engines and fusion for case_id and verify identical outputs."""
    require_role(principal, {Role.analyst, Role.researcher, Role.admin})
    _ = gate

    claims = session.execute(
        select(ClaimRow).where(ClaimRow.case_id == case_id)
    ).scalars().all()
    if not claims:
        return ReproduceReport(
            identical=False,
            matched_engines=0,
            matched_verdicts=0,
            mismatches=[f"No claims found for case '{case_id}'."],
        )

    mismatches: list[str] = []
    matched_engines = 0
    matched_verdicts = 0

    for claim_row in claims:
        claim = Claim(
            id=claim_row.id,
            case_id=claim_row.case_id,
            type=ClaimType(claim_row.type),
            place=Place.model_validate(claim_row.place) if claim_row.place else None,
            time=TimeRange.model_validate(claim_row.time) if claim_row.time else None,
            statement=claim_row.statement,
            is_known_false=None,
            created_by=claim_row.created_by,
            created_at=claim_row.created_at,
        )
        safe_claim = sanitize_claim_for_engine(claim)

        stored_runs = session.execute(
            select(EngineRunRow).where(EngineRunRow.claim_id == claim.id)
        ).scalars().all()
        repro_results: list[EngineResult] = []
        for run_row in stored_runs:
            eng = registry.get(run_row.engine_name)
            if eng.version != run_row.engine_version:
                mismatches.append(
                    f"Version mismatch for {run_row.engine_name}: "
                    f"{eng.version} != {run_row.engine_version}"
                )
                continue
            inputs = inputs_by_engine.get(run_row.engine_name)
            if inputs is None:
                mismatches.append(f"Missing inputs for engine '{run_row.engine_name}'.")
                continue

            cfg = eng.ConfigModel.model_validate(run_row.config)
            seed = run_row.seed or 0
            ctx = EngineContext(
                seed=seed,
                rng=random.Random(seed),
                logger=get_logger(f"signaltrace.reproduce.{eng.name}"),
            )
            repro_res = eng.run(inputs, safe_claim, cfg, ctx)
            repro_results.append(repro_res)
            if repro_res.output_hash == run_row.output_hash:
                matched_engines += 1
            else:
                mismatches.append(
                    f"Engine output_hash mismatch for {run_row.engine_name}: "
                    f"{repro_res.output_hash} != {run_row.output_hash}"
                )

        stored_verdicts = session.execute(
            select(VerdictRow).where(VerdictRow.claim_id == claim.id)
        ).scalars().all()
        for v_row in stored_verdicts:
            f_cfg = FusionConfig.model_validate(v_row.config)
            repro_v, _ = fuse(
                claim=claim,
                results=repro_results,
                domain_keys=domain_keys,
                claimed_keys=claimed_keys,
                cfg=f_cfg,
            )
            prob_ok = (
                repro_v.probability is None and v_row.probability is None
            ) or (
                repro_v.probability is not None
                and v_row.probability is not None
                and math.isclose(repro_v.probability, v_row.probability, rel_tol=1e-9)
            )
            if repro_v.state == VerdictState(v_row.state) and prob_ok:
                matched_verdicts += 1
            else:
                mismatches.append(
                    f"Verdict mismatch for claim {claim.id}: "
                    f"{repro_v.state.value}/{repro_v.probability} != "
                    f"{v_row.state}/{v_row.probability}"
                )

    return ReproduceReport(
        identical=len(mismatches) == 0,
        matched_engines=matched_engines,
        matched_verdicts=matched_verdicts,
        mismatches=mismatches,
    )
