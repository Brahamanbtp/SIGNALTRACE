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
