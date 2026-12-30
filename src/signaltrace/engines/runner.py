"""Job runner for executing engines with policy enforcement, caching, and persistence."""

import random
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from signaltrace.audit.log import append_audit_entry
from signaltrace.core.hashing import content_hash
from signaltrace.core.logging import get_logger
from signaltrace.core.schemas import (
    Claim,
    Decision,
    EngineResult,
    EngineStatus,
    Quality,
    Role,
    Uncertainty,
)
from signaltrace.engines.base import (
    EngineContext,
    EngineInputs,
    EngineRegistry,
    build_engine_result,
    sanitize_claim_for_engine,
)
from signaltrace.policy.auth import Principal, require_role
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.models import RequestDeclaration
from signaltrace.store.models import EngineRunRow


@dataclass(frozen=True)
class JobRunOutcome:
    """Result of executing or retrieving a cached engine run."""

    result: EngineResult
    from_cache: bool
    blocked_by_policy: bool


class EngineJobRunner:
    """Executes registered engines behind PolicyGate with deterministic result caching."""

    def __init__(self, *, registry: EngineRegistry, gate: PolicyGate) -> None:
        self._registry = registry
        self._gate = gate
        self._logger = get_logger("signaltrace.engines.runner")

    def _find_cached(
        self,
        session: Session,
        *,
        engine_name: str,
        engine_version: str,
        config_hash: str,
        seed: int,
        media_sha256s: list[str],
        claim_id: str | None,
    ) -> EngineRunRow | None:
        rows = session.execute(
            select(EngineRunRow).where(
                EngineRunRow.engine_name == engine_name,
                EngineRunRow.engine_version == engine_version,
                EngineRunRow.config_hash == config_hash,
                EngineRunRow.seed == seed,
            )
        ).scalars().all()
        target_media = sorted(media_sha256s)
        for row in rows:
            if sorted(row.media_sha256s) == target_media and row.claim_id == claim_id:
                return row
        return None

    def _row_to_result(self, row: EngineRunRow) -> EngineResult:
        return EngineResult(
            id=row.id,
            engine_name=row.engine_name,
            engine_version=row.engine_version,
            config=row.config,
            config_hash=row.config_hash,
            seed=row.seed,
            media_sha256s=row.media_sha256s,
            claim_id=row.claim_id,
            status=EngineStatus(row.status),
            quality=Quality(row.quality),
            quality_score=row.quality_score,
            reasons=row.reasons,
            likelihood=None,
            summary=row.summary,
            uncertainty=Uncertainty.model_validate(row.uncertainty),
            source_tags=row.source_tags,
            runtime_seconds=row.runtime_seconds,
            created_at=row.created_at,
            output_hash=row.output_hash,
        )

    def run_engine(
        self,
        *,
        session: Session,
        principal: Principal,
        declaration: RequestDeclaration,
        engine_name: str,
        inputs: EngineInputs,
        claim: Claim | None,
        raw_config: dict[str, Any] | None = None,
        seed: int = 0,
        references: dict[str, Any] | None = None,
    ) -> JobRunOutcome:
        """Enforce RBAC + PolicyGate, check cache, run engine, and persist result."""
        require_role(principal, {Role.analyst, Role.researcher, Role.admin})
        engine = self._registry.get(engine_name)
        cfg = engine.ConfigModel.model_validate(raw_config or {})
        cfg_hash = content_hash(cfg.model_dump(mode="json"))

        pre = self._gate.evaluate_pre(session, principal=principal, declaration=declaration)
        if pre.decision != Decision.allow:
            blocked_res = build_engine_result(
                engine=engine,
                inputs=inputs,
                claim=sanitize_claim_for_engine(claim),
                config=cfg,
                seed=seed,
                status=EngineStatus.failed,
                quality=Quality.unusable,
                quality_score=0.0,
                reasons=[f"policy_blocked:{pre.decision.value}", *pre.rule_ids],
                likelihood=None,
                summary={},
                runtime_seconds=0.0,
            )
            return JobRunOutcome(result=blocked_res, from_cache=False, blocked_by_policy=True)

        safe_claim = sanitize_claim_for_engine(claim)
        claim_id = safe_claim.id if safe_claim else None

        cached = self._find_cached(
            session,
            engine_name=engine.name,
            engine_version=engine.version,
            config_hash=cfg_hash,
            seed=seed,
            media_sha256s=inputs.media_sha256s,
            claim_id=claim_id,
        )
        if cached is not None:
            return JobRunOutcome(
                result=self._row_to_result(cached),
                from_cache=True,
                blocked_by_policy=False,
            )

        ctx = EngineContext(
            seed=seed,
            rng=random.Random(seed),
            logger=get_logger(f"signaltrace.engines.{engine.name}"),
            references=references or {},
        )

        start = time.perf_counter()
        try:
            app = engine.applicable(inputs, safe_claim, cfg)
            if not app.applicable:
                res = build_engine_result(
                    engine=engine,
                    inputs=inputs,
                    claim=safe_claim,
                    config=cfg,
                    seed=seed,
                    status=EngineStatus.not_applicable,
                    quality=app.quality,
                    quality_score=None,
                    reasons=app.reasons or ["not_applicable"],
                    likelihood=None,
                    summary={},
                    runtime_seconds=time.perf_counter() - start,
                )
            else:
                res = engine.run(inputs, safe_claim, cfg, ctx)
        except Exception as exc:
            self._logger.warning("Engine %s failed: %s", engine.name, exc)
            res = build_engine_result(
                engine=engine,
                inputs=inputs,
                claim=safe_claim,
                config=cfg,
                seed=seed,
                status=EngineStatus.failed,
                quality=Quality.unusable,
                quality_score=0.0,
                reasons=[f"exception:{type(exc).__name__}: {exc}"],
                likelihood=None,
                summary={},
                runtime_seconds=time.perf_counter() - start,
            )

        row = EngineRunRow(
            id=res.id,
            engine_name=res.engine_name,
            engine_version=res.engine_version,
            config=res.config,
            config_hash=res.config_hash,
            seed=res.seed,
            media_sha256s=res.media_sha256s,
            claim_id=res.claim_id,
            status=res.status.value,
            quality=res.quality.value,
            quality_score=res.quality_score,
            reasons=res.reasons,
            likelihood_uri=None,
            summary=res.summary,
            uncertainty=res.uncertainty.model_dump(mode="json"),
            source_tags=res.source_tags,
            runtime_seconds=res.runtime_seconds,
            created_at=res.created_at,
            output_hash=res.output_hash,
        )
        session.add(row)
        session.flush()

        append_audit_entry(
            session,
            actor=principal.actor,
            role=principal.role,
            action="engine.run",
            object_type="engine_result",
            object_id=res.id,
            payload={
                "engine_name": res.engine_name,
                "engine_version": res.engine_version,
                "config_hash": res.config_hash,
                "seed": res.seed,
                "status": res.status.value,
                "output_hash": res.output_hash,
            },
            ts=res.created_at,
        )
        return JobRunOutcome(result=res, from_cache=False, blocked_by_policy=False)
