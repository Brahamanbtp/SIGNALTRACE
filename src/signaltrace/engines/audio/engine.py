"""Audio events and species engine (docs/ENGINES.md section 7)."""

from dataclasses import asdict
from typing import Any, ClassVar

import numpy as np
from pydantic import BaseModel, Field

from signaltrace.core.schemas import (
    Claim,
    EngineResult,
    EngineStatus,
    MediaKind,
    Quality,
)
from signaltrace.engines.audio.backends import BirdNetWrapper, PannsWrapper
from signaltrace.engines.base import (
    Applicability,
    Engine,
    EngineContext,
    EngineInputs,
    build_engine_result,
)


class AudioEventsConfig(BaseModel):
    """Configuration for AudioEventsEngine (all thresholds configurable)."""

    min_duration_s: float = Field(default=2.0, gt=0.0)
    clipping_threshold: float = Field(default=0.99, gt=0.0, le=1.0)
    max_clipping_fraction: float = Field(default=0.05, ge=0.0, le=1.0)


class AudioEventsEngine(Engine[AudioEventsConfig]):
    """L2 engine wrapping PANNs and BirdNET without location filtering."""

    name = "audio_events"
    version = "0.1.0"
    level = "L2"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.audio, MediaKind.video}
    source_tags: ClassVar[set[str]] = {"audio.stream"}
    ConfigModel = AudioEventsConfig

    def _get_audio(self, inputs: EngineInputs) -> tuple[Any, int] | None:
        samples = inputs.extra.get("audio_samples")
        sr = inputs.extra.get("sample_rate_hz")
        if samples is None or not isinstance(sr, int) or sr <= 0:
            return None
        return samples, sr

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: AudioEventsConfig,
    ) -> Applicability:
        _ = claim, cfg
        if self._get_audio(inputs) is None:
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["no_audio_samples_provided"],
            )
        return Applicability(applicable=True, quality=Quality.reliable, reasons=[])

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: AudioEventsConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        audio = self._get_audio(inputs)
        if audio is None:
            return build_engine_result(
                engine=self,
                inputs=inputs,
                claim=claim,
                config=cfg,
                seed=ctx.seed,
                status=EngineStatus.not_applicable,
                quality=Quality.unusable,
                quality_score=None,
                reasons=["no_audio_samples_provided"],
                likelihood=None,
                summary={},
                runtime_seconds=0.0,
            )

        samples, sr = audio
        arr = np.asarray(samples, dtype=np.float64)
        duration_s = float(len(arr)) / float(sr)
        clip_frac = float(np.mean(np.abs(arr) >= cfg.clipping_threshold)) if len(arr) else 0.0

        status = EngineStatus.ok
        quality = Quality.reliable
        q_score = 0.85
        reasons: list[str] = []

        if duration_s < cfg.min_duration_s:
            status = EngineStatus.degraded
            quality = Quality.ambiguous
            q_score = 0.35
            reasons.append("clip_shorter_than_minimum")

        if clip_frac > cfg.max_clipping_fraction:
            status = EngineStatus.degraded
            quality = Quality.ambiguous
            q_score = min(q_score, 0.35)
            reasons.append("audio_clipping_detected")

        panns = ctx.references.get("panns_wrapper")
        birdnet = ctx.references.get("birdnet_wrapper")
        panns_wrap = panns if isinstance(panns, PannsWrapper) else PannsWrapper()
        birdnet_wrap = birdnet if isinstance(birdnet, BirdNetWrapper) else BirdNetWrapper()

        events = panns_wrap.detect(arr, sr)
        species = birdnet_wrap.detect(arr, sr)

        # Species range data is not yet licensed/configured, so report hints without likelihood.
        return build_engine_result(
            engine=self,
            inputs=inputs,
            claim=claim,
            config=cfg,
            seed=ctx.seed,
            status=status,
            quality=quality,
            quality_score=q_score,
            reasons=reasons,
            likelihood=None,
            summary={
                "duration_s": duration_s,
                "clipping_fraction": clip_frac,
                "events": [asdict(e) for e in events],
                "species_hints": [asdict(s) for s in species],
                "confidence_status": "uncalibrated",
                "limits": [
                    "Event and species confidences are uncalibrated.",
                    "Species detections are hints only until range data licence is settled.",
                    "BirdNET location filter is disabled to avoid circular claim confirmation.",
                ],
            },
            runtime_seconds=0.0,
        )
