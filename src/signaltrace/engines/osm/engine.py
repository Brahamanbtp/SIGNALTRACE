"""Map-feature search engine using OpenStreetMap clues (docs/ENGINES.md section 4)."""

import math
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
    Quality,
)
from signaltrace.engines.base import (
    Applicability,
    Engine,
    EngineContext,
    EngineInputs,
    build_engine_result,
)
from signaltrace.engines.osm.client import CachedOsmClient, OsmFeature
from signaltrace.grid.base import get_grid

EARTH_RADIUS_M = 6_371_000.0


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


class OsmConfig(BaseModel):
    """Configuration for OsmFeatureEngine (all thresholds configurable)."""

    grid_scheme: Literal["h3", "latlon"] = "latlon"
    grid_resolution: int = Field(default=10, gt=0)
    time_bin_seconds: int = Field(default=3600, gt=0)
    max_cells_budget: int = Field(default=500, gt=0)
    # Placeholder incomplete-mapping parameter (ENGINES.md section 4)
    map_incompleteness: float = Field(default=0.1, ge=0.0, lt=1.0)


class OsmFeatureEngine(Engine[OsmConfig]):
    """L1 engine ranking candidate cells inside a claimed region from OSM clue tags."""

    name = "osm"
    version = "0.1.0"
    level = "L1"
    supported_media: ClassVar[set[MediaKind]] = {MediaKind.image, MediaKind.video}
    source_tags: ClassVar[set[str]] = {"reference.osm"}
    ConfigModel = OsmConfig

    def _extract_clues(self, inputs: EngineInputs) -> list[dict[str, Any]]:
        raw = inputs.extra.get("clues")
        if not isinstance(raw, list):
            return []
        return [c for c in raw if isinstance(c, dict) and "tag" in c]

    def applicable(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: OsmConfig,
    ) -> Applicability:
        _ = cfg
        clues = self._extract_clues(inputs)
        if not clues:
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["no_clues_provided"],
            )
        if claim is None or claim.place is None:
            return Applicability(
                applicable=False,
                quality=Quality.unusable,
                reasons=["no_claimed_region"],
            )
        return Applicability(applicable=True, quality=Quality.reliable, reasons=[])

    def run(
        self,
        inputs: EngineInputs,
        claim: Claim | None,
        cfg: OsmConfig,
        ctx: EngineContext,
    ) -> EngineResult:
        clues = self._extract_clues(inputs)
        if not clues or claim is None or claim.place is None:
            return build_engine_result(
                engine=self,
                inputs=inputs,
                claim=claim,
                config=cfg,
                seed=ctx.seed,
                status=EngineStatus.not_applicable,
                quality=Quality.unusable,
                quality_score=None,
                reasons=["no_clues_or_region"],
                likelihood=None,
                summary={},
                runtime_seconds=0.0,
            )

        client = ctx.references.get("osm_client")
        if not isinstance(client, CachedOsmClient):
            return build_engine_result(
                engine=self,
                inputs=inputs,
                claim=claim,
                config=cfg,
                seed=ctx.seed,
                status=EngineStatus.failed,
                quality=Quality.unusable,
                quality_score=0.0,
                reasons=["missing_osm_client_reference"],
                likelihood=None,
                summary={},
                runtime_seconds=0.0,
            )

        grid = get_grid(cfg.grid_scheme)
        cells = grid.cells(claim.place, cfg.grid_resolution)
        status = EngineStatus.ok
        quality = Quality.reliable
        q_score = 0.9
        reasons: list[str] = []

        if len(cells) > cfg.max_cells_budget:
            cells = cells[: cfg.max_cells_budget]
            status = EngineStatus.degraded
            quality = Quality.unknown
            q_score = 0.4
            reasons.append("region_exceeds_query_budget")

        coords = [grid.cell_to_latlon(c, cfg.grid_resolution) for c in cells]
        lats = [p[0] for p in coords]
        lons = [p[1] for p in coords]
        pad = 0.05
        clue_tags = [str(c["tag"]) for c in clues]
        features = client.query_features(
            clue_tags=clue_tags,
            min_lat=min(lats) - pad,
            max_lat=max(lats) + pad,
            min_lon=min(lons) - pad,
            max_lon=max(lons) + pad,
        )

        # Group features by cell_id (and also allow neighbor co-occurrence for distance checks)
        by_cell: dict[str, list[OsmFeature]] = {}
        for feat in features:
            cid = grid.latlon_to_cell(feat.lat, feat.lon, cfg.grid_resolution)
            by_cell.setdefault(cid, []).append(feat)

        relations = inputs.extra.get("distance_relations", [])
        rel_list = (
            [r for r in relations if isinstance(r, dict)]
            if isinstance(relations, list)
            else []
        )

        total_clues = len(set(clue_tags))
        lik_cells: list[LikelihoodCell] = []
        for cid in cells:
            local_feats = list(by_cell.get(cid, []))
            for n_cid in grid.neighbors(cid, cfg.grid_resolution):
                local_feats.extend(by_cell.get(n_cid, []))

            cell_tags = {f.clue_tag for f in by_cell.get(cid, [])}
            # Fallback to local neighborhood tags only for distance relation checks
            matched_fraction = len(cell_tags & set(clue_tags)) / max(1, total_clues)

            relation_bonus = 0.0
            for rel in rel_list:
                tag_a = str(rel.get("tag_a", ""))
                tag_b = str(rel.get("tag_b", ""))
                max_d = float(rel.get("max_distance_m", 1000.0))
                feats_a = [f for f in local_feats if f.clue_tag == tag_a]
                feats_b = [f for f in local_feats if f.clue_tag == tag_b]
                if any(
                    _haversine_m(fa.lat, fa.lon, fb.lat, fb.lon) <= max_d
                    for fa in feats_a
                    for fb in feats_b
                ):
                    relation_bonus += 1.0

            raw_score = matched_fraction + 0.5 * relation_bonus
            # Account for incomplete OSM mapping: missing features don't zero out a cell.
            val = cfg.map_incompleteness + (1.0 - cfg.map_incompleteness) * raw_score
            lik_cells.append(LikelihoodCell(cell_id=cid, t_bin=None, value=val))

        grid_spec = GridSpec(
            scheme=cfg.grid_scheme,
            resolution=cfg.grid_resolution,
            time_bin_seconds=cfg.time_bin_seconds,
            region=claim.place,
        )
        likelihood = Likelihood(
            grid=grid_spec,
            cells=lik_cells,
            support_cells=cells,
            support_time=claim.time,
            normalised=False,
        )

        inherited_tags = {
            str(c["source_tag"]) for c in clues if isinstance(c.get("source_tag"), str)
        }
        all_tags = sorted(self.source_tags | inherited_tags)

        res = build_engine_result(
            engine=self,
            inputs=inputs,
            claim=claim,
            config=cfg,
            seed=ctx.seed,
            status=status,
            quality=quality,
            quality_score=q_score,
            reasons=reasons,
            likelihood=likelihood,
            summary={
                "clue_tags": sorted(set(clue_tags)),
                "features_found": len(features),
                "limits": [
                    "OpenStreetMap coverage is incomplete and varies by region.",
                    "Co-occurrence depends on grid resolution and query budget.",
                ],
            },
            runtime_seconds=0.0,
        )
        return res.model_copy(update={"source_tags": all_tags})
