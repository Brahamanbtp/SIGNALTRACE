"""Solar position wrapper using astral (docs/ARCHITECTURE.md section 3)."""

from dataclasses import dataclass
from datetime import datetime

from astral import Observer
from astral.sun import azimuth as astral_azimuth
from astral.sun import elevation as astral_elevation

from signaltrace.core.time import ensure_utc


@dataclass(frozen=True)
class SolarPosition:
    """Predicted solar elevation and azimuth in degrees."""

    elevation_deg: float
    azimuth_deg: float


def solar_position(lat: float, lon: float, dt_utc: datetime) -> SolarPosition:
    """Compute solar elevation and azimuth (degrees) at (lat, lon) and UTC time."""
    observer = Observer(latitude=lat, longitude=lon, elevation=0.0)
    ts = ensure_utc(dt_utc)
    elev = float(astral_elevation(observer=observer, dateandtime=ts))
    az = float(astral_azimuth(observer=observer, dateandtime=ts)) % 360.0
    return SolarPosition(elevation_deg=elev, azimuth_deg=az)
