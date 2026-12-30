"""Unit tests for media intake, validation, metadata extraction, and CLI ingest."""

import hashlib
import json
import stat
from pathlib import Path

import pytest

from signaltrace.audit.log import verify_audit_chain
from signaltrace.cli.main import main as cli_main
from signaltrace.core.schemas import MediaKind, Role, Trust
from signaltrace.intake.metadata import ExtractedMetadata, extract_metadata
from signaltrace.intake.service import derive_object, ingest_media
from signaltrace.intake.validation import UnsupportedMediaError, validate_media_bytes
from signaltrace.policy.auth import Principal
from signaltrace.policy.gate import PolicyGate
from signaltrace.store.db import create_db_engine, get_session_factory, init_db
from signaltrace.store.models import AuditLogRow, MediaRow, ObservationRow
from signaltrace.store.object_store import ObjectStore

# Minimal valid JPEG header + EOI marker
SAMPLE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
# Minimal valid WAV header (RIFF....WAVE)
SAMPLE_WAV = (
    b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
    b"\x44\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
)


def test_validate_media_bytes_accepts_supported_and_rejects_unknown() -> None:
    """Supported formats pass; unknown/empty/oversized payloads are rejected."""
    kind, mime = validate_media_bytes(SAMPLE_JPEG, filename="photo.jpg")
    assert kind == MediaKind.image
    assert mime == "image/jpeg"

    kind_wav, mime_wav = validate_media_bytes(SAMPLE_WAV, filename="clip.wav")
    assert kind_wav == MediaKind.audio
    assert mime_wav == "audio/wav"

    with pytest.raises(UnsupportedMediaError):
        validate_media_bytes(b"NOT_A_MEDIA_FILE", filename="malware.exe")

    with pytest.raises(UnsupportedMediaError):
        validate_media_bytes(b"", filename="empty.jpg")

    with pytest.raises(UnsupportedMediaError):
        validate_media_bytes(SAMPLE_JPEG, filename="photo.jpg", max_bytes=4)


def test_extract_metadata_parses_tool_outputs_as_untrusted(tmp_path: Path) -> None:
    """Mocked ffprobe/exiftool JSON outputs become untrusted observations."""
    sample = tmp_path / "sample.jpg"
    sample.write_bytes(SAMPLE_JPEG)

    def _fake_runner(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[0] == "ffprobe":
            ffprobe_payload = {
                "format": {"format_name": "image2", "size": str(len(SAMPLE_JPEG))},
                "streams": [{"codec_name": "mjpeg", "width": 640, "height": 480}],
            }
            return 0, json.dumps(ffprobe_payload), ""
        if cmd[0] == "exiftool":
            exif_payload = [{"DateTimeOriginal": "2026:12:20 10:15:00", "Make": "TestCam"}]
            return 0, json.dumps(exif_payload), ""
        return 127, "", "not found"

    extracted: ExtractedMetadata = extract_metadata(sample, runner=_fake_runner)
    assert len(extracted.observations) >= 4
    names = {o.name for o in extracted.observations}
    assert "ffprobe.format_name" in names
    assert "ffprobe.stream.0.codec_name" in names
    assert "exif.DateTimeOriginal" in names
    assert all(o.trust == Trust.untrusted for o in extracted.observations)


def test_ingest_media_hashes_readonly_untrusted_and_reconstructs_chain(tmp_path: Path) -> None:
    """ingest_media stores read-only original, untrusted metadata, and audit chain."""
    db_url = f"sqlite:///{tmp_path / 'intake.db'}"
    engine = create_db_engine(db_url)
    init_db(engine)
    sf = get_session_factory(engine)
    store = ObjectStore(tmp_path / "objects")
    gate = PolicyGate.from_default_rules()
    principal = Principal(actor="analyst-1", role=Role.analyst)

    src_file = tmp_path / "input.jpg"
    src_file.write_bytes(SAMPLE_JPEG)
    expected_sha256 = hashlib.sha256(SAMPLE_JPEG).hexdigest()

    try:
        with sf() as session:
            result = ingest_media(
                session=session,
                store=store,
                gate=gate,
                principal=principal,
                file_path=src_file,
                consent_id=None,
            )
            derived = derive_object(
                session=session,
                store=store,
                principal=principal,
                parent_sha256=result.media.sha256,
                derived_bytes=b"derived-frame-bytes",
                kind=MediaKind.image,
                mime="image/png",
                tool="test_frame_extractor",
                tool_version="0.1.0",
                parameters={"frame_idx": 0},
            )
            session.commit()

            assert result.media.sha256 == expected_sha256
            stored_path = store.path_for(expected_sha256)
            assert stored_path.exists()
            assert (stored_path.stat().st_mode & stat.S_IWRITE) == 0

            media_rows = session.query(MediaRow).all()
            assert len(media_rows) == 2
            obs_rows = session.query(ObservationRow).all()
            assert all(r.trust == Trust.untrusted.value for r in obs_rows)

            audit_rows = session.query(AuditLogRow).order_by(AuditLogRow.seq.asc()).all()
            actions = [r.action for r in audit_rows]
            assert "intake.ingest" in actions
            assert "intake.derive" in actions
            assert derived.parent_sha256 == expected_sha256
            assert verify_audit_chain(session).valid is True
    finally:
        engine.dispose()


def test_cli_ingest_command(tmp_path: Path) -> None:
    """CLI `ingest` ingests a supported file and exits 0."""
    db_path = tmp_path / "cli_intake.db"
    objects_dir = tmp_path / "objects"
    src_file = tmp_path / "clip.wav"
    src_file.write_bytes(SAMPLE_WAV)

    exit_code = cli_main(
        [
            "ingest",
            str(src_file),
            "--db-url",
            f"sqlite:///{db_path}",
            "--objects-dir",
            str(objects_dir),
            "--actor",
            "analyst-1",
            "--role",
            "analyst",
        ]
    )
    assert exit_code == 0
    expected_sha = hashlib.sha256(SAMPLE_WAV).hexdigest()
    assert (objects_dir / expected_sha).is_file()
