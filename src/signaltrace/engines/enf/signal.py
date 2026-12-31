"""ENF synthetic generator, harmonic estimator, quality gate, and reference matcher."""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import signal

from signaltrace.core.schemas import Quality


@dataclass(frozen=True)
class SyntheticEnf:
    """Synthetic audio containing ENF harmonics, noise, and optional interference."""

    audio: NDArray[np.float64]
    sample_rate_hz: int
    true_freq_1hz: NDArray[np.float64]


@dataclass(frozen=True)
class ExtractedEnf:
    """Extracted ENF frequency trace and per-frame quality diagnostics."""

    frequencies_hz: NDArray[np.float64]
    snr_db_per_frame: NDArray[np.float64]
    harmonic_agreement: float
    detectable_fraction: float
    trace_std_hz: float
    duration_s: float


@dataclass(frozen=True)
class EnfQualityReport:
    """Quality classification and reasons for an extracted ENF trace."""

    quality: Quality
    score: float
    reasons: list[str]


@dataclass(frozen=True)
class EnfMatchResult:
    """Result of sliding-window correlation against a mains reference log."""

    best_offset_s: int
    best_corr: float
    z_score: float
    null_mean: float
    null_std: float
    shifted_corr: float
    offset_scores: NDArray[np.float64]


def generate_synthetic_enf(
    *,
    duration_s: float,
    sample_rate_hz: int = 1000,
    nominal_hz: float = 50.0,
    harmonics: list[int] | None = None,
    snr_db: float = 15.0,
    interference_amp: float = 0.0,
    true_freq_override: NDArray[np.float64] | None = None,
    seed: int = 0,
) -> SyntheticEnf:
    """Generate synthetic audio with random-walk ENF, harmonics, noise, and interference."""
    rng = np.random.default_rng(seed)
    harms = harmonics or [1, 2, 3]
    n_sec = max(1, round(duration_s))
    n_samples = round(duration_s * sample_rate_hz)

    if true_freq_override is not None:
        true_1hz = np.asarray(true_freq_override, dtype=np.float64)
        n_sec = len(true_1hz)
        n_samples = n_sec * sample_rate_hz
    else:
        steps = rng.normal(0.0, 0.015, size=n_sec)
        true_1hz = nominal_hz + np.cumsum(steps)

    t_1hz = np.arange(n_sec, dtype=np.float64)
    t_audio = np.arange(n_samples, dtype=np.float64) / float(sample_rate_hz)
    inst_freq = np.interp(t_audio, t_1hz, true_1hz)
    phase = 2.0 * math.pi * np.cumsum(inst_freq) / float(sample_rate_hz)

    clean = np.zeros(n_samples, dtype=np.float64)
    for idx, h in enumerate(harms):
        amp = 1.0 / (idx + 1)
        clean += amp * np.sin(h * phase)

    sig_power = float(np.mean(clean**2)) + 1e-12
    noise_power = sig_power / (10.0 ** (snr_db / 10.0))
    noise = rng.normal(0.0, math.sqrt(noise_power), size=n_samples)

    audio = clean + noise
    if interference_amp > 0.0:
        # Speech-like modulated broadband/band-limited interference above ENF band
        speech_carrier = np.sin(2.0 * math.pi * 230.0 * t_audio) * (
            0.5 + 0.5 * np.sin(2.0 * math.pi * 3.0 * t_audio)
        )
        audio = audio + interference_amp * speech_carrier

    return SyntheticEnf(audio=audio, sample_rate_hz=sample_rate_hz, true_freq_1hz=true_1hz)


def _parabolic_peak(mag: NDArray[np.float64], idx: int) -> float:
    """Quadratic interpolation around FFT bin idx."""
    if idx <= 0 or idx >= len(mag) - 1:
        return float(idx)
    y0, y1, y2 = float(mag[idx - 1]), float(mag[idx]), float(mag[idx + 1])
    denom = y0 - 2.0 * y1 + y2
    if abs(denom) < 1e-12:
        return float(idx)
    delta = 0.5 * (y0 - y2) / denom
    return float(idx) + max(-0.5, min(0.5, delta))


def extract_enf_trace(
    *,
    samples: NDArray[np.float64],
    sample_rate_hz: int,
    nominal_hz: float = 50.0,
    harmonics: list[int] | None = None,
    target_rate_hz: int = 400,
    window_s: float = 4.0,
    hop_s: float = 1.0,
    band_half_width_hz: float = 1.0,
) -> ExtractedEnf:
    """Resample, band-pass around harmonics, and estimate ENF via weighted STFT peaks."""
    harms = harmonics or [1, 2, 3]
    arr = np.asarray(samples, dtype=np.float64)
    duration_s = float(len(arr)) / float(sample_rate_hz)

    if sample_rate_hz != target_rate_hz:
        g = math.gcd(sample_rate_hz, target_rate_hz)
        up = target_rate_hz // g
        down = sample_rate_hz // g
        arr = signal.resample_poly(arr, up, down)
        fs = target_rate_hz
    else:
        fs = sample_rate_hz

    win_len = max(16, round(window_s * fs))
    hop_len = max(1, round(hop_s * fs))
    if len(arr) < win_len:
        return ExtractedEnf(
            frequencies_hz=np.array([], dtype=np.float64),
            snr_db_per_frame=np.array([], dtype=np.float64),
            harmonic_agreement=0.0,
            detectable_fraction=0.0,
            trace_std_hz=0.0,
            duration_s=duration_s,
        )

    nfft = max(4096, 1 << math.ceil(math.log2(win_len * 8)))
    freqs_axis = np.fft.rfftfreq(nfft, d=1.0 / float(fs))
    hann = np.hanning(win_len)

    valid_harms = [h for h in harms if h * nominal_hz + band_half_width_hz < fs / 2.0]
    if not valid_harms:
        valid_harms = [1]

    # Band-pass each harmonic first
    filtered_per_h: dict[int, NDArray[np.float64]] = {}
    for h in valid_harms:
        low = max(1.0, h * nominal_hz - band_half_width_hz)
        high = min(fs / 2.0 - 1.0, h * nominal_hz + band_half_width_hz)
        sos = signal.butter(4, [low, high], btype="bandpass", fs=fs, output="sos")
        filtered_per_h[h] = signal.sosfiltfilt(sos, arr)

    n_frames = 1 + (len(arr) - win_len) // hop_len
    est_freqs = np.zeros(n_frames, dtype=np.float64)
    frame_snrs = np.zeros(n_frames, dtype=np.float64)
    harm_estimates = np.zeros((len(valid_harms), n_frames), dtype=np.float64)

    for fi in range(n_frames):
        s_idx = fi * hop_len
        e_idx = s_idx + win_len
        weighted_sum = 0.0
        weight_total = 0.0
        best_snr_db = -60.0

        for hi, h in enumerate(valid_harms):
            seg = filtered_per_h[h][s_idx:e_idx] * hann
            spec = np.abs(np.fft.rfft(seg, n=nfft))
            low_f = h * nominal_hz - band_half_width_hz
            high_f = h * nominal_hz + band_half_width_hz
            mask = (freqs_axis >= low_f) & (freqs_axis <= high_f)
            band_indices = np.where(mask)[0]
            if len(band_indices) == 0:
                continue

            band_mag = spec[band_indices]
            local_peak = int(np.argmax(band_mag))
            global_idx = int(band_indices[local_peak])
            interp_idx = _parabolic_peak(spec, global_idx)
            f_peak = interp_idx * (float(fs) / float(nfft)) / float(h)
            harm_estimates[hi, fi] = f_peak

            peak_pow = float(band_mag[local_peak] ** 2)
            noise_med = float(np.median(band_mag) ** 2) + 1e-12
            snr_lin = max(1e-6, peak_pow / noise_med)
            snr_db = 10.0 * math.log10(snr_lin)
            best_snr_db = max(best_snr_db, snr_db)

            w = snr_lin
            weighted_sum += w * f_peak
            weight_total += w

        est_freqs[fi] = weighted_sum / weight_total if weight_total > 0.0 else nominal_hz
        frame_snrs[fi] = best_snr_db

    detectable_frac = float(np.mean(frame_snrs >= 6.0))
    trace_std = float(np.std(est_freqs)) if len(est_freqs) > 1 else 0.0

    if len(valid_harms) >= 2 and n_frames > 0:
        spread_per_frame = np.std(harm_estimates, axis=0)
        agreement = float(np.mean(spread_per_frame < 0.08))
    else:
        agreement = 1.0

    return ExtractedEnf(
        frequencies_hz=est_freqs,
        snr_db_per_frame=frame_snrs,
        harmonic_agreement=agreement,
        detectable_fraction=detectable_frac,
        trace_std_hz=trace_std,
        duration_s=duration_s,
    )


def classify_enf_quality(
    trace: ExtractedEnf,
    *,
    min_duration_s: float = 20.0,
    reliable_snr_db: float = 10.0,
    ambiguous_snr_db: float = 5.0,
    min_detectable_fraction: float = 0.6,
    min_harmonic_agreement: float = 0.5,
) -> EnfQualityReport:
    """Classify ENF trace as reliable, ambiguous, or unusable."""
    reasons: list[str] = []
    if trace.duration_s < min_duration_s or len(trace.frequencies_hz) < 5:
        reasons.append("recording_shorter_than_minimum_duration")
        return EnfQualityReport(quality=Quality.unusable, score=0.1, reasons=reasons)

    mean_snr = float(np.mean(trace.snr_db_per_frame)) if len(trace.snr_db_per_frame) else -60.0
    if mean_snr < ambiguous_snr_db or trace.detectable_fraction < min_detectable_fraction * 0.5:
        reasons.append("trace_snr_unusable")
        return EnfQualityReport(quality=Quality.unusable, score=0.15, reasons=reasons)

    if (
        mean_snr < reliable_snr_db
        or trace.detectable_fraction < min_detectable_fraction
        or trace.harmonic_agreement < min_harmonic_agreement
    ):
        if mean_snr < reliable_snr_db:
            reasons.append("trace_snr_below_reliable_threshold")
        if trace.detectable_fraction < min_detectable_fraction:
            reasons.append("low_detectable_peak_fraction")
        if trace.harmonic_agreement < min_harmonic_agreement:
            reasons.append("low_harmonic_agreement")
        return EnfQualityReport(quality=Quality.ambiguous, score=0.45, reasons=reasons)

    score = min(1.0, 0.6 + 0.4 * trace.detectable_fraction)
    return EnfQualityReport(quality=Quality.reliable, score=score, reasons=[])


def _norm_corr(a: NDArray[np.float64], b: NDArray[np.float64]) -> float:
    a0 = a - np.mean(a)
    b0 = b - np.mean(b)
    denom = float(np.linalg.norm(a0) * np.linalg.norm(b0))
    if denom < 1e-12:
        return 0.0
    return float(np.dot(a0, b0) / denom)


def match_enf_reference(
    *,
    trace_1hz: NDArray[np.float64],
    reference_1hz: NDArray[np.float64],
    null_shift_s: int = 120,
) -> EnfMatchResult:
    """Slide ENF trace over reference, compute correlation, and evaluate time-shift control."""
    m = len(trace_1hz)
    n = len(reference_1hz)
    if m == 0 or n < m:
        raise ValueError("Reference log must be at least as long as the ENF trace.")

    num_offsets = n - m + 1
    corrs = np.zeros(num_offsets, dtype=np.float64)
    for idx in range(num_offsets):
        corrs[idx] = _norm_corr(trace_1hz, reference_1hz[idx : idx + m])

    best_idx = int(np.argmax(corrs))
    best_corr = float(corrs[best_idx])

    # Null distribution excluding a small neighborhood around the peak
    mask = np.ones(num_offsets, dtype=bool)
    lo = max(0, best_idx - 10)
    hi = min(num_offsets, best_idx + 11)
    mask[lo:hi] = False
    null_vals = corrs[mask] if np.any(mask) else corrs
    null_mean = float(np.mean(null_vals))
    null_std = float(np.std(null_vals)) + 1e-6
    z_score = (best_corr - null_mean) / null_std

    # Time-shift null control: evaluate correlation at shifted offset
    shifted_idx = (best_idx + null_shift_s) % num_offsets
    shifted_corr = float(corrs[shifted_idx])

    return EnfMatchResult(
        best_offset_s=best_idx,
        best_corr=best_corr,
        z_score=z_score,
        null_mean=null_mean,
        null_std=null_std,
        shifted_corr=shifted_corr,
        offset_scores=corrs,
    )
