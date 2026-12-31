"""Cached OpenStreetMap query layer and offline extract reader (ENGINES.md section 4)."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from signaltrace.core.hashing import content_hash


@dataclass(frozen=True)
class OsmFeature:
    """One OSM feature with coordinates and normalized clue tag."""

    id: str
    lat: float
    lon: float
    clue_tag: str
    tags: dict[str, str]


# Mapping from SIGNALTRACE clue tags to OSM Overpass tag filters.
CLUE_TO_OSM_TAGS: dict[str, dict[str, str]] = {
    "railway_crossing": {"railway": "level_crossing"},
    "water_tower": {"man_made": "water_tower"},
    "roundabout": {"junction": "roundabout"},
    "bridge": {"bridge": "yes"},
    "church": {"amenity": "place_of_worship"},
    "school": {"amenity": "school"},
}


class CachedOsmClient:
    """Offline-capable OSM client backed by a local extract and disk JSON cache."""

    def __init__(
        self,
        *,
        features: list[OsmFeature],
        cache_dir: Path | None = None,
    ) -> None:
        self._features = features
        self._cache_dir = cache_dir
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_extract_file(
        cls,
        extract_path: Path,
        *,
        cache_dir: Path | None = None,
    ) -> "CachedOsmClient":
        """Load features from a committed JSON extract file."""
        raw: dict[str, Any] = json.loads(extract_path.read_text(encoding="utf-8"))
        features = [
            OsmFeature(
                id=str(item["id"]),
                lat=float(item["lat"]),
                lon=float(item["lon"]),
                clue_tag=str(item["clue_tag"]),
                tags={str(k): str(v) for k, v in item.get("tags", {}).items()},
            )
            for item in raw.get("features", [])
        ]
        return cls(features=features, cache_dir=cache_dir)

    def query_features(
        self,
        *,
        clue_tags: list[str],
        min_lat: float,
        max_lat: float,
        min_lon: float,
        max_lon: float,
    ) -> list[OsmFeature]:
        """Return features matching clue_tags within the bounding box, using disk cache."""
        cache_key = content_hash(
            {
                "clue_tags": sorted(clue_tags),
                "bbox": [min_lat, max_lat, min_lon, max_lon],
            }
        )
        if self._cache_dir is not None:
            cache_file = self._cache_dir / f"{cache_key}.json"
            if cache_file.is_file():
                cached_raw: list[dict[str, Any]] = json.loads(
                    cache_file.read_text(encoding="utf-8")
                )
                return [
                    OsmFeature(
                        id=str(x["id"]),
                        lat=float(x["lat"]),
                        lon=float(x["lon"]),
                        clue_tag=str(x["clue_tag"]),
                        tags={str(k): str(v) for k, v in x.get("tags", {}).items()},
                    )
                    for x in cached_raw
                ]

        tag_set = set(clue_tags)
        matched = [
            f
            for f in self._features
            if f.clue_tag in tag_set
            and min_lat <= f.lat <= max_lat
            and min_lon <= f.lon <= max_lon
        ]

        if self._cache_dir is not None:
            cache_file = self._cache_dir / f"{cache_key}.json"
            serialized = [
                {
                    "id": f.id,
                    "lat": f.lat,
                    "lon": f.lon,
                    "clue_tag": f.clue_tag,
                    "tags": f.tags,
                }
                for f in matched
            ]
            cache_file.write_text(json.dumps(serialized, sort_keys=True), encoding="utf-8")

        return matched
