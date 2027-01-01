"""Integration tests for the SIGNALTRACE FastAPI surface (ARCHITECTURE.md section 7)."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from signaltrace.api.app import create_app
from signaltrace.core.schemas import Role
from signaltrace.policy.auth import Principal, issue_token

SAMPLE_JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def _auth_headers(actor: str, role: Role, secret: str) -> dict[str, str]:
    tok = issue_token(Principal(actor=actor, role=role), secret=secret)
    return {"Authorization": f"Bearer {tok}"}


def test_api_case_flow_policy_rbac_and_eval(tmp_path: Path) -> None:
    """Full API flow: /engines, /cases, /claims, /run, /report, /audit, /eval/*."""
    secret = "test-secret-for-ci-only"
    app = create_app(
        db_url=f"sqlite:///{tmp_path / 'api.db'}",
        objects_dir=tmp_path / "objects",
        auth_secret=secret,
    )
    client = TestClient(app)

    analyst_hdr = _auth_headers("analyst-1", Role.analyst, secret)
    researcher_hdr = _auth_headers("researcher-1", Role.researcher, secret)
    admin_hdr = _auth_headers("admin-1", Role.admin, secret)

    # 1. GET /engines
    r_eng = client.get("/engines", headers=analyst_hdr)
    assert r_eng.status_code == 200
    engine_names = {e["name"] for e in r_eng.json()}
    assert {"sun", "osm", "reuse", "enf", "audio_events", "clues"}.issubset(engine_names)

    # 2. Policy gate refuses private-person claim on POST /cases
    bad_decl = {
        "purpose": "claim_verification",
        "subject_type": "public_place",
        "statement": "Find where John Doe lives",
        "lat": 51.5,
        "lon": -0.1,
        "radius_m": 500.0,
        "time_utc": "2026-06-21T11:30:00Z",
    }
    r_bad = client.post(
        "/cases",
        headers=analyst_hdr,
        files={"file": ("bad.jpg", SAMPLE_JPEG, "image/jpeg")},
        data={"declaration_json": json.dumps(bad_decl)},
    )
    assert r_bad.status_code == 403

    # 3. Allowed POST /cases
    good_decl = {
        "purpose": "claim_verification",
        "subject_type": "public_event",
        "statement": "Verify daytime public park photo",
        "lat": 51.5074,
        "lon": -0.1278,
        "radius_m": 100000.0,
        "time_utc": "2026-06-21T11:30:00Z",
    }
    r_case = client.post(
        "/cases",
        headers=analyst_hdr,
        files={"file": ("park.jpg", SAMPLE_JPEG, "image/jpeg")},
        data={"declaration_json": json.dumps(good_decl)},
    )
    assert r_case.status_code == 200
    case_id = r_case.json()["case"]["id"]

    # 4. POST /cases/{id}/claims
    r_claim = client.post(
        f"/cases/{case_id}/claims",
        headers=analyst_hdr,
        json={
            "type": "place",
            "statement": "Secondary public square claim",
            "lat": 51.5074,
            "lon": -0.1278,
            "radius_m": 50000.0,
            "time_utc": "2026-06-21T11:30:00Z",
        },
    )
    assert r_claim.status_code == 200

    # 5. POST /cases/{id}/run
    r_run = client.post(
        f"/cases/{case_id}/run",
        headers=analyst_hdr,
        json={
            "method": "dependency_aware",
            "shadow": {"object_height_m": 2.0, "shadow_length_m": 1.1},
        },
    )
    assert r_run.status_code == 200
    assert len(r_run.json()["verdicts"]) >= 1

    # 6. GET /cases/{id} and GET /cases/{id}/report
    r_get = client.get(f"/cases/{case_id}", headers=analyst_hdr)
    assert r_get.status_code == 200
    assert len(r_get.json()["claims"]) >= 1

    r_rep = client.get(f"/cases/{case_id}/report?fmt=markdown", headers=analyst_hdr)
    assert r_rep.status_code == 200
    assert "SIGNALTRACE Verification Report" in r_rep.text

    # 7. GET /audit (admin only)
    assert client.get("/audit", headers=analyst_hdr).status_code == 403
    r_audit = client.get("/audit", headers=admin_hdr)
    assert r_audit.status_code == 200
    assert len(r_audit.json()) >= 1

    # 8. /eval/seal & /eval/unseal (researcher/admin only)
    assert client.post("/eval/seal", headers=analyst_hdr, json={}).status_code == 403
    labels_path = tmp_path / "sealed.json"
    r_seal = client.post(
        "/eval/seal",
        headers=researcher_hdr,
        json={
            "dataset_version": "v0.1",
            "labels_path": str(labels_path),
            "labels": [
                {
                    "item_id": "item-1",
                    "true_place": {"kind": "point", "lat": 51.5, "lon": -0.1, "radius_m": 500.0},
                    "true_time": {
                        "start_utc": "2026-06-21T11:30:00Z",
                        "end_utc": "2026-06-21T11:35:00Z",
                    },
                    "mains_log_ref": None,
                    "claims": [{"id": "c1", "is_true": True}],
                }
            ],
        },
    )
    assert r_seal.status_code == 200
    seal_id = r_seal.json()["id"]

    r_unseal = client.post(
        "/eval/unseal",
        headers=researcher_hdr,
        json={"seal_id": seal_id, "labels_path": str(labels_path)},
    )
    assert r_unseal.status_code == 200
    assert len(r_unseal.json()["labels"]) == 1
