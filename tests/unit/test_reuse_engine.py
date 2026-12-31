"""Unit tests for perceptual hashing and the re-use check engine."""

import io
from datetime import UTC, datetime

from PIL import Image, ImageDraw

from signaltrace.core.schemas import EngineStatus, MediaKind, Quality, Trust
from signaltrace.engines.base import EngineInputs, default_context
from signaltrace.engines.reuse.engine import ReuseCheckEngine, ReuseConfig
from signaltrace.engines.reuse.hashing import (
    LocalReferenceSet,
    compute_frame_hashes,
    manual_external_observation,
)


def _make_patterned_image(seed_offset: int = 0) -> Image.Image:
    """Create a synthetic high-contrast image with distinct geometric shapes."""
    img = Image.new("RGB", (256, 256), color=(240, 240, 240))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20 + seed_offset, 20, 120, 180], fill=(20, 60, 180))
    draw.ellipse([110, 80 + seed_offset, 220, 210], fill=(200, 40, 40))
    draw.line([0, 255, 255, 0], fill=(10, 140, 40), width=8)
    return img


def _make_unrelated_image() -> Image.Image:
    """Create a structurally unrelated image (horizontal stripes)."""
    img = Image.new("RGB", (256, 256), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    for y in range(0, 256, 32):
        draw.rectangle([0, y, 256, y + 14], fill=(10, 10, 10))
    return img


def _to_jpeg_bytes(img: Image.Image, quality: int = 85) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def test_reuse_matches_reencoded_resized_cropped_and_rejects_unrelated() -> None:
    """Re-encoded, resized, and lightly cropped copies match; unrelated images do not."""
    orig = _make_patterned_image()
    orig_bytes = _to_jpeg_bytes(orig, quality=95)
    ref_entry = compute_frame_hashes(orig_bytes, item_id="ref-1")

    ref_set = LocalReferenceSet.from_entries([ref_entry])
    assert ref_set.size == 1
    assert len(ref_set.set_hash) == 64

    # 1. Re-encoded + resized + lightly cropped copy
    cropped = orig.crop((8, 8, 248, 248)).resize((192, 192))
    copy_bytes = _to_jpeg_bytes(cropped, quality=60)

    engine = ReuseCheckEngine()
    cfg = ReuseConfig(max_hamming_distance=14)
    ctx = default_context(0)
    ctx.references["reuse_reference_set"] = ref_set

    inputs_copy = EngineInputs(
        media_sha256s=["a" * 64],
        media_kinds={MediaKind.image},
        extra={"frames_bytes": [copy_bytes]},
    )
    res_copy = engine.run(inputs_copy, None, cfg, ctx)
    assert res_copy.status == EngineStatus.ok
    assert res_copy.likelihood is None
    assert res_copy.summary["reference_set_hash"] == ref_set.set_hash
    assert res_copy.summary["reference_set_size"] == 1
    assert len(res_copy.summary["matches"]) == 1
    assert res_copy.summary["matches"][0]["item_id"] == "ref-1"

    # 2. Unrelated image does not match
    unrelated_bytes = _to_jpeg_bytes(_make_unrelated_image(), quality=85)
    inputs_unrel = EngineInputs(
        media_sha256s=["b" * 64],
        media_kinds={MediaKind.image},
        extra={"frames_bytes": [unrelated_bytes]},
    )
    res_unrel = engine.run(inputs_unrel, None, cfg, ctx)
    assert res_unrel.status == EngineStatus.ok
    assert res_unrel.summary["matches"] == []


def test_reuse_degrades_when_too_few_key_frames() -> None:
    """Quality gate returns degraded when fewer than min_key_frames are extracted."""
    engine = ReuseCheckEngine()
    cfg = ReuseConfig(min_key_frames=3)
    ref_set = LocalReferenceSet.from_entries([])
    ctx = default_context(0)
    ctx.references["reuse_reference_set"] = ref_set

    img_bytes = _to_jpeg_bytes(_make_patterned_image())
    inputs = EngineInputs(
        media_sha256s=["c" * 64],
        media_kinds={MediaKind.video},
        extra={"frames_bytes": [img_bytes]},
    )
    res = engine.run(inputs, None, cfg, ctx)
    assert res.status == EngineStatus.degraded
    assert res.quality == Quality.ambiguous
    assert "fewer_than_min_key_frames" in res.reasons


def test_manual_external_observation_is_unverified() -> None:
    """Manual external search observations carry URL, date, and trust=unverified."""
    obs = manual_external_observation(
        media_sha256="d" * 64,
        url="https://example.com/archive/clip1",
        observed_date=datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC),
        note="Found earlier upload",
    )
    assert obs.trust == Trust.unverified
    assert obs.source == "user"
    assert obs.value["url"] == "https://example.com/archive/clip1"
