"""Unit tests for external baseline wrappers (docs/EVALUATION.md section 7)."""

from datetime import UTC, datetime
from pathlib import Path

from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    DatasetItem,
    Place,
    TimeRange,
    VerdictState,
)
from signaltrace.engines.clues.client import CachedVLMClient, VLMClient, VLMResponse
from signaltrace.eval.baselines.agent import AgentBaseline
from signaltrace.eval.baselines.base import BaselineConfig, BaselineRegistry
from signaltrace.eval.baselines.time_model import TimeModelBaseline
from signaltrace.eval.baselines.vlm_verifier import VlmVerifierBaseline


class _MockVerifierVLM(VLMClient):
    model_name = "mock-verifier-vlm"
    model_version = "1.0.0"

    def __init__(self, verdict_token: str) -> None:
        self._token = verdict_token

    def extract(self, *, image_bytes: bytes, prompt: str, temperature: float) -> VLMResponse:
        _ = image_bytes
        return VLMResponse(
            model_name=self.model_name,
            model_version=self.model_version,
            prompt=prompt,
            temperature=temperature,
            raw_text=self._token,
            clues=[],
        )


def _sample_item_and_claim() -> tuple[DatasetItem, Claim]:
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    item = DatasetItem(
        id="item-b1",
        media_sha256="a" * 64,
        volunteer_id="v1",
        device_id="d1",
        site_id="s1",
        split="val",
        consent_id="c1",
        label_ref="labels.json",
    )
    claim = Claim(
        id="claim-b1",
        case_id="case-b1",
        type=ClaimType.place,
        place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=500.0),
        time=TimeRange(start_utc=now, end_utc=now),
        statement="Verify public square",
        is_known_false=None,
        created_by="researcher-1",
        created_at=now,
    )
    return item, claim


def test_vlm_verifier_baseline_records_version_config_and_cost(tmp_path: Path) -> None:
    """base.vlm_verifier maps response to VerdictState and records version, config, and cost."""
    item, claim = _sample_item_and_claim()
    vlm = CachedVLMClient(client=_MockVerifierVLM("supported"), cache_dir=tmp_path / "cache")
    baseline = VlmVerifierBaseline(vlm_client=vlm, cost_per_call_usd=0.002)
    cfg = BaselineConfig(temperature=0.0, max_budget_usd=1.0)

    res = baseline.evaluate_item(
        item=item,
        claim=claim,
        image_bytes=b"synthetic-frame",
        cfg=cfg,
    )
    assert res.status == "ok"
    assert res.state == VerdictState.supported
    assert res.model_version == "1.0.0"
    assert res.cost_usd == 0.002
    assert len(res.config_hash) == 64


def test_time_model_baseline_converts_predictions_and_handles_drop() -> None:
    """base.time_model computes claim log-LR when available and drops cleanly when absent."""
    item, claim = _sample_item_and_claim()
    domain: list[tuple[str, int | None]] = [("c1", 0), ("c2", 0), ("c3", 0), ("c4", 0)]
    claimed: list[tuple[str, int | None]] = [("c1", 0)]

    # 1. Unavailable / unapproved licence -> explicit drop with reason
    dropped_model = TimeModelBaseline(predictor_fn=None, drop_reason="licence_unapproved")
    res_drop = dropped_model.evaluate_item(
        item=item, claim=claim, domain_keys=domain, claimed_keys=claimed
    )
    assert res_drop.status == "dropped"
    assert res_drop.state == VerdictState.abstain
    assert res_drop.drop_reason == "licence_unapproved"

    # 2. Available predictor -> computes claim log_lr and VerdictState
    def _pred(_item: DatasetItem) -> dict[tuple[str, int | None], float]:
        return {("c1", 0): 0.9, ("c2", 0): 0.04, ("c3", 0): 0.03, ("c4", 0): 0.03}

    active_model = TimeModelBaseline(predictor_fn=_pred, model_version="gtloc-0.1")
    res_ok = active_model.evaluate_item(
        item=item, claim=claim, domain_keys=domain, claimed_keys=claimed
    )
    assert res_ok.status == "ok"
    assert res_ok.state == VerdictState.supported
    assert res_ok.model_version == "gtloc-0.1"


def test_agent_baseline_maps_outputs_and_enforces_budget() -> None:
    """base.agent maps Nguyen et al. outputs to permitted VerdictStates and enforces budget."""
    item, claim = _sample_item_and_claim()

    def _fake_agent(_item: DatasetItem, _claim: Claim) -> tuple[str, float]:
        return "contradicted", 0.05

    agent = AgentBaseline(runner_fn=_fake_agent, model_version="nguyen-icmr2026")
    res_ok = agent.evaluate_item(
        item=item,
        claim=claim,
        cfg=BaselineConfig(max_budget_usd=0.10),
    )
    assert res_ok.status == "ok"
    assert res_ok.state == VerdictState.contradicted
    assert res_ok.cost_usd == 0.05

    # Over budget -> dropped cleanly
    res_over = agent.evaluate_item(
        item=item,
        claim=claim,
        cfg=BaselineConfig(max_budget_usd=0.01),
    )
    assert res_over.status == "dropped"
    assert res_over.drop_reason == "exceeds_budget_cap"

    reg = BaselineRegistry()
    reg.register(agent)
    assert reg.get("base.agent").name == "base.agent"
