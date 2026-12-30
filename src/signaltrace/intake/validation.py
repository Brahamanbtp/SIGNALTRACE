"""Upload format and size validation for SIGNALTRACE intake."""

from pathlib import Path

from signaltrace.core.schemas import MediaKind

# Placeholder configuration default: 512 MiB max upload size.
DEFAULT_MAX_UPLOAD_BYTES = 512 * 1024 * 1024


class UnsupportedMediaError(ValueError):
    """Raised when an uploaded file is empty, oversized, or in an unsupported format."""


SUPPORTED_EXTENSIONS: dict[str, tuple[MediaKind, str]] = {
    ".jpg": (MediaKind.image, "image/jpeg"),
    ".jpeg": (MediaKind.image, "image/jpeg"),
    ".png": (MediaKind.image, "image/png"),
    ".webp": (MediaKind.image, "image/webp"),
    ".mp4": (MediaKind.video, "video/mp4"),
    ".mov": (MediaKind.video, "video/quicktime"),
    ".mkv": (MediaKind.video, "video/x-matroska"),
    ".webm": (MediaKind.video, "video/webm"),
    ".wav": (MediaKind.audio, "audio/wav"),
    ".mp3": (MediaKind.audio, "audio/mpeg"),
    ".flac": (MediaKind.audio, "audio/flac"),
    ".ogg": (MediaKind.audio, "audio/ogg"),
    ".m4a": (MediaKind.audio, "audio/mp4"),
}


def _matches_magic(data: bytes, mime: str) -> bool:
    """Verify basic file-header magic bytes for supported formats."""
    if mime == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if mime in ("video/mp4", "video/quicktime", "audio/mp4"):
        return len(data) >= 8 and data[4:8] == b"ftyp"
    if mime in ("video/x-matroska", "video/webm"):
        return data.startswith(b"\x1a\x45\xdf\xa3")
    if mime == "audio/wav":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    if mime == "audio/mpeg":
        return data.startswith(b"ID3") or (
            len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
        )
    if mime == "audio/flac":
        return data.startswith(b"fLaC")
    if mime == "audio/ogg":
        return data.startswith(b"OggS")
    return False


def validate_media_bytes(
    data: bytes,
    *,
    filename: str,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> tuple[MediaKind, str]:
    """Validate non-empty, size-bounded, supported media bytes and return (kind, mime)."""
    if not data:
        raise UnsupportedMediaError(f"Uploaded file '{filename}' is empty.")
    if len(data) > max_bytes:
        raise UnsupportedMediaError(
            f"Uploaded file '{filename}' exceeds max size ({len(data)} > {max_bytes} bytes)."
        )

    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise UnsupportedMediaError(
            f"Unsupported extension '{ext}' for '{filename}'. Supported: {supported}"
        )

    kind, mime = SUPPORTED_EXTENSIONS[ext]
    if not _matches_magic(data, mime):
        raise UnsupportedMediaError(
            f"File header for '{filename}' does not match expected format '{mime}'."
        )
    return kind, mime
