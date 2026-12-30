"""Canonical JSON serialization and SHA-256 content hashing."""

import hashlib
import math
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel

from signaltrace.core.time import format_utc_z


def _encode_value(value: Any) -> str:
    """Encode a Python value into canonical JSON according to DATA_MODEL.md."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float cannot be canonicalized: {value!r}")
        return repr(value)
    if isinstance(value, Enum):
        return _encode_value(value.value)
    if isinstance(value, datetime):
        return _encode_string(format_utc_z(value))
    if isinstance(value, str):
        return _encode_string(value)
    if isinstance(value, BaseModel):
        return _encode_value(value.model_dump(mode="python"))
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_encode_value(item) for item in value) + "]"
    if isinstance(value, dict):
        items = sorted(((str(k), v) for k, v in value.items()), key=lambda kv: kv[0])
        inner = ",".join(f"{_encode_string(k)}:{_encode_value(v)}" for k, v in items)
        return "{" + inner + "}"
    raise TypeError(f"Unsupported type for canonical JSON: {type(value).__name__}")


def _encode_string(text: str) -> str:
    """JSON-escape a string while preserving UTF-8 characters."""
    import json

    return json.dumps(text, ensure_ascii=False, separators=(",", ":"))


def canonical_json(obj: Any) -> str:
    """Return canonical JSON: UTF-8, sorted keys, no insignificant whitespace, float repr."""
    return _encode_value(obj)


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def content_hash(obj: Any) -> str:
    """Return SHA-256 hex digest of the canonical JSON representation of obj."""
    return sha256_bytes(canonical_json(obj).encode("utf-8"))
