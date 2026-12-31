"""Clue extraction engine using VLMClient behind PolicyGate (ENGINES.md section 8)."""

from typing import Any, ClassVar

from pydantic import BaseModel, Field

from signaltrace.audit.log import append_audit_entry
from signaltrace.core.schemas import (
    Claim,
    EngineResult,
    EngineStatus,
    MediaKind,
    Quality,
    Role,
)
from signaltrace.engines.base import (
    Applicability,
    Engine,
    EngineContext,
    EngineInputs,
    build_engine_result,
)
from signaltrace.engines.clues.client import CachedVLMClient, ExtractedClue
from signaltrace.engines.clues.filter import filter_sensitive_clues
from signaltrace.policy.auth import Principal

DEFAULT_CLUE_PROMPT = (
    "List observable physical scene clues (sign_text, road_marking, vegetation, "
    "architecture, infrastructure, language_or_script, water, terrain, other). "
    "Do not guess a location and do not extract personal identifiers."
)


class CluesConfig(BaseModel):
    """Configuration for ClueExtractionEngine."""

    prompt: str = DEFAULT_CLUE_PROMPT
    temperature: float = Field(default=0.0, ge=0.0, le=1.0)


def confirm_clue(clue: ExtractedClue, *, confirmed_by: str) -> ExtractedClue:
    """Mark an unverified clue as verified after human or engine confirmation."""
    return clue.model_copy(update={"status": "verified", "confirmed_by": confirmed_by})


def verified_clues_for_osm(clues: list[ExtractedClue]) -> list[ExtractedClue]:
    """Return only verified clues; unverified clues must never affect verdicts."""
    return [c for c in clues if c.status == "verified"]


class ClueExtractionEngine(Engine[CluesConfig]):
    """L2 engine proposing structured, unverified scene clues via VLMClient."""

    name = "clues"
    version = "0.1.0"
    level = "L2"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.image, MediaKind.video}
    source_tags: ClassVar[set[str]] = {"image.pixels", "model.vlm"}
    ConfigModel = CluesConfig

    def _get_image_bytes(self, inputs: EngineInputs) -> bytes | None:
        raw = inputs.extra.get("image_bytes")
        return raw if isinstance(raw, bytes) and len(raw) > 0 else None

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: CluesConfig,
    ) -> Applicability:
        _ = claim, cfg
        if self._get_image_bytes(inputs) is None:
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["no_image_bytes_provided"],
            )
        return Applicability(applicable=True, quality=Quality.reliable, reasons=[])

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: CluesConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        image_bytes = self._get_image_bytes(inputs)
        if image_bytes is None:
            return build_engine_result(
                engine=self,
                inputs=inputs,
                claim=claim,
                config=cfg,
                seed=ctx.seed,
                status=EngineStatus.not_applicable,
                quality=Quality.unusable,
                quality_score=None,
                reasons=["no_image_bytes_provided"],
                likelihood=None,
                summary={},
                runtime_seconds=0.0,
            )

        vlm = ctx.references.get("vlm_client")
        if not isinstance(vlm, CachedVLMClient):
            return build_engine_result(
                engine=self,
                inputs=inputs,
                claim=claim,
                config=cfg,
                seed=ctx.seed,
                status=EngineStatus.failed,
                quality=Quality.unusable,
                quality_score=0.0,
                reasons=["missing_vlm_client_reference"],
                likelihood=None,
                summary={},
                runtime_seconds=0.0,
            )

        cached = vlm.extract_cached(
            image_bytes=image_bytes,
            prompt=cfg.prompt,
            temperature=cfg.temperature,
        )
        filtered = filter_sensitive_clues(cached.response.clues)

        # Log ignored prompt injections to audit_log if a DB session is present
        db_session: Any = ctx.references.get("db_session")
        principal: Any = ctx.references.get("principal")
        if filtered.injection_ignored_count > 0 and db_session is not None:
            actor = principal.actor if isinstance(principal, Principal) else "system"
            role = principal.role if isinstance(principal, Principal) else Role.analyst
            append_audit_entry(
                db_session,
                actor=actor,
                role=role,
                action="policy.r9_injection_ignored",
                object_type="media",
                object_id=inputs.media_sha256s[0] if inputs.media_sha256s else "unknown",
                payload={"ignored_count": filtered.injection_ignored_count},
            )

        media_tag = "video.pixels" if MediaKind.video in inputs.media_kinds else "image.pixels"
        tags = sorted({media_tag, "model.vlm"})

        res = build_engine_result(
            engine=self,
            inputs=inputs,
            claim=claim,
            config=cfg,
            seed=ctx.seed,
            status=EngineStatus.ok,
            quality=Quality.reliable,
            quality_score=0.8 if filtered.kept else 0.5,
            reasons=[],
            likelihood=None,
            summary={
                "model_name": cached.response.model_name,
                "model_version": cached.response.model_version,
                "prompt": cached.response.prompt,
                "temperature": cached.response.temperature,
                "cache_hit": cached.cache_hit,
                "clues": [c.model_dump(mode="json") for c in filtered.kept],
                "filtered_count": filtered.filtered_count,
                "injection_ignored_count": filtered.injection_ignored_count,
                "limits": [
                    "Clues start unverified and cannot affect verdicts until confirmed.",
                    "VLM outputs can hallucinate; sensitive identifiers are filtered.",
                ],
            },
            runtime_seconds=0.0,
        )
        return res.model_copy(update={"source_tags": tags})
