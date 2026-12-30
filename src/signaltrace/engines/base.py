"""Engine interface, registry, context, and deterministic result helpers."""

import logging
import random
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar, Generic, Literal, TypeVar

from pydantic import BaseModel

from signaltrace.core.hashing import content_hash
from signaltrace.core.logging import get_logger
from signaltrace.core.schemas import (
    Claim,
    EngineResult,
    EngineStatus,
    Likelihood,
    MediaKind,
    Quality,
    Uncertainty,
)
from signaltrace.core.time import utc_now

ConfigT = TypeVar("ConfigT", bound=BaseModel)


@dataclass(frozen=True)
class EngineInputs:
    """Media identifiers and optional pre-extracted measurements passed to an engine."""

    media_sha256s: list[str]
    media_kinds: set[MediaKind]
    observations: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Applicability:
    """Outcome of Engine.applicable() before any scoring."""

    applicable: bool
    quality: Quality
    reasons: list[str] = field(default_factory=list)


@dataclass
class EngineContext:
    """Deterministic execution context provided to Engine.run()."""

    seed: int
    rng: random.Random
    logger: logging.Logger
    references: dict[str, Any] = field(default_factory=dict)


class Engine(ABC, Generic[ConfigT]):
    """Abstract base class for all SIGNALTRACE evidence engines."""

    name: str
    version: str
    level: Literal["L1", "L2", "L3"]
    supported_media: ClassVar[set[MediaKind]]
    source_tags: ClassVar[set[str]]
    ConfigModel: type[ConfigT]

    @abstractmethod
    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: ConfigT,
    ) -> Applicability:
        """Check whether the engine can run on inputs; decline early if not."""

    @abstractmethod
    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: ConfigT,
        ctx: EngineContext,
    ) -> EngineResult:
        """Execute the engine and return a structured EngineResult."""


def sanitize_claim_for_engine(claim: Claim | None) -> Claim | None:
    """Return a copy of claim with evaluation ground truth (is_known_false) stripped."""
    if claim is None:
        return None
    return claim.model_copy(update={"is_known_false": None})


def compute_engine_cache_key(
    *,
    media_sha256s: list[str],
    engine_name: str,
    engine_version: str,
    config_hash: str,
    seed: int | None,
) -> str:
    """Compute canonical cache key for an engine run."""
    return content_hash(
        {
            "media_sha256s": sorted(media_sha256s),
            "engine_name": engine_name,
            "engine_version": engine_version,
            "config_hash": config_hash,
            "seed": seed,
        }
    )


def build_engine_result(
    *,
    engine: Engine[Any],
    inputs: EngineInputs,
    claim: Claim | None,
    config: BaseModel,
    seed: int | None,
    status: EngineStatus,
    quality: Quality,
    quality_score: float | None,
    reasons: list[str],
    likelihood: Likelihood | None,
    summary: dict[str, Any],
    uncertainty: Uncertainty | None = None,
    runtime_seconds: float = 0.0,
) -> EngineResult:
    """Construct an EngineResult with canonical config_hash and output_hash."""
    config_dict = config.model_dump(mode="json")
    cfg_hash = content_hash(config_dict)
    unc = uncertainty or Uncertainty(
        kind="none",
        low=None,
        high=None,
        level=None,
        note="not_applicable" if status != EngineStatus.ok else "none_provided",
    )
    now = utc_now()
    result_id = str(uuid.uuid4())

    payload_for_hash = {
        "engine_name": engine.name,
        "engine_version": engine.version,
        "config": config_dict,
        "config_hash": cfg_hash,
        "seed": seed,
        "media_sha256s": inputs.media_sha256s,
        "claim_id": claim.id if claim else None,
        "status": status.value,
        "quality": quality.value,
        "quality_score": quality_score,
        "reasons": reasons,
        "likelihood": likelihood.model_dump(mode="json") if likelihood else None,
        "summary": summary,
        "uncertainty": unc.model_dump(mode="json"),
        "source_tags": sorted(engine.source_tags),
    }
    output_hash = content_hash(payload_for_hash)

    return EngineResult(
        id=result_id,
        engine_name=engine.name,
        engine_version=engine.version,
        config=config_dict,
        config_hash=cfg_hash,
        seed=seed,
        media_sha256s=list(inputs.media_sha256s),
        claim_id=claim.id if claim else None,
        status=status,
        quality=quality,
        quality_score=quality_score,
        reasons=list(reasons),
        likelihood=likelihood,
        summary=summary,
        uncertainty=unc,
        source_tags=sorted(engine.source_tags),
        runtime_seconds=runtime_seconds,
        created_at=now,
        output_hash=output_hash,
    )


class EngineRegistry:
    """Registry of available evidence engines."""

    def __init__(self) -> None:
        self._engines: dict[str, Engine[Any]] = {}

    def register(self, engine: Engine[Any]) -> None:
        """Register an engine instance by its unique name."""
        if engine.name in self._engines:
            raise ValueError(f"Engine '{engine.name}' is already registered.")
        self._engines[engine.name] = engine

    def get(self, name: str) -> Engine[Any]:
        """Retrieve a registered engine by name."""
        if name not in self._engines:
            raise KeyError(f"Engine '{name}' is not registered.")
        return self._engines[name]

    def list_specs(self) -> list[dict[str, Any]]:
        """Return metadata and config JSON Schema for every registered engine."""
        specs: list[dict[str, Any]] = []
        for name in sorted(self._engines):
            eng = self._engines[name]
            specs.append(
                {
                    "name": eng.name,
                    "version": eng.version,
                    "level": eng.level,
                    "supported_media": sorted(m.value for m in eng.supported_media),
                    "source_tags": sorted(eng.source_tags),
                    "config_schema": eng.ConfigModel.model_json_schema(),
                }
            )
        return specs


def default_context(seed: int = 0) -> EngineContext:
    """Build a deterministic EngineContext with a seeded RNG and project logger."""
    return EngineContext(
        seed=seed,
        rng=random.Random(seed),
        logger=get_logger("signaltrace.engines"),
    )
