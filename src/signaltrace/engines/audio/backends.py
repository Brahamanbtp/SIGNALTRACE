"""PANNs and BirdNET wrapper interfaces (location filter strictly disabled)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True)
class AudioEventDetection:
    """Timestamped AudioSet event detection (confidence marked uncalibrated)."""

    label: str
    start_s: float
    end_s: float
    confidence: float
    calibrated: bool = False


@dataclass(frozen=True)
class SpeciesDetection:
    """Timestamped BirdNET species detection (confidence marked uncalibrated)."""

    species_common: str
    species_scientific: str
    start_s: float
    end_s: float
    confidence: float
    calibrated: bool = False


PannsDetectorFn = Callable[[NDArray[np.float64], int], list[AudioEventDetection]]


class BirdNetDetectorFn(Protocol):
    """Protocol enforcing that BirdNET wrapper explicitly accepts use_location_filter."""

    def __call__(
        self,
        samples: NDArray[np.float64],
        sr: int,
        *,
        use_location_filter: bool = False,
    ) -> list[SpeciesDetection]: ...


class PannsWrapper:
    """Wrapper around PANNs (CNN14) sound event detection."""

    def __init__(self, detector_fn: PannsDetectorFn | None = None) -> None:
        self._detector_fn = detector_fn

    def detect(
        self, samples: NDArray[np.float64], sample_rate_hz: int
    ) -> list[AudioEventDetection]:
        """Run PANNs event detection; returns empty list if no backend is configured."""
        if self._detector_fn is None:
            return []
        raw = self._detector_fn(samples, sample_rate_hz)
        return [
            AudioEventDetection(
                label=d.label,
                start_s=d.start_s,
                end_s=d.end_s,
                confidence=d.confidence,
                calibrated=False,
            )
            for d in raw
        ]


class BirdNetWrapper:
    """Wrapper around BirdNET-Analyzer with location filter permanently disabled."""

    def __init__(self, detector_fn: BirdNetDetectorFn | None = None) -> None:
        self._detector_fn = detector_fn

    def detect(self, samples: NDArray[np.float64], sample_rate_hz: int) -> list[SpeciesDetection]:
        """Run BirdNET species detection with use_location_filter=False."""
        if self._detector_fn is None:
            return []
        # Hard invariant (AGENTS.md / ENGINES.md): never pass claimed location to BirdNET.
        raw = self._detector_fn(samples, sample_rate_hz, use_location_filter=False)
        return [
            SpeciesDetection(
                species_common=d.species_common,
                species_scientific=d.species_scientific,
                start_s=d.start_s,
                end_s=d.end_s,
                confidence=d.confidence,
                calibrated=False,
            )
            for d in raw
        ]
