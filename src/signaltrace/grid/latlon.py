"""Plain latitude/longitude rectangular grid implementation."""

import math
from typing import Literal

from signaltrace.core.schemas import Place
from signaltrace.grid.base import Grid

EARTH_RADIUS_M = 6_371_000.0


class LatLonGrid(Grid):
    """Rectangular lat/lon grid where resolution = degrees * 1000 (e.g. 1000 = 1.0 deg)."""

    scheme: Literal["h3", "latlon"] = "latlon"

    @staticmethod
    def _step_deg(resolution: int) -> float:
        if resolution <= 0:
            raise ValueError("resolution must be positive.")
        return resolution / 1000.0

    @staticmethod
    def _parse_cell(cell_id: str) -> tuple[int, int]:
        lat_s, lon_s = cell_id.split(":", 1)
        return int(lat_s), int(lon_s)

    def latlon_to_cell(self, lat: float, lon: float, resolution: int) -> str:
        step = self._step_deg(resolution)
        lat_idx = math.floor((lat + 90.0) / step)
        lon_idx = math.floor((lon + 180.0) / step)
        return f"{lat_idx}:{lon_idx}"

    def cell_to_latlon(self, cell_id: str, resolution: int) -> tuple[float, float]:
        step = self._step_deg(resolution)
        lat_idx, lon_idx = self._parse_cell(cell_id)
        lat = -90.0 + (lat_idx + 0.5) * step
        lon = -180.0 + (lon_idx + 0.5) * step
        return lat, lon

    def neighbors(self, cell_id: str, resolution: int) -> list[str]:
        _ = resolution
        lat_idx, lon_idx = self._parse_cell(cell_id)
        out: list[str] = []
        for dlat in (-1, 0, 1):
            for dlon in (-1, 0, 1):
                if dlat == 0 and dlon == 0:
                    continue
                out.append(f"{lat_idx + dlat}:{lon_idx + dlon}")
        return out

    def cell_area_m2(self, cell_id: str, resolution: int) -> float:
        step = self._step_deg(resolution)
        lat_center, _ = self.cell_to_latlon(cell_id, resolution)
        dlat_rad = math.radians(step)
        dlon_rad = math.radians(step)
        lat1 = math.radians(max(-90.0, lat_center - step / 2.0))
        lat2 = math.radians(min(90.0, lat_center + step / 2.0))
        return abs(
            (EARTH_RADIUS_M**2) * dlon_rad * (math.sin(lat2) - math.sin(lat1))
        ) or (EARTH_RADIUS_M**2) * dlat_rad * dlon_rad

    def cells(self, region: Place, resolution: int) -> list[str]:
        step = self._step_deg(resolution)
        if region.kind == "point":
            assert region.lat is not None and region.lon is not None
            radius_m = region.radius_m or 0.0
            dlat = math.degrees(radius_m / EARTH_RADIUS_M)
            cos_lat = max(0.01, math.cos(math.radians(region.lat)))
            dlon = dlat / cos_lat
            min_lat, max_lat = region.lat - dlat, region.lat + dlat
            min_lon, max_lon = region.lon - dlon, region.lon + dlon
        else:
            # Bounding box from GeoJSON coordinates
            coords = _extract_geojson_coords(region.geojson or {})
            if not coords:
                return []
            lons = [c[0] for c in coords]
            lats = [c[1] for c in coords]
            min_lat, max_lat = min(lats), max(lats)
            min_lon, max_lon = min(lons), max(lons)

        lat_start = math.floor((max(-90.0, min_lat) + 90.0) / step)
        lat_end = math.floor((min(90.0, max_lat) + 90.0) / step)
        lon_start = math.floor((max(-180.0, min_lon) + 180.0) / step)
        lon_end = math.floor((min(180.0, max_lon) + 180.0) / step)

        result: list[str] = []
        for li in range(lat_start, lat_end + 1):
            for lj in range(lon_start, lon_end + 1):
                result.append(f"{li}:{lj}")
        return result


def _extract_geojson_coords(obj: object) -> list[tuple[float, float]]:
    """Recursively extract (lon, lat) pairs from a GeoJSON dict."""
    if isinstance(obj, dict):
        if "coordinates" in obj:
            return _extract_geojson_coords(obj["coordinates"])
        out: list[tuple[float, float]] = []
        for val in obj.values():
            out.extend(_extract_geojson_coords(val))
        return out
    if isinstance(obj, list) and obj:
        if isinstance(obj[0], (int, float)) and len(obj) >= 2:
            return [(float(obj[0]), float(obj[1]))]
        out = []
        for item in obj:
            out.extend(_extract_geojson_coords(item))
        return out
    return []
