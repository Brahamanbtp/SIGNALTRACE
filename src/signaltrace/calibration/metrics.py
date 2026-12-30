"""Calibration utilities: Platt scaling, ECE, Cllr, and d-prime (FUSION.md section 6)."""

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class CalibrationParams:
    """Platt/temperature scaling parameters: p = sigmoid(a * logit + b)."""

    a: float = 1.0
    b: float = 0.0


def sigmoid(x: float) -> float:
    """Numerically stable logistic sigmoid."""
    if x >= 0.0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def apply_calibration(log_lr: float, prior_log_odds: float, params: CalibrationParams) -> float:
    """Compute calibrated probability p = sigmoid(a * (log_lr + prior_log_odds) + b)."""
    lambda_claim = log_lr + prior_log_odds
    return sigmoid(params.a * lambda_claim + params.b)


def fit_platt_scaling(
    logits: list[float],
    labels: list[int],
    *,
    steps: int = 300,
    lr: float = 0.05,
) -> CalibrationParams:
    """Fit Platt scaling (a, b) by gradient descent on validation log-loss."""
    if len(logits) != len(labels) or not logits:
        raise ValueError("logits and labels must be non-empty and of equal length.")

    a = 1.0
    b = 0.0
    n = float(len(logits))
    for _ in range(steps):
        grad_a = 0.0
        grad_b = 0.0
        for x, y in zip(logits, labels, strict=True):
            p = sigmoid(a * x + b)
            err = p - float(y)
            grad_a += err * x
            grad_b += err
        a -= lr * (grad_a / n)
        b -= lr * (grad_b / n)
    return CalibrationParams(a=a, b=b)


def expected_calibration_error(
    probs: list[float],
    labels: list[int],
    *,
    n_bins: int = 10,
) -> float:
    """Compute Expected Calibration Error (ECE) with equal-mass bins."""
    if len(probs) != len(labels) or not probs:
        raise ValueError("probs and labels must be non-empty and of equal length.")

    paired = sorted(zip(probs, labels, strict=True), key=lambda t: t[0])
    n = len(paired)
    bins = max(1, min(n_bins, n))
    ece = 0.0
    for b_idx in range(bins):
        start = (b_idx * n) // bins
        end = ((b_idx + 1) * n) // bins
        chunk = paired[start:end]
        if not chunk:
            continue
        avg_conf = sum(p for p, _ in chunk) / len(chunk)
        avg_acc = sum(y for _, y in chunk) / len(chunk)
        ece += (len(chunk) / n) * abs(avg_acc - avg_conf)
    return ece


def cllr(lrs_true: list[float], lrs_false: list[float]) -> float:
    """Compute Cllr calibration/discrimination metric (FUSION.md section 6)."""
    if not lrs_true or not lrs_false:
        raise ValueError("Both lrs_true and lrs_false must be non-empty.")

    term_true = sum(math.log2(1.0 + 1.0 / max(lr, 1e-15)) for lr in lrs_true) / len(lrs_true)
    term_false = sum(math.log2(1.0 + max(lr, 0.0)) for lr in lrs_false) / len(lrs_false)
    return 0.5 * (term_true + term_false)


def d_prime(scores_true: list[float], scores_false: list[float]) -> float:
    """Compute sensitivity index d-prime between true and false claim scores."""
    if len(scores_true) < 2 or len(scores_false) < 2:
        mean_t = sum(scores_true) / max(1, len(scores_true))
        mean_f = sum(scores_false) / max(1, len(scores_false))
        return mean_t - mean_f

    mean_t = sum(scores_true) / len(scores_true)
    mean_f = sum(scores_false) / len(scores_false)
    var_t = sum((x - mean_t) ** 2 for x in scores_true) / (len(scores_true) - 1)
    var_f = sum((x - mean_f) ** 2 for x in scores_false) / (len(scores_false) - 1)
    pooled_std = math.sqrt(0.5 * (var_t + var_f))
    if pooled_std <= 1e-12:
        return 0.0
    return (mean_t - mean_f) / pooled_std
