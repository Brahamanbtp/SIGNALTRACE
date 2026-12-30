"""Content-addressed, read-only local object store."""

import stat
from pathlib import Path

from signaltrace.core.hashing import sha256_bytes


class ObjectIntegrityError(Exception):
    """Raised when a stored object's SHA-256 does not match its address."""


class ObjectNotFoundError(FileNotFoundError):
    """Raised when a requested object SHA-256 does not exist in the store."""


class ObjectStore:
    """Local content-addressed object store rooted at a directory."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, sha256: str) -> Path:
        """Return the storage path for a given lowercase hex SHA-256."""
        return self.root / sha256.lower()

    def exists(self, sha256: str) -> bool:
        """Return True if an object with this SHA-256 exists in the store."""
        return self.path_for(sha256).is_file()

    def put_bytes(self, data: bytes) -> tuple[str, Path]:
        """Store bytes once at <root>/<sha256> and mark the file read-only."""
        digest = sha256_bytes(data)
        target = self.path_for(digest)
        if target.exists():
            if not self.verify(digest):
                raise ObjectIntegrityError(
                    f"Existing object {digest} failed integrity verification."
                )
            return digest, target

        tmp_path = self.root / f".tmp-{digest}"
        tmp_path.write_bytes(data)
        tmp_path.replace(target)
        # Remove write bits so stored originals are read-only on disk.
        target.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        return digest, target

    def verify(self, sha256: str) -> bool:
        """Verify that the stored object exists and matches its SHA-256 address."""
        target = self.path_for(sha256)
        if not target.is_file():
            return False
        actual = sha256_bytes(target.read_bytes())
        return actual == sha256.lower()

    def get_bytes(self, sha256: str) -> bytes:
        """Read and integrity-check an object's bytes."""
        target = self.path_for(sha256)
        if not target.is_file():
            raise ObjectNotFoundError(f"Object not found: {sha256}")
        data = target.read_bytes()
        actual = sha256_bytes(data)
        if actual != sha256.lower():
            raise ObjectIntegrityError(
                f"Integrity check failed for {sha256}: actual={actual}"
            )
        return data
