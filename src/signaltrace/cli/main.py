"""Command-line interface for SIGNALTRACE."""

import argparse
import sys
from pathlib import Path

from signaltrace.audit.log import verify_audit_chain
from signaltrace.core.schemas import Role
from signaltrace.intake.service import ingest_media
from signaltrace.intake.validation import UnsupportedMediaError
from signaltrace.policy.auth import Principal
from signaltrace.policy.gate import PolicyGate
from signaltrace.store.db import create_db_engine, get_session_factory, init_db
from signaltrace.store.object_store import ObjectStore


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="signaltrace", description="SIGNALTRACE CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest_p = subparsers.add_parser("ingest", help="Ingest a media file into the object store.")
    ingest_p.add_argument("file", type=Path, help="Path to the media file to ingest.")
    ingest_p.add_argument(
        "--db-url",
        default="sqlite:///data/signaltrace.db",
        help="SQLAlchemy database URL.",
    )
    ingest_p.add_argument(
        "--objects-dir",
        type=Path,
        default=Path("data/objects"),
        help="Content-addressed object store directory.",
    )
    ingest_p.add_argument("--consent-id", default=None, help="Consent record ID (optional).")
    ingest_p.add_argument("--actor", default="local-analyst", help="Actor identifier.")
    ingest_p.add_argument(
        "--role",
        default=Role.analyst.value,
        choices=[r.value for r in Role],
        help="Actor role.",
    )

    audit_p = subparsers.add_parser("audit-verify", help="Verify the audit log hash chain.")
    audit_p.add_argument(
        "--db-url",
        default="sqlite:///data/signaltrace.db",
        help="SQLAlchemy database URL.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    engine = create_db_engine(args.db_url)
    try:
        init_db(engine)
        sf = get_session_factory(engine)
        if args.command == "ingest":
            store = ObjectStore(args.objects_dir)
            gate = PolicyGate.from_default_rules()
            principal = Principal(actor=args.actor, role=Role(args.role))
            with sf() as session:
                try:
                    res = ingest_media(
                        session=session,
                        store=store,
                        gate=gate,
                        principal=principal,
                        file_path=args.file,
                        consent_id=args.consent_id,
                    )
                    session.commit()
                except UnsupportedMediaError as exc:
                    sys.stderr.write(f"Rejected: {exc}\n")
                    return 2
            sys.stdout.write(
                f"Ingested sha256={res.media.sha256} kind={res.media.kind.value} "
                f"observations={len(res.observations)}\n"
            )
            return 0

        if args.command == "audit-verify":
            with sf() as session:
                report = verify_audit_chain(session)
            if report.valid:
                sys.stdout.write(f"OK: verified {report.checked_entries} audit entries.\n")
                return 0
            sys.stderr.write(f"FAILED at seq={report.first_broken_seq}: {report.reason}\n")
            return 1
    finally:
        engine.dispose()

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
