"""Provider-agnostic VLMClient interface and response cache (ENGINES.md section 8)."""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field

from signaltrace.core.hashing import content_hash, sha256_bytes
from signaltrace.core.schemas import SignalTraceModel

ClueCategory = Literal[
    "sign_text",
    "road_marking",
    "vegetation",
    "architecture",
    "infrastructure",
    "language_or_script",
    "water",
    "terrain",
    "other",
]


class ExtractedClue(SignalTraceModel):
    """Fixed schema for a proposed scene clue (starts unverified)."""

    type: ClueCategory
    description: str
    frame_or_region: str
    confidence: float = Field(ge=0.0, le=1.0)
    status: Literal["unverified", "verified"] = "unverified"
    confirmed_by: str | None = None


class VLMResponse(SignalTraceModel):
    """Recorded response from a vision-language model."""

    model_name: str
    model_version: str
    prompt: str
    temperature: float
    raw_text: str
    clues: list[ExtractedClue]


class VLMClient(ABC):
    """Provider-agnostic vision-language model client."""

    model_name: str
    model_version: str

    @abstractmethod
    def extract(self, *, image_bytes: bytes, prompt: str, temperature: float) -> VLMResponse:
        """Extract structured clues from image_bytes without location guessing."""


@dataclass(frozen=True)
class CachedVLMResult:
    """Response plus whether it was served from the disk cache."""

    response: VLMResponse
    cache_hit: bool


class CachedVLMClient:
    """Caches VLM responses by (prompt, image_sha256, model_name, model_version, temperature)."""

    def __init__(self, *, client: VLMClient, cache_dir: Path | None = None) -> None:
        self._client = client
        self._cache_dir = cache_dir
        if self._cache_dir is not None:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._memory_cache: dict[str, VLMResponse] = {}

    def extract_cached(
        self,
        *,
        image_bytes: bytes,
        prompt: str,
        temperature: float = 0.0,
    ) -> CachedVLMResult:
        """Return a cached VLMResponse or invoke the underlying VLMClient."""
        key = content_hash(
            {
                "image_sha256": sha256_bytes(image_bytes),
                "prompt": prompt,
                "model_name": self._client.model_name,
                "model_version": self._client.model_version,
                "temperature": temperature,
            }
        )
        if key in self._memory_cache:
            return CachedVLMResult(response=self._memory_cache[key], cache_hit=True)

        if self._cache_dir is not None:
            cache_file = self._cache_dir / f"{key}.json"
            if cache_file.is_file():
                resp = VLMResponse.model_validate_json(cache_file.read_text(encoding="utf-8"))
                self._memory_cache[key] = resp
                return CachedVLMResult(response=resp, cache_hit=True)

        resp = self._client.extract(
            image_bytes=image_bytes,
            prompt=prompt,
            temperature=temperature,
        )
        # Enforce all newly extracted clues start unverified
        unverified_clues = [
            c.model_copy(update={"status": "unverified", "confirmed_by": None})
            for c in resp.clues
        ]
        normalized = resp.model_copy(update={"clues": unverified_clues})
        self._memory_cache[key] = normalized

        if self._cache_dir is not None:
            cache_file = self._cache_dir / f"{key}.json"
            cache_file.write_text(
                json.dumps(normalized.model_dump(mode="json"), sort_keys=True),
                encoding="utf-8",
            )
        return CachedVLMResult(response=normalized, cache_hit=False)
