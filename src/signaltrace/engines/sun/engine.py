"""Sun and shadow geometry engine (docs/ENGINES.md section 3)."""

import math
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from signaltrace.core.schemas import (
    Claim,
    EngineResult,
    EngineStatus,
    GridSpec,
    Likelihood,
    LikelihoodCell,
    MediaKind,
    Place,
    Quality,
    TimeRange,
    Uncertainty,
)
from signaltrace.engines.base import (
    Applicability,
    Engine,
    EngineContext,
    EngineInputs,
    build_engine_result,
)
from signaltrace.engines.sun.solar import solar_position
from signaltrace.grid.base import TimeAxis, get_grid


class SunShadowConfig(BaseModel):
    """Configuration for SunShadowEngine (all thresholds configurable)."""

    grid_scheme: Literal["h3", "latlon"] = "latlon"
    grid_resolution: int = Field(default=1000, gt=0)
    time_bin_seconds: int = Field(default=3600, gt=0)
    slope_allowance_deg: float = Field(default=1.0, ge=0.0)
    low_sun_threshold_deg: float = Field(default=10.0, ge=0.0)
    low_sun_extra_sigma_deg: float = Field(default=1.5, ge=0.0)
    default_sigma_h_m: float = Field(default=0.05, gt=0.0)
    default_sigma_l_m: float = Field(default=0.05, gt=0.0)
    default_sigma_az_deg: float = Field(default=10.0, gt=0.0)
    default_radius_m: float = Field(default=100_000.0, gt=0.0)
    default_time_window_hours: float = Field(default=6.0, gt=0.0)


@dataclass(frozen=True)
class SyntheticShadow:
    """Synthetic shadow observation generated from known truth."""

    object_height_m: float
    shadow_length_m: float
    sigma_h_m: float
    sigma_l_m: float
    shadow_azimuth_deg: float
    sigma_az_deg: float
    true_elevation_deg: float
    true_azimuth_deg: float


def estimate_elevation_and_sigma(
    *,
    object_height_m: float,
    shadow_length_m: float,
    sigma_h_m: float,
    sigma_l_m: float,
    slope_allowance_deg: float = 1.0,
    low_sun_threshold_deg: float = 10.0,
    low_sun_extra_sigma_deg: float = 1.5,
) -> tuple[float, float]:
    """Compute observed sun elevation (deg) and propagated 1-sigma uncertainty (deg)."""
    if object_height_m <= 0.0 or shadow_length_m <= 0.0:
        raise ValueError("object_height_m and shadow_length_m must be positive.")

    ratio = object_height_m / shadow_length_m
    e_rad = math.atan(ratio)
    e_deg = math.degrees(e_rad)

    denom = 1.0 + ratio * ratio
    de_dh = (1.0 / shadow_length_m) / denom
    de_dl = -(object_height_m / (shadow_length_m * shadow_length_m)) / denom

    sigma_rad = math.sqrt((de_dh * sigma_h_m) ** 2 + (de_dl * sigma_l_m) ** 2)
    sigma_deg = math.sqrt(math.degrees(sigma_rad) ** 2 + slope_allowance_deg**2)
    if e_deg < low_sun_threshold_deg:
        sigma_deg = math.sqrt(sigma_deg**2 + low_sun_extra_sigma_deg**2)
    return e_deg, sigma_deg


def generate_synthetic_shadow(
    *,
    lat: float,
    lon: float,
    dt_utc: datetime,
    object_height_m: float,
    sigma_h_m: float = 0.02,
    sigma_l_m: float = 0.02,
    sigma_az_deg: float = 5.0,
    seed: int = 0,
) -> SyntheticShadow:
    """Generate synthetic shadow measurements with Gaussian noise from true sun position."""
    pos = solar_position(lat, lon, dt_utc)
    if pos.elevation_deg <= 0.0:
        raise ValueError("Sun is below the horizon at the given place and time.")

    rng = random.Random(seed)
    true_length = object_height_m / math.tan(math.radians(pos.elevation_deg))
    noisy_h = max(0.01, object_height_m + rng.gauss(0.0, sigma_h_m))
    noisy_l = max(0.01, true_length + rng.gauss(0.0, sigma_l_m))
    true_shadow_az = (pos.azimuth_deg + 180.0) % 360.0
    noisy_az = (true_shadow_az + rng.gauss(0.0, sigma_az_deg)) % 360.0
    return SyntheticShadow(
        object_height_m=noisy_h,
        shadow_length_m=noisy_l,
        sigma_h_m=sigma_h_m,
        sigma_l_m=sigma_l_m,
        shadow_azimuth_deg=noisy_az,
        sigma_az_deg=sigma_az_deg,
        true_elevation_deg=pos.elevation_deg,
        true_azimuth_deg=pos.azimuth_deg,
    )


def _angular_diff_deg(a: float, b: float) -> float:
    diff = (a - b + 180.0) % 360.0 - 180.0
    return abs(diff)


class SunShadowEngine(Engine[SunShadowConfig]):
    """L1 engine checking shadow geometry against predicted solar elevation and azimuth."""

    name = "sun"
    version = "0.1.0"
    level = "L1"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.image, MediaKind.video}
    source_tags: ClassVar[set[str]] = {"image.pixels"}
    ConfigModel = SunShadowConfig

    def _extract_shadow(self, inputs: EngineInputs) -> dict[str, Any] | None:
        raw = inputs.extra.get("shadow")
        return raw if isinstance(raw, dict) else None

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: SunShadowConfig,
    ) -> Applicability:
        _ = claim, cfg
        shadow = self._extract_shadow(inputs)
        if shadow is None:
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["no_measurable_shadow"],
            )
        if shadow.get("diffuse_light"):
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["diffuse_light_no_sharp_shadow"],
            )
        if shadow.get("sloped_ground_uncorrected"):
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["sloped_ground_without_correction"],
            )
        h = shadow.get("object_height_m")
        length = shadow.get("shadow_length_m")
        if not isinstance(h, (int, float)) or not isinstance(length, (int, float)):
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["missing_height_or_shadow_length"],
            )
        if h <= 0.0 or length <= 0.0:
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["non_positive_shadow_geometry"],
            )
        return Applicability(applicable=True, quality=Quality.reliable, reasons=[])

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: SunShadowConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        shadow = self._extract_shadow(inputs)
        if shadow is None:
            return build_engine_result(
                engine=self,
                inputs=inputs,
                claim=claim,
                config=cfg,
                seed=ctx.seed,
                status=EngineStatus.not_applicable,
                quality=Quality.unusable,
                quality_score=None,
                reasons=["no_measurable_shadow"],
                likelihood=None,
                summary={},
                runtime_seconds=0.0,
            )

        h = float(shadow["object_height_m"])
        length = float(shadow["shadow_length_m"])
        sigma_h = float(shadow.get("sigma_h_m", cfg.default_sigma_h_m))
        sigma_l = float(shadow.get("sigma_l_m", cfg.default_sigma_l_m))
        e_obs, sigma_e = estimate_elevation_and_sigma(
            object_height_m=h,
            shadow_length_m=length,
            sigma_h_m=sigma_h,
            sigma_l_m=sigma_l,
            slope_allowance_deg=cfg.slope_allowance_deg,
            low_sun_threshold_deg=cfg.low_sun_threshold_deg,
            low_sun_extra_sigma_deg=cfg.low_sun_extra_sigma_deg,
        )

        # Resolve spatial region and time range (handle missing axes per ENGINES.md)
        region = (
            claim.place
            if claim and claim.place
            else Place(kind="point", lat=0.0, lon=0.0, radius_m=cfg.default_radius_m)
        )
        if claim and claim.time:
            time_range = claim.time
        else:
            now = datetime(2026, 6, 21, 12, 0, 0, tzinfo=UTC)
            half = timedelta(hours=cfg.default_time_window_hours / 2.0)
            time_range = TimeRange(start_utc=now - half, end_utc=now + half)

        grid = get_grid(cfg.grid_scheme)
        cells = grid.cells(region, cfg.grid_resolution)
        axis = TimeAxis(time_range=time_range, bin_seconds=cfg.time_bin_seconds)

        use_azimuth = bool(
            shadow.get("camera_heading_confirmed") and shadow.get("shadow_azimuth_deg") is not None
        )
        obs_shadow_az = float(shadow["shadow_azimuth_deg"]) if use_azimuth else 0.0
        sigma_az = float(shadow.get("sigma_az_deg", cfg.default_sigma_az_deg))

        lik_cells: list[LikelihoodCell] = []
        for cid in cells:
            clat, clon = grid.cell_to_latlon(cid, cfg.grid_resolution)
            for t_bin in range(axis.num_bins):
                tr = axis.range_for(t_bin)
                mid_dt = tr.start_utc + (tr.end_utc - tr.start_utc) / 2
                pred = solar_position(clat, clon, mid_dt)
                if pred.elevation_deg <= 0.0:
                    val = 1e-12
                else:
                    z_e = (e_obs - pred.elevation_deg) / sigma_e
                    val = math.exp(-0.5 * z_e * z_e)
                    if use_azimuth:
                        pred_shadow_az = (pred.azimuth_deg + 180.0) % 360.0
                        d_az = _angular_diff_deg(obs_shadow_az, pred_shadow_az)
                        z_az = d_az / sigma_az
                        val *= math.exp(-0.5 * z_az * z_az)
                lik_cells.append(LikelihoodCell(cell_id=cid, t_bin=t_bin, value=val))

        grid_spec = GridSpec(
            scheme=cfg.grid_scheme,
            resolution=cfg.grid_resolution,
            time_bin_seconds=cfg.time_bin_seconds,
            region=region,
        )
        likelihood = Likelihood(
            grid=grid_spec,
            cells=lik_cells,
            support_cells=cells,
            support_time=time_range,
            normalised=False,
        )

        # Lower quality score for low sun elevation
        quality = Quality.reliable
        q_score = 0.9 if e_obs >= cfg.low_sun_threshold_deg else 0.55

        tags = sorted(
            self.source_tags | ({"user.measurement"} if shadow.get("measured_by_user") else set())
        )
        res = build_engine_result(
            engine=self,
            inputs=inputs,
            claim=claim,
            config=cfg,
            seed=ctx.seed,
            status=EngineStatus.ok,
            quality=quality,
            quality_score=q_score,
            reasons=[],
            likelihood=likelihood,
            summary={
                "observed_elevation_deg": e_obs,
                "sigma_elevation_deg": sigma_e,
                "used_azimuth": use_azimuth,
                "limits": [
                    "Assumes flat ground and a vertical shadow-casting object.",
                    "Camera heading from metadata is ignored unless confirmed.",
                ],
            },
            uncertainty=Uncertainty(
                kind="interval",
                low=max(0.0, e_obs - 1.96 * sigma_e),
                high=min(90.0, e_obs + 1.96 * sigma_e),
                level=0.95,
                note=None,
            ),
            runtime_seconds=0.0,
        )
        return res.model_copy(update={"source_tags": tags})
