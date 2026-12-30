"""Unit tests for the append-only hash-linked audit log."""

from pathlib import Path

import pytest
from sqlalchemy import text

from signaltrace.audit.log import (
    GENESIS_HASH,
    AuditTamperError,
    append_audit_entry,
    verify_audit_chain,
)
from signaltrace.core.schemas import Role
from signaltrace.store.db import create_db_engine, get_session_factory, init_db


def _make_session_factory(tmp_path: Path):  # type: ignore[no-untyped-def]
    db_url = f"sqlite:///{tmp_path / 'audit_test.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    return engine, get_session_factory(engine)


def test_audit_chain_append_and_verify(tmp_path: Path) -> None:
    """Appending entries forms a valid hash chain starting from GENESIS_HASH."""
    engine, session_factory = _make_session_factory(tmp_path)
    try:
        with session_factory() as session:
            e1 = append_audit_entry(
                session,
                actor="analyst1",
                role=Role.analyst,
                action="case.create",
                object_type="case",
                object_id="case-1",
                payload={"mode": "analysis"},
            )
            e2 = append_audit_entry(
                session,
                actor="analyst1",
                role=Role.analyst,
                action="policy.allow",
                object_type="policy_decision",
                object_id="pd-1",
                payload={"rule_ids": ["R1"]},
            )
            session.commit()

            assert e1.seq == 1
            assert e1.prev_hash == GENESIS_HASH
            assert e2.seq == 2
            assert e2.prev_hash == e1.entry_hash

            report = verify_audit_chain(session)
            assert report.valid is True
            assert report.checked_entries == 2
            assert report.first_broken_seq is None
    finally:
        engine.dispose()


def test_audit_chain_detects_tampering_and_reports_first_break(tmp_path: Path) -> None:
    """Tampering with an entry in SQLite is detected and reports the first broken seq."""
    engine, session_factory = _make_session_factory(tmp_path)
    try:
        with session_factory() as session:
            append_audit_entry(
                session,
                actor="analyst1",
                role=Role.analyst,
                action="case.create",
                object_type="case",
                object_id="case-1",
                payload={"step": 1},
            )
            append_audit_entry(
                session,
                actor="analyst1",
                role=Role.analyst,
                action="engine.run",
                object_type="engine_result",
                object_id="er-1",
                payload={"step": 2},
            )
            append_audit_entry(
                session,
                actor="admin1",
                role=Role.admin,
                action="audit.verify",
                object_type="audit",
                object_id="all",
                payload={"step": 3},
            )
            session.commit()

        # Tamper directly via raw SQL with entry seq=2
        with session_factory() as session:
            session.execute(
                text("UPDATE audit_log SET actor = 'attacker' WHERE seq = 2")
            )
            session.commit()

        with session_factory() as session:
            report = verify_audit_chain(session)
            assert report.valid is False
            assert report.first_broken_seq == 2
            assert report.reason is not None

            with pytest.raises(AuditTamperError) as exc_info:
                verify_audit_chain(session, raise_on_error=True)
            assert exc_info.value.seq == 2
    finally:
        engine.dispose()
