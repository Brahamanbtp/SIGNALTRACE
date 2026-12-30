"""Sparse log-space likelihood utilities (docs/FUSION.md section 2)."""

import math
from collections.abc import Iterable

from signaltrace.core.schemas import Likelihood, LikelihoodCell

CellTimeKey = tuple[str, int | None]


def apply_floor(likelihood: Likelihood, *, eps: float = 1e-3) -> Likelihood:
    """Apply configurable floor max(L_e(x), eps * max_x L_e(x)) over declared support."""
    if eps < 0.0:
        raise ValueError("eps must be non-negative.")
    if not likelihood.cells:
        return likelihood

    max_val = max(cell.value for cell in likelihood.cells)
    if max_val <= 0.0:
        return likelihood

    floor_val = eps * max_val
    cell_map: dict[CellTimeKey, float] = {
        (c.cell_id, c.t_bin): max(c.value, floor_val) for c in likelihood.cells
    }

    # Ensure every cell in explicit support_cells has at least floor_val
    if likelihood.support_cells is not None:
        t_bins = {c.t_bin for c in likelihood.cells} or {None}
        for cid in likelihood.support_cells:
            for tb in t_bins:
                key = (cid, tb)
                if key not in cell_map:
                    cell_map[key] = floor_val

    updated_cells = [
        LikelihoodCell(cell_id=cid, t_bin=tb, value=val)
        for (cid, tb), val in sorted(cell_map.items(), key=lambda kv: (kv[0][0], kv[0][1] or -1))
    ]
    return likelihood.model_copy(update={"cells": updated_cells, "normalised": False})


def to_log_likelihood_map(
    likelihood: Likelihood,
    domain_keys: Iterable[CellTimeKey],
) -> dict[CellTimeKey, float]:
    """Map domain (cell_id, t_bin) keys to ln L_e(x).

    Cells outside declared support receive 0.0 (unknown, not zero probability).
    """
    value_map: dict[CellTimeKey, float] = {
        (c.cell_id, c.t_bin): c.value for c in likelihood.cells
    }
    support_set = set(likelihood.support_cells) if likelihood.support_cells is not None else None

    log_map: dict[CellTimeKey, float] = {}
    for cid, tb in domain_keys:
        if support_set is not None and cid not in support_set:
            # Outside support => unknown => neutral log-likelihood 0.0
            log_map[(cid, tb)] = 0.0
            continue

        val = value_map.get((cid, tb))
        if val is None and tb is not None:
            # Missing time axis => constant across time
            val = value_map.get((cid, None))

        if val is None or val <= 0.0:
            log_map[(cid, tb)] = 0.0
        else:
            log_map[(cid, tb)] = math.log(val)
    return log_map


def combine_log_likelihoods(
    log_maps: Iterable[dict[CellTimeKey, float]],
) -> dict[CellTimeKey, float]:
    """Sum log-likelihood maps across engines."""
    combined: dict[CellTimeKey, float] = {}
    for lmap in log_maps:
        for key, lval in lmap.items():
            combined[key] = combined.get(key, 0.0) + lval
    return combined


def normalize_over_support(
    likelihood: Likelihood,
    domain_keys: Iterable[CellTimeKey],
) -> dict[CellTimeKey, float]:
    """Compute normalized probabilities over domain_keys using log-sum-exp."""
    keys = list(domain_keys)
    if not keys:
        return {}
    log_map = to_log_likelihood_map(likelihood, keys)
    max_log = max(log_map.values())
    weights = {k: math.exp(v - max_log) for k, v in log_map.items()}
    total = sum(weights.values())
    if total <= 0.0:
        uniform = 1.0 / len(keys)
        return {k: uniform for k in keys}
    return {k: w / total for k, w in weights.items()}
