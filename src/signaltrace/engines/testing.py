"""Dummy, declining, and failing engines for testing the engine framework."""

from typing import ClassVar

from pydantic import BaseModel

from signaltrace.core.schemas import (
    Claim,
    EngineResult,
    EngineStatus,
    MediaKind,
    Quality,
)
from signaltrace.engines.base import (
    Applicability,
    Engine,
    EngineContext,
    EngineInputs,
    build_engine_result,
)


class DummyConfig(BaseModel):
    factor: float = 1.0


class DummyEngine(Engine[DummyConfig]):
    """Deterministic test engine that always returns status=ok."""

    name = "dummy"
    version = "0.1.0"
    level = "L1"
    supported_media: ClassVar[set[MediaKind]] = {
        MediaKind.image,
        MediaKind.video,
        MediaKind.audio,
    }
    source_tags: ClassVar[set[str]] = {"test.dummy"}
    ConfigModel = DummyConfig

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: DummyConfig,
    ) -> Applicability:
        return Applicability(applicable=True, quality=Quality.reliable, reasons=[])

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: DummyConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        return build_engine_result(
            engine=self,
            inputs=inputs,
            claim=claim,
            config=cfg,
            seed=ctx.seed,
            status=EngineStatus.ok,
            quality=Quality.reliable,
            quality_score=1.0,
            reasons=[],
            likelihood=None,
            summary={"factor": cfg.factor, "sample": ctx.rng.random()},
            runtime_seconds=0.0,
        )


class EmptyConfig(BaseModel):
    pass


class DecliningEngine(Engine[EmptyConfig]):
    """Test engine that declines early with not_applicable."""

    name = "declining"
    version = "0.1.0"
    level = "L1"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.image}
    source_tags: ClassVar[set[str]] = {"test.declining"}
    ConfigModel = EmptyConfig

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: EmptyConfig,
    ) -> Applicability:
        return Applicability(
            applicable=False,
            quality=Quality.unusable,
            reasons=["no_usable_signal"],
        )

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: EmptyConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        raise AssertionError("run() must not be called when applicable() returns False")


class FailingEngine(Engine[EmptyConfig]):
    """Test engine that raises an exception to verify failure recording."""

    name = "failing"
    version = "0.1.0"
    level = "L1"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.image}
    source_tags: ClassVar[set[str]] = {"test.failing"}
    ConfigModel = EmptyConfig

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: EmptyConfig,
    ) -> Applicability:
        return Applicability(applicable=True, quality=Quality.reliable, reasons=[])

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: EmptyConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        raise RuntimeError("simulated engine crash")
