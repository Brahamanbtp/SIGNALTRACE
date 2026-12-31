"""Label sealing and unsealing protocol (docs/EVALUATION.md section 5)."""

import json
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from signaltrace.audit.log import append_audit_entry
from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import Role, SealedLabels, TruthLabel
from signaltrace.core.time import utc_now
from signaltrace.policy.auth import Principal, require_role
from signaltrace.store.models import SealedLabelsRow


class SealTamperError(RuntimeError):
    """Raised when unsealing detects that labels changed after sealing."""


def seal_labels(
    *,
    session: Session,
    principal: Principal,
    labels: list[TruthLabel],
    dataset_version: str,
    labels_path: Path,
) -> SealedLabels:
    """Write canonical labels JSON, compute SHA-256 seal_hash, and record in DB/audit."""
    require_role(principal, {Role.researcher, Role.admin})
    labels_path.parent.mkdir(parents=True, exist_ok=True)
    raw_dicts = [lbl.model_dump(mode="json") for lbl in labels]
    seal_hash = content_hash(raw_dicts)
    labels_path.write_text(
        json.dumps(raw_dicts, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    now = utc_now()
    seal_id = str(uuid.uuid4())
    session.add(
        SealedLabelsRow(
            id=seal_id,
            dataset_version=dataset_version,
            seal_hash=seal_hash,
            labels_uri=str(labels_path),
            sealed_at=now,
            unsealed_at=None,
        )
    )
    session.flush()

    append_audit_entry(
        session,
        actor=principal.actor,
        role=principal.role,
        action="eval.seal",
        object_type="sealed_labels",
        object_id=seal_id,
        payload={"dataset_version": dataset_version, "seal_hash": seal_hash},
        ts=now,
    )
    return SealedLabels(
        id=seal_id,
        dataset_version=dataset_version,
        seal_hash=seal_hash,
        labels_uri=str(labels_path),
        sealed_at=now,
        unsealed_at=None,
    )


def unseal_labels(
    *,
    session: Session,
    principal: Principal,
    seal_id: str,
    labels_path: Path | None = None,
) -> list[TruthLabel]:
    """Verify SHA-256 of sealed labels before returning TruthLabel objects."""
    require_role(principal, {Role.researcher, Role.admin})
    row = session.execute(
        select(SealedLabelsRow).where(SealedLabelsRow.id == seal_id)
    ).scalar_one_or_none()
    if row is None:
        raise ValueError(f"SealedLabels '{seal_id}' not found.")

    path = labels_path if labels_path is not None else Path(row.labels_uri)
    raw_dicts = json.loads(path.read_text(encoding="utf-8"))
    actual_hash = content_hash(raw_dicts)
    if actual_hash != row.seal_hash:
        raise SealTamperError(
            f"Sealed labels hash mismatch: expected {row.seal_hash}, got {actual_hash}."
        )

    now = utc_now()
    row.unsealed_at = now
    session.flush()

    append_audit_entry(
        session,
        actor=principal.actor,
        role=principal.role,
        action="eval.unseal",
        object_type="sealed_labels",
        object_id=seal_id,
        payload={"seal_hash": row.seal_hash, "verified": True},
        ts=now,
    )
    return [TruthLabel.model_validate(d) for d in raw_dicts]
