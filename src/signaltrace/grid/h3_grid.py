"""H3 hierarchical hexagonal grid implementation."""

import math
from typing import Literal

import h3

from signaltrace.core.schemas import Place
from signaltrace.grid.base import Grid


class H3Grid(Grid):
    """H3 hexagonal grid wrapping uber/h3-py."""

    scheme: Literal["h3", "latlon"] = "h3"

    def latlon_to_cell(self, lat: float, lon: float, resolution: int) -> str:
        return str(h3.latlng_to_cell(lat, lon, resolution))

    def cell_to_latlon(self, cell_id: str, resolution: int) -> tuple[float, float]:
        _ = resolution
        lat, lon = h3.cell_to_latlng(cell_id)
        return float(lat), float(lon)

    def neighbors(self, cell_id: str, resolution: int) -> list[str]:
        _ = resolution
        ring = h3.grid_ring(cell_id, 1)
        return sorted(str(c) for c in ring if str(c) != cell_id)

    def cell_area_m2(self, cell_id: str, resolution: int) -> float:
        _ = resolution
        return float(h3.cell_area(cell_id, unit="m^2"))

    def cells(self, region: Place, resolution: int) -> list[str]:
        if region.kind == "point":
            assert region.lat is not None and region.lon is not None
            center = self.latlon_to_cell(region.lat, region.lon, resolution)
            radius_m = region.radius_m or 0.0
            if radius_m <= 0.0:
                return [center]
            area = self.cell_area_m2(center, resolution)
            approx_cell_radius_m = math.sqrt(area / math.pi)
            k = max(1, math.ceil(radius_m / max(1.0, approx_cell_radius_m)))
            return sorted(str(c) for c in h3.grid_disk(center, k))

        geojson = region.geojson or {}
        poly_cells = h3.geo_to_cells(geojson, res=resolution)
        return sorted(str(c) for c in poly_cells)
