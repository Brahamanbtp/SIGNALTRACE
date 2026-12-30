"""Case, claim, and verdict persistence helpers."""

import uuid

from sqlalchemy.orm import Session

from signaltrace.audit.log import append_audit_entry
from signaltrace.core.schemas import (
    Case,
    Claim,
    ClaimType,
    EvidenceRecord,
    Mode,
    Place,
    Role,
    TimeRange,
    Verdict,
)
from signaltrace.core.time import utc_now
from signaltrace.policy.auth import Principal, require_role
from signaltrace.store.models import (
    CaseRow,
    ClaimRow,
    EvidenceRecordRow,
    VerdictRow,
)


def create_case_with_claim(
    *,
    session: Session,
    principal: Principal,
    mode: Mode,
    media_sha256s: list[str],
    claim_type: ClaimType,
    place: Place | None = None,
    time: TimeRange | None = None,
    statement: str | None = None,
    is_known_false: bool | None = None,
) -> tuple[Case, Claim]:
    """Create and persist a Case and an initial Claim, logging both to audit_log."""
    require_role(principal, {Role.analyst, Role.researcher, Role.admin})
    now = utc_now()
    case_id = str(uuid.uuid4())
    claim_id = str(uuid.uuid4())

    case_row = CaseRow(
        id=case_id,
        mode=mode.value,
        media_sha256s=list(media_sha256s),
        claim_ids=[claim_id],
        created_by=principal.actor,
        created_at=now,
    )
    claim_row = ClaimRow(
        id=claim_id,
        case_id=case_id,
        type=claim_type.value,
        place=place.model_dump(mode="json") if place else None,
        time=time.model_dump(mode="json") if time else None,
        statement=statement,
        is_known_false=is_known_false,
        created_by=principal.actor,
        created_at=now,
    )
    session.add(case_row)
    session.add(claim_row)
    session.flush()

    append_audit_entry(
        session,
        actor=principal.actor,
        role=principal.role,
        action="case.create",
        object_type="case",
        object_id=case_id,
        payload={"mode": mode.value, "media_sha256s": media_sha256s, "claim_id": claim_id},
        ts=now,
    )

    case = Case(
        id=case_id,
        mode=mode,
        media_sha256s=list(media_sha256s),
        claim_ids=[claim_id],
        created_by=principal.actor,
        created_at=now,
    )
    claim = Claim(
        id=claim_id,
        case_id=case_id,
        type=claim_type,
        place=place,
        time=time,
        statement=statement,
        is_known_false=is_known_false,
        created_by=principal.actor,
        created_at=now,
    )
    return case, claim


def persist_fusion_results(
    *,
    session: Session,
    verdict: Verdict,
    evidence_records: list[EvidenceRecord],
) -> None:
    """Persist EvidenceRecords and Verdict to the database."""
    for ev in evidence_records:
        session.add(
            EvidenceRecordRow(
                id=ev.id,
                engine_result_id=ev.engine_result_id,
                media_sha256s=ev.media_sha256s,
                claim_id=ev.claim_id,
                relation=ev.relation.value,
                log_lr=ev.log_lr,
                strength_note=ev.strength_note,
                limits=ev.limits,
                derived_from=ev.derived_from,
                dependency_group=ev.dependency_group,
                created_at=ev.created_at,
            )
        )
    session.add(
        VerdictRow(
            id=verdict.id,
            claim_id=verdict.claim_id,
            method=verdict.method,
            state=verdict.state.value,
            probability=verdict.probability,
            abstain_reasons=verdict.abstain_reasons,
            contributions=[c.model_dump(mode="json") for c in verdict.contributions],
            info_gain=verdict.info_gain.model_dump(mode="json") if verdict.info_gain else None,
            config=verdict.config,
            config_hash=verdict.config_hash,
            created_at=verdict.created_at,
        )
    )
    session.flush()
