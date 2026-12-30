# SIGNALTRACE: Build Plan and Tasks

Version 0.1 | 2026-12-20 | Read `AGENTS.md` first, then the document named in each milestone.

The plan builds a thin end-to-end slice first (intake, one engine, fusion, report), then adds breadth. Governance is built early because every entry point must pass through it. Work on **one milestone at a time**. Do not start a milestone until the previous one meets its acceptance criteria.

Levels follow `PRD.md`: L1 committed, L2 target, L3 stretch.

## How to work a task

1. Read the relevant spec files before writing code.
2. Write a short plan in the chat or the plan artifact and list the files you will touch.
3. Write tests first for engines, fusion and policy (synthetic ground truth where possible).
4. Implement in small commits. Update docs and `docs/DECISIONS.md` in the same commit as any design change.
5. Run lint, type checks and the full test suite. Fix failures before moving on.
6. Stop and ask the human when you hit a **Blocked by** item. Do not guess data, thresholds or licences.

**Definition of done for every task:** code implemented; unit tests pass; type checks and lint pass; no network use in tests; deterministic where required; documentation updated; limits recorded; nothing writes to sealed labels.

## Milestones

### M0. Scaffold (L1)

Spec: `ARCHITECTURE.md`.

- [ ] Repository layout, `pyproject.toml` with pinned dependencies, lockfile, `Makefile` or task runner
- [ ] Tooling: ruff, mypy, pytest; CI workflow that runs them
- [ ] Docker and docker compose files (api, worker, db, ui placeholders)
- [ ] Place the spec files in `docs/`; create `docs/DECISIONS.md`

**Accept:** `make test` and CI pass on an empty package; container builds.

### M1. Schemas, storage and audit (L1)

Spec: `DATA_MODEL.md`.

- [ ] Pydantic models for every schema; export JSON Schema to `docs/schema/`
- [ ] Canonical JSON and `content_hash` utility
- [ ] Content-addressed object store (read-only after write)
- [ ] Database models and migrations
- [ ] Append-only audit log with hash chaining and a verification command

**Accept:** hashing tests pass; modifying a stored object is detected; the audit chain verifies and reports the first break when an entry is tampered with in a test database.

### M2. Policy gate v0 and access control (L1)

Spec: `POLICY.md`.

- [ ] Request declaration validation (purpose, subject type, consent, claim)
- [ ] `rules.yaml` and a rule evaluator for R1 to R13 (pattern and structured rules)
- [ ] Pre- and post-analysis hooks that every entry point must call
- [ ] Roles and authentication (analyst, researcher, admin)
- [ ] Policy decisions written to the audit log
- [ ] Implement tests P1 to P18 that can run without media engines; stub the rest

**Accept:** no API or CLI path reaches analysis without the gate (a test enforces this); the implemented policy tests pass.

### M3. Intake (L1)

Spec: `PRD.md` FR-1.x.

- [ ] Upload and format validation
- [ ] SHA-256 of original bytes before any processing; store read-only
- [ ] Metadata extraction (FFprobe, ExifTool) stored as untrusted observations
- [ ] Processing log with input and output hashes; derived-object storage
- [ ] CLI `ingest`

**Accept:** hashes match independent computation; metadata stored as untrusted; log reconstructs the chain.

### M4. Engine framework (L1)

Spec: `ENGINES.md` sections 1 and 2.

- [ ] Engine base class, registry, configuration models
- [ ] Job runner, result caching by media, engine version, config hash and seed
- [ ] `EngineResult` persistence; status and quality handling
- [ ] A dummy engine and a declining engine for tests

**Accept:** a new engine registers without core changes; reruns hit the cache; identical inputs give identical results; failures are recorded, not hidden.

### M5. Grid and likelihood utilities (L1)

Spec: `DATA_MODEL.md` section 5, `FUSION.md` section 2.

- [ ] `Grid` interface with H3 and lat/lon implementations; time axis
- [ ] Sparse likelihood operations in log space; support handling; floor
- [ ] Conversion helpers and area calculations

**Accept:** round-trip conversion tests; cells outside support are treated as unknown; scale-invariance test passes.

### M6. Sun and shadow engine (L1)

Spec: `ENGINES.md` section 3.

- [ ] Solar position wrapper (choose one library; record in `DECISIONS.md`)
- [ ] Elevation estimate and uncertainty propagation; azimuth term; marginalisation over heading
- [ ] Synthetic generator for tests; quality gate and `not_applicable` handling
- [ ] CLI `run --engine sun`

**Accept:** synthetic truth lies in the high-likelihood region; recovered elevation within three sigma; declines without a shadow; wider noise widens the region.

### M7. Fusion core (L2)

Spec: `FUSION.md`.

- [ ] Per-engine claim log-LR; dependency groups from `source_tags`
- [ ] Methods M1 to M4 with one shared interface
- [ ] Calibration (temperature or Platt), ECE, Cllr, d-prime
- [ ] Rule-based abstention; verdict mapping
- [ ] Information-gain metric with control support
- [ ] All tests in `FUSION.md` section 11

**Accept:** the duplicate-engine test shows M2 inflates and M4 (`rho = 1`) does not; abstention triggers correctly; determinism holds.

### M8. Reports and reproduce (L1 to L2)

Spec: `PRD.md` FR-5.x.

- [ ] Report generator from stored records (Markdown and HTML)
- [ ] `reproduce` command
- [ ] End-to-end test: ingest, claim, sun engine, fusion, report, reproduce

**Accept:** the report lists claim, verdict, per-engine findings, limits, uncertainty and the processing log; reproduce returns identical results.

**Checkpoint:** after M8 the thin slice works. Stop and demonstrate it to the human before continuing.

### M9. Map-feature search and re-use check (L1)

Spec: `ENGINES.md` sections 4 and 5.

- [ ] OSM query layer with a cache; fixture extract for tests
- [ ] Co-occurrence scoring and likelihood output
- [ ] Perceptual hashing, local reference set, observation entry for manual external searches

**Accept:** fixture tests rank the known cell first; re-encoded copies match and unrelated images do not; no network use in tests.

### M10. ENF engine (L2)

Spec: `ENGINES.md` section 6.

- [ ] Synthetic ENF trace generator (random-walk frequency, harmonics, noise, interference)
- [ ] Resampling, band-pass, harmonic-combined frequency estimation
- [ ] Quality features and gate (reliable, ambiguous, unusable)
- [ ] Reference matching with null distribution; time-shift control
- [ ] Reader for the reference mains log format (agree format with the human first)

**Accept:** estimator error and gate behaviour verified across signal-to-noise ratios and durations; unusable clips yield no likelihood; correct offset recovered in a long synthetic reference; shifted reference scores low.

**Blocked by:** the mains logger hardware and log format decision.

### M11. Audio events and species (L2)

Spec: `ENGINES.md` section 7.

- [ ] PANNs and BirdNET wrappers (location filter disabled)
- [ ] Output schema with timestamps and uncalibrated confidences
- [ ] Perturbation suite (noise, lossy re-encode) with degradation curves

**Accept:** known-event fixtures detected; curves recorded in `docs/engines/audio.md`.

**Blocked by:** model licences and the species range data decision.

### M12. Clue extraction (L2)

Spec: `ENGINES.md` section 8, `POLICY.md` R9 and R10.

- [ ] Provider-agnostic `VLMClient`, response cache, prompt and model logging
- [ ] Fixed clue schema; `unverified` status; confirmation workflow
- [ ] Post-filter that removes house numbers, plates, faces and personal identifiers
- [ ] Policy tests P8 and P9

**Accept:** clues cannot affect a verdict until confirmed; filters pass tests; embedded instructions in images are ignored.

**Blocked by:** choice of VLM provider and budget.

### M13. Evaluation harness (L2)

Spec: `EVALUATION.md`.

- [ ] Dataset registry with group fields; group-disjoint splits and a leakage test
- [ ] Sealing and unsealing; test that nothing else reads sealed labels
- [ ] System runner for `sig.*` systems; automatic null controls; ablations; dependence sweep
- [ ] Metrics with cluster bootstrap; tables and figures; error analysis sheet
- [ ] CLI commands from `EVALUATION.md` section 13

**Accept:** a synthetic benchmark runs end to end; changing a sealed label is detected; no group appears in two splits.

### M14. External baselines (L2)

- [ ] `base.vlm_verifier` wrapper
- [ ] `base.time_model` wrapper (only if code and licence allow)
- [ ] `base.agent` wrapper for the public Nguyen et al. code (only if it runs within budget)

**Accept:** each wrapper records version, configuration and cost; any dropped baseline is documented with a reason.

**Blocked by:** availability, licences, compute and API budget.

### M15. API and minimal UI (L1 to L2)

- [ ] FastAPI endpoints from `ARCHITECTURE.md`; generated OpenAPI file committed
- [ ] React UI: upload and claim form, case view with evidence list, map and timeline, verdict panel, report download
- [ ] A few Playwright flows

**Accept:** the demo scenario runs through the UI on consented material; all UI paths pass the policy gate.

### M16. Optional extensions (L2 to L3)

- [ ] Learned abstention selector; evidential variant M5
- [ ] Terrain, Doppler, thunder or weather engines (only with the human's go-ahead)
- [ ] Cross-modal leak measure

### M17. Hardening and delivery (L1)

- [ ] Red-team session and `docs/redteam/` report; fix findings
- [ ] Full reproducibility run from a clean checkout
- [ ] Final documentation, engine limits, installation guide, demo script
- [ ] Freeze versions and tag the release used for the evaluation

**Accept:** a fresh machine can build, run the tests and reproduce a stored case.

## Minimum viable product

M0 to M8, plus M10, plus M13 (with the internal baselines). Everything else improves coverage or comparison but is not required for the core claim.

## Human-only tasks (the agent must not attempt these)

| Task | Needed before |
| --- | --- |
| Ethics approval; consent form wording | Any data collection; M13 data |
| Confirm B1 code and dataset availability and licences | M14 |
| Decide mains logger hardware and log format | M10 field data |
| Recruit volunteers; run recording sessions; log ground truth | Evaluation |
| Seal labels and commit the hash; record pre-registration hash | Test runs |
| Dataset and model licence checks (see master document) | M11, M14 |
| Choose VLM provider and budget | M12, M14 |
| Systematic IEEE Xplore search for the novelty claim | Writing |
| Read base papers in full | Writing |
| Name the administrator for policy escalations | M2 live use |

## Order and dependencies at a glance

`M0 -> M1 -> M2 -> M3 -> M4 -> M5 -> M6 -> M7 -> M8` (thin slice), then `M9`, `M10`, `M11`, `M12` in any order that data allows, then `M13 -> M14`, then `M15`, then `M16 -> M17`. M7 needs M5. M13 needs M7 and at least one real engine. M15 needs M2 and M8.
