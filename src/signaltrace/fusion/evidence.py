"""Per-engine claim log-LR, usability filtering, and dependency grouping (FUSION.md 3-4)."""

import math
import uuid

from signaltrace.core.schemas import (
    Claim,
    EngineResult,
    EngineStatus,
    EvidenceRecord,
    Quality,
    Relation,
)
from signaltrace.core.time import utc_now
from signaltrace.grid.likelihood import CellTimeKey, apply_floor, to_log_likelihood_map


def is_usable_result(result: EngineResult) -> bool:
    """Return True if an EngineResult is usable for fusion (FUSION.md section 3)."""
    if result.status not in (EngineStatus.ok, EngineStatus.degraded):
        return False
    return result.quality not in (Quality.ambiguous, Quality.unusable)


def excluded_reasons(results: list[EngineResult]) -> list[str]:
    """Collect reasons for engines excluded from fusion."""
    reasons: list[str] = []
    for res in results:
        if not is_usable_result(res):
            reasons.append(
                f"excluded:{res.engine_name}:{res.status.value}/{res.quality.value}"
            )
    return reasons


def build_dependency_groups(results: list[EngineResult]) -> dict[str, str]:
    """Assign connected-component dependency group IDs based on source_tags overlap."""
    n = len(results)
    if n == 0:
        return {}

    tag_sets = [set(r.source_tags) for r in results]
    adj: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            if tag_sets[i] & tag_sets[j]:
                adj[i].append(j)
                adj[j].append(i)

    visited = [False] * n
    groups: dict[str, str] = {}
    comp_idx = 0

    for start in range(n):
        if visited[start]:
            continue
        stack = [start]
        visited[start] = True
        members: list[int] = []
        while stack:
            curr = stack.pop()
            members.append(curr)
            for nxt in adj[curr]:
                if not visited[nxt]:
                    visited[nxt] = True
                    stack.append(nxt)

        merged_tags = sorted(set().union(*(tag_sets[m] for m in members)))
        group_name = "+".join(merged_tags) if merged_tags else f"group_{comp_idx}"
        for m in members:
            groups[results[m].id] = group_name
        comp_idx += 1

    return groups


def compute_claim_log_lr(
    *,
    result: EngineResult,
    domain_keys: list[CellTimeKey],
    claimed_keys: list[CellTimeKey],
    prior: dict[CellTimeKey, float],
    eps_floor: float = 1e-3,
    delta: float = 0.2,
) -> tuple[float | None, Relation]:
    """Compute per-engine claim log-LR and Relation over D_e = D intersect support_e."""
    if not is_usable_result(result) or result.likelihood is None:
        return None, Relation.inconclusive

    floored = apply_floor(result.likelihood, eps=eps_floor)
    log_map = to_log_likelihood_map(floored, domain_keys)

    support_set = (
        set(result.likelihood.support_cells)
        if result.likelihood.support_cells is not None
        else {k[0] for k in domain_keys}
    )
    claimed_set = set(claimed_keys)
    s_in = [k for k in domain_keys if k in claimed_set and k[0] in support_set]
    s_out = [k for k in domain_keys if k not in claimed_set and k[0] in support_set]

    if not s_in or not s_out:
        return None, Relation.inconclusive

    # If claimed set lies mostly outside support_e (< 50%), treat as inconclusive.
    if len(s_in) < 0.5 * len(claimed_set):
        return None, Relation.inconclusive

    pi_in_sum = sum(prior.get(k, 0.0) for k in s_in)
    pi_out_sum = sum(prior.get(k, 0.0) for k in s_out)
    if pi_in_sum <= 0.0 or pi_out_sum <= 0.0:
        return None, Relation.inconclusive

    max_log = max(log_map[k] for k in s_in + s_out)
    num = sum((prior[k] / pi_in_sum) * math.exp(log_map[k] - max_log) for k in s_in)
    den = sum((prior[k] / pi_out_sum) * math.exp(log_map[k] - max_log) for k in s_out)
    if num <= 0.0 or den <= 0.0:
        return None, Relation.inconclusive

    log_lr = math.log(num / den)
    if log_lr > delta:
        relation = Relation.supports
    elif log_lr < -delta:
        relation = Relation.contradicts
    else:
        relation = Relation.inconclusive
    return log_lr, relation


def build_evidence_records(
    *,
    claim: Claim,
    results: list[EngineResult],
    log_lrs: dict[str, tuple[float | None, Relation]],
    groups: dict[str, str],
) -> list[EvidenceRecord]:
    """Construct EvidenceRecord objects for every EngineResult."""
    now = utc_now()
    records: list[EvidenceRecord] = []
    for res in results:
        log_lr, relation = log_lrs.get(res.id, (None, Relation.inconclusive))
        raw_limits = res.summary.get("limits", [])
        limits = [str(x) for x in raw_limits] if isinstance(raw_limits, list) else []
        records.append(
            EvidenceRecord(
                id=str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"{claim.id}:{res.id}:{res.output_hash}",
                    )
                ),
                engine_result_id=res.id,
                media_sha256s=list(res.media_sha256s),
                claim_id=claim.id,
                relation=relation,
                log_lr=log_lr,
                strength_note=None if log_lr is not None else "no_likelihood_or_unusable",
                limits=limits,
                derived_from=[],
                dependency_group=groups.get(res.id),
                created_at=now,
            )
        )
    return records
