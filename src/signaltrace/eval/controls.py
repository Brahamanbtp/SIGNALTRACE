"""Null controls, engine ablations, and dependence sweep (EVALUATION.md section 8)."""

import random
from typing import TYPE_CHECKING

from signaltrace.core.schemas import Verdict
from signaltrace.fusion.methods import FusionConfig, fuse
from signaltrace.grid.likelihood import CellTimeKey

if TYPE_CHECKING:
    from signaltrace.eval.runner import EvalItemInput


def scramble_claimed_keys(
    *,
    domain_keys: list[CellTimeKey],
    n_claimed: int,
    seed: int = 0,
) -> list[CellTimeKey]:
    """Draw a random claimed set from domain_keys for the scrambled-claim null control."""
    if not domain_keys:
        return []
    rng = random.Random(seed)
    k = max(1, min(n_claimed, len(domain_keys)))
    return rng.sample(domain_keys, k)


def run_dependence_sweep(
    item_input: "EvalItemInput",
    *,
    rhos: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0),
) -> dict[float, Verdict]:
    """Run M4 (dependency_aware) across rho values."""
    out: dict[float, Verdict] = {}
    for rho in rhos:
        cfg = FusionConfig(method="dependency_aware", rho=rho, n_min=1, delta_bits=0.0)
        verdict, _ = fuse(
            claim=item_input.claim,
            results=item_input.results,
            domain_keys=item_input.domain_keys,
            claimed_keys=item_input.claimed_keys,
            cfg=cfg,
        )
        out[rho] = verdict
    return out


def run_engine_ablations(
    item_input: "EvalItemInput",
    *,
    cfg: FusionConfig | None = None,
) -> dict[str, Verdict]:
    """Leave-one-engine-out ablation returning Verdict keyed by omitted engine_name."""
    base_cfg = cfg or FusionConfig(method="dependency_aware", n_min=1, delta_bits=0.0)
    out: dict[str, Verdict] = {}
    engine_names = sorted({r.engine_name for r in item_input.results})
    for omitted in engine_names:
        subset = [r for r in item_input.results if r.engine_name != omitted]
        verdict, _ = fuse(
            claim=item_input.claim,
            results=subset,
            domain_keys=item_input.domain_keys,
            claimed_keys=item_input.claimed_keys,
            cfg=base_cfg,
        )
        out[omitted] = verdict
    return out
