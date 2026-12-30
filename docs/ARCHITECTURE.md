# SIGNALTRACE: Architecture

Version 0.1 | 2026-12-20 | Read `PRD.md` first. Schemas are in `DATA_MODEL.md`, engine specs in `ENGINES.md`, fusion in `FUSION.md`, policy in `POLICY.md`.

Defaults below are suggestions, not commandments. If you deviate, write a short justification in `docs/DECISIONS.md` and keep the interfaces in this file stable.

## 1. Design principles

1. **Core library first.** All logic lives in a pure Python package (`signaltrace`). The API, the command line and the web UI are thin layers over it.
2. **Everything is reproducible.** A result is identified by the media hash, engine version and configuration hash. Same inputs, same result, for deterministic engines.
3. **Engines are plug-ins.** New evidence types are added without changing core code.
4. **Evidence is data.** Engines return structured results with uncertainty and a status; they never return a verdict.
5. **Fusion is separate from engines.** Only the fusion layer combines evidence and produces verdicts.
6. **Governance in code.** The policy gate sits in the request path, not in a document.
7. **Small and boring.** One repository, one database, one container build. Avoid distributed systems.

## 2. System overview

```
              +-------------------- policy gate (pre) ---------------------+
              |                                                            |
 CLI / API / UI --> intake --> object store (immutable, content-addressed) |
                       |                                                   |
                       v                                                   |
                 case + claims  -->  job runner  -->  engines (plug-ins)   |
                                                         |                 |
                                                         v                 |
                                   engine results --> place-and-time grid  |
                                                         |                 |
                                                         v                 |
                                              fusion + abstention          |
                                                         |                 |
                                                         v                 |
                          evidence records, verdict, report  <-- policy gate (post)
              |                                                            |
              +-------- audit log (append-only) records every step --------+

 evaluation harness (offline): dataset registry, sealing, baselines, null controls, metrics
```

## 3. Technology stack (suggested defaults)

| Area | Default | Notes |
| --- | --- | --- |
| Language | Python 3.11 or newer | Type hints everywhere |
| Schemas and validation | Pydantic v2 | One source of truth for `DATA_MODEL.md` |
| API | FastAPI | Auto-generated OpenAPI file committed to the repo |
| Database | SQLite for development, PostgreSQL for deployment | Use SQLAlchemy and Alembic migrations |
| Object storage | Local content-addressed directory `data/objects/<sha256>` | Interface allows an S3-compatible backend later |
| Job running | A simple job table and worker process | Avoid heavy queue frameworks unless profiling shows a need |
| Signal processing | NumPy, SciPy, soundfile | ENF and audio features |
| Video and image | FFmpeg through PyAV, OpenCV, Pillow | Metadata through FFprobe and ExifTool |
| Solar geometry | pvlib or astral | Pick one and wrap it behind `engines/sun/solar.py` |
| Perceptual hashing | imagehash | For the re-use check |
| Maps and grid | H3 hexagonal grid behind a `Grid` interface | Approximately equal area; a plain lat/lon grid is an acceptable fallback |
| OpenStreetMap | Overpass client with a response cache, or a local extract | Never hit public endpoints in tests |
| ML wrappers | PyTorch, `panns_inference`, BirdNET-Analyzer | Wrapped, not retrained |
| Experiments | MLflow and DVC | Optional; the harness must also run without them |
| Web UI | React with TypeScript (Vite), a map component such as Leaflet | Keep it minimal |
| Testing | pytest, plus Playwright for a few UI flows | |
| Quality | ruff, mypy | Run in CI |
| Packaging | Docker and docker compose | Pinned dependency lockfile |

## 4. Repository layout

```
signaltrace/
  AGENTS.md  GEMINI.md  PRD.md  README.md
  docs/                 ARCHITECTURE.md DATA_MODEL.md ENGINES.md FUSION.md
                        EVALUATION.md POLICY.md TASKS.md DECISIONS.md
  src/signaltrace/
    core/               config, ids, hashing, time, logging
    store/              object store, database models, migrations
    intake/             upload, validation, metadata extraction
    cases/              case and claim management
    engines/
      base.py           Engine interface, registry, EngineResult
      sun/  enf/  audio/  osm/  reuse/  clues/  (optional: terrain/ doppler/)
    grid/               Grid interface, H3 implementation, time axis
    fusion/             average, product, corroboration, dependency_aware
    abstain/            abstention selector
    calibration/        ECE, reliability, temperature scaling, Cllr
    metrics/            information-gain metric, evaluation metrics
    report/             Markdown and HTML report generation
    policy/             policy gate, rules, refusal log
    audit/              append-only audit log
    eval/               registry, sealing, baselines, null controls, runner
    api/                FastAPI app and routers
    cli/                command-line entry points
  ui/                   React app
  tests/                unit/  integration/  e2e/  fixtures/
  scripts/  docker/  pyproject.toml  docker-compose.yml
```

## 5. Core components

### 5.1 Intake and object store

- Receives bytes, computes SHA-256, writes the file once to `data/objects/<sha256>` as read-only, then records it in the database.
- Rejects unsupported formats and oversized files.
- Extracts metadata with FFprobe and ExifTool and stores it as observations flagged `untrusted`.
- Never modifies the original. Derived files (frames, spectrograms, audio extracts) are stored as separate objects with their own hash and a link to the parent.

### 5.2 Cases and claims

A case holds media items and zero or more claims. A claim has a type (`place`, `time`, `authenticity`) and structured content (see `DATA_MODEL.md`). A case without a claim runs in open analysis mode and returns evidence only.

### 5.3 Job runner

- Creates one `engine_run` per (media, engine, config) and executes it in a worker process.
- Results are cached by key `(media_sha256, engine_name, engine_version, config_hash, seed)`.
- Failures are recorded, not swallowed: status `failed` with a reason.
- Engines with heavy models run with a timeout and a memory limit.

### 5.4 Engines

Defined in `ENGINES.md`. Each engine implements `Engine.run(inputs, claim, config) -> EngineResult` and declares:

- `name`, `version`, `supported_media`, `level` (L1, L2 or L3),
- `source_tags`: the data it depends on, for example `video.pixels`, `audio.stream`, `reference.mains_log`, `reference.osm`,
- a Pydantic config model,
- `quality(inputs)`: a function that can return `not_applicable` or `unusable` before any scoring.

Engines are discovered through a registry (Python entry points or a decorator). The fusion layer uses `source_tags` to avoid double counting.

### 5.5 Place-and-time grid

- The `Grid` interface exposes `cells(region, resolution)`, `neighbors`, `cell_area` and conversion to and from latitude and longitude.
- The time axis is a list of bins with configurable width.
- Engines return sparse likelihoods: a mapping from cell and time bin to a non-negative likelihood, plus a declared support (the cells and times the engine actually evaluated). Cells outside the support are treated as unknown, not as zero.

### 5.6 Fusion and abstention

Defined in `FUSION.md`. Inputs: all `EngineResult` objects for a claim, the dependency declarations and the claim. Outputs: a `Verdict` (supported, contradicted, inconclusive or abstain) with reasons, the contributing evidence records and the location-information metric.

### 5.7 Reports

Generated from stored records only (never from live engine state), so a report can be regenerated at any time. Formats: Markdown and HTML required, PDF optional.

### 5.8 Policy gate

Defined in `POLICY.md`. It runs at two points:

- **Pre-analysis:** inspects the request (claim text, target description, mode) and refuses disallowed uses.
- **Post-analysis:** inspects the output before it is shown and strips or blocks outputs that would amount to locating a private individual or home.

Every decision, including allowed ones, is written to the audit log.

### 5.9 Audit log

Append-only table. Each entry stores a hash of the previous entry so that tampering is detectable. The application has no update or delete path for this table.

### 5.10 Evaluation harness

Defined in `EVALUATION.md`. It is an offline component that uses the same core library: dataset registry with grouped splits, label sealing and unsealing, a baseline runner, automatic null controls, metrics and table export.

## 6. Data flow for one case

1. Upload arrives, passes the pre-analysis policy check, is hashed and stored.
2. A case and claim are created; consent is checked in evaluation mode.
3. The job runner schedules each applicable engine; each returns an `EngineResult`.
4. Results are written as evidence records linked to the media hash and engine version.
5. Fusion reads the results, applies the chosen method, and returns a verdict or abstains.
6. The post-analysis policy check runs, then the verdict and report are stored.
7. The audit log records each step.

## 7. API surface (initial)

| Method and path | Purpose |
| --- | --- |
| `POST /cases` | Create a case with media upload and optional claims |
| `GET /cases/{id}` | Case, claims, evidence records and verdicts |
| `POST /cases/{id}/claims` | Add a claim |
| `POST /cases/{id}/run` | Run engines and fusion with a named configuration |
| `GET /cases/{id}/report` | Report in the requested format |
| `GET /engines` | Registered engines with versions and configuration schemas |
| `GET /audit` | Audit entries (admin only) |
| `POST /eval/seal`, `POST /eval/unseal` | Sealing operations (researcher role) |
| `POST /eval/runs` | Start an evaluation run |

The command line mirrors these operations (`signaltrace ingest`, `run`, `report`, `reproduce`, `eval seal`, `eval run`, and so on).

## 8. Configuration and reproducibility

- Configuration is YAML validated by Pydantic. The full resolved configuration and its hash are stored with each run.
- Every random process takes an explicit seed.
- The `reproduce` command reads a stored run and re-executes it; deterministic engines must return identical results.
- Dependencies are pinned and the container image is built from the lockfile.

## 9. Security and access

- Authentication for the API, role-based access (`analyst`, `researcher`, `admin`), least privilege.
- Secrets come from the environment, never from the repository.
- Raw clips are stored encrypted at rest if the deployment allows; deletion is supported through the retention command and logged.

## 10. Deployment

`docker compose` with services: `api`, `worker`, `db` and `ui`. A GPU is optional and only needed for heavy wrapped models. Everything must also run locally without Docker for development.

## 11. Testing strategy

- Unit tests per engine with synthetic ground truth (for example rendered sun positions or generated 50 Hz traces with known variation).
- Property tests for hashing, grid conversions and the audit chain.
- Integration tests for the case flow using small fixtures.
- Policy tests listed in `POLICY.md` must pass in CI.
- Evaluation-harness tests verify that sealing detects label changes and that grouped splits never leak groups.

## 12. Extension points

New engines, new fusion methods and new baselines are added by implementing an interface and registering it. Optional engines (terrain, Doppler, thunder, weather) follow the same engine interface and must declare `source_tags`.

## 13. Open items

- Choice between pvlib and astral for solar geometry.
- H3 versus a simple grid, decided after a short spike.
- Whether MLflow and DVC are used from the start or added later.
- VLM provider for clue extraction, and whether it runs locally or through an API.
