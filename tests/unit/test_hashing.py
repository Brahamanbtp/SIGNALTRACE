"""Unit tests for canonical JSON and hashing utilities."""

from datetime import UTC, datetime

from signaltrace.core.hashing import canonical_json, content_hash, sha256_bytes


def test_canonical_json_key_order_and_whitespace() -> None:
    """Keys are sorted and insignificant whitespace is omitted."""
    a = {"b": 1, "a": {"d": 4, "c": 3}}
    b = {"a": {"c": 3, "d": 4}, "b": 1}
    assert canonical_json(a) == '{"a":{"c":3,"d":4},"b":1}'
    assert canonical_json(a) == canonical_json(b)


def test_canonical_json_float_repr_and_utf8() -> None:
    """Floats use Python repr and non-ASCII characters are preserved as UTF-8."""
    val = 0.1 + 0.2
    out = canonical_json({"text": "café", "val": val})
    assert repr(val) in out
    assert "café" in out


def test_canonical_json_datetime_utc_z() -> None:
    """Datetimes serialize in UTC ISO 8601 with Z suffix."""
    dt = datetime(2026, 12, 20, 10, 15, 0, tzinfo=UTC)
    assert canonical_json({"ts": dt}) == '{"ts":"2026-12-20T10:15:00Z"}'


def test_content_hash_deterministic() -> None:
    """content_hash returns lowercase 64-char hex SHA-256."""
    h1 = content_hash({"x": 1, "y": [2, 3]})
    h2 = content_hash({"y": [2, 3], "x": 1})
    assert h1 == h2
    assert len(h1) == 64
    assert h1 == h1.lower()


def test_sha256_bytes() -> None:
    """sha256_bytes matches known SHA-256 digest of empty bytes."""
    empty_sha256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert sha256_bytes(b"") == empty_sha256
