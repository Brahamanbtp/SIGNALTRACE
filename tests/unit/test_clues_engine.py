"""Unit tests for the clue extraction engine, VLMClient cache, and confirmation workflow."""

from pathlib import Path

from signaltrace.core.schemas import EngineStatus, MediaKind
from signaltrace.engines.base import EngineInputs, default_context
from signaltrace.engines.clues.client import (
    CachedVLMClient,
    ExtractedClue,
    VLMClient,
    VLMResponse,
)
from signaltrace.engines.clues.engine import (
    ClueExtractionEngine,
    CluesConfig,
    confirm_clue,
    verified_clues_for_osm,
)


class _StubVLMClient(VLMClient):
    model_name = "stub-vlm"
    model_version = "0.1.0"

    def __init__(self, clues: list[ExtractedClue]) -> None:
        self._clues = clues
        self.calls = 0

    def extract(self, *, image_bytes: bytes, prompt: str, temperature: float) -> VLMResponse:
        _ = image_bytes
        self.calls += 1
        return VLMResponse(
            model_name=self.model_name,
            model_version=self.model_version,
            prompt=prompt,
            temperature=temperature,
            raw_text="stub response",
            clues=list(self._clues),
        )


def test_clue_extraction_caches_and_starts_unverified(tmp_path: Path) -> None:
    """Clues start unverified, cache hits avoid repeat VLM calls, and only verified affect OSM."""
    stub = _StubVLMClient(
        [
            ExtractedClue(
                type="infrastructure",
                description="Red brick water tower on horizon",
                frame_or_region="frame_0",
                confidence=0.88,
                status="unverified",
            )
        ]
    )
    cached_client = CachedVLMClient(client=stub, cache_dir=tmp_path / "vlm_cache")
    engine = ClueExtractionEngine()
    cfg = CluesConfig(temperature=0.0)
    ctx = default_context(0)
    ctx.references["vlm_client"] = cached_client

    inputs = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.image},
        extra={"image_bytes": b"synthetic-image-bytes"},
    )
    r1 = engine.run(inputs, None, cfg, ctx)
    r2 = engine.run(inputs, None, cfg, ctx)

    assert r1.status == EngineStatus.ok
    assert r1.likelihood is None
    assert stub.calls == 1
    assert r2.summary["cache_hit"] is True
    assert "image.pixels" in r1.source_tags
    assert "model.vlm" in r1.source_tags

    clues = [ExtractedClue.model_validate(c) for c in r1.summary["clues"]]
    assert len(clues) == 1
    assert clues[0].status == "unverified"
    # Unverified clues cannot affect downstream OSM/verdicts
    assert verified_clues_for_osm(clues) == []

    # After human or engine confirmation, clue becomes verified
    confirmed = confirm_clue(clues[0], confirmed_by="analyst-1")
    assert confirmed.status == "verified"
    assert len(verified_clues_for_osm([confirmed])) == 1


def test_empty_image_returns_empty_clue_list(tmp_path: Path) -> None:
    """Images without usable clues return an empty list rather than invented clues."""
    stub = _StubVLMClient([])
    cached_client = CachedVLMClient(client=stub, cache_dir=tmp_path / "vlm_cache")
    engine = ClueExtractionEngine()
    ctx = default_context(0)
    ctx.references["vlm_client"] = cached_client

    inputs = EngineInputs(
        media_sha256s=["b" * 64],
        media_kinds={MediaKind.image},
        extra={"image_bytes": b"blank-sky"},
    )
    res = engine.run(inputs, None, CluesConfig(), ctx)
    assert res.status == EngineStatus.ok
    assert res.summary["clues"] == []
