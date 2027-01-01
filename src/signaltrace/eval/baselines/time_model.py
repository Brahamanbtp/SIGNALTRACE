"""base.time_model wrapper (docs/EVALUATION.md section 7)."""

import math
from collections.abc import Callable

from signaltrace.calibration.metrics import sigmoid
from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import Claim, DatasetItem, VerdictState
from signaltrace.eval.baselines.base import BaselineConfig, BaselineResult, ExternalBaseline
from signaltrace.grid.likelihood import CellTimeKey

TimeModelPredictorFn = Callable[[DatasetItem], dict[CellTimeKey, float]]


class TimeModelBaseline(ExternalBaseline):
    """GT-Loc-style time/place model baseline converted to claim LR via FUSION.md."""

    name = "base.time_model"

    def __init__(
        self,
        *,
        predictor_fn: TimeModelPredictorFn | None = None,
        model_version: str = "unavailable",
        drop_reason: str = "code_or_licence_unavailable",
    ) -> None:
        self._predictor_fn = predictor_fn
        self.model_version = model_version
        self._drop_reason = drop_reason

    def evaluate_item(
        self,
        *,
        item: DatasetItem,
        claim: Claim,
        domain_keys: list[CellTimeKey],
        claimed_keys: list[CellTimeKey],
        cfg: BaselineConfig | None = None,
    ) -> BaselineResult:
        _ = claim
        config = cfg or BaselineConfig()
        cfg_hash = content_hash(config.model_dump(mode="json"))

        if self._predictor_fn is None:
            return BaselineResult(
                system=self.name,
                model_version=self.model_version,
                config_hash=cfg_hash,
                status="dropped",
                state=VerdictState.abstain,
                cost_usd=0.0,
                drop_reason=self._drop_reason,
            )

        probs = self._predictor_fn(item)
        claimed_set = set(claimed_keys)
        s_in = [k for k in domain_keys if k in claimed_set]
        s_out = [k for k in domain_keys if k not in claimed_set]
        if not s_in or not s_out:
            return BaselineResult(
                system=self.name,
                model_version=self.model_version,
                config_hash=cfg_hash,
                status="ok",
                state=VerdictState.inconclusive,
                probability=0.5,
                cost_usd=0.0,
            )

        mean_in = sum(max(1e-12, probs.get(k, 1e-12)) for k in s_in) / len(s_in)
        mean_out = sum(max(1e-12, probs.get(k, 1e-12)) for k in s_out) / len(s_out)
        log_lr = math.log(mean_in / mean_out)
        prior_log_odds = math.log(len(s_in) / len(s_out))
        p = sigmoid(log_lr + prior_log_odds)

        if p >= config.tau_s:
            state = VerdictState.supported
        elif p <= config.tau_c:
            state = VerdictState.contradicted
        else:
            state = VerdictState.inconclusive

        return BaselineResult(
            system=self.name,
            model_version=self.model_version,
            config_hash=cfg_hash,
            status="ok",
            state=state,
            probability=p,
            cost_usd=0.0,
        )
