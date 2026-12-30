"""Rule-based abstention selector (docs/FUSION.md section 7)."""

from signaltrace.core.schemas import EngineResult, EngineStatus, EvidenceRecord, InfoGain, Quality


def select_abstention(
    *,
    probability: float | None,
    usable_results: list[EngineResult],
    evidence_records: list[EvidenceRecord],
    groups: dict[str, str],
    info_gain: InfoGain | None,
    n_min: int = 2,
    tau_conf: float = 0.7,
    delta_bits: float = 0.1,
    conflict_log_lr_threshold: float = 1.0,
) -> tuple[bool, list[str]]:
    """Evaluate all 5 abstention rules from FUSION.md section 7."""
    reasons: list[str] = []

    if not usable_results:
        reasons.append("no_usable_engines")
        return True, reasons

    usable_groups = {groups[r.id] for r in usable_results if r.id in groups}
    if len(usable_groups) < n_min:
        reasons.append("fewer_than_n_min_usable_groups")

    if probability is not None and max(probability, 1.0 - probability) < tau_conf:
        reasons.append("confidence_below_tau_conf")

    if info_gain is not None:
        net_bits = info_gain.bits - (info_gain.control_bits or 0.0)
        if net_bits < delta_bits:
            reasons.append("info_gain_below_delta_bits")

    # Rule 4: strong supports and strong contradicts from different groups, neither dominating
    usable_ids = {r.id for r in usable_results}
    strong_sup_groups: set[str] = set()
    strong_con_groups: set[str] = set()
    max_sup = 0.0
    max_con = 0.0
    for ev in evidence_records:
        if ev.engine_result_id not in usable_ids or ev.log_lr is None:
            continue
        grp = ev.dependency_group or ev.engine_result_id
        if ev.log_lr >= conflict_log_lr_threshold:
            strong_sup_groups.add(grp)
            max_sup = max(max_sup, ev.log_lr)
        elif ev.log_lr <= -conflict_log_lr_threshold:
            strong_con_groups.add(grp)
            max_con = max(max_con, abs(ev.log_lr))

    if strong_sup_groups and strong_con_groups and strong_sup_groups != strong_con_groups:
        ratio = min(max_sup, max_con) / max(max_sup, max_con, 1e-9)
        if ratio >= 0.5:
            reasons.append("unresolved_conflict")

    # Rule 5: every usable engine has quality degraded
    if all(
        r.status == EngineStatus.degraded or r.quality == Quality.unknown for r in usable_results
    ):
        reasons.append("all_usable_engines_degraded")

    return len(reasons) > 0, reasons
