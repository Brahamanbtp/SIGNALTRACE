"""Audio perturbation suite (additive noise and lossy re-encoding simulation)."""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import signal

from signaltrace.engines.audio.backends import PannsDetectorFn


@dataclass(frozen=True)
class PerturbationPoint:
    """Detection summary for one perturbation condition."""

    condition: str
    detection_count: int
    mean_confidence: float


def add_gaussian_noise(
    samples: NDArray[np.float64],
    *,
    snr_db: float,
    seed: int = 0,
) -> NDArray[np.float64]:
    """Add deterministic zero-mean Gaussian noise at the requested SNR (dB)."""
    rng = np.random.default_rng(seed)
    arr = np.asarray(samples, dtype=np.float64)
    sig_power = float(np.mean(arr**2)) + 1e-12
    noise_power = sig_power / (10.0 ** (snr_db / 10.0))
    noise = rng.normal(0.0, math.sqrt(noise_power), size=len(arr))
    return arr + noise


def simulate_lossy_reencode(
    samples: NDArray[np.float64],
    *,
    sample_rate_hz: int,
    cutoff_hz: float = 3400.0,
    bit_depth: int = 8,
) -> NDArray[np.float64]:
    """Simulate lossy audio re-encoding via low-pass filtering and uniform quantization."""
    arr = np.asarray(samples, dtype=np.float64)
    nyq = 0.5 * float(sample_rate_hz)
    if cutoff_hz < nyq:
        sos = signal.butter(4, cutoff_hz, btype="lowpass", fs=sample_rate_hz, output="sos")
        arr = signal.sosfiltfilt(sos, arr)

    peak = float(np.max(np.abs(arr))) + 1e-12
    levels = float(2 ** max(2, bit_depth - 1))
    quantized = np.round((arr / peak) * levels) / levels
    return quantized * peak


def evaluate_perturbation_suite(
    *,
    samples: NDArray[np.float64],
    sample_rate_hz: int,
    detector_fn: PannsDetectorFn,
    snr_levels_db: list[float] | None = None,
    seed: int = 0,
) -> list[PerturbationPoint]:
    """Evaluate detector degradation across SNR levels and a lossy re-encode pass."""
    snrs = snr_levels_db if snr_levels_db is not None else [20.0, 10.0, 0.0, -10.0]
    points: list[PerturbationPoint] = []

    for snr in snrs:
        perturbed = add_gaussian_noise(samples, snr_db=snr, seed=seed)
        dets = detector_fn(perturbed, sample_rate_hz)
        mean_conf = sum(d.confidence for d in dets) / len(dets) if dets else 0.0
        points.append(
            PerturbationPoint(
                condition=f"snr_{snr:.0f}db",
                detection_count=len(dets),
                mean_confidence=mean_conf,
            )
        )

    lossy = simulate_lossy_reencode(samples, sample_rate_hz=sample_rate_hz)
    dets_lossy = detector_fn(lossy, sample_rate_hz)
    mean_lossy = sum(d.confidence for d in dets_lossy) / len(dets_lossy) if dets_lossy else 0.0
    points.append(
        PerturbationPoint(
            condition="lossy_reencode_3400hz_8bit",
            detection_count=len(dets_lossy),
            mean_confidence=mean_lossy,
        )
    )
    return points
