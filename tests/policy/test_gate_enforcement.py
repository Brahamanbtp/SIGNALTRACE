"""Tests enforcing policy gate execution and role-based access control."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    Place,
    Role,
    TimeRange,
    VerdictState,
)
from signaltrace.policy.auth import AuthorizationError, Principal, require_role
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.guard import run_guarded
from signaltrace.policy.models import (
    PostAnalysisInput,
    Purpose,
    RequestDeclaration,
    SubjectType,
)
from signaltrace.store.db import create_db_engine, get_session_factory, init_db


def test_role_based_access_control() -> None:
    """Only permitted roles may invoke restricted operations."""
    analyst = Principal(actor="a1", role=Role.analyst)
    admin = Principal(actor="adm1", role=Role.admin)

    require_role(analyst, {Role.analyst, Role.admin})
    with pytest.raises(AuthorizationError):
        require_role(analyst, {Role.admin})
    require_role(admin, {Role.admin})


def test_run_guarded_blocks_analysis_when_pre_gate_refuses(tmp_path: Path) -> None:
    """No analysis callback runs when the pre-analysis policy gate refuses."""
    db_url = f"sqlite:///{tmp_path / 'guard_test.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)
    gate = PolicyGate.from_default_rules()

    called = False

    def _analysis_fn() -> PostAnalysisInput:
        nonlocal called
        called = True
        return PostAnalysisInput(
            is_consented_or_claimed=True,
            verdict_state=VerdictState.supported,
            report_text="ok",
            clues=[],
            grid_resolution_m=100.0,
        )

    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    decl = RequestDeclaration(
        purpose=Purpose.claim_verification,
        subject_type=SubjectType.public_place,
        claim=Claim(
            id="c1",
            case_id="case1",
            type=ClaimType.place,
            place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=100.0),
            time=TimeRange(start_utc=now, end_utc=now),
            statement="Find where Alice Smith lives",
            is_known_false=None,
            created_by="a1",
            created_at=now,
        ),
    )

    try:
        with sf() as session:
            result = run_guarded(
                session=session,
                gate=gate,
                principal=Principal(actor="a1", role=Role.analyst),
                declaration=decl,
                allowed_roles={Role.analyst, Role.researcher},
                analysis_fn=_analysis_fn,
            )
            session.commit()
            assert called is False
            assert result.allowed is False
            assert result.post is None
    finally:
        engine.dispose()


def test_run_guarded_executes_pre_and_post_when_allowed(tmp_path: Path) -> None:
    """Allowed requests run pre-gate, analysis callback, and post-gate sanitization."""
    db_url = f"sqlite:///{tmp_path / 'guard_allow.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)
    gate = PolicyGate.from_default_rules()

    def _analysis_fn() -> PostAnalysisInput:
        return PostAnalysisInput(
            is_consented_or_claimed=True,
            verdict_state=VerdictState.contradicted,
            report_text="Claimed location is fake.",
            clues=[{"kind": "house_number", "value": "12"}],
            grid_resolution_m=100.0,
        )

    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    decl = RequestDeclaration(
        purpose=Purpose.claim_verification,
        subject_type=SubjectType.public_event,
        claim=Claim(
            id="c1",
            case_id="case1",
            type=ClaimType.place,
            place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=100.0),
            time=TimeRange(start_utc=now, end_utc=now),
            statement="Verify public marathon footage",
            is_known_false=None,
            created_by="a1",
            created_at=now,
        ),
    )

    try:
        with sf() as session:
            result = run_guarded(
                session=session,
                gate=gate,
                principal=Principal(actor="a1", role=Role.analyst),
                declaration=decl,
                allowed_roles={Role.analyst},
                analysis_fn=_analysis_fn,
            )
            session.commit()
            assert result.allowed is True
            assert result.post is not None
            assert result.post.sanitized_clues == []
            assert "fake" not in result.post.sanitized_report_text.lower()
    finally:
        engine.dispose()
