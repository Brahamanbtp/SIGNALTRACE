"""Command-line interface for SIGNALTRACE."""

import argparse
import sys
import uuid
from datetime import timedelta
from pathlib import Path

from signaltrace.audit.log import verify_audit_chain
from signaltrace.core.schemas import Claim, ClaimType, MediaKind, Place, Role, TimeRange, TruthLabel
from signaltrace.core.time import parse_utc_z, utc_now
from signaltrace.engines.base import EngineInputs, EngineRegistry
from signaltrace.engines.runner import EngineJobRunner
from signaltrace.engines.sun.engine import SunShadowEngine
from signaltrace.eval.registry import load_manifest_csv, register_dataset_items
from signaltrace.eval.sealing import seal_labels, unseal_labels
from signaltrace.intake.service import ingest_media
from signaltrace.intake.validation import UnsupportedMediaError
from signaltrace.policy.auth import Principal
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.models import Purpose, RequestDeclaration, SubjectType
from signaltrace.report.generator import generate_report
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

    run_p = subparsers.add_parser("run", help="Run an evidence engine behind the policy gate.")
    run_p.add_argument("--engine", required=True, choices=["sun"], help="Engine name.")
    run_p.add_argument("--db-url", default="sqlite:///data/signaltrace.db", help="Database URL.")
    run_p.add_argument("--media-sha256", required=True, help="SHA-256 of ingested media.")
    run_p.add_argument("--lat", type=float, required=True, help="Claimed latitude.")
    run_p.add_argument("--lon", type=float, required=True, help="Claimed longitude.")
    run_p.add_argument("--radius-m", type=float, default=100_000.0, help="Claim radius (m).")
    run_p.add_argument("--time-utc", required=True, help="Claimed UTC time (ISO 8601 Z).")
    run_p.add_argument("--object-height", type=float, required=True, help="Object height (m).")
    run_p.add_argument("--shadow-length", type=float, required=True, help="Shadow length (m).")
    run_p.add_argument("--actor", default="local-analyst", help="Actor identifier.")
    run_p.add_argument(
        "--role",
        default=Role.analyst.value,
        choices=[r.value for r in Role],
        help="Actor role.",
    )

    rep_p = subparsers.add_parser("report", help="Generate a Markdown or HTML report for a case.")
    rep_p.add_argument("--case-id", required=True, help="Case ID.")
    rep_p.add_argument("--db-url", default="sqlite:///data/signaltrace.db", help="Database URL.")
    rep_p.add_argument(
        "--format",
        default="markdown",
        choices=["markdown", "html"],
        help="Output format.",
    )
    rep_p.add_argument("--actor", default="local-analyst", help="Actor identifier.")
    rep_p.add_argument(
        "--role",
        default=Role.analyst.value,
        choices=[r.value for r in Role],
        help="Actor role.",
    )

    eval_p = subparsers.add_parser("eval", help="Evaluation harness commands.")
    eval_sub = eval_p.add_subparsers(dest="eval_command", required=True)

    ev_reg = eval_sub.add_parser("register", help="Register dataset manifest CSV.")
    ev_reg.add_argument("--manifest", type=Path, required=True, help="Manifest CSV path.")
    ev_reg.add_argument("--db-url", default="sqlite:///data/signaltrace.db", help="Database URL.")

    ev_seal = eval_sub.add_parser("seal", help="Seal truth labels JSON.")
    ev_seal.add_argument("--labels", type=Path, required=True, help="Labels JSON path.")
    ev_seal.add_argument("--dataset-version", default="v0.1", help="Dataset version.")
    ev_seal.add_argument("--db-url", default="sqlite:///data/signaltrace.db", help="Database URL.")
    ev_seal.add_argument("--actor", default="researcher-1", help="Actor identifier.")

    ev_unseal = eval_sub.add_parser("unseal", help="Verify and unseal truth labels.")
    ev_unseal.add_argument("--seal-id", required=True, help="SealedLabels record ID.")
    ev_unseal.add_argument("--labels", type=Path, default=None, help="Optional labels JSON path.")
    ev_unseal.add_argument(
        "--db-url", default="sqlite:///data/signaltrace.db", help="Database URL."
    )
    ev_unseal.add_argument("--actor", default="researcher-1", help="Actor identifier.")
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

        if args.command == "run":
            registry = EngineRegistry()
            registry.register(SunShadowEngine())
            gate = PolicyGate.from_default_rules()
            runner = EngineJobRunner(registry=registry, gate=gate)
            principal = Principal(actor=args.actor, role=Role(args.role))
            claim_dt = parse_utc_z(args.time_utc)
            claim = Claim(
                id=str(uuid.uuid4()),
                case_id=str(uuid.uuid4()),
                type=ClaimType.place,
                place=Place(
                    kind="point",
                    lat=args.lat,
                    lon=args.lon,
                    radius_m=args.radius_m,
                ),
                time=TimeRange(
                    start_utc=claim_dt - timedelta(hours=1),
                    end_utc=claim_dt + timedelta(hours=1),
                ),
                statement="CLI sun engine verification",
                is_known_false=None,
                created_by=args.actor,
                created_at=utc_now(),
            )
            decl = RequestDeclaration(
                purpose=Purpose.claim_verification,
                subject_type=SubjectType.public_place,
                claim=claim,
            )
            inputs = EngineInputs(
                media_sha256s=[args.media_sha256],
                media_kinds={MediaKind.image},
                extra={
                    "shadow": {
                        "object_height_m": args.object_height,
                        "shadow_length_m": args.shadow_length,
                    }
                },
            )
            with sf() as session:
                outcome = runner.run_engine(
                    session=session,
                    principal=principal,
                    declaration=decl,
                    engine_name=args.engine,
                    inputs=inputs,
                    claim=claim,
                    seed=0,
                )
                session.commit()
            sys.stdout.write(
                f"Engine={outcome.result.engine_name} status={outcome.result.status.value} "
                f"output_hash={outcome.result.output_hash}\n"
            )
            return 0 if not outcome.blocked_by_policy else 3

        if args.command == "report":
            gate = PolicyGate.from_default_rules()
            principal = Principal(actor=args.actor, role=Role(args.role))
            with sf() as session:
                text = generate_report(
                    session=session,
                    gate=gate,
                    principal=principal,
                    case_id=args.case_id,
                    fmt=args.format,
                )
                session.commit()
            sys.stdout.write(text)
            return 0

        if args.command == "eval":
            import json

            if args.eval_command == "register":
                items = load_manifest_csv(args.manifest)
                with sf() as session:
                    register_dataset_items(session=session, items=items)
                    session.commit()
                sys.stdout.write(f"Registered {len(items)} dataset items.\n")
                return 0
            if args.eval_command == "seal":
                raw = json.loads(args.labels.read_text(encoding="utf-8"))
                labels = [TruthLabel.model_validate(x) for x in raw]
                principal = Principal(actor=args.actor, role=Role.researcher)
                with sf() as session:
                    sealed = seal_labels(
                        session=session,
                        principal=principal,
                        labels=labels,
                        dataset_version=args.dataset_version,
                        labels_path=args.labels,
                    )
                    session.commit()
                sys.stdout.write(f"Sealed id={sealed.id} hash={sealed.seal_hash}\n")
                return 0
            if args.eval_command == "unseal":
                principal = Principal(actor=args.actor, role=Role.researcher)
                with sf() as session:
                    unsealed = unseal_labels(
                        session=session,
                        principal=principal,
                        seal_id=args.seal_id,
                        labels_path=args.labels,
                    )
                    session.commit()
                sys.stdout.write(f"Unsealed {len(unsealed)} truth labels.\n")
                return 0
    finally:
        engine.dispose()

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
