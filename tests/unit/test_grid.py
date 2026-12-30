"""Unit tests for Grid implementations, TimeAxis, and sparse likelihood utilities."""

import math
from datetime import UTC, datetime, timedelta

from signaltrace.core.schemas import GridSpec, Likelihood, LikelihoodCell, Place, TimeRange
from signaltrace.grid.base import TimeAxis, get_grid
from signaltrace.grid.h3_grid import H3Grid
from signaltrace.grid.latlon import LatLonGrid
from signaltrace.grid.likelihood import (
    apply_floor,
    combine_log_likelihoods,
    normalize_over_support,
    to_log_likelihood_map,
)


def test_latlon_grid_roundtrip_neighbors_and_area() -> None:
    """LatLonGrid converts lat/lon -> cell -> lat/lon, finds neighbors, and computes area."""
    grid = LatLonGrid()
    res = 1000  # 1 degree
    cell = grid.latlon_to_cell(51.5, -0.1, res)
    lat, lon = grid.cell_to_latlon(cell, res)
    assert abs(lat - 51.5) <= 1.0
    assert abs(lon - (-0.1)) <= 1.0

    neighbors = grid.neighbors(cell, res)
    assert len(neighbors) == 8
    assert cell not in neighbors

    area = grid.cell_area_m2(cell, res)
    assert area > 0.0

    region = Place(kind="point", lat=51.5, lon=-0.1, radius_m=50_000.0)
    cells = grid.cells(region, res)
    assert cell in cells


def test_h3_grid_roundtrip_neighbors_and_area() -> None:
    """H3Grid converts lat/lon -> H3 cell -> lat/lon, finds ring neighbors, and computes area."""
    grid = H3Grid()
    res = 6
    cell = grid.latlon_to_cell(51.5074, -0.1278, res)
    lat, lon = grid.cell_to_latlon(cell, res)
    assert abs(lat - 51.5074) < 0.1
    assert abs(lon - (-0.1278)) < 0.1

    neighbors = grid.neighbors(cell, res)
    assert len(neighbors) == 6
    assert cell not in neighbors

    area = grid.cell_area_m2(cell, res)
    assert area > 0.0

    region = Place(kind="point", lat=51.5074, lon=-0.1278, radius_m=15_000.0)
    cells = grid.cells(region, res)
    assert cell in cells

    assert isinstance(get_grid("h3"), H3Grid)
    assert isinstance(get_grid("latlon"), LatLonGrid)


def test_time_axis_binning_roundtrip() -> None:
    """TimeAxis maps datetimes to bin indices and bin ranges consistently."""
    start = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    end = start + timedelta(hours=3)
    axis = TimeAxis(time_range=TimeRange(start_utc=start, end_utc=end), bin_seconds=3600)

    assert axis.num_bins == 3
    t_mid = start + timedelta(minutes=90)
    idx = axis.bin_for(t_mid)
    assert idx == 1
    b_range = axis.range_for(idx)
    assert b_range.start_utc <= t_mid < b_range.end_utc


def test_outside_support_is_unknown_not_zero() -> None:
    """Cells outside support_cells receive log-likelihood 0.0 (unknown), not -inf."""
    grid_spec = GridSpec(scheme="latlon", resolution=1000, time_bin_seconds=3600, region=None)
    lik = Likelihood(
        grid=grid_spec,
        cells=[LikelihoodCell(cell_id="c1", t_bin=0, value=0.8)],
        support_cells=["c1", "c2"],
        support_time=None,
        normalised=False,
    )
    domain_keys = [("c1", 0), ("c2", 0), ("c3", 0)]
    floored = apply_floor(lik, eps=1e-3)
    log_map = to_log_likelihood_map(floored, domain_keys)

    # c1 has positive likelihood; c2 is in support with implicit low value (floored);
    # c3 is OUTSIDE support so its log-likelihood is 0.0 (neutral/unknown).
    assert log_map[("c3", 0)] == 0.0
    assert log_map[("c2", 0)] < log_map[("c1", 0)]


def test_likelihood_scale_invariance() -> None:
    """Scaling all likelihood values by a constant > 0 leaves normalized posteriors identical."""
    grid_spec = GridSpec(scheme="latlon", resolution=1000, time_bin_seconds=3600, region=None)
    lik1 = Likelihood(
        grid=grid_spec,
        cells=[
            LikelihoodCell(cell_id="c1", t_bin=0, value=0.2),
            LikelihoodCell(cell_id="c2", t_bin=0, value=0.6),
        ],
        support_cells=["c1", "c2"],
        support_time=None,
        normalised=False,
    )
    lik2 = Likelihood(
        grid=grid_spec,
        cells=[
            LikelihoodCell(cell_id="c1", t_bin=0, value=200.0),
            LikelihoodCell(cell_id="c2", t_bin=0, value=600.0),
        ],
        support_cells=["c1", "c2"],
        support_time=None,
        normalised=False,
    )

    domain_keys = [("c1", 0), ("c2", 0)]
    norm1 = normalize_over_support(apply_floor(lik1, eps=1e-3), domain_keys)
    norm2 = normalize_over_support(apply_floor(lik2, eps=1e-3), domain_keys)

    assert math.isclose(norm1[("c1", 0)], norm2[("c1", 0)], rel_tol=1e-9)
    assert math.isclose(norm1[("c2", 0)], norm2[("c2", 0)], rel_tol=1e-9)

    # Also verify combine_log_likelihoods preserves relative log differences
    log1 = to_log_likelihood_map(apply_floor(lik1, eps=1e-3), domain_keys)
    log2 = to_log_likelihood_map(apply_floor(lik2, eps=1e-3), domain_keys)
    comb1 = combine_log_likelihoods([log1])
    comb2 = combine_log_likelihoods([log2])
    diff1 = comb1[("c2", 0)] - comb1[("c1", 0)]
    diff2 = comb2[("c2", 0)] - comb2[("c1", 0)]
    assert math.isclose(diff1, diff2, rel_tol=1e-9)
