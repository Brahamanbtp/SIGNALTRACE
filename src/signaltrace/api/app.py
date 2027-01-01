"""FastAPI application and routers for SIGNALTRACE (docs/ARCHITECTURE.md section 7)."""

import json
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy import select

from signaltrace.cases.service import create_case_with_claim, persist_fusion_results
from signaltrace.core.schemas import (
    Claim,
    ClaimType,
    Decision,
    MediaKind,
    Mode,
    Place,
    Role,
    TimeRange,
    TruthLabel,
)
from signaltrace.core.time import parse_utc_z, utc_now
from signaltrace.engines.audio.engine import AudioEventsEngine
from signaltrace.engines.base import EngineInputs, EngineRegistry
from signaltrace.engines.clues.engine import ClueExtractionEngine
from signaltrace.engines.enf.engine import EnfEngine
from signaltrace.engines.osm.engine import OsmFeatureEngine
from signaltrace.engines.reuse.engine import ReuseCheckEngine
from signaltrace.engines.runner import EngineJobRunner
from signaltrace.engines.sun.engine import SunShadowEngine
from signaltrace.eval.sealing import SealTamperError, seal_labels, unseal_labels
from signaltrace.fusion.methods import FusionConfig, fuse
from signaltrace.grid.base import TimeAxis, get_grid
from signaltrace.intake.service import ingest_media
from signaltrace.intake.validation import UnsupportedMediaError
from signaltrace.policy.auth import (
    AuthError,
    AuthorizationError,
    Principal,
    authenticate_token,
    require_role,
)
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.models import Purpose, RequestDeclaration, SubjectType
from signaltrace.report.generator import generate_report
from signaltrace.store.db import create_db_engine, get_session_factory, init_db
from signaltrace.store.models import (
    AuditLogRow,
    CaseRow,
    ClaimRow,
    EvidenceRecordRow,
    VerdictRow,
)
from signaltrace.store.object_store import ObjectStore


class AddClaimRequest(BaseModel):
    type: ClaimType = ClaimType.place
    statement: str | None = None
    lat: float | None = None
    lon: float | None = None
    radius_m: float = 50_000.0
    time_utc: str | None = None


class RunCaseRequest(BaseModel):
    method: Literal["average", "product", "corroboration", "dependency_aware"] = "dependency_aware"
    shadow: dict[str, Any] | None = None
    seed: int = 0


class SealRequest(BaseModel):
    dataset_version: str = "v0.1"
    labels_path: str
    labels: list[TruthLabel]


class UnsealRequest(BaseModel):
    seal_id: str
    labels_path: str | None = None


class EvalRunRequest(BaseModel):
    system: str = "sig.dependency_aware"
    dataset_version: str = "v0.1"
    seed: int = 0


def _build_default_registry() -> EngineRegistry:
    reg = EngineRegistry()
    reg.register(SunShadowEngine())
    reg.register(OsmFeatureEngine())
    reg.register(ReuseCheckEngine())
    reg.register(EnfEngine())
    reg.register(AudioEventsEngine())
    reg.register(ClueExtractionEngine())
    return reg


def create_app(
    *,
    db_url: str = "sqlite:///data/signaltrace.db",
    objects_dir: Path = Path("data/objects"),
    auth_secret: str | None = None,
) -> FastAPI:
    """Create and configure the SIGNALTRACE FastAPI application."""
    app = FastAPI(title="SIGNALTRACE API", version="0.1.0")
    # Local/institutional origin only (POLICY.md section 3)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    engine_db = create_db_engine(db_url)
    init_db(engine_db)
    session_factory = get_session_factory(engine_db)
    store = ObjectStore(objects_dir)
    gate = PolicyGate.from_default_rules()
    registry = _build_default_registry()
    runner = EngineJobRunner(registry=registry, gate=gate)

    def _get_principal(authorization: str | None = Header(default=None)) -> Principal:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing Bearer token.")
        token = authorization.removeprefix("Bearer ").strip()
        try:
            return authenticate_token(token, secret=auth_secret)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @app.get("/engines")
    def list_engines(principal: Principal = Depends(_get_principal)) -> list[dict[str, Any]]:
        _ = principal
        return registry.list_specs()

    @app.post("/cases")
    async def create_case_endpoint(
        file: UploadFile = File(...),
        declaration_json: str = Form(...),
        principal: Principal = Depends(_get_principal),
    ) -> dict[str, Any]:
        raw_decl = json.loads(declaration_json)
        purpose = Purpose(raw_decl.get("purpose", Purpose.claim_verification.value))
        subject_type = SubjectType(raw_decl.get("subject_type", SubjectType.public_place.value))
        consent_id = raw_decl.get("consent_id")
        statement = raw_decl.get("statement")
        lat = raw_decl.get("lat")
        lon = raw_decl.get("lon")
        radius_m = float(raw_decl.get("radius_m", 50_000.0))
        time_utc_str = raw_decl.get("time_utc")

        place = (
            Place(kind="point", lat=float(lat), lon=float(lon), radius_m=radius_m)
            if lat is not None and lon is not None
            else None
        )
        time_range = None
        if time_utc_str:
            dt = parse_utc_z(str(time_utc_str))
            time_range = TimeRange(
                start_utc=dt - timedelta(hours=1),
                end_utc=dt + timedelta(hours=1),
            )

        now = utc_now()
        temp_claim = Claim(
            id=str(uuid.uuid4()),
            case_id="pending",
            type=ClaimType.place,
            place=place,
            time=time_range,
            statement=statement,
            is_known_false=None,
            created_by=principal.actor,
            created_at=now,
        )
        decl = RequestDeclaration(
            purpose=purpose,
            subject_type=subject_type,
            consent_id=consent_id,
            claim=temp_claim,
            contains_minor=bool(raw_decl.get("contains_minor", False)),
        )

        content = await file.read()
        safe_name = Path(file.filename or "upload.bin").name
        tmp_path = objects_dir / f".upload-{uuid.uuid4()}-{safe_name}"
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_bytes(content)

        try:
            with session_factory() as session:
                pre = gate.evaluate_pre(session, principal=principal, declaration=decl)
                if pre.decision != Decision.allow:
                    session.commit()
                    raise HTTPException(status_code=403, detail=pre.message)

                try:
                    ing = ingest_media(
                        session=session,
                        store=store,
                        gate=gate,
                        principal=principal,
                        file_path=tmp_path,
                        consent_id=consent_id,
                    )
                except UnsupportedMediaError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc

                mode = Mode.evaluation if purpose == Purpose.evaluation else Mode.analysis
                case, claim = create_case_with_claim(
                    session=session,
                    principal=principal,
                    mode=mode,
                    media_sha256s=[ing.media.sha256],
                    claim_type=ClaimType.place,
                    place=place,
                    time=time_range,
                    statement=statement,
                )
                session.commit()
                return {
                    "case": case.model_dump(mode="json"),
                    "claim": claim.model_dump(mode="json"),
                    "media": ing.media.model_dump(mode="json"),
                }
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

    @app.get("/cases/{case_id}")
    def get_case(
        case_id: str,
        principal: Principal = Depends(_get_principal),
    ) -> dict[str, Any]:
        _ = principal
        with session_factory() as session:
            case_row = session.execute(
                select(CaseRow).where(CaseRow.id == case_id)
            ).scalar_one_or_none()
            if case_row is None:
                raise HTTPException(status_code=404, detail="Case not found.")
            claims = session.execute(
                select(ClaimRow).where(ClaimRow.case_id == case_id)
            ).scalars().all()
            claim_ids = [c.id for c in claims]
            ev_rows = (
                session.execute(
                    select(EvidenceRecordRow).where(EvidenceRecordRow.claim_id.in_(claim_ids))
                )
                .scalars()
                .all()
                if claim_ids
                else []
            )
            verdict_rows = (
                session.execute(select(VerdictRow).where(VerdictRow.claim_id.in_(claim_ids)))
                .scalars()
                .all()
                if claim_ids
                else []
            )
            return {
                "case": {
                    "id": case_row.id,
                    "mode": case_row.mode,
                    "media_sha256s": case_row.media_sha256s,
                    "claim_ids": case_row.claim_ids,
                },
                "claims": [
                    {
                        "id": c.id,
                        "type": c.type,
                        "statement": c.statement,
                        "place": c.place,
                        "time": c.time,
                    }
                    for c in claims
                ],
                "evidence_records": [
                    {
                        "id": e.id,
                        "relation": e.relation,
                        "log_lr": e.log_lr,
                        "dependency_group": e.dependency_group,
                        "limits": e.limits,
                    }
                    for e in ev_rows
                ],
                "verdicts": [
                    {
                        "id": v.id,
                        "claim_id": v.claim_id,
                        "method": v.method,
                        "state": v.state,
                        "probability": v.probability,
                        "abstain_reasons": v.abstain_reasons,
                        "info_gain": v.info_gain,
                    }
                    for v in verdict_rows
                ],
            }

    @app.post("/cases/{case_id}/claims")
    def add_claim(
        case_id: str,
        body: AddClaimRequest,
        principal: Principal = Depends(_get_principal),
    ) -> dict[str, Any]:
        with session_factory() as session:
            case_row = session.execute(
                select(CaseRow).where(CaseRow.id == case_id)
            ).scalar_one_or_none()
            if case_row is None:
                raise HTTPException(status_code=404, detail="Case not found.")

            place = (
                Place(kind="point", lat=body.lat, lon=body.lon, radius_m=body.radius_m)
                if body.lat is not None and body.lon is not None
                else None
            )
            tr = None
            if body.time_utc:
                dt = parse_utc_z(body.time_utc)
                tr = TimeRange(start_utc=dt - timedelta(hours=1), end_utc=dt + timedelta(hours=1))

            claim_id = str(uuid.uuid4())
            now = utc_now()
            claim = Claim(
                id=claim_id,
                case_id=case_id,
                type=body.type,
                place=place,
                time=tr,
                statement=body.statement,
                is_known_false=None,
                created_by=principal.actor,
                created_at=now,
            )
            decl = RequestDeclaration(
                purpose=Purpose.claim_verification,
                subject_type=SubjectType.public_place,
                claim=claim,
            )
            pre = gate.evaluate_pre(session, principal=principal, declaration=decl)
            if pre.decision != Decision.allow:
                session.commit()
                raise HTTPException(status_code=403, detail=pre.message)

            session.add(
                ClaimRow(
                    id=claim_id,
                    case_id=case_id,
                    type=body.type.value,
                    place=place.model_dump(mode="json") if place else None,
                    time=tr.model_dump(mode="json") if tr else None,
                    statement=body.statement,
                    is_known_false=None,
                    created_by=principal.actor,
                    created_at=now,
                )
            )
            case_row.claim_ids = [*case_row.claim_ids, claim_id]
            session.commit()
            return claim.model_dump(mode="json")

    @app.post("/cases/{case_id}/run")
    def run_case(
        case_id: str,
        body: RunCaseRequest,
        principal: Principal = Depends(_get_principal),
    ) -> dict[str, Any]:
        with session_factory() as session:
            case_row = session.execute(
                select(CaseRow).where(CaseRow.id == case_id)
            ).scalar_one_or_none()
            if case_row is None:
                raise HTTPException(status_code=404, detail="Case not found.")
            claims = session.execute(
                select(ClaimRow).where(ClaimRow.case_id == case_id)
            ).scalars().all()
            verdicts_out: list[dict[str, Any]] = []
            for crow in claims:
                place = Place.model_validate(crow.place) if crow.place else None
                tr = TimeRange.model_validate(crow.time) if crow.time else None
                claim = Claim(
                    id=crow.id,
                    case_id=case_id,
                    type=ClaimType(crow.type),
                    place=place,
                    time=tr,
                    statement=crow.statement,
                    is_known_false=None,
                    created_by=crow.created_by,
                    created_at=crow.created_at,
                )
                decl = RequestDeclaration(
                    purpose=Purpose.claim_verification,
                    subject_type=SubjectType.public_place,
                    claim=claim,
                )
                extra: dict[str, Any] = {}
                if body.shadow is not None:
                    extra["shadow"] = body.shadow
                inputs = EngineInputs(
                    media_sha256s=list(case_row.media_sha256s),
                    media_kinds={MediaKind.image},
                    extra=extra,
                )
                out = runner.run_engine(
                    session=session,
                    principal=principal,
                    declaration=decl,
                    engine_name="sun",
                    inputs=inputs,
                    claim=claim,
                    raw_config={
                        "grid_scheme": "latlon",
                        "grid_resolution": 1000,
                        "time_bin_seconds": 900,
                    },
                    seed=body.seed,
                )
                if out.blocked_by_policy:
                    session.commit()
                    raise HTTPException(status_code=403, detail="Blocked by policy gate.")

                grid = get_grid("latlon")
                domain_cells = (
                    grid.cells(place, 1000)
                    if place
                    else [grid.latlon_to_cell(0.0, 0.0, 1000)]
                )
                t_bins = (
                    list(range(TimeAxis(time_range=tr, bin_seconds=900).num_bins))
                    if tr
                    else [0]
                )
                domain_keys: list[tuple[str, int | None]] = [
                    (c, tb) for c in domain_cells for tb in t_bins
                ]
                claimed_keys = domain_keys[:1]
                verdict, evs = fuse(
                    claim=claim,
                    results=[out.result],
                    domain_keys=domain_keys,
                    claimed_keys=claimed_keys,
                    cfg=FusionConfig(method=body.method, n_min=1, delta_bits=0.0),
                )
                persist_fusion_results(session=session, verdict=verdict, evidence_records=evs)
                verdicts_out.append(verdict.model_dump(mode="json"))

            session.commit()
            return {"case_id": case_id, "verdicts": verdicts_out}

    @app.get("/cases/{case_id}/report")
    def get_report(
        case_id: str,
        fmt: Literal["markdown", "html"] = Query(default="markdown"),
        principal: Principal = Depends(_get_principal),
    ) -> PlainTextResponse:
        with session_factory() as session:
            try:
                content = generate_report(
                    session=session,
                    gate=gate,
                    principal=principal,
                    case_id=case_id,
                    fmt=fmt,
                )
                session.commit()
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        media_type = "text/html" if fmt == "html" else "text/markdown"
        return PlainTextResponse(content=content, media_type=media_type)

    @app.get("/audit")
    def get_audit(principal: Principal = Depends(_get_principal)) -> list[dict[str, Any]]:
        try:
            require_role(principal, {Role.admin})
        except AuthorizationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session_factory() as session:
            rows = session.execute(
                select(AuditLogRow).order_by(AuditLogRow.seq.asc())
            ).scalars().all()
            return [
                {
                    "seq": r.seq,
                    "actor": r.actor,
                    "role": r.role,
                    "action": r.action,
                    "object_type": r.object_type,
                    "object_id": r.object_id,
                    "entry_hash": r.entry_hash,
                }
                for r in rows
            ]

    @app.post("/eval/seal")
    def eval_seal(
        body: dict[str, Any],
        principal: Principal = Depends(_get_principal),
    ) -> dict[str, Any]:
        try:
            require_role(principal, {Role.researcher, Role.admin})
        except AuthorizationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        req = SealRequest.model_validate(body)
        with session_factory() as session:
            sealed = seal_labels(
                session=session,
                principal=principal,
                labels=req.labels,
                dataset_version=req.dataset_version,
                labels_path=Path(req.labels_path),
            )
            session.commit()
            return sealed.model_dump(mode="json")

    @app.post("/eval/unseal")
    def eval_unseal(
        body: UnsealRequest,
        principal: Principal = Depends(_get_principal),
    ) -> dict[str, Any]:
        try:
            require_role(principal, {Role.researcher, Role.admin})
        except AuthorizationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        with session_factory() as session:
            try:
                labels = unseal_labels(
                    session=session,
                    principal=principal,
                    seal_id=body.seal_id,
                    labels_path=Path(body.labels_path) if body.labels_path else None,
                )
                session.commit()
            except SealTamperError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            return {"labels": [lbl.model_dump(mode="json") for lbl in labels]}

    @app.post("/eval/runs")
    def eval_runs(
        body: EvalRunRequest,
        principal: Principal = Depends(_get_principal),
    ) -> dict[str, Any]:
        try:
            require_role(principal, {Role.researcher, Role.admin})
        except AuthorizationError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return {
            "status": "accepted",
            "system": body.system,
            "dataset_version": body.dataset_version,
            "seed": body.seed,
        }

    return app


def export_openapi(output_path: Path = Path("docs/openapi.json")) -> Path:
    """Write the generated OpenAPI schema to docs/openapi.json."""
    app = create_app(db_url="sqlite:///:memory:")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return output_path


if __name__ == "__main__":
    export_openapi()
