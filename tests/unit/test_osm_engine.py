"""Unit tests for the offline OSM map-feature search engine."""

from datetime import UTC, datetime
from pathlib import Path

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
from signaltrace.engines.osm.client import CachedOsmClient
from signaltrace.engines.osm.engine import OsmConfig, OsmFeatureEngine
from signaltrace.grid.base import get_grid

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "osm_extract.json"


def _make_claim(radius_m: float = 4000.0) -> Claim:
    now = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    return Claim(
        id="claim-osm-1",
        case_id="case-osm-1",
        type=ClaimType.place,
        place=Place(kind="point", lat=51.5074, lon=-0.1278, radius_m=radius_m),
        time=TimeRange(start_utc=now, end_utc=now),
        statement="Verify intersection near railway crossing and water tower",
        is_known_false=None,
        created_by="analyst-1",
        created_at=now,
    )


def test_osm_known_cell_ranks_first_offline(tmp_path: Path) -> None:
    """Known cell with co-occurring features ranks first using committed offline fixture."""
    client = CachedOsmClient.from_extract_file(FIXTURE_PATH, cache_dir=tmp_path / "osm_cache")
    engine = OsmFeatureEngine()
    claim = _make_claim()
    inputs = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.image},
        extra={
            "clues": [
                {"tag": "railway_crossing", "source_tag": "image.pixels"},
                {"tag": "water_tower", "source_tag": "image.pixels"},
                {"tag": "roundabout", "source_tag": "user.observation"},
            ],
            "distance_relations": [
                {"tag_a": "railway_crossing", "tag_b": "water_tower", "max_distance_m": 500.0}
            ],
        },
    )
    cfg = OsmConfig(grid_scheme="latlon", grid_resolution=10)
    ctx = default_context(0)
    ctx.references["osm_client"] = client

    res = engine.run(inputs, claim, cfg, ctx)
    assert res.status == EngineStatus.ok
    assert res.quality == Quality.reliable
    assert res.likelihood is not None
    assert "reference.osm" in res.source_tags
    assert "image.pixels" in res.source_tags

    grid = get_grid("latlon")
    expected_cell = grid.latlon_to_cell(51.5074, -0.1278, 10)
    best_cell = max(res.likelihood.cells, key=lambda c: c.value)
    assert best_cell.cell_id == expected_cell


def test_osm_declines_without_clues_and_degrades_on_large_region(tmp_path: Path) -> None:
    """Engine returns not_applicable without clues and degraded if region exceeds budget."""
    engine = OsmFeatureEngine()
    cfg = OsmConfig(grid_scheme="latlon", grid_resolution=10, max_cells_budget=50)

    no_clues = EngineInputs(media_sha256s=["a" * 64], media_kinds={MediaKind.image}, extra={})
    app = engine.applicable(no_clues, _make_claim(), cfg)
    assert app.applicable is False

    client = CachedOsmClient.from_extract_file(FIXTURE_PATH, cache_dir=tmp_path / "osm_cache")
    ctx = default_context(0)
    ctx.references["osm_client"] = client
    with_clues = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.image},
        extra={"clues": [{"tag": "roundabout"}]},
    )
    res = engine.run(with_clues, _make_claim(radius_m=50_000.0), cfg, ctx)
    assert res.status == EngineStatus.degraded
    assert "region_exceeds_query_budget" in res.reasons
