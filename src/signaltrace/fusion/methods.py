"""Fusion methods M1 to M4 and verdict mapping (docs/FUSION.md sections 5, 8, 10)."""

import math
import uuid
from typing import Literal

from pydantic import BaseModel, Field

from signaltrace.abstain.selector import select_abstention
from signaltrace.calibration.metrics import CalibrationParams, apply_calibration, sigmoid
from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import (
    Claim,
    Contribution,
    EngineResult,
    EvidenceRecord,
    InfoGain,
    Relation,
    Verdict,
    VerdictState,
)
from signaltrace.core.time import utc_now
from signaltrace.fusion.evidence import (
    build_dependency_groups,
    build_evidence_records,
    compute_claim_log_lr,
    is_usable_result,
)
from signaltrace.grid.likelihood import CellTimeKey, apply_floor, to_log_likelihood_map
from signaltrace.metrics.info_gain import compute_info_gain


class FusionConfig(BaseModel):
    """Configuration for fusion methods M1-M4 and abstention (all defaults placeholders)."""

    method: Literal["average", "product", "corroboration", "dependency_aware"] = "dependency_aware"
    rho: float = Field(default=1.0, ge=0.0, le=1.0)
    eps_floor: float = Field(default=1e-3, ge=0.0)
    delta: float = Field(default=0.2, ge=0.0)
    k: int = Field(default=2, ge=1)
    tau_s: float = Field(default=0.8, ge=0.0, le=1.0)
    tau_c: float = Field(default=0.2, ge=0.0, le=1.0)
    tau_conf: float = Field(default=0.7, ge=0.0, le=1.0)
    n_min: int = Field(default=2, ge=1)
    delta_bits: float = Field(default=0.1)
    control_bits: float | None = None
    calibration_a: float = 1.0
    calibration_b: float = 0.0


def _uniform_prior(domain_keys: list[CellTimeKey]) -> dict[CellTimeKey, float]:
    n = len(domain_keys)
    if n == 0:
        return {}
    u = 1.0 / n
    return {k: u for k in domain_keys}


def _combine_cells_log(
    *,
    usable: list[EngineResult],
    groups: dict[str, str],
    domain_keys: list[CellTimeKey],
    rho: float,
    eps_floor: float,
) -> tuple[dict[CellTimeKey, float], dict[str, float]]:
    """Combine cell-level log-likelihoods with within-group redundancy discount."""
    group_members: dict[str, list[EngineResult]] = {}
    for res in usable:
        if res.likelihood is None:
            continue
        gid = groups[res.id]
        group_members.setdefault(gid, []).append(res)

    combined: dict[CellTimeKey, float] = {k: 0.0 for k in domain_keys}
    weights: dict[str, float] = {}

    for _gid, members in group_members.items():
        n_g = len(members)
        w = 1.0 / (1.0 + (n_g - 1) * rho)
        for res in members:
            weights[res.id] = w
            assert res.likelihood is not None
            floored = apply_floor(res.likelihood, eps=eps_floor)
            lmap = to_log_likelihood_map(floored, domain_keys)
            for k in domain_keys:
                combined[k] += w * lmap[k]

    return combined, weights


def _posterior_from_log(
    *,
    log_lambda: dict[CellTimeKey, float],
    prior: dict[CellTimeKey, float],
) -> dict[CellTimeKey, float]:
    if not prior:
        return {}
    log_unnorm = {
        k: math.log(max(prior[k], 1e-300)) + log_lambda.get(k, 0.0) for k in prior
    }
    max_val = max(log_unnorm.values())
    weights = {k: math.exp(v - max_val) for k, v in log_unnorm.items()}
    total = sum(weights.values())
    if total <= 0.0:
        return dict(prior)
    return {k: w / total for k, w in weights.items()}


def _claim_log_lr_from_cells(
    *,
    log_lambda: dict[CellTimeKey, float],
    domain_keys: list[CellTimeKey],
    claimed_keys: list[CellTimeKey],
    prior: dict[CellTimeKey, float],
) -> float:
    claimed_set = set(claimed_keys)
    s_in = [k for k in domain_keys if k in claimed_set]
    s_out = [k for k in domain_keys if k not in claimed_set]
    if not s_in or not s_out:
        return 0.0

    pi_in = sum(prior.get(k, 0.0) for k in s_in)
    pi_out = sum(prior.get(k, 0.0) for k in s_out)
    if pi_in <= 0.0 or pi_out <= 0.0:
        return 0.0

    max_log = max(log_lambda.get(k, 0.0) for k in domain_keys)
    num = sum((prior[k] / pi_in) * math.exp(log_lambda.get(k, 0.0) - max_log) for k in s_in)
    den = sum((prior[k] / pi_out) * math.exp(log_lambda.get(k, 0.0) - max_log) for k in s_out)
    if num <= 0.0 or den <= 0.0:
        return 0.0
    return math.log(num / den)


def fuse(
    *,
    claim: Claim,
    results: list[EngineResult],
    domain_keys: list[CellTimeKey],
    claimed_keys: list[CellTimeKey],
    prior: dict[CellTimeKey, float] | None = None,
    cfg: FusionConfig | None = None,
) -> tuple[Verdict, list[EvidenceRecord]]:
    """Run fusion method M1-M4 on EngineResults and return (Verdict, EvidenceRecords)."""
    config = cfg or FusionConfig()
    pi = prior if prior is not None else _uniform_prior(domain_keys)

    usable = [r for r in results if is_usable_result(r)]
    groups = build_dependency_groups(usable)
    per_engine: dict[str, tuple[float | None, Relation]] = {
        r.id: compute_claim_log_lr(
            result=r,
            domain_keys=domain_keys,
            claimed_keys=claimed_keys,
            prior=pi,
            eps_floor=config.eps_floor,
            delta=config.delta,
        )
        for r in usable
    }
    evidence_records = build_evidence_records(
        claim=claim,
        results=results,
        log_lrs=per_engine,
        groups=groups,
    )
    ev_by_res = {ev.engine_result_id: ev for ev in evidence_records}

    probability: float | None = None
    gain: InfoGain | None = None
    weights: dict[str, float] = {}
    corroboration_state: VerdictState | None = None

    if usable:
        if config.method == "average":
            scores = [
                sigmoid(val) for val, _ in per_engine.values() if val is not None
            ]
            probability = sum(scores) / len(scores) if scores else None
            for r in usable:
                weights[r.id] = 1.0 / len(usable)
        elif config.method == "corroboration":
            sup_groups: set[str] = set()
            con_groups: set[str] = set()
            for r in usable:
                _, rel = per_engine[r.id]
                gid = groups[r.id]
                weights[r.id] = 1.0
                if rel == Relation.supports:
                    sup_groups.add(gid)
                elif rel == Relation.contradicts:
                    con_groups.add(gid)
            if len(sup_groups) >= config.k and not con_groups:
                corroboration_state = VerdictState.supported
            elif len(con_groups) >= config.k and not sup_groups:
                corroboration_state = VerdictState.contradicted
            else:
                corroboration_state = VerdictState.inconclusive
        else:
            rho = 0.0 if config.method == "product" else config.rho
            log_lambda, weights = _combine_cells_log(
                usable=usable,
                groups=groups,
                domain_keys=domain_keys,
                rho=rho,
                eps_floor=config.eps_floor,
            )
            pi_in = sum(pi.get(k, 0.0) for k in claimed_keys)
            pi_out = max(1e-12, 1.0 - pi_in)
            prior_log_odds = math.log(max(pi_in, 1e-12) / pi_out)
            claim_log_lr = _claim_log_lr_from_cells(
                log_lambda=log_lambda,
                domain_keys=domain_keys,
                claimed_keys=claimed_keys,
                prior=pi,
            )
            probability = apply_calibration(
                claim_log_lr,
                prior_log_odds,
                CalibrationParams(a=config.calibration_a, b=config.calibration_b),
            )
            posterior = _posterior_from_log(log_lambda=log_lambda, prior=pi)
            gain = compute_info_gain(
                posterior=posterior,
                prior=pi,
                control_bits=config.control_bits,
            )

    abstain, abstain_reasons = select_abstention(
        probability=probability,
        usable_results=usable,
        evidence_records=evidence_records,
        groups=groups,
        info_gain=gain,
        n_min=config.n_min,
        tau_conf=config.tau_conf,
        delta_bits=config.delta_bits,
    )

    if abstain:
        state = VerdictState.abstain
    elif corroboration_state is not None:
        state = corroboration_state
    elif probability is not None:
        if probability >= config.tau_s:
            state = VerdictState.supported
        elif probability <= config.tau_c:
            state = VerdictState.contradicted
        else:
            state = VerdictState.inconclusive
    else:
        state = VerdictState.inconclusive

    contributions = [
        Contribution(
            evidence_id=ev_by_res[r.id].id,
            weight=weights.get(r.id, 0.0),
            dependency_group=groups.get(r.id),
        )
        for r in usable
    ]

    cfg_dict = config.model_dump(mode="json")
    verdict = Verdict(
        id=str(uuid.uuid4()),
        claim_id=claim.id,
        method=config.method,
        state=state,
        probability=probability,
        abstain_reasons=abstain_reasons,
        contributions=contributions,
        info_gain=gain,
        config=cfg_dict,
        config_hash=content_hash(cfg_dict),
        created_at=utc_now(),
    )
    return verdict, evidence_records
