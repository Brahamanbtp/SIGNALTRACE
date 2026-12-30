"""UTC time helpers following SIGNALTRACE conventions (ISO 8601 with Z suffix)."""

from datetime import UTC, datetime


def utc_now() -> datetime:
    """Return the current UTC datetime."""
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    """Normalize a datetime to UTC; naive datetimes are assumed to be UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_utc_z(dt: datetime) -> str:
    """Format a datetime as UTC ISO 8601 with a trailing 'Z'."""
    utc_dt = ensure_utc(dt)
    return utc_dt.isoformat().replace("+00:00", "Z")


def parse_utc_z(value: str) -> datetime:
    """Parse an ISO 8601 UTC string (with optional trailing 'Z') into a UTC datetime."""
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    return ensure_utc(datetime.fromisoformat(normalized))
