"""ENF (Electric Network Frequency) engine (docs/ENGINES.md section 6)."""

import math
from typing import Any, ClassVar, Literal

import numpy as np
from pydantic import BaseModel, Field

from signaltrace.core.schemas import (
    Claim,
    EngineResult,
    EngineStatus,
    GridSpec,
    Likelihood,
    LikelihoodCell,
    MediaKind,
    Quality,
    TimeRange,
    Uncertainty,
)
from signaltrace.engines.base import (
    Applicability,
    Engine,
    EngineContext,
    EngineInputs,
    build_engine_result,
)
from signaltrace.engines.enf.reference import MainsReferenceLog
from signaltrace.engines.enf.signal import (
    classify_enf_quality,
    extract_enf_trace,
    match_enf_reference,
)
from signaltrace.grid.base import TimeAxis, get_grid


class EnfConfig(BaseModel):
    """Configuration for EnfEngine (all thresholds configurable placeholders)."""

    nominal_hz: float = Field(default=50.0, gt=0.0)
    harmonics: list[int] = Field(default_factory=lambda: [1, 2, 3])
    target_rate_hz: int = Field(default=400, gt=0)
    window_s: float = Field(default=4.0, gt=0.0)
    hop_s: float = Field(default=1.0, gt=0.0)
    band_half_width_hz: float = Field(default=1.0, gt=0.0)
    min_duration_s: float = Field(default=20.0, gt=0.0)
    reliable_snr_db: float = Field(default=10.0)
    ambiguous_snr_db: float = Field(default=5.0)
    min_detectable_fraction: float = Field(default=0.6, ge=0.0, le=1.0)
    min_harmonic_agreement: float = Field(default=0.5, ge=0.0, le=1.0)
    null_shift_s: int = Field(default=120, ge=1)
    grid_scheme: Literal["h3", "latlon"] = "latlon"
    grid_resolution: int = Field(default=1000, gt=0)
    time_bin_seconds: int = Field(default=60, gt=0)


class EnfEngine(Engine[EnfConfig]):
    """L2 engine extracting ENF traces and matching reliable traces against a mains log."""

    name = "enf"
    version = "0.1.0"
    level = "L2"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.audio, MediaKind.video}
    source_tags: ClassVar[set[str]] = {"audio.stream", "reference.mains_log"}
    ConfigModel = EnfConfig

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
        cfg: EnfConfig,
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
        cfg: EnfConfig,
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
        extracted = extract_enf_trace(
            samples=arr,
            sample_rate_hz=sr,
            nominal_hz=cfg.nominal_hz,
            harmonics=cfg.harmonics,
            target_rate_hz=cfg.target_rate_hz,
            window_s=cfg.window_s,
            hop_s=cfg.hop_s,
            band_half_width_hz=cfg.band_half_width_hz,
        )
        q_report = classify_enf_quality(
            extracted,
            min_duration_s=cfg.min_duration_s,
            reliable_snr_db=cfg.reliable_snr_db,
            ambiguous_snr_db=cfg.ambiguous_snr_db,
            min_detectable_fraction=cfg.min_detectable_fraction,
            min_harmonic_agreement=cfg.min_harmonic_agreement,
        )

        trace_mean = (
            float(np.mean(extracted.frequencies_hz))
            if len(extracted.frequencies_hz)
            else cfg.nominal_hz
        )
        trace_std = extracted.trace_std_hz
        processing_detected = bool(inputs.extra.get("audio_processing_detected", False))

        summary: dict[str, Any] = {
            "trace_hz_mean": trace_mean,
            "trace_hz_std": trace_std,
            "duration_s": extracted.duration_s,
            "detectable_fraction": extracted.detectable_fraction,
            "harmonic_agreement": extracted.harmonic_agreement,
            "audio_processing_detected": processing_detected,
            "limits": [
                "Noise suppression or lossy compression can attenuate or remove ENF.",
                "ENF matching can be attacked by anti-forensic frequency injection.",
            ],
        }

        uncertainty = Uncertainty(
            kind="interval",
            low=trace_mean - 1.96 * trace_std,
            high=trace_mean + 1.96 * trace_std,
            level=0.95,
            note=None,
        )

        # Hard rule: ambiguous and unusable results contribute no likelihood.
        ref_log = ctx.references.get("mains_log")
        if q_report.quality != Quality.reliable or not isinstance(ref_log, MainsReferenceLog):
            tags = (
                ["audio.stream", "reference.mains_log"]
                if isinstance(ref_log, MainsReferenceLog)
                else ["audio.stream"]
            )
            reasons = list(q_report.reasons)
            if q_report.quality == Quality.reliable and not isinstance(ref_log, MainsReferenceLog):
                reasons.append("no_mains_reference_log")
            res = build_engine_result(
                engine=self,
                inputs=inputs,
                claim=claim,
                config=cfg,
                seed=ctx.seed,
                status=EngineStatus.ok,
                quality=q_report.quality,
                quality_score=q_report.score,
                reasons=reasons,
                likelihood=None,
                summary=summary,
                uncertainty=uncertainty,
                runtime_seconds=0.0,
            )
            return res.model_copy(update={"source_tags": sorted(tags)})

        # Match reliable trace against mains reference log
        match = match_enf_reference(
            trace_1hz=extracted.frequencies_hz,
            reference_1hz=ref_log.frequencies_hz,
            null_shift_s=cfg.null_shift_s,
        )
        summary["best_offset_s"] = match.best_offset_s
        summary["best_corr"] = match.best_corr
        summary["z_score"] = match.z_score
        summary["null_control"] = {
            "null_mean": match.null_mean,
            "null_std": match.null_std,
            "shifted_corr": match.shifted_corr,
        }

        # Build time-axis likelihood over the reference window
        ref_start = ref_log.timestamps_utc[0]
        ref_end = ref_log.timestamps_utc[-1]
        ref_range = TimeRange(start_utc=ref_start, end_utc=ref_end)
        axis = TimeAxis(time_range=ref_range, bin_seconds=cfg.time_bin_seconds)

        # Aggregate offset scores per time bin
        bin_scores: dict[int, float] = {}
        for off_idx, corr_val in enumerate(match.offset_scores):
            ts = ref_log.timestamps_utc[off_idx]
            tb = axis.bin_for(ts)
            z = (float(corr_val) - match.null_mean) / match.null_std
            score = math.exp(max(-10.0, min(10.0, z)))
            if tb not in bin_scores or score > bin_scores[tb]:
                bin_scores[tb] = score

        # Map spatial support: claimed cells if present, else a single global cell
        grid = get_grid(cfg.grid_scheme)
        if claim and claim.place:
            support_cells = grid.cells(claim.place, cfg.grid_resolution)
        else:
            support_cells = [grid.latlon_to_cell(0.0, 0.0, cfg.grid_resolution)]

        lik_cells: list[LikelihoodCell] = []
        for cid in support_cells:
            for tb, val in sorted(bin_scores.items()):
                lik_cells.append(LikelihoodCell(cell_id=cid, t_bin=tb, value=val))

        likelihood = Likelihood(
            grid=GridSpec(
                scheme=cfg.grid_scheme,
                resolution=cfg.grid_resolution,
                time_bin_seconds=cfg.time_bin_seconds,
                region=claim.place if claim else None,
            ),
            cells=lik_cells,
            support_cells=support_cells,
            support_time=ref_range,
            normalised=False,
        )

        return build_engine_result(
            engine=self,
            inputs=inputs,
            claim=claim,
            config=cfg,
            seed=ctx.seed,
            status=EngineStatus.ok,
            quality=q_report.quality,
            quality_score=q_report.score,
            reasons=[],
            likelihood=likelihood,
            summary=summary,
            uncertainty=uncertainty,
            runtime_seconds=0.0,
        )
