"""base.vlm_verifier wrapper (docs/EVALUATION.md section 7)."""

from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import Claim, DatasetItem, VerdictState
from signaltrace.engines.clues.client import CachedVLMClient
from signaltrace.eval.baselines.base import (
    BaselineConfig,
    BaselineResult,
    ExternalBaseline,
    normalize_verdict_label,
)

DEFAULT_VERIFIER_PROMPT = (
    "Given the image frame and the stated claim, respond with one of: "
    "supported, contradicted, inconclusive, or abstain."
)


class VlmVerifierBaseline(ExternalBaseline):
    """External VLM verifier baseline at temperature 0 with fixed prompt and cost tracking."""

    name = "base.vlm_verifier"

    def __init__(
        self,
        *,
        vlm_client: CachedVLMClient | None = None,
        prompt: str = DEFAULT_VERIFIER_PROMPT,
        cost_per_call_usd: float = 0.0,
        drop_reason: str = "vlm_provider_not_configured",
    ) -> None:
        self._vlm = vlm_client
        self._prompt = prompt
        self._cost_per_call_usd = cost_per_call_usd
        self._drop_reason = drop_reason
        self.model_version = "unconfigured"

    def evaluate_item(
        self,
        *,
        item: DatasetItem,
        claim: Claim,
        image_bytes: bytes | None = None,
        cfg: BaselineConfig | None = None,
    ) -> BaselineResult:
        _ = item
        config = cfg or BaselineConfig(temperature=0.0)
        cfg_hash = content_hash(
            {"config": config.model_dump(mode="json"), "prompt": self._prompt}
        )
        if self._vlm is None or image_bytes is None:
            return BaselineResult(
                system=self.name,
                model_version=self.model_version,
                config_hash=cfg_hash,
                status="dropped",
                state=VerdictState.abstain,
                cost_usd=0.0,
                drop_reason=self._drop_reason,
            )

        if self._cost_per_call_usd > config.max_budget_usd:
            return BaselineResult(
                system=self.name,
                model_version=self.model_version,
                config_hash=cfg_hash,
                status="dropped",
                state=VerdictState.abstain,
                cost_usd=0.0,
                drop_reason="exceeds_budget_cap",
            )

        full_prompt = f"{self._prompt}\nClaim ({claim.type.value}): {claim.statement or ''}"
        cached = self._vlm.extract_cached(
            image_bytes=image_bytes,
            prompt=full_prompt,
            temperature=0.0,
        )
        self.model_version = cached.response.model_version
        state = normalize_verdict_label(cached.response.raw_text)
        cost = 0.0 if cached.cache_hit else self._cost_per_call_usd
        return BaselineResult(
            system=self.name,
            model_version=cached.response.model_version,
            config_hash=cfg_hash,
            status="ok",
            state=state,
            cost_usd=cost,
            notes=f"model={cached.response.model_name},cache_hit={cached.cache_hit}",
        )
