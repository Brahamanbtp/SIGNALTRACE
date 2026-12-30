"""End-to-end thin slice test: ingest -> claim -> sun engine -> fusion -> report -> reproduce."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from signaltrace.cases.service import create_case_with_claim, persist_fusion_results
from signaltrace.cli.main import main as cli_main
from signaltrace.core.schemas import (
    ClaimType,
    EngineStatus,
    MediaKind,
    Mode,
    Place,
    Role,
    TimeRange,
)
from signaltrace.engines.base import EngineInputs, EngineRegistry
from signaltrace.engines.runner import EngineJobRunner
from signaltrace.engines.sun.engine import SunShadowEngine, generate_synthetic_shadow
from signaltrace.fusion.methods import FusionConfig, fuse
from signaltrace.grid.base import TimeAxis, get_grid
from signaltrace.intake.service import ingest_media
from signaltrace.policy.auth import Principal
from signaltrace.policy.gate import PolicyGate
from signaltrace.policy.models import Purpose, RequestDeclaration, SubjectType
from signaltrace.report.generator import generate_report
from signaltrace.report.reproduce import reproduce_case
from signaltrace.store.db import create_db_engine, get_session_factory, init_db
from signaltrace.store.object_store import ObjectStore

SAMPLE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def test_end_to_end_thin_slice_ingest_to_reproduce(tmp_path: Path) -> None:
    """Full M8 thin slice: ingest, claim, sun engine, fusion, Markdown/HTML report, reproduce."""
    db_path = tmp_path / "e2e.db"
    db_url = f"sqlite:///{db_path}"
    engine_db = create_db_engine(db_url)
    init_db(engine_db)
    sf = get_session_factory(engine_db)
    store = ObjectStore(tmp_path / "objects")
    gate = PolicyGate.from_default_rules()
    principal = Principal(actor="analyst-e2e", role=Role.analyst)

    media_file = tmp_path / "park.jpg"
    media_file.write_bytes(SAMPLE_JPEG)

    true_lat, true_lon = 51.5074, -0.1278
    true_dt = datetime(2026, 6, 21, 11, 30, 0, tzinfo=UTC)
    synth = generate_synthetic_shadow(
        lat=true_lat,
        lon=true_lon,
        dt_utc=true_dt,
        object_height_m=2.0,
        sigma_h_m=0.02,
        sigma_l_m=0.02,
        sigma_az_deg=5.0,
        seed=42,
    )

    registry = EngineRegistry()
    registry.register(SunShadowEngine())
    runner = EngineJobRunner(registry=registry, gate=gate)

    try:
        with sf() as session:
            # 1. Ingest
            ingested = ingest_media(
                session=session,
                store=store,
                gate=gate,
                principal=principal,
                file_path=media_file,
            )

            # 2. Case + Claim
            claim_place = Place(kind="point", lat=true_lat, lon=true_lon, radius_m=150_000.0)
            claim_time = TimeRange(
                start_utc=true_dt - timedelta(hours=1),
                end_utc=true_dt + timedelta(hours=1),
            )
            case, claim = create_case_with_claim(
                session=session,
                principal=principal,
                mode=Mode.analysis,
                media_sha256s=[ingested.media.sha256],
                claim_type=ClaimType.place,
                place=claim_place,
                time=claim_time,
                statement="Verify daytime park photo in London",
            )

            # 3. Run sun engine
            decl = RequestDeclaration(
                purpose=Purpose.claim_verification,
                subject_type=SubjectType.public_place,
                claim=claim,
            )
            inputs = EngineInputs(
                media_sha256s=[ingested.media.sha256],
                media_kinds={MediaKind.image},
                extra={
                    "shadow": {
                        "object_height_m": synth.object_height_m,
                        "shadow_length_m": synth.shadow_length_m,
                        "sigma_h_m": synth.sigma_h_m,
                        "sigma_l_m": synth.sigma_l_m,
                        "shadow_azimuth_deg": synth.shadow_azimuth_deg,
                        "sigma_az_deg": synth.sigma_az_deg,
                        "camera_heading_confirmed": True,
                        "measured_by_user": True,
                    }
                },
            )
            run_out = runner.run_engine(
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
                seed=42,
            )
            assert run_out.result.status == EngineStatus.ok

            # 4. Fusion
            grid = get_grid("latlon")
            domain_cells = grid.cells(claim_place, 1000)
            axis = TimeAxis(time_range=claim_time, bin_seconds=900)
            domain_keys: list[tuple[str, int | None]] = [
                (c, tb) for c in domain_cells for tb in range(axis.num_bins)
            ]
            true_cell = grid.latlon_to_cell(true_lat, true_lon, 1000)
            true_bin = axis.bin_for(true_dt)
            claimed_keys: list[tuple[str, int | None]] = [(true_cell, true_bin)]

            fusion_cfg = FusionConfig(method="dependency_aware", n_min=1, delta_bits=0.01)
            verdict, ev_records = fuse(
                claim=claim,
                results=[run_out.result],
                domain_keys=domain_keys,
                claimed_keys=claimed_keys,
                cfg=fusion_cfg,
            )
            persist_fusion_results(session=session, verdict=verdict, evidence_records=ev_records)
            session.commit()

            # 5. Generate Markdown and HTML reports from stored records
            md_report = generate_report(
                session=session,
                gate=gate,
                principal=principal,
                case_id=case.id,
                fmt="markdown",
            )
            html_report = generate_report(
                session=session,
                gate=gate,
                principal=principal,
                case_id=case.id,
                fmt="html",
            )
            session.commit()

            assert "Verify daytime park photo in London" in md_report
            assert verdict.state.value in md_report
            assert "sun" in md_report
            assert "Assumes flat ground" in md_report
            assert "Processing Log" in md_report
            assert "<html" in html_report.lower()
            assert verdict.state.value in html_report

            # 6. Reproduce from stored records
            repro = reproduce_case(
                session=session,
                registry=registry,
                gate=gate,
                principal=principal,
                case_id=case.id,
                inputs_by_engine={"sun": inputs},
                domain_keys=domain_keys,
                claimed_keys=claimed_keys,
            )
            assert repro.identical is True
            assert repro.matched_engines == 1
            assert repro.matched_verdicts == 1

            # 7. CLI report command works
            rc = cli_main(
                [
                    "report",
                    "--case-id",
                    case.id,
                    "--db-url",
                    db_url,
                    "--format",
                    "markdown",
                ]
            )
            assert rc == 0
    finally:
        engine_db.dispose()
