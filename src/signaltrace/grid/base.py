"""Grid interface, TimeAxis, and grid factory."""

import math
from abc import ABC, abstractmethod
from datetime import datetime, timedelta
from typing import Literal

from signaltrace.core.schemas import Place, TimeRange
from signaltrace.core.time import ensure_utc


class Grid(ABC):
    """Abstract spatial grid interface (docs/ARCHITECTURE.md section 5.5)."""

    scheme: Literal["h3", "latlon"]

    @abstractmethod
    def latlon_to_cell(self, lat: float, lon: float, resolution: int) -> str:
        """Return the cell ID containing (lat, lon) at the given resolution."""

    @abstractmethod
    def cell_to_latlon(self, cell_id: str, resolution: int) -> tuple[float, float]:
        """Return the representative (lat, lon) center of cell_id."""

    @abstractmethod
    def neighbors(self, cell_id: str, resolution: int) -> list[str]:
        """Return adjacent neighbor cell IDs."""

    @abstractmethod
    def cell_area_m2(self, cell_id: str, resolution: int) -> float:
        """Return the approximate area of cell_id in square metres."""

    @abstractmethod
    def cells(self, region: Place, resolution: int) -> list[str]:
        """Return all cell IDs covering the given Place region."""


class TimeAxis:
    """Discrete UTC time axis with configurable bin width."""

    def __init__(self, *, time_range: TimeRange, bin_seconds: int) -> None:
        if bin_seconds <= 0:
            raise ValueError("bin_seconds must be positive.")
        self.time_range = time_range
        self.bin_seconds = bin_seconds
        total_s = (time_range.end_utc - time_range.start_utc).total_seconds()
        self.num_bins = max(1, math.ceil(total_s / bin_seconds))

    def bin_for(self, dt: datetime) -> int:
        """Return the 0-based bin index for dt."""
        utc_dt = ensure_utc(dt)
        offset_s = (utc_dt - self.time_range.start_utc).total_seconds()
        if offset_s < 0:
            raise ValueError("Datetime is before TimeAxis start_utc.")
        idx = int(offset_s // self.bin_seconds)
        return min(idx, self.num_bins - 1)

    def range_for(self, t_bin: int) -> TimeRange:
        """Return the UTC TimeRange covered by bin index t_bin."""
        if t_bin < 0 or t_bin >= self.num_bins:
            raise IndexError(f"t_bin {t_bin} out of range [0, {self.num_bins}).")
        start = self.time_range.start_utc + timedelta(seconds=t_bin * self.bin_seconds)
        end = min(
            self.time_range.end_utc,
            start + timedelta(seconds=self.bin_seconds),
        )
        return TimeRange(start_utc=start, end_utc=end)


def get_grid(scheme: Literal["h3", "latlon"]) -> Grid:
    """Factory returning the Grid implementation for the requested scheme."""
    if scheme == "h3":
        from signaltrace.grid.h3_grid import H3Grid

        return H3Grid()
    if scheme == "latlon":
        from signaltrace.grid.latlon import LatLonGrid

        return LatLonGrid()
    raise ValueError(f"Unsupported grid scheme: {scheme}")
