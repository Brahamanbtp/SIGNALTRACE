"""Unit tests for the content-addressed read-only object store."""

import stat
from pathlib import Path

import pytest

from signaltrace.store.object_store import ObjectIntegrityError, ObjectStore


def test_put_get_and_readonly(tmp_path: Path) -> None:
    """Stored objects are content-addressed, readable, and marked read-only."""
    store = ObjectStore(tmp_path / "objects")
    payload = b"signaltrace-synthetic-media-bytes"
    sha256, path = store.put_bytes(payload)

    assert path.exists()
    assert path.name == sha256
    assert store.get_bytes(sha256) == payload

    mode = path.stat().st_mode
    assert (mode & stat.S_IWRITE) == 0


def test_put_idempotent(tmp_path: Path) -> None:
    """Writing identical bytes twice returns the same hash and path without error."""
    store = ObjectStore(tmp_path / "objects")
    payload = b"identical-bytes"
    sha1, path1 = store.put_bytes(payload)
    sha2, path2 = store.put_bytes(payload)
    assert sha1 == sha2
    assert path1 == path2


def test_tampering_detected_on_read_and_verify(tmp_path: Path) -> None:
    """Modifying a stored object on disk is detected by verify and get_bytes."""
    store = ObjectStore(tmp_path / "objects")
    sha256, path = store.put_bytes(b"original-content")

    # Simulate external tampering by making writable and overwriting bytes.
    path.chmod(stat.S_IWRITE | stat.S_IREAD)
    path.write_bytes(b"tampered-content")

    assert store.verify(sha256) is False
    with pytest.raises(ObjectIntegrityError):
        store.get_bytes(sha256)
