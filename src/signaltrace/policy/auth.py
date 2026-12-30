"""Role-based access control and token authentication."""

import hashlib
import hmac
import json
import os
from dataclasses import dataclass

from signaltrace.core.schemas import Role


class AuthError(Exception):
    """Raised when authentication fails."""


class AuthorizationError(PermissionError):
    """Raised when an authenticated principal lacks the required role."""


@dataclass(frozen=True)
class Principal:
    """Authenticated actor and role."""

    actor: str
    role: Role


def require_role(principal: Principal, allowed_roles: set[Role]) -> None:
    """Enforce that principal.role is in allowed_roles."""
    if principal.role not in allowed_roles:
        raise AuthorizationError(
            f"Role '{principal.role.value}' is not permitted; required one of "
            f"{sorted(r.value for r in allowed_roles)}."
        )


def _get_signing_secret(secret: str | None) -> bytes:
    resolved = secret if secret is not None else os.environ.get("SIGNALTRACE_AUTH_SECRET", "")
    if not resolved:
        raise AuthError("SIGNALTRACE_AUTH_SECRET is not configured.")
    return resolved.encode("utf-8")


def issue_token(principal: Principal, *, secret: str | None = None) -> str:
    """Create a minimal HMAC-SHA256 signed token (<payload_hex>.<sig_hex>)."""
    key = _get_signing_secret(secret)
    payload = json.dumps(
        {"actor": principal.actor, "role": principal.role.value},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    sig = hmac.new(key, payload, hashlib.sha256).hexdigest()
    return f"{payload.hex()}.{sig}"


def authenticate_token(token: str, *, secret: str | None = None) -> Principal:
    """Verify an HMAC-SHA256 signed token and return its Principal."""
    key = _get_signing_secret(secret)
    if "." not in token:
        raise AuthError("Malformed token.")
    payload_hex, provided_sig = token.split(".", 1)
    try:
        payload = bytes.fromhex(payload_hex)
    except ValueError as exc:
        raise AuthError("Malformed token payload.") from exc

    expected_sig = hmac.new(key, payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise AuthError("Invalid token signature.")

    data = json.loads(payload.decode("utf-8"))
    return Principal(actor=str(data["actor"]), role=Role(data["role"]))
