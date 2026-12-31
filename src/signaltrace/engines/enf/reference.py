"""Mains reference log reader for agreed CSV format (timestamp_utc, frequency_hz)."""

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from signaltrace.core.time import parse_utc_z


@dataclass(frozen=True)
class MainsReferenceLog:
    """Time-indexed mains frequency reference series (default 1 Hz)."""

    timestamps_utc: list[datetime]
    frequencies_hz: NDArray[np.float64]


def read_mains_csv(path: Path) -> MainsReferenceLog:
    """Read a CSV mains log with columns timestamp_utc (ISO 8601 Z) and frequency_hz."""
    timestamps: list[datetime] = []
    freqs: list[float] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not {"timestamp_utc", "frequency_hz"}.issubset(
            set(reader.fieldnames)
        ):
            raise ValueError(
                "Mains CSV must contain 'timestamp_utc' and 'frequency_hz' columns."
            )
        for row in reader:
            timestamps.append(parse_utc_z(row["timestamp_utc"].strip()))
            freqs.append(float(row["frequency_hz"]))

    return MainsReferenceLog(
        timestamps_utc=timestamps,
        frequencies_hz=np.asarray(freqs, dtype=np.float64),
    )
