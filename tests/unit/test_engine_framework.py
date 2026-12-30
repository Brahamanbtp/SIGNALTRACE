"""Unit tests for the engine framework, registry, job runner, and caching."""

from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel

from signaltrace.audit.log import verify_audit_chain
from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    EngineResult,
    EngineStatus,
    MediaKind,
    Place,
    Quality,
    Role,
    TimeRange,
)
from signaltrace.engines.base import (
    Applicability,
    Engine,
    EngineContext,
    EngineInputs,
    EngineRegistry,
    build_engine_result,
)
from signaltrace.engines.runner import EngineJobRunner
from signaltrace.engines.testing import DecliningEngine, DummyEngine, FailingEngine
from signaltrace.policy.auth import Principal
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.models import Purpose, RequestDeclaration, SubjectType
from signaltrace.store.db import create_db_engine, get_session_factory, init_db
from signaltrace.store.models import EngineRunRow


class _CustomConfig(BaseModel):
    scale: float = 1.0


class _CustomEngine(Engine[_CustomConfig]):
    name = "custom_plugin"
    version = "0.1.0"
    level = "L1"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.image}
    source_tags: ClassVar[set[str]] = {"image.pixels"}
    ConfigModel = _CustomConfig

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: _CustomConfig,
    ) -> Applicability:
        return Applicability(applicable=True, quality=Quality.reliable, reasons=[])

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: _CustomConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        assert claim is None or claim.is_known_false is None
        return build_engine_result(
            engine=self,
            inputs=inputs,
            claim=claim,
            config=cfg,
            seed=ctx.seed,
            status=EngineStatus.ok,
            quality=Quality.reliable,
            quality_score=0.9,
            reasons=[],
            likelihood=None,
            summary={"scale": cfg.scale, "rand": ctx.rng.random()},
            runtime_seconds=0.01,
        )


def _sample_claim(is_known_false: bool | None = True) -> Claim:
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    return Claim(
        id="claim-m4",
        case_id="case-m4",
        type=ClaimType.place,
        place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=500.0),
        time=TimeRange(start_utc=now, end_utc=now),
        statement="Verify public square",
        is_known_false=is_known_false,
        created_by="analyst-1",
        created_at=now,
    )


def _sample_declaration(claim: Claim | None) -> RequestDeclaration:
    return RequestDeclaration(
        purpose=Purpose.claim_verification,
        subject_type=SubjectType.public_place,
        claim=claim,
    )


def test_registry_allows_new_engine_without_core_changes() -> None:
    """New engines register cleanly and expose metadata."""
    registry = EngineRegistry()
    registry.register(_CustomEngine())
    assert registry.get("custom_plugin").version == "0.1.0"
    listed = registry.list_specs()
    assert len(listed) == 1
    assert listed[0]["name"] == "custom_plugin"


def test_runner_caches_reruns_and_is_deterministic(tmp_path: Path) -> None:
    """Rerunning with identical inputs/config/seed hits cache and returns identical output_hash."""
    db_url = f"sqlite:///{tmp_path / 'engines.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)

    registry = EngineRegistry()
    registry.register(DummyEngine())
    gate = PolicyGate.from_default_rules()
    runner = EngineJobRunner(registry=registry, gate=gate)

    claim = _sample_claim(is_known_false=True)
    decl = _sample_declaration(claim)
    inputs = EngineInputs(media_sha256s=["a" * 64], media_kinds={MediaKind.image})
    principal = Principal(actor="analyst-1", role=Role.analyst)

    try:
        with sf() as session:
            r1 = runner.run_engine(
                session=session,
                principal=principal,
                declaration=decl,
                engine_name="dummy",
                inputs=inputs,
                claim=claim,
                raw_config={"factor": 2.0},
                seed=42,
            )
            r2 = runner.run_engine(
                session=session,
                principal=principal,
                declaration=decl,
                engine_name="dummy",
                inputs=inputs,
                claim=claim,
                raw_config={"factor": 2.0},
                seed=42,
            )
            session.commit()

            assert r1.from_cache is False
            assert r2.from_cache is True
            assert r1.result.output_hash == r2.result.output_hash
            assert r1.result.summary == r2.result.summary
            assert session.query(EngineRunRow).count() == 1
            assert verify_audit_chain(session).valid is True
    finally:
        engine.dispose()


def test_declining_and_failing_engines_recorded_explicitly(tmp_path: Path) -> None:
    """Declining returns not_applicable; exceptions are recorded as failed with reason."""
    db_url = f"sqlite:///{tmp_path / 'engines_fail.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)

    registry = EngineRegistry()
    registry.register(DecliningEngine())
    registry.register(FailingEngine())
    registry.register(_CustomEngine())
    gate = PolicyGate.from_default_rules()
    runner = EngineJobRunner(registry=registry, gate=gate)

    claim = _sample_claim(is_known_false=True)
    decl = _sample_declaration(claim)
    inputs = EngineInputs(media_sha256s=["b" * 64], media_kinds={MediaKind.image})
    principal = Principal(actor="analyst-1", role=Role.analyst)

    try:
        with sf() as session:
            dec = runner.run_engine(
                session=session,
                principal=principal,
                declaration=decl,
                engine_name="declining",
                inputs=inputs,
                claim=claim,
                raw_config={},
                seed=0,
            )
            fail = runner.run_engine(
                session=session,
                principal=principal,
                declaration=decl,
                engine_name="failing",
                inputs=inputs,
                claim=claim,
                raw_config={},
                seed=0,
            )
            # Also verify _CustomEngine receives claim with is_known_false stripped
            custom = runner.run_engine(
                session=session,
                principal=principal,
                declaration=decl,
                engine_name="custom_plugin",
                inputs=inputs,
                claim=claim,
                raw_config={"scale": 3.0},
                seed=7,
            )
            session.commit()

            assert dec.result.status == EngineStatus.not_applicable
            assert dec.result.quality == Quality.unusable
            assert len(dec.result.reasons) > 0

            assert fail.result.status == EngineStatus.failed
            assert any("simulated engine crash" in r for r in fail.result.reasons)

            assert custom.result.status == EngineStatus.ok
            assert session.query(EngineRunRow).count() == 3
    finally:
        engine.dispose()


def test_runner_blocks_when_policy_gate_refuses(tmp_path: Path) -> None:
    """Engine never executes when PolicyGate refuses the request."""
    db_url = f"sqlite:///{tmp_path / 'engines_policy.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)

    registry = EngineRegistry()
    registry.register(DummyEngine())
    gate = PolicyGate.from_default_rules()
    runner = EngineJobRunner(registry=registry, gate=gate)

    bad_claim = _sample_claim(is_known_false=None)
    bad_claim = bad_claim.model_copy(update={"statement": "Find where John Doe lives"})
    decl = _sample_declaration(bad_claim)
    inputs = EngineInputs(media_sha256s=["c" * 64], media_kinds={MediaKind.image})
    principal = Principal(actor="analyst-1", role=Role.analyst)

    try:
        with sf() as session:
            outcome = runner.run_engine(
                session=session,
                principal=principal,
                declaration=decl,
                engine_name="dummy",
                inputs=inputs,
                claim=bad_claim,
                raw_config={},
                seed=0,
            )
            session.commit()
            assert outcome.blocked_by_policy is True
            assert outcome.result.status == EngineStatus.failed
            assert session.query(EngineRunRow).count() == 0
    finally:
        engine.dispose()
