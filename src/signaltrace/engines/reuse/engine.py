"""Re-use check engine using perceptual hashes against a local set (ENGINES.md 5)."""

from typing import Any, ClassVar

from pydantic import BaseModel, Field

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
from signaltrace.engines.reuse.hashing import (
    LocalReferenceSet,
    compute_frame_hashes,
    hamming_distance,
)


class ReuseConfig(BaseModel):
    """Configuration for ReuseCheckEngine (all thresholds configurable)."""

    max_hamming_distance: int = Field(default=12, ge=0)
    min_key_frames: int = Field(default=1, ge=1)


class ReuseCheckEngine(Engine[ReuseConfig]):
    """L1 engine checking perceptual hash similarity against a local reference set."""

    name = "reuse"
    version = "0.1.0"
    level = "L1"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.image, MediaKind.video}
    source_tags: ClassVar[set[str]] = {"image.pixels", "reference.local_set"}
    ConfigModel = ReuseConfig

    def _get_frames(self, inputs: EngineInputs) -> list[bytes]:
        raw = inputs.extra.get("frames_bytes")
        if not isinstance(raw, list):
            return []
        return [b for b in raw if isinstance(b, bytes)]

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: ReuseConfig,
    ) -> Applicability:
        _ = claim, cfg
        frames = self._get_frames(inputs)
        if not frames:
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["no_key_frames_provided"],
            )
        return Applicability(applicable=True, quality=Quality.reliable, reasons=[])

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: ReuseConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        frames = self._get_frames(inputs)
        if not frames:
            return build_engine_result(
                engine=self,
                inputs=inputs,
                claim=claim,
                config=cfg,
                seed=ctx.seed,
                status=EngineStatus.not_applicable,
                quality=Quality.unusable,
                quality_score=None,
                reasons=["no_key_frames_provided"],
                likelihood=None,
                summary={},
                runtime_seconds=0.0,
            )

        ref_set = ctx.references.get("reuse_reference_set")
        if not isinstance(ref_set, LocalReferenceSet):
            ref_set = LocalReferenceSet.from_entries([])

        status = EngineStatus.ok
        quality = Quality.reliable
        q_score = 0.9
        reasons: list[str] = []
        if len(frames) < cfg.min_key_frames:
            status = EngineStatus.degraded
            quality = Quality.ambiguous
            q_score = 0.4
            reasons.append("fewer_than_min_key_frames")

        matches: list[dict[str, Any]] = []
        for idx, frame_bytes in enumerate(frames):
            q_entry = compute_frame_hashes(frame_bytes, item_id=f"frame-{idx}")
            for ref in ref_set.entries:
                d_phash = hamming_distance(q_entry.phash_hex, ref.phash_hex)
                d_dhash = hamming_distance(q_entry.dhash_hex, ref.dhash_hex)
                best_d = min(d_phash, d_dhash)
                if best_d <= cfg.max_hamming_distance:
                    matches.append(
                        {
                            "frame_index": idx,
                            "item_id": ref.item_id,
                            "phash_distance": d_phash,
                            "dhash_distance": d_dhash,
                            "min_distance": best_d,
                        }
                    )

        matches.sort(key=lambda m: (int(m["min_distance"]), str(m["item_id"])))
        media_tag = "video.pixels" if MediaKind.video in inputs.media_kinds else "image.pixels"
        tags = sorted({media_tag, "reference.local_set"})

        res = build_engine_result(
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
                "reference_set_hash": ref_set.set_hash,
                "reference_set_size": ref_set.size,
                "matches": matches,
                "limits": [
                    "Checks local reference set only; does not scrape external services.",
                    "Heavy cropping or geometric distortion can defeat perceptual hashes.",
                ],
            },
            runtime_seconds=0.0,
        )
        return res.model_copy(update={"source_tags": tags})
