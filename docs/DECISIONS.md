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

## ADR-003: M2 Policy Gate v0 and Access Control (2026-12-30)

- **Rule engine:** Pattern and structured rules for R1–R13 live in `src/signaltrace/policy/rules.yaml` and are evaluated by `PolicyGate` (`src/signaltrace/policy/gate.py`). Every decision (`allow`, `refuse`, `escalate`) is persisted to `policy_decisions` and `audit_log`.
- **Fail-closed & non-approvable rules:** Any internal error during pre-analysis rule evaluation defaults to `escalate`. Rules `R1`, `R2`, `R3`, `R4`, `R7`, and `R13` are marked non-approvable even for administrators.
- **Placeholder thresholds (from `docs/POLICY.md`):**
  - `unconsented_resolution_cap_m: 10000.0` (city-scale placeholder cap for R11).
  - `max_target_requests_per_window: 2` (placeholder threshold for R4 repeated-target tracking).
- **Authentication & RBAC:** `src/signaltrace/policy/auth.py` provides `Principal`, `require_role`, and HMAC-SHA256 token issuance/verification (`SIGNALTRACE_AUTH_SECRET` from environment).
- **Entry-point enforcement:** `run_guarded` in `src/signaltrace/policy/guard.py` enforces role check -> pre-gate -> analysis -> post-gate sanitization.
- **Dev type stubs:** Added `types-PyYAML==6.0.12.20261230` (Apache-2.0) for strict `mypy` checking.

## ADR-004: M3 Media Intake, Metadata Extraction, and CLI (2026-12-30)

- **Format validation:** `src/signaltrace/intake/validation.py` validates extension + magic bytes for common image (`.jpg`, `.jpeg`, `.png`, `.webp`), video (`.mp4`, `.mov`, `.mkv`, `.webm`), and audio (`.wav`, `.mp3`, `.flac`, `.ogg`, `.m4a`) formats.
- **Placeholder size limit:** `DEFAULT_MAX_UPLOAD_BYTES` is set to `512 * 1024 * 1024` (512 MiB) as a configurable default.
- **Metadata extraction:** `ffprobe` and `exiftool` are invoked via `subprocess.run` without shell interpolation; all extracted values are stored as `Observation`s with `trust = "untrusted"`. Missing or failing binaries are recorded explicitly as `ffprobe.status` / `exif.status` untrusted observations rather than failing intake silently.
- **Processing chain & derived objects:** `ingest_media` and `derive_object` in `src/signaltrace/intake/service.py` log input hash, tool, version, parameters, and output hash to `audit_log` so the full chain from original to derived objects is reconstructible.
- **CLI:** Added `signaltrace` entrypoint (`src/signaltrace/cli/main.py`) with `ingest` and `audit-verify` subcommands.

## ADR-006: M5 Grid and Sparse Likelihood Utilities (2026-12-30)

- **Grid implementations:** Both `H3Grid` (`h3==4.5.1`, Apache-2.0) and `LatLonGrid` (fallback rectangular grid with `resolution` = degrees × 1000) implement the `Grid` interface (`src/signaltrace/grid/base.py`).
- **Time axis:** `TimeAxis` maps UTC `TimeRange`s to integer bin indices of width `bin_seconds`.
- **Sparse log-space likelihoods:** `src/signaltrace/grid/likelihood.py` implements `apply_floor` (`max(L_e(x), eps * max_x L_e(x))`), `to_log_likelihood_map` (cells outside `support_cells` receive `0.0` log-likelihood = unknown, never `-inf`), `combine_log_likelihoods`, and `normalize_over_support`.

### Recorded Licences (M5)

| Package | Version | Licence | Purpose |
| --- | --- | --- | --- |
| `h3` | 4.5.1 | Apache-2.0 | Hierarchical hexagonal geospatial grid |

## ADR-007: M6 Sun and Shadow Engine (2026-12-30)

- **Solar position library:** Chose `astral==3.2` (Apache-2.0) wrapped behind `src/signaltrace/engines/sun/solar.py` (`solar_position`) rather than `pvlib`, avoiding heavy scientific stack dependencies at L1 while keeping the wrapper swappable.
- **Uncertainty propagation:** Elevation `e_obs = atan(h / l)` propagates `sigma_h_m` and `sigma_l_m` in quadrature with `slope_allowance_deg` (placeholder `1.0°`) and `low_sun_extra_sigma_deg` (placeholder `1.5°` below `10.0°`).
- **Azimuth & heading:** Azimuth term (`sun_azimuth + 180°`) is applied only when `camera_heading_confirmed` is true; otherwise heading is marginalised out.

### Recorded Licences (M6)

| Package | Version | Licence | Purpose |
| --- | --- | --- | --- |
| `astral` | 3.2 | Apache-2.0 | Solar elevation and azimuth calculation |

## ADR-008: M7 Fusion Core, Calibration, Abstention, and Info-Gain (2026-12-30)

- **Dependency grouping:** Connected components on `EngineResult.source_tags` intersection (`src/signaltrace/fusion/evidence.py`).
- **Fusion methods (M1–M4):** Unified under `fuse()` (`src/signaltrace/fusion/methods.py`): `average`, `product` (`rho = 0`), `corroboration`, and `dependency_aware` (default `rho = 1.0`).
- **Placeholder thresholds in `FusionConfig` (to be tuned on validation data):** `eps_floor = 1e-3`, `delta = 0.2`, `k = 2`, `tau_s = 0.8`, `tau_c = 0.2`, `tau_conf = 0.7`, `n_min = 2`, `delta_bits = 0.1`.
- **Calibration & metrics:** Pure-Python Platt scaling gradient descent, equal-mass-bin ECE, Cllr, and d-prime in `src/signaltrace/calibration/metrics.py`; information gain (`N0`, `N1`, `bits`, `kl_divergence`) in `src/signaltrace/metrics/info_gain.py`.

## ADR-009: M8 Report Generation and Reproduce (2026-12-30)

- **Stored-record reports:** `generate_report` (`src/signaltrace/report/generator.py`) reads only persisted DB rows (`cases`, `claims`, `verdicts`, `evidence_records`, `engine_runs`, `audit_log`) and passes the rendered text through `PolicyGate.evaluate_post` before returning Markdown or HTML.
- **Reproduce:** `reproduce_case` (`src/signaltrace/report/reproduce.py`) re-executes deterministic engines and fusion from stored configs and seeds, verifying identical `output_hash`, `VerdictState`, and calibrated probability.

## ADR-010: M9 Map-Feature Search (OSM) and Re-use Check Engines (2026-12-31)

- **OSM query layer (`osm`):** `CachedOsmClient` (`src/signaltrace/engines/osm/client.py`) reads from a local JSON extract or disk-cached query responses, never hitting public Overpass endpoints in tests. `OsmFeatureEngine` scores co-occurring features and distance relations using `map_incompleteness` (placeholder default `0.1`) and inherits `source_tags` from clue sources.
- **Re-use check (`reuse`):** `ReuseCheckEngine` (`src/signaltrace/engines/reuse/engine.py`) computes pHash and dHash via `imagehash==5.0.3` and `pillow==13.0.0` against a content-hashed `LocalReferenceSet` (`reference_set_hash` and `reference_set_size` recorded in `summary`). Manual external search results are recorded via `manual_external_observation` with `trust = "unverified"`.

### Recorded Licences (M9)

| Package | Version | Licence | Purpose |
| --- | --- | --- | --- |
| `pillow` | 13.0.0 | MIT-CMU | Image decoding and preprocessing |
| `ImageHash` | 5.0.3 | BSD-2-Clause | Perceptual hashing (pHash, dHash) |

## ADR-011: M10 ENF Engine and Mains Reference Format (2026-12-31)

- **Agreed mains reference log format:** CSV with columns `timestamp_utc` (ISO 8601 `Z`) and `frequency_hz` at 1 Hz cadence (`src/signaltrace/engines/enf/reference.py`), with `nominal_hz = 50.0` as the default.
- **Extraction & quality gate:** Resamples via `scipy.signal.resample_poly`, band-passes configured harmonics (`[1, 2, 3]`), estimates per-frame frequency via zero-padded FFT + parabolic peak interpolation weighted by per-frame SNR, and classifies traces as `reliable`, `ambiguous`, or `unusable`. Per `ENGINES.md`, `ambiguous` and `unusable` traces return `likelihood = None`.
- **Null control:** `match_enf_reference` reports both the peak correlation/z-score and a time-shifted null control (`null_shift_s = 120` placeholder).

### Recorded Licences (M10)

| Package | Version | Licence | Purpose |
| --- | --- | --- | --- |
| `numpy` | 2.6.0 | BSD-3-Clause AND 0BSD AND MIT AND CC0-1.0 | Numerical arrays and FFT |
| `scipy` | 1.18.1 | BSD-3-Clause | Resampling and Butterworth SOS filtering |

## ADR-012: M11 Audio Events and Species Engine (2026-12-31)

- **Wrapper interfaces:** `PannsWrapper` and `BirdNetWrapper` (`src/signaltrace/engines/audio/backends.py`) isolate the engine from heavy ML dependencies (`panns_inference`, `BirdNET-Analyzer`) until model licences and weights are approved.
- **Location filter disabled:** `BirdNetWrapper.detect()` permanently sets `use_location_filter=False`.
- **Range consistency deferred:** Species detections are reported as uncalibrated hints (`likelihood = None`) until a species range dataset and licence are chosen (`docs/ENGINES.md` section 7).
- **Perturbation suite:** `src/signaltrace/engines/audio/perturbation.py` provides additive Gaussian noise and lossy re-encoding simulation; baseline curves are documented in `docs/engines/audio.md`.

## ADR-013: M12 Clue Extraction Engine and VLMClient Interface (2026-12-31)

- **Provider-agnostic `VLMClient`:** Defined `VLMClient` and `CachedVLMClient` in `src/signaltrace/engines/clues/client.py`, caching responses by `(image_sha256, prompt, model_name, model_version, temperature)` and keeping the live API provider configurable.
- **Unverified-by-default invariant:** Every extracted clue starts with `status = "unverified"`. `verified_clues_for_osm()` filters out unverified clues so they cannot affect verdicts until confirmed via `confirm_clue()`.
- **Policy post-filter (R9, R10):** `filter_sensitive_clues()` (`src/signaltrace/engines/clues/filter.py`) strips embedded prompt-injection instructions (R9, logged to `audit_log`) and sensitive identifiers such as house numbers, licence plates, and faces (R10).

## ADR-014: M13 Evaluation Harness, Sealing, and Cluster Bootstrap (2026-12-31)

- **Group-disjoint splits:** `assign_group_disjoint_splits` (`src/signaltrace/eval/registry.py`) groups items by connected components over `(volunteer_id, device_id, site_id)` and enforces `verify_no_group_leakage` plus non-withdrawn consent records.
- **Label sealing:** `seal_labels` and `unseal_labels` (`src/signaltrace/eval/sealing.py`) compute/verify SHA-256 over canonical JSON; a unit test enforces that no non-test source module outside `eval/sealing.py` reads `SealedLabels`.
- **Cluster bootstrap & exports:** `cluster_bootstrap_ci` resamples by group (`volunteer_id` default) and `export_eval_outputs` writes `results.csv`, `metrics.csv`, `table.md`, `table.tex`, and `error_analysis.csv`.

## ADR-015: M14 External Baselines (2027-01-01)

- **Baseline wrappers:** Implemented `ExternalBaseline`, `BaselineRegistry`, `VlmVerifierBaseline` (`base.vlm_verifier`), `TimeModelBaseline` (`base.time_model`), and `AgentBaseline` (`base.agent`) under `src/signaltrace/eval/baselines/`.
- **Version, config & cost tracking:** Every `BaselineResult` records `model_version`, `config_hash`, `cost_usd`, and maps outputs strictly to the four permitted `VerdictState`s (`supported`, `contradicted`, `inconclusive`, `abstain`).
- **Explicit drop policy:** When external code, licences, API keys, or budget caps are unavailable/exceeded, wrappers return `status = "dropped"` with an explicit `drop_reason`.

## ADR-016: M15 FastAPI Surface and Minimal React UI (2027-01-01)

- **API:** Implemented all endpoints from `docs/ARCHITECTURE.md` section 7 in `src/signaltrace/api/app.py` with Bearer token auth, RBAC, and `PolicyGate` enforcement. Generated OpenAPI schema committed at `docs/openapi.json`.
- **UI:** Minimal React + TypeScript (Vite) application in `ui/` with upload & claim declaration form, case view (evidence list, place/time summary, verdict panel), and Markdown/HTML report download.

### Recorded Licences (M15)

| Package | Version | Licence | Purpose |
| --- | --- | --- | --- |
| `fastapi` | 0.170.9 | MIT | HTTP API and OpenAPI schema generation |
| `uvicorn` | 0.58.0 | BSD-3-Clause | ASGI server |
| `python-multipart` | 0.0.37 | Apache-2.0 | Multipart file uploads |
| `httpx` | 0.29.0 | BSD-3-Clause | FastAPI TestClient transport |

## ADR-005: M4 Engine Framework, Caching, and Truth Isolation (2026-12-30)

- **Engine interface & registry:** `Engine[ConfigT]` in `src/signaltrace/engines/base.py` requires `applicable()`, `run()`, semantic `version`, `supported_media`, `source_tags`, and a Pydantic `ConfigModel`. `EngineRegistry` allows registering new engines without modifying core code.
- **Truth isolation:** `sanitize_claim_for_engine` strips `is_known_false` before any `Claim` is passed to `applicable()` or `run()`.
- **Policy-gated job runner & caching:** `EngineJobRunner` (`src/signaltrace/engines/runner.py`) enforces RBAC and `PolicyGate.evaluate_pre` before checking cache or running any engine. Results are cached in `engine_runs` by `(media_sha256s, engine_name, engine_version, config_hash, seed, claim_id)` and failures are recorded explicitly as `EngineStatus.failed` with reasons.
