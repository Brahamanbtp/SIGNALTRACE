"""Unit tests for the ENF engine, quality gate, reference matching, and CSV reader."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    EngineStatus,
    MediaKind,
    Place,
    Quality,
    TimeRange,
)
from signaltrace.engines.base import EngineInputs, default_context
from signaltrace.engines.enf.engine import EnfConfig, EnfEngine
from signaltrace.engines.enf.reference import MainsReferenceLog, read_mains_csv
from signaltrace.engines.enf.signal import (
    extract_enf_trace,
    generate_synthetic_enf,
)


def _make_claim(start: datetime, duration_s: float) -> Claim:
    return Claim(
        id="claim-enf-1",
        case_id="case-enf-1",
        type=ClaimType.time,
        place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=50_000.0),
        time=TimeRange(start_utc=start, end_utc=start + timedelta(seconds=duration_s)),
        statement="Verify recording time via mains ENF",
        is_known_false=None,
        created_by="analyst-1",
        created_at=start,
    )


def test_read_mains_csv_roundtrip(tmp_path: Path) -> None:
    """Agreed CSV format (timestamp_utc, frequency_hz) parses cleanly at 1 Hz."""
    csv_path = tmp_path / "mains.csv"
    t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    lines = ["timestamp_utc,frequency_hz"]
    for i in range(10):
        ts = (t0 + timedelta(seconds=i)).isoformat().replace("+00:00", "Z")
        lines.append(f"{ts},{50.0 + 0.01 * i:.5f}")
    csv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    log = read_mains_csv(csv_path)
    assert len(log.timestamps_utc) == 10
    assert log.timestamps_utc[0] == t0
    assert abs(log.frequencies_hz[5] - 50.05) < 1e-6


def test_enf_estimator_accuracy_on_clean_synthetic_trace() -> None:
    """Harmonic-combined estimator recovers synthetic random-walk ENF within small RMSE."""
    synth = generate_synthetic_enf(
        duration_s=60.0,
        sample_rate_hz=1000,
        nominal_hz=50.0,
        harmonics=[1, 2, 3],
        snr_db=20.0,
        interference_amp=0.1,
        seed=7,
    )
    est = extract_enf_trace(
        samples=synth.audio,
        sample_rate_hz=synth.sample_rate_hz,
        nominal_hz=50.0,
        harmonics=[1, 2, 3],
        window_s=4.0,
        hop_s=1.0,
    )
    # Compare estimated trace against ground-truth 1 Hz trace (skip edge frames)
    n = min(len(est.frequencies_hz), len(synth.true_freq_1hz))
    assert n >= 50
    rmse = float(np.sqrt(np.mean((est.frequencies_hz[:n] - synth.true_freq_1hz[:n]) ** 2)))
    assert rmse < 0.05


def test_enf_quality_gate_rejects_low_snr_and_short_duration() -> None:
    """Low SNR and short clips are classified unusable/ambiguous and yield likelihood=None."""
    engine = EnfEngine()
    cfg = EnfConfig()
    ctx = default_context(0)
    t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)

    # 1. Very short clip (8 seconds < min_duration_s)
    short_synth = generate_synthetic_enf(
        duration_s=8.0, sample_rate_hz=1000, nominal_hz=50.0, snr_db=20.0, seed=1
    )
    short_in = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.audio},
        extra={"audio_samples": short_synth.audio, "sample_rate_hz": 1000},
    )
    res_short = engine.run(short_in, _make_claim(t0, 60.0), cfg, ctx)
    assert res_short.quality in (Quality.unusable, Quality.ambiguous)
    assert res_short.likelihood is None

    # 2. Very noisy clip (-35 dB wideband SNR -> below narrowband ENF threshold)
    noisy_synth = generate_synthetic_enf(
        duration_s=45.0, sample_rate_hz=1000, nominal_hz=50.0, snr_db=-35.0, seed=2
    )
    noisy_in = EngineInputs(
        media_sha256s=["b" * 64],
        media_kinds={MediaKind.audio},
        extra={"audio_samples": noisy_synth.audio, "sample_rate_hz": 1000},
    )
    res_noisy = engine.run(noisy_in, _make_claim(t0, 60.0), cfg, ctx)
    assert res_noisy.quality in (Quality.unusable, Quality.ambiguous)
    assert res_noisy.likelihood is None


def test_enf_recovers_offset_in_long_reference_and_shifted_scores_low() -> None:
    """Reliable trace recovers true offset in a long reference; shifted control scores low."""
    rng = np.random.default_rng(42)
    ref_len = 600  # 10 minutes at 1 Hz
    ref_freq = 50.0 + np.cumsum(rng.normal(0.0, 0.015, size=ref_len))
    t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    ref_times = [t0 + timedelta(seconds=i) for i in range(ref_len)]
    ref_log = MainsReferenceLog(timestamps_utc=ref_times, frequencies_hz=ref_freq)

    true_offset_s = 240
    clip_dur_s = 60
    true_slice = ref_freq[true_offset_s : true_offset_s + clip_dur_s]
    synth = generate_synthetic_enf(
        duration_s=float(clip_dur_s),
        sample_rate_hz=1000,
        nominal_hz=50.0,
        harmonics=[1, 2, 3],
        snr_db=25.0,
        true_freq_override=true_slice,
        seed=42,
    )

    engine = EnfEngine()
    cfg = EnfConfig(time_bin_seconds=60)
    ctx = default_context(42)
    ctx.references["mains_log"] = ref_log

    claim = Claim(
        id="claim-enf-match",
        case_id="case-enf-match",
        type=ClaimType.time,
        place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=50_000.0),
        time=TimeRange(
            start_utc=t0 + timedelta(seconds=true_offset_s),
            end_utc=t0 + timedelta(seconds=true_offset_s + clip_dur_s),
        ),
        statement="Verify clip recorded at +240s",
        is_known_false=None,
        created_by="analyst-1",
        created_at=t0,
    )
    inputs = EngineInputs(
        media_sha256s=["c" * 64],
        media_kinds={MediaKind.audio},
        extra={"audio_samples": synth.audio, "sample_rate_hz": 1000},
    )
    res = engine.run(inputs, claim, cfg, ctx)
    assert res.status == EngineStatus.ok
    assert res.quality == Quality.reliable
    assert res.likelihood is not None
    assert abs(res.summary["best_offset_s"] - true_offset_s) <= 3
    assert res.summary["best_corr"] > 0.7
    assert "null_control" in res.summary
    assert res.summary["null_control"]["shifted_corr"] < res.summary["best_corr"]
