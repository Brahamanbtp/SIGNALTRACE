"""Unit tests for the sun and shadow engine using synthetic ground truth."""

import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

from signaltrace.cli.main import main as cli_main
from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    EngineStatus,
    MediaKind,
    Place,
    Quality,
    Role,
    TimeRange,
)
from signaltrace.engines.base import EngineInputs, EngineRegistry
from signaltrace.engines.runner import EngineJobRunner
from signaltrace.engines.sun.engine import (
    SunShadowConfig,
    SunShadowEngine,
    estimate_elevation_and_sigma,
    generate_synthetic_shadow,
)
from signaltrace.engines.sun.solar import solar_position
from signaltrace.grid.base import TimeAxis, get_grid
from signaltrace.policy.auth import Principal
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.models import Purpose, RequestDeclaration, SubjectType
from signaltrace.store.db import create_db_engine, get_session_factory, init_db


def _make_claim(lat: float, lon: float, dt: datetime, radius_m: float = 200_000.0) -> Claim:
    return Claim(
        id="claim-sun-1",
        case_id="case-sun-1",
        type=ClaimType.place,
        place=Place(kind="point", lat=lat, lon=lon, radius_m=radius_m),
        time=TimeRange(start_utc=dt - timedelta(hours=2), end_utc=dt + timedelta(hours=2)),
        statement="Verify daytime outdoor photo",
        is_known_false=None,
        created_by="analyst-1",
        created_at=dt,
    )


def test_synthetic_truth_in_high_likelihood_and_three_sigma() -> None:
    """Synthetic truth cell/time lies in high-likelihood region and elevation is within 3 sigma."""
    true_lat, true_lon = 51.5074, -0.1278
    true_dt = datetime(2026, 6, 21, 11, 30, 0, tzinfo=UTC)
    true_pos = solar_position(true_lat, true_lon, true_dt)
    assert true_pos.elevation_deg > 10.0

    synth = generate_synthetic_shadow(
        lat=true_lat,
        lon=true_lon,
        dt_utc=true_dt,
        object_height_m=2.0,
        sigma_h_m=0.02,
        sigma_l_m=0.02,
        sigma_az_deg=5.0,
        seed=42,
    )
    e_obs_deg, sigma_e_deg = estimate_elevation_and_sigma(
        object_height_m=synth.object_height_m,
        shadow_length_m=synth.shadow_length_m,
        sigma_h_m=synth.sigma_h_m,
        sigma_l_m=synth.sigma_l_m,
    )
    assert abs(e_obs_deg - true_pos.elevation_deg) <= 3.0 * sigma_e_deg

    engine = SunShadowEngine()
    claim = _make_claim(true_lat, true_lon, true_dt)
    inputs = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.image},
        extra={
            "shadow": {
                "object_height_m": synth.object_height_m,
                "shadow_length_m": synth.shadow_length_m,
                "sigma_h_m": synth.sigma_h_m,
                "sigma_l_m": synth.sigma_l_m,
                "shadow_azimuth_deg": synth.shadow_azimuth_deg,
                "sigma_az_deg": synth.sigma_az_deg,
                "camera_heading_confirmed": True,
                "measured_by_user": True,
            }
        },
    )
    from signaltrace.engines.base import default_context

    cfg = SunShadowConfig(grid_scheme="latlon", grid_resolution=1000, time_bin_seconds=900)
    res = engine.run(inputs, claim, cfg, default_context(seed=42))

    assert res.status == EngineStatus.ok
    assert res.likelihood is not None
    assert "image.pixels" in res.source_tags
    assert "user.measurement" in res.source_tags

    grid = get_grid("latlon")
    true_cell = grid.latlon_to_cell(true_lat, true_lon, 1000)
    axis = TimeAxis(time_range=claim.time, bin_seconds=900)  # type: ignore[arg-type]
    true_bin = axis.bin_for(true_dt)

    max_val = max(c.value for c in res.likelihood.cells)
    true_vals = [
        c.value
        for c in res.likelihood.cells
        if c.cell_id == true_cell and c.t_bin == true_bin
    ]
    assert len(true_vals) == 1
    assert true_vals[0] >= 0.5 * max_val


def test_declines_without_usable_shadow() -> None:
    """Engine returns not_applicable when no shadow measurement or diffuse light."""
    engine = SunShadowEngine()
    claim = _make_claim(51.5, -0.1, datetime(2026, 6, 21, 12, 0, 0, tzinfo=UTC))
    cfg = SunShadowConfig()

    no_shadow = EngineInputs(media_sha256s=["a" * 64], media_kinds={MediaKind.image}, extra={})
    app1 = engine.applicable(no_shadow, claim, cfg)
    assert app1.applicable is False
    assert app1.quality == Quality.unusable

    diffuse = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.image},
        extra={
            "shadow": {
                "object_height_m": 2.0,
                "shadow_length_m": 1.5,
                "diffuse_light": True,
            }
        },
    )
    app2 = engine.applicable(diffuse, claim, cfg)
    assert app2.applicable is False


def test_wider_noise_widens_high_likelihood_region() -> None:
    """Increasing measurement noise widens the high-likelihood region."""
    lat, lon = 48.8566, 2.3522
    dt = datetime(2026, 5, 15, 10, 0, 0, tzinfo=UTC)
    pos = solar_position(lat, lon, dt)
    h = 2.0
    l_exact = h / math.tan(math.radians(pos.elevation_deg))

    engine = SunShadowEngine()
    claim = _make_claim(lat, lon, dt, radius_m=400_000.0)
    cfg = SunShadowConfig(grid_scheme="latlon", grid_resolution=1000, time_bin_seconds=3600)

    from signaltrace.engines.base import default_context

    narrow_inputs = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.image},
        extra={
            "shadow": {
                "object_height_m": h,
                "shadow_length_m": l_exact,
                "sigma_h_m": 0.01,
                "sigma_l_m": 0.01,
            }
        },
    )
    wide_inputs = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.image},
        extra={
            "shadow": {
                "object_height_m": h,
                "shadow_length_m": l_exact,
                "sigma_h_m": 0.25,
                "sigma_l_m": 0.25,
            }
        },
    )

    res_narrow = engine.run(narrow_inputs, claim, cfg, default_context(0))
    res_wide = engine.run(wide_inputs, claim, cfg, default_context(0))
    assert res_narrow.likelihood is not None and res_wide.likelihood is not None

    narrow_max = max(c.value for c in res_narrow.likelihood.cells)
    wide_max = max(c.value for c in res_wide.likelihood.cells)
    narrow_high = sum(1 for c in res_narrow.likelihood.cells if c.value >= 0.5 * narrow_max)
    wide_high = sum(1 for c in res_wide.likelihood.cells if c.value >= 0.5 * wide_max)
    assert wide_high >= narrow_high
    assert res_wide.summary["sigma_elevation_deg"] > res_narrow.summary["sigma_elevation_deg"]


def test_runner_and_cli_run_sun(tmp_path: Path) -> None:
    """EngineJobRunner and CLI `run --engine sun` execute end-to-end behind PolicyGate."""
    db_path = tmp_path / "sun_cli.db"
    db_url = f"sqlite:///{db_path}"
    engine_db = create_db_engine(db_url)
    init_db(engine_db)
    sf = get_session_factory(engine_db)

    registry = EngineRegistry()
    registry.register(SunShadowEngine())
    gate = PolicyGate.from_default_rules()
    runner = EngineJobRunner(registry=registry, gate=gate)

    dt = datetime(2026, 6, 21, 12, 0, 0, tzinfo=UTC)
    claim = _make_claim(51.5, -0.1, dt)
    decl = RequestDeclaration(
        purpose=Purpose.claim_verification,
        subject_type=SubjectType.public_place,
        claim=claim,
    )
    inputs = EngineInputs(
        media_sha256s=["d" * 64],
        media_kinds={MediaKind.image},
        extra={"shadow": {"object_height_m": 2.0, "shadow_length_m": 1.2}},
    )
    try:
        with sf() as session:
            out = runner.run_engine(
                session=session,
                principal=Principal(actor="analyst-1", role=Role.analyst),
                declaration=decl,
                engine_name="sun",
                inputs=inputs,
                claim=claim,
                seed=0,
            )
            session.commit()
            assert out.result.status == EngineStatus.ok
    finally:
        engine_db.dispose()

    exit_code = cli_main(
        [
            "run",
            "--engine",
            "sun",
            "--db-url",
            db_url,
            "--media-sha256",
            "d" * 64,
            "--lat",
            "51.5",
            "--lon",
            "-0.1",
            "--time-utc",
            "2026-06-21T12:00:00Z",
            "--object-height",
            "2.0",
            "--shadow-length",
            "1.2",
        ]
    )
    assert exit_code == 0
