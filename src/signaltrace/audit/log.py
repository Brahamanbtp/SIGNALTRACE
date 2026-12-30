"""Append-only hash-linked audit log and chain verification."""

import argparse
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import AuditEntry, Role
from signaltrace.core.time import ensure_utc, utc_now
from signaltrace.store.db import create_db_engine, get_session_factory
from signaltrace.store.models import AuditLogRow

GENESIS_HASH = "0" * 64


class AuditTamperError(Exception):
    """Raised when audit chain verification fails."""

    def __init__(self, seq: int, reason: str) -> None:
        self.seq = seq
        self.reason = reason
        super().__init__(f"Audit chain broken at seq={seq}: {reason}")


@dataclass(frozen=True)
class AuditVerificationReport:
    """Outcome of walking and verifying the audit_log hash chain."""

    valid: bool
    checked_entries: int
    first_broken_seq: int | None
    reason: str | None


def compute_entry_hash(
    *,
    seq: int,
    ts: datetime,
    actor: str,
    role: Role | str,
    action: str,
    object_type: str,
    object_id: str,
    payload_hash: str,
    prev_hash: str,
) -> str:
    """Compute canonical SHA-256 entry_hash for an audit log record."""
    role_val = role.value if isinstance(role, Role) else role
    record = {
        "seq": seq,
        "ts": ensure_utc(ts),
        "actor": actor,
        "role": role_val,
        "action": action,
        "object_type": object_type,
        "object_id": object_id,
        "payload_hash": payload_hash,
        "prev_hash": prev_hash,
    }
    return content_hash(record)


def append_audit_entry(
    session: Session,
    *,
    actor: str,
    role: Role,
    action: str,
    object_type: str,
    object_id: str,
    payload: Any,
    ts: datetime | None = None,
) -> AuditEntry:
    """Append a new hash-linked entry to audit_log (append-only)."""
    last_row = session.execute(
        select(AuditLogRow).order_by(AuditLogRow.seq.desc()).limit(1)
    ).scalar_one_or_none()

    next_seq = 1 if last_row is None else last_row.seq + 1
    prev_hash = GENESIS_HASH if last_row is None else last_row.entry_hash
    entry_ts = ensure_utc(ts) if ts is not None else utc_now()
    payload_hash = content_hash(payload)
    entry_hash = compute_entry_hash(
        seq=next_seq,
        ts=entry_ts,
        actor=actor,
        role=role,
        action=action,
        object_type=object_type,
        object_id=object_id,
        payload_hash=payload_hash,
        prev_hash=prev_hash,
    )

    row = AuditLogRow(
        seq=next_seq,
        ts=entry_ts,
        actor=actor,
        role=role.value,
        action=action,
        object_type=object_type,
        object_id=object_id,
        payload_hash=payload_hash,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
    )
    session.add(row)
    session.flush()

    return AuditEntry(
        seq=next_seq,
        ts=entry_ts,
        actor=actor,
        role=role,
        action=action,
        object_type=object_type,
        object_id=object_id,
        payload_hash=payload_hash,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
    )


def verify_audit_chain(
    session: Session,
    *,
    raise_on_error: bool = False,
) -> AuditVerificationReport:
    """Walk the audit_log in seq order and report the first hash-chain break."""
    rows = session.execute(select(AuditLogRow).order_by(AuditLogRow.seq.asc())).scalars().all()
    expected_prev = GENESIS_HASH
    expected_seq = 1

    for idx, row in enumerate(rows):
        if row.seq != expected_seq:
            reason = f"sequence gap or mismatch: expected seq={expected_seq}, got {row.seq}"
            if raise_on_error:
                raise AuditTamperError(row.seq, reason)
            return AuditVerificationReport(
                valid=False,
                checked_entries=idx,
                first_broken_seq=row.seq,
                reason=reason,
            )

        if row.prev_hash != expected_prev:
            reason = "prev_hash does not match previous entry_hash"
            if raise_on_error:
                raise AuditTamperError(row.seq, reason)
            return AuditVerificationReport(
                valid=False,
                checked_entries=idx,
                first_broken_seq=row.seq,
                reason=reason,
            )

        recomputed = compute_entry_hash(
            seq=row.seq,
            ts=row.ts,
            actor=row.actor,
            role=row.role,
            action=row.action,
            object_type=row.object_type,
            object_id=row.object_id,
            payload_hash=row.payload_hash,
            prev_hash=row.prev_hash,
        )
        if row.entry_hash != recomputed:
            reason = "entry_hash mismatch (record contents were modified)"
            if raise_on_error:
                raise AuditTamperError(row.seq, reason)
            return AuditVerificationReport(
                valid=False,
                checked_entries=idx,
                first_broken_seq=row.seq,
                reason=reason,
            )

        expected_prev = row.entry_hash
        expected_seq += 1

    return AuditVerificationReport(
        valid=True,
        checked_entries=len(rows),
        first_broken_seq=None,
        reason=None,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for verifying the audit log hash chain."""
    parser = argparse.ArgumentParser(description="Verify SIGNALTRACE audit log chain.")
    parser.add_argument(
        "--db-url",
        default="sqlite:///data/signaltrace.db",
        help="SQLAlchemy database URL (default: sqlite:///data/signaltrace.db)",
    )
    args = parser.parse_args(argv)

    engine = create_db_engine(args.db_url)
    try:
        session_factory = get_session_factory(engine)
        with session_factory() as session:
            report = verify_audit_chain(session)
    finally:
        engine.dispose()

    if report.valid:
        sys.stdout.write(f"OK: verified {report.checked_entries} audit entries.\n")
        return 0
    sys.stderr.write(
        f"FAILED at seq={report.first_broken_seq}: {report.reason}\n"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
