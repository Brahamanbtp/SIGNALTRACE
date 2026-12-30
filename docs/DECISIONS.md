# SIGNALTRACE: Design Decisions

This file records design decisions, dependency licences, and deviations from suggested defaults in `docs/ARCHITECTURE.md`.

## ADR-001: M0 Scaffold, Tooling, and Dependency Pinning (2026-12-30)

- **Python version:** `>=3.11` (developed and tested on Python 3.13.3).
- **Packaging and lockfile:** `pyproject.toml` using `setuptools.build_meta` with `src/` layout, exact-pinned runtime and dev dependencies, and `requirements.lock` generated via `pip freeze` for reproducible installs in CI and Docker.
- **Quality gates:** `ruff` (linting), `mypy` (`strict = true`), and `pytest` (offline unit tests).
- **Container placeholders:** `docker-compose.yml` defines placeholder services for `db` (PostgreSQL 16 Alpine), `api`, `worker`, and `ui` (`docker/Dockerfile`, `docker/ui.Dockerfile`).
- **Windows developer note:** `Makefile` targets (`install`, `lint`, `types`, `test`, `check`, `up`) are provided per `AGENTS.md`. On Windows environments without `make`, the same commands can be invoked directly via `.venv\Scripts\python.exe -m <ruff|mypy|pytest>`.

### Recorded Licences (M0)

| Package | Version | Licence | Purpose |
| --- | --- | --- | --- |
| `pydantic` | 2.14.4 | MIT | Schema validation (Pydantic v2) |
| `pyyaml` | 6.0.5 | MIT | YAML configuration parsing |
| `ruff` | 0.17.8 | MIT | Linter and code quality checks |
| `mypy` | 2.5.0 | MIT | Static type checking |
| `pytest` | 9.2.0 | MIT | Offline test runner |

## ADR-002: M1 Schemas, Object Store, Database, and Audit Log (2026-12-30)

- **Canonical JSON & hashing:** `signaltrace.core.hashing.canonical_json` serializes dicts with sorted keys, UTF-8 characters preserved, no insignificant whitespace, floats via Python `repr`, and `datetime` values normalized to UTC ISO 8601 with `Z` suffix.
- **Object store:** Local content-addressed store under `data/objects/<sha256>` marks files read-only (`0444` / `S_IREAD`) after atomic write and verifies SHA-256 on every read.
- **Database & migrations:** SQLAlchemy 2.1.10 ORM models for all 14 tables in `docs/DATA_MODEL.md` section 12, with Alembic 1.20.1 migrations under `src/signaltrace/store/migrations/`.
- **Audit log:** `audit_log` is append-only in application code with SHA-256 chaining from `GENESIS_HASH = "0" * 64`; `verify_audit_chain` and `python -m signaltrace.audit.log` walk entries in `seq` order and report the first broken sequence number.

### Recorded Licences (M1)

| Package | Version | Licence | Purpose |
| --- | --- | --- | --- |
| `SQLAlchemy` | 2.1.10 | MIT | Database ORM and engine abstraction |
| `alembic` | 1.20.1 | MIT | Database schema migrations |
