"""Media intake service: hash, store read-only, extract metadata, and log chain."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from signaltrace.audit.log import append_audit_entry
from signaltrace.core.hashing import sha256_bytes
from signaltrace.core.logging import get_logger
from signaltrace.core.schemas import MediaKind, MediaObject, Observation, Role
from signaltrace.core.time import utc_now
from signaltrace.intake.metadata import CommandRunner, extract_metadata
from signaltrace.intake.validation import DEFAULT_MAX_UPLOAD_BYTES, validate_media_bytes
from signaltrace.policy.auth import Principal, require_role
from signaltrace.policy.gate import PolicyGate
from signaltrace.store.models import MediaRow, ObservationRow
from signaltrace.store.object_store import ObjectStore

logger = get_logger(__name__)


@dataclass(frozen=True)
class IngestResult:
    """Outcome of ingesting one media file."""

    media: MediaObject
    observations: list[Observation]
    tool_errors: list[str]


def ingest_media(
    *,
    session: Session,
    store: ObjectStore,
    gate: PolicyGate,
    principal: Principal,
    file_path: Path,
    consent_id: str | None = None,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
    metadata_runner: CommandRunner | None = None,
) -> IngestResult:
    """Validate, hash, store read-only, extract untrusted metadata, and audit-log."""
    require_role(principal, {Role.analyst, Role.researcher, Role.admin})
    _ = gate  # PolicyGate instance is required on the intake boundary.

    raw_bytes = file_path.read_bytes()
    # Compute SHA-256 of original bytes before any processing.
    original_sha256 = sha256_bytes(raw_bytes)
    kind, mime = validate_media_bytes(raw_bytes, filename=file_path.name, max_bytes=max_bytes)

    stored_sha256, stored_path = store.put_bytes(raw_bytes)
    if stored_sha256 != original_sha256:
        raise RuntimeError("ObjectStore digest mismatch during intake.")

    now = utc_now()
    existing = session.execute(
        select(MediaRow).where(MediaRow.sha256 == original_sha256)
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            MediaRow(
                sha256=original_sha256,
                kind=kind.value,
                mime=mime,
                size_bytes=len(raw_bytes),
                storage_uri=str(stored_path),
                parent_sha256=None,
                derivation=None,
                consent_id=consent_id,
                created_at=now,
            )
        )
        session.flush()

    extracted = extract_metadata(
        stored_path,
        media_sha256=original_sha256,
        runner=metadata_runner,
    )
    for obs in extracted.observations:
        session.add(
            ObservationRow(
                id=obs.id,
                media_sha256=original_sha256,
                name=obs.name,
                value=obs.value,
                source=obs.source,
                trust=obs.trust.value,
                created_at=obs.created_at,
            )
        )
    session.flush()

    append_audit_entry(
        session,
        actor=principal.actor,
        role=principal.role,
        action="intake.ingest",
        object_type="media",
        object_id=original_sha256,
        payload={
            "input_hash": original_sha256,
            "tool": "signaltrace.intake",
            "tool_version": "0.1.0",
            "parameters": {"kind": kind.value, "mime": mime, "size_bytes": len(raw_bytes)},
            "output_hash": original_sha256,
            "observation_count": len(extracted.observations),
        },
        ts=now,
    )
    logger.info(
        "Ingested media sha256=%s kind=%s size=%d",
        original_sha256,
        kind.value,
        len(raw_bytes),
    )

    media_obj = MediaObject(
        sha256=original_sha256,
        kind=kind,
        mime=mime,
        size_bytes=len(raw_bytes),
        storage_uri=str(stored_path),
        parent_sha256=None,
        derivation=None,
        consent_id=consent_id,
        created_at=now,
    )
    return IngestResult(
        media=media_obj,
        observations=extracted.observations,
        tool_errors=extracted.tool_errors,
    )


def derive_object(
    *,
    session: Session,
    store: ObjectStore,
    principal: Principal,
    parent_sha256: str,
    derived_bytes: bytes,
    kind: MediaKind,
    mime: str,
    tool: str,
    tool_version: str,
    parameters: dict[str, Any],
) -> MediaObject:
    """Store a derived artifact read-only and link it to its parent in DB and audit_log."""
    require_role(principal, {Role.analyst, Role.researcher, Role.admin})

    derived_sha256, stored_path = store.put_bytes(derived_bytes)
    now = utc_now()
    derivation_meta = {
        "tool": tool,
        "tool_version": tool_version,
        "parameters": parameters,
    }

    existing = session.execute(
        select(MediaRow).where(MediaRow.sha256 == derived_sha256)
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            MediaRow(
                sha256=derived_sha256,
                kind=kind.value,
                mime=mime,
                size_bytes=len(derived_bytes),
                storage_uri=str(stored_path),
                parent_sha256=parent_sha256,
                derivation=derivation_meta,
                consent_id=None,
                created_at=now,
            )
        )
        session.flush()

    append_audit_entry(
        session,
        actor=principal.actor,
        role=principal.role,
        action="intake.derive",
        object_type="media",
        object_id=derived_sha256,
        payload={
            "input_hash": parent_sha256,
            "tool": tool,
            "tool_version": tool_version,
            "parameters": parameters,
            "output_hash": derived_sha256,
        },
        ts=now,
    )

    return MediaObject(
        sha256=derived_sha256,
        kind=kind,
        mime=mime,
        size_bytes=len(derived_bytes),
        storage_uri=str(stored_path),
        parent_sha256=parent_sha256,
        derivation=derivation_meta,
        consent_id=None,
        created_at=now,
    )
