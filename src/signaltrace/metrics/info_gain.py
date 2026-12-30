"""Location-information metric (docs/FUSION.md section 9)."""

import math

from signaltrace.core.schemas import InfoGain
from signaltrace.grid.likelihood import CellTimeKey


def _entropy_nats(probs: dict[CellTimeKey, float]) -> float:
    h = 0.0
    for p in probs.values():
        if p > 0.0:
            h -= p * math.log(p)
    return h


def compute_info_gain(
    *,
    posterior: dict[CellTimeKey, float],
    prior: dict[CellTimeKey, float],
    control_bits: float | None = None,
) -> InfoGain:
    """Compute N0, N1, bits = log2(N0/N1), and KL divergence (FUSION.md section 9)."""
    if not prior:
        return InfoGain(n0=0, n1=0, bits=0.0, kl_divergence=0.0, control_bits=control_bits)

    h_prior = _entropy_nats(prior)
    h_post = _entropy_nats(posterior)
    n0 = max(1, round(math.exp(h_prior)))
    n1 = max(1, round(math.exp(h_post)))
    bits = (h_prior - h_post) / math.log(2.0)

    kl = 0.0
    for k, p_val in posterior.items():
        pi_val = prior.get(k, 0.0)
        if p_val > 0.0 and pi_val > 0.0:
            kl += p_val * math.log(p_val / pi_val)

    return InfoGain(
        n0=n0,
        n1=n1,
        bits=bits,
        kl_divergence=kl,
        control_bits=control_bits,
    )
