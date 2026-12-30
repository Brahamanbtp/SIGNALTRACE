"""Markdown and HTML report generator from stored records only (PRD FR-5.2)."""

import html
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from signaltrace.core.schemas import Role, VerdictState
from signaltrace.core.time import format_utc_z
from signaltrace.policy.auth import Principal, require_role
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.models import PostAnalysisInput
from signaltrace.store.models import (
    AuditLogRow,
    CaseRow,
    ClaimRow,
    EngineRunRow,
    EvidenceRecordRow,
    VerdictRow,
)


def generate_report(
    *,
    session: Session,
    gate: PolicyGate,
    principal: Principal,
    case_id: str,
    fmt: Literal["markdown", "html"] = "markdown",
) -> str:
    """Build a Markdown or HTML report from stored DB records and pass post-gate."""
    require_role(principal, {Role.analyst, Role.researcher, Role.admin})

    case_row = session.execute(
        select(CaseRow).where(CaseRow.id == case_id)
    ).scalar_one_or_none()
    if case_row is None:
        raise ValueError(f"Case '{case_id}' not found.")

    claims = session.execute(
        select(ClaimRow).where(ClaimRow.case_id == case_id)
    ).scalars().all()
    audit_rows = session.execute(
        select(AuditLogRow).order_by(AuditLogRow.seq.asc())
    ).scalars().all()

    lines: list[str] = [
        f"# SIGNALTRACE Verification Report: Case {case_row.id}",
        "",
        f"- **Mode:** `{case_row.mode}`",
        f"- **Media SHA-256:** {', '.join(f'`{m}`' for m in case_row.media_sha256s)}",
        f"- **Created:** `{format_utc_z(case_row.created_at)}` by `{case_row.created_by}`",
        "",
    ]

    last_verdict_state = VerdictState.inconclusive
    for claim in claims:
        lines.append(f"## Claim `{claim.id}` ({claim.type})")
        if claim.statement:
            lines.append(f"- **Statement:** {claim.statement}")

        verdicts = session.execute(
            select(VerdictRow)
            .where(VerdictRow.claim_id == claim.id)
            .order_by(VerdictRow.created_at.desc())
        ).scalars().all()
        if verdicts:
            v = verdicts[0]
            last_verdict_state = VerdictState(v.state)
            lines.append(f"- **Verdict:** `{v.state}` (method: `{v.method}`)")
            if v.probability is not None:
                lines.append(f"- **Calibrated Probability:** {v.probability:.4f}")
            if v.abstain_reasons:
                lines.append(f"- **Abstain Reasons:** {', '.join(v.abstain_reasons)}")
            if v.info_gain:
                ig = v.info_gain
                lines.append(
                    f"- **Information Gain:** {ig.get('bits', 0.0):.3f} bits "
                    f"(N0={ig.get('n0')}, N1={ig.get('n1')})"
                )
        else:
            lines.append("- **Verdict:** `inconclusive` (no verdict recorded)")

        lines.append("")
        lines.append("### Engine Findings, Uncertainty, and Limits")
        ev_rows = session.execute(
            select(EvidenceRecordRow).where(EvidenceRecordRow.claim_id == claim.id)
        ).scalars().all()
        for ev in ev_rows:
            run_row = session.execute(
                select(EngineRunRow).where(EngineRunRow.id == ev.engine_result_id)
            ).scalar_one_or_none()
            eng_label = (
                f"{run_row.engine_name} v{run_row.engine_version}"
                if run_row
                else ev.engine_result_id
            )
            lines.append(
                f"- **{eng_label}**: relation=`{ev.relation}`, "
                f"log_lr={ev.log_lr}, group=`{ev.dependency_group}`"
            )
            if run_row:
                lines.append(
                    f"  - Status: `{run_row.status}`, Quality: `{run_row.quality}` "
                    f"(score={run_row.quality_score})"
                )
                lines.append(f"  - Uncertainty: `{run_row.uncertainty}`")
            if ev.limits:
                lines.append(f"  - Limits: {'; '.join(ev.limits)}")
        lines.append("")

    lines.append("## Processing Log")
    for a in audit_rows:
        lines.append(
            f"- `seq={a.seq}` `{format_utc_z(a.ts)}` `{a.actor}` `{a.action}` "
            f"`{a.object_type}:{a.object_id}` `hash={a.entry_hash[:12]}...`"
        )

    raw_md = "\n".join(lines) + "\n"
    post_out = gate.evaluate_post(
        session,
        principal=principal,
        payload=PostAnalysisInput(
            is_consented_or_claimed=True,
            verdict_state=last_verdict_state,
            report_text=raw_md,
            clues=[],
            grid_resolution_m=1000.0,
        ),
    )
    sanitized_md = post_out.sanitized_report_text
    if fmt == "markdown":
        return sanitized_md

    escaped = html.escape(sanitized_md)
    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"en\">\n"
        "<head><meta charset=\"utf-8\"><title>SIGNALTRACE Report</title></head>\n"
        "<body>\n"
        f"<pre>{escaped}</pre>\n"
        "</body>\n"
        "</html>\n"
    )
