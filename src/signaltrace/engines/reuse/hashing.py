"""Perceptual hashing (pHash/dHash), local reference set, and manual observations."""

import io
import uuid
from dataclasses import dataclass
from datetime import datetime

import imagehash
from PIL import Image

from signaltrace.core.hashing import content_hash
from signaltrace.core.schemas import Observation, Trust
from signaltrace.core.time import ensure_utc, utc_now


@dataclass(frozen=True)
class FrameHashEntry:
    """Perceptual hashes for one image or key frame."""

    item_id: str
    phash_hex: str
    dhash_hex: str


def compute_frame_hashes(image_bytes: bytes, *, item_id: str = "query") -> FrameHashEntry:
    """Compute pHash and dHash for raw image bytes."""
    with Image.open(io.BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        p_hash = imagehash.phash(rgb)
        d_hash = imagehash.dhash(rgb)
    return FrameHashEntry(
        item_id=item_id,
        phash_hex=str(p_hash),
        dhash_hex=str(d_hash),
    )


def hamming_distance(hex_a: str, hex_b: str) -> int:
    """Compute Hamming distance between two hex perceptual hashes."""
    return int(imagehash.hex_to_hash(hex_a) - imagehash.hex_to_hash(hex_b))


class LocalReferenceSet:
    """Content-hashed local reference set of perceptual hashes (no external scraping)."""

    def __init__(self, entries: list[FrameHashEntry], set_hash: str) -> None:
        self.entries = entries
        self.set_hash = set_hash

    @property
    def size(self) -> int:
        return len(self.entries)

    @classmethod
    def from_entries(cls, entries: list[FrameHashEntry]) -> "LocalReferenceSet":
        sorted_entries = sorted(entries, key=lambda e: (e.item_id, e.phash_hex, e.dhash_hex))
        set_hash = content_hash(
            [
                {"item_id": e.item_id, "phash": e.phash_hex, "dhash": e.dhash_hex}
                for e in sorted_entries
            ]
        )
        return cls(entries=sorted_entries, set_hash=set_hash)


def manual_external_observation(
    *,
    media_sha256: str,
    url: str,
    observed_date: datetime,
    note: str | None = None,
) -> Observation:
    """Record a manual external search result as an unverified user observation."""
    return Observation(
        id=str(uuid.uuid4()),
        media_sha256=media_sha256,
        name="reuse.manual_external_search",
        value={
            "url": url,
            "observed_date_utc": ensure_utc(observed_date).isoformat().replace("+00:00", "Z"),
            "note": note,
        },
        source="user",
        trust=Trust.unverified,
        created_at=utc_now(),
    )
