"""base.agent wrapper for the Nguyen et al. (ICMR 2026) agent baseline."""

from collections.abc import Callable

from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import Claim, DatasetItem, VerdictState
from signaltrace.eval.baselines.base import (
    BaselineConfig,
    BaselineResult,
    ExternalBaseline,
    normalize_verdict_label,
)

AgentRunnerFn = Callable[[DatasetItem, Claim], tuple[str, float]]


class AgentBaseline(ExternalBaseline):
    """Wrapper for public Nguyen et al. agent baseline with budget cap and cost logging."""

    name = "base.agent"

    def __init__(
        self,
        *,
        runner_fn: AgentRunnerFn | None = None,
        model_version: str = "unavailable",
        drop_reason: str = "agent_code_or_budget_unavailable",
    ) -> None:
        self._runner_fn = runner_fn
        self.model_version = model_version
        self._drop_reason = drop_reason

    def evaluate_item(
        self,
        *,
        item: DatasetItem,
        claim: Claim,
        cfg: BaselineConfig | None = None,
    ) -> BaselineResult:
        config = cfg or BaselineConfig()
        cfg_hash = content_hash(config.model_dump(mode="json"))

        if self._runner_fn is None:
            return BaselineResult(
                system=self.name,
                model_version=self.model_version,
                config_hash=cfg_hash,
                status="dropped",
                state=VerdictState.abstain,
                cost_usd=0.0,
                drop_reason=self._drop_reason,
            )

        raw_verdict, cost_usd = self._runner_fn(item, claim)
        if cost_usd > config.max_budget_usd:
            return BaselineResult(
                system=self.name,
                model_version=self.model_version,
                config_hash=cfg_hash,
                status="dropped",
                state=VerdictState.abstain,
                cost_usd=cost_usd,
                drop_reason="exceeds_budget_cap",
            )

        return BaselineResult(
            system=self.name,
            model_version=self.model_version,
            config_hash=cfg_hash,
            status="ok",
            state=normalize_verdict_label(raw_verdict),
            cost_usd=cost_usd,
        )
