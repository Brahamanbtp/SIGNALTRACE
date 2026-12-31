"""Unit tests for audio events & species engine and perturbation suite."""

from datetime import UTC, datetime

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
from signaltrace.engines.audio.backends import (
    AudioEventDetection,
    BirdNetWrapper,
    PannsWrapper,
    SpeciesDetection,
)
from signaltrace.engines.audio.engine import AudioEventsConfig, AudioEventsEngine
from signaltrace.engines.audio.perturbation import (
    add_gaussian_noise,
    evaluate_perturbation_suite,
    simulate_lossy_reencode,
)
from signaltrace.engines.base import EngineInputs, default_context


def _make_claim() -> Claim:
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    return Claim(
        id="claim-audio-1",
        case_id="case-audio-1",
        type=ClaimType.place,
        place=Place(kind="point", lat=51.5, lon=-0.1, radius_m=50_000.0),
        time=TimeRange(start_utc=now, end_utc=now),
        statement="Verify outdoor park recording",
        is_known_false=None,
        created_by="analyst-1",
        created_at=now,
    )


def _tone_fixture(freq_hz: float = 1000.0, duration_s: float = 5.0, sr: int = 16000) -> np.ndarray:
    t = np.arange(int(duration_s * sr), dtype=np.float64) / float(sr)
    return 0.5 * np.sin(2.0 * math_pi() * freq_hz * t)


def math_pi() -> float:
    return 3.141592653589793


def test_audio_engine_detects_events_and_species_without_location_filter() -> None:
    """Known events/species are detected, marked uncalibrated, and never receive claim location."""
    received_kwargs: dict[str, object] = {}

    def _fake_panns(samples: np.ndarray, sr: int) -> list[AudioEventDetection]:
        _ = samples, sr
        return [
            AudioEventDetection(
                label="Bird vocalization",
                start_s=0.5,
                end_s=2.0,
                confidence=0.82,
                calibrated=False,
            )
        ]

    def _fake_birdnet(
        samples: np.ndarray, sr: int, *, use_location_filter: bool = False
    ) -> list[SpeciesDetection]:
        _ = samples, sr
        received_kwargs["use_location_filter"] = use_location_filter
        return [
            SpeciesDetection(
                species_common="European Robin",
                species_scientific="Erithacus rubecula",
                start_s=0.5,
                end_s=2.0,
                confidence=0.77,
                calibrated=False,
            )
        ]

    panns = PannsWrapper(detector_fn=_fake_panns)
    birdnet = BirdNetWrapper(detector_fn=_fake_birdnet)

    engine = AudioEventsEngine()
    cfg = AudioEventsConfig()
    ctx = default_context(0)
    ctx.references["panns_wrapper"] = panns
    ctx.references["birdnet_wrapper"] = birdnet

    samples = _tone_fixture()
    inputs = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.audio},
        extra={"audio_samples": samples, "sample_rate_hz": 16000},
    )
    res = engine.run(inputs, _make_claim(), cfg, ctx)

    assert res.status == EngineStatus.ok
    assert res.likelihood is None  # Hints only until species range licence is settled
    assert received_kwargs["use_location_filter"] is False
    assert res.summary["events"][0]["calibrated"] is False
    assert res.summary["species_hints"][0]["calibrated"] is False
    assert "audio.stream" in res.source_tags


def test_audio_engine_degrades_on_short_or_clipping_audio() -> None:
    """Short or heavily clipped audio triggers quality=degraded."""
    engine = AudioEventsEngine()
    cfg = AudioEventsConfig(min_duration_s=3.0, clipping_threshold=0.99)
    ctx = default_context(0)

    # Short clip (1.0s < 3.0s)
    short_in = EngineInputs(
        media_sha256s=["b" * 64],
        media_kinds={MediaKind.audio},
        extra={"audio_samples": _tone_fixture(duration_s=1.0), "sample_rate_hz": 16000},
    )
    res_short = engine.run(short_in, _make_claim(), cfg, ctx)
    assert res_short.status == EngineStatus.degraded
    assert res_short.quality == Quality.ambiguous
    assert "clip_shorter_than_minimum" in res_short.reasons

    # Clipping audio
    clipped = np.ones(16000 * 4, dtype=np.float64)
    clip_in = EngineInputs(
        media_sha256s=["c" * 64],
        media_kinds={MediaKind.audio},
        extra={"audio_samples": clipped, "sample_rate_hz": 16000},
    )
    res_clip = engine.run(clip_in, _make_claim(), cfg, ctx)
    assert res_clip.status == EngineStatus.degraded
    assert "audio_clipping_detected" in res_clip.reasons


def test_perturbation_suite_produces_degradation_curve() -> None:
    """Noise and lossy re-encoding perturbations produce monotonic/valid degradation records."""
    clean = _tone_fixture(freq_hz=880.0, duration_s=4.0, sr=16000)

    def _snr_sensitive_detector(samples: np.ndarray, sr: int) -> list[AudioEventDetection]:
        _ = sr
        # Simple energy-in-tone-band proxy for deterministic offline perturbation testing
        fft_mag = np.abs(np.fft.rfft(samples))
        peak_ratio = float(np.max(fft_mag) / (np.mean(fft_mag) + 1e-9))
        conf = min(0.99, max(0.05, peak_ratio / 100.0))
        if conf < 0.25:
            return []
        return [
            AudioEventDetection(
                label="ToneEvent",
                start_s=0.0,
                end_s=4.0,
                confidence=conf,
                calibrated=False,
            )
        ]

    noisy = add_gaussian_noise(clean, snr_db=0.0, seed=0)
    assert len(noisy) == len(clean)
    lossy = simulate_lossy_reencode(clean, sample_rate_hz=16000, cutoff_hz=3400.0, bit_depth=8)
    assert len(lossy) == len(clean)

    curve = evaluate_perturbation_suite(
        samples=clean,
        sample_rate_hz=16000,
        detector_fn=_snr_sensitive_detector,
        snr_levels_db=[30.0, 10.0, 0.0, -10.0],
        seed=0,
    )
    assert len(curve) == 5  # 4 SNR levels + 1 lossy re-encode
    assert curve[0].mean_confidence >= curve[-2].mean_confidence
