# SIGNALTRACE: Product Requirements Document (PRD)

Version 0.1 | 2026-12-20 | Status: draft for implementation

Related files: `AGENTS.md` (rules), `ARCHITECTURE.md`, `DATA_MODEL.md`, `ENGINES.md`, `FUSION.md`, `EVALUATION.md`, `POLICY.md`, `TASKS.md`.

## 1. Purpose

SIGNALTRACE is a research platform that helps a human analyst check whether a claim about a photo, video or audio clip is supported by physical evidence. A claim is a statement about where it was made, when it was made, or whether it is authentic. The system runs several evidence engines, combines their outputs on a shared place-and-time grid, reports calibrated uncertainty, and abstains when the evidence is insufficient. Every result is hash-linked and reproducible.

The project is also a research study. The platform exists to run a controlled evaluation: does fusing physical evidence with calibrated abstention reduce confident errors compared with simple baselines and existing systems, on sealed-truth consented data?

## 2. Context in one paragraph

Existing work already covers image geolocation, time-from-image models, deepfake detection, LLM-based agent verification and image-level privacy defences, often at higher accuracy than this project can reach. This project therefore does not compete on accuracy. It builds only the physical, small and fusion-related parts, and wraps existing models as engines or baselines. The contribution is calibrated, dependency-aware fusion with abstention, plus a sealed-truth evaluation.

## 3. Users

| User | Needs |
| --- | --- |
| Analyst | Upload media, state a claim, see supported, contradicted, inconclusive or abstain with reasons and limits, and export a report |
| Data collector (volunteer coordinator) | Register consented clips with true place, time and mains reference, and seal the labels |
| Researcher (student, supervisor) | Run baselines and the system on the same items, apply null controls, and export metrics and tables |
| Administrator | Manage access, read the audit log, enforce retention |

## 4. Goals and non-goals

**Goals**

1. Verify a claimed place and time using several physical evidence types at once.
2. Quantify uncertainty and abstain when evidence is weak.
3. Keep every finding traceable and reproducible.
4. Provide an evaluation harness with sealed truth, null controls and external baselines.
5. Enforce governance in software, not only in documentation.

**Non-goals (do not build)**

- Locating private individuals or homes, tracking people, face recognition, people search.
- A new deepfake detector, a new image geolocation model, or image leak defences.
- A C2PA or watermark engine as a headline feature (a metadata check is fine).
- Any output that labels media as genuine or fake.
- Beating published accuracy of existing geolocation or detection systems.

## 5. Key concepts

| Term | Meaning |
| --- | --- |
| Case | One media item (or set) plus zero or more claims |
| Claim | A statement to verify: place (point and radius, or region), time (UTC range), or authenticity |
| Engine | A module that analyses media and returns an EngineResult |
| EngineResult | Likelihood over the place-and-time grid, an uncertainty, a status and a quality flag |
| Evidence record | A stored, hash-linked finding with engine version, configuration and limits |
| Verdict | supported, contradicted, inconclusive or abstain, with reasons |
| Abstain | The system declines to give a verdict because evidence is insufficient |
| Sealed truth | Ground-truth labels hashed with SHA-256 before any run, revealed after all runs |
| Null control | A rerun with the true signal removed, for example a time-shifted audio clip |

## 6. Functional requirements

Priority: L1 = committed, L2 = target, L3 = stretch.

### 6.1 Intake and integrity

| ID | Requirement | Level | Acceptance criteria |
| --- | --- | --- | --- |
| FR-1.1 | Accept image, video and audio uploads in common formats | L1 | Supported formats are listed; unsupported files are rejected with a clear message |
| FR-1.2 | Compute SHA-256 of the original bytes before any processing and store the original read-only | L1 | Hash is stored with the case; any modification of the stored original is detected |
| FR-1.3 | Extract technical metadata (container, codec, EXIF where present) | L1 | Metadata is stored as observations flagged untrusted |
| FR-1.4 | Log every processing step with input hash, tool and version, parameters, output hash and timestamp | L1 | The log can reconstruct the full chain from original to report |

### 6.2 Claims

| ID | Requirement | Level | Acceptance criteria |
| --- | --- | --- | --- |
| FR-2.1 | Create a case with an optional claim (place, time, authenticity) | L1 | A case with no claim runs in open analysis mode and returns evidence only |
| FR-2.2 | Support several claims per case, including known-false claims in evaluation mode | L1 | Each claim receives its own verdict |

### 6.3 Evidence engines

| ID | Requirement | Level | Acceptance criteria |
| --- | --- | --- | --- |
| FR-3.1 | Common engine interface: `run(media, claim, config) -> EngineResult`; engines are pluggable, versioned and deterministic given a seed | L1 | A new engine can be added without changing core code; status is ok, degraded, failed or not_applicable with a reason |
| FR-3.2 | Sun and shadow engine: from shadow geometry and the claimed place and time, test consistency and solve jointly when several values are unknown | L1 | Correct on synthetic cases with known sun position within stated tolerance; returns not_applicable when no usable shadow exists |
| FR-3.3 | Map-feature search: use OpenStreetMap queries to rank candidate cells inside the claimed region from clue tags | L1 | Works offline against a cached extract in tests |
| FR-3.4 | Re-use check: perceptual hashing against a local reference set; manual external search results recorded as observations | L1 | No automated scraping that violates a service's terms |
| FR-3.5 | ENF engine: extract the trace near 50 Hz and harmonics, compute a quality score, classify as reliable, ambiguous or unusable, and compare reliable traces with a logged mains reference | L2 | Unusable clips are rejected, not guessed; matching reports the control result beside the real result |
| FR-3.6 | Audio events and species: wrap PANNs and BirdNET-Analyzer | L2 | Outputs include timestamps and confidence; confidence is marked uncalibrated until calibrated |
| FR-3.7 | Clue extraction: a vision-language model proposes clues in a fixed schema | L2 | Every clue starts unverified and cannot affect a verdict until an engine or a human reviewer confirms it; runs behind the policy gate |
| FR-3.8 | Optional engines (terrain, Doppler, thunder, weather) as plug-ins | L3 | Same interface as FR-3.1 |

### 6.4 Fusion and abstention

| ID | Requirement | Level | Acceptance criteria |
| --- | --- | --- | --- |
| FR-4.1 | Combine engine likelihoods on a shared hierarchical place grid and a time axis | L2 | Engines with no spatial output still contribute through time or claim consistency |
| FR-4.2 | Selectable fusion methods: naive average, independent product, detector corroboration, dependency-aware | L2 | Chosen by configuration; all four run on the same inputs |
| FR-4.3 | Each engine declares its source dependencies (media stream and reference data) | L2 | Dependency-aware fusion uses these declarations; two engines sharing a source are never counted as independent confirmation |
| FR-4.4 | Abstention selector with reasons | L2 | Abstain rate and the coverage-accuracy curve are reportable |
| FR-4.5 | Verdict states: supported, contradicted, inconclusive, abstain | L2 | The system never outputs genuine or fake |
| FR-4.6 | Calibration utilities: ECE, reliability diagram, temperature scaling on validation data, Cllr | L2 | Recalibration never uses test data |
| FR-4.7 | Location-information metric: N0/N1, bits and KL divergence, reported beside a control | L2 | Computed per case and per clue set |

### 6.5 Evidence record and reports

| ID | Requirement | Level | Acceptance criteria |
| --- | --- | --- | --- |
| FR-5.1 | Store every finding as an evidence record (see `DATA_MODEL.md`) | L1 | Records link to the input hash, engine version, configuration and output hash |
| FR-5.2 | Report generator (Markdown and HTML at minimum) | L1 | Shows claim, verdict, per-engine findings, uncertainty, limits and the processing log |
| FR-5.3 | Reproduce command | L1 | Re-running a case from its recorded configuration gives the same result for deterministic engines |

### 6.6 Evaluation harness

| ID | Requirement | Level | Acceptance criteria |
| --- | --- | --- | --- |
| FR-6.1 | Dataset registry with splits grouped by volunteer, device and site | L2 | A clip from one group never appears in two splits |
| FR-6.2 | Sealing tool: hash labels before runs and verify at unsealing | L2 | Unsealing fails if labels changed |
| FR-6.3 | Run baselines and the system on identical items with identical logging | L2 | Results saved in one comparable format |
| FR-6.4 | Built-in null controls (time shift, scrambled claim) | L2 | Every run can be repeated automatically with its control |
| FR-6.5 | Metrics, bootstrap confidence intervals and exportable tables | L2 | Output can be pasted into the dissertation |

### 6.7 Governance

| ID | Requirement | Level | Acceptance criteria |
| --- | --- | --- | --- |
| FR-7.1 | Policy gate before and after analysis (see `POLICY.md`) | L1 | Requests aimed at private residences or named individuals are refused and the refusal is logged |
| FR-7.2 | Role-based access and an append-only audit log | L1 | Audit entries cannot be edited through the application |
| FR-7.3 | Consent registry: evaluation clips must reference a consent record | L1 | Unconsented media is rejected in evaluation mode |
| FR-7.4 | Retention command to delete raw clips | L1 | Deletion is logged; hashes and derived metrics remain |

### 6.8 Interfaces

| ID | Requirement | Level | Acceptance criteria |
| --- | --- | --- | --- |
| FR-8.1 | Command-line interface for every core operation | L1 | Evaluation can run without the web UI |
| FR-8.2 | Minimal web UI: upload and claim form, case view (evidence list, map, timeline), verdict panel, report download | L1 to L2 | Supports the demo on consented material |

## 7. Non-functional requirements

- **Reproducibility:** fixed seeds, pinned dependencies, container build, recorded configuration for every run.
- **Explainability:** every verdict lists the evidence records and weights that produced it.
- **Testing:** unit tests per engine with synthetic ground truth, plus end-to-end tests on a small fixture set.
- **Security basics:** authentication, least-privilege roles, no secrets in the repository.
- **Performance:** profile first and record results; do not promise numbers before measuring.
- **Licensing:** record the licence of every dataset and library used.
- **Documentation:** each engine documents its assumptions and failure modes.

## 8. Release levels

- **Level 1 (committed):** FR-1.x, FR-2.x, FR-3.1 to FR-3.4, FR-5.x, FR-7.x, FR-8.1.
- **Level 2 (target):** FR-3.5 to FR-3.7, FR-4.x, FR-6.x, FR-8.2.
- **Level 3 (stretch):** FR-3.8 and the cross-modal leak measure.

**MVP definition:** Level 1 plus the ENF engine, the four fusion methods, the abstention selector and a working evaluation harness on a small sealed-truth set.

## 9. Success criteria

1. Every finding is hash-linked and reproducible from its logged configuration.
2. Each engine is evaluated against baselines and a null control.
3. The fusion is compared with naive averaging, the independent product and corroboration at equal coverage.
4. The abstention curve is reported.
5. Governance tests pass, including refusal of private-target requests.
6. Limitations are documented for every engine.

## 10. Assumptions, risks and open questions

- Assumes consented volunteers can record clips with logged place, time and mains reference.
- Risk: scope. Commit to two or three evidence types first.
- Risk: overlap with existing systems. Position the work as implementation and evaluation, and run the public Nguyen et al. agent code as a baseline.
- Open: B1 code and dataset availability and licence; VLM baseline choice and cost; GPU access.
- Details and the decision log are in the project master document.

## 11. Traceability to research questions

| Research question | Requirements |
| --- | --- |
| RQ2 engine reliability against null controls | FR-3.x, FR-6.4 |
| RQ3 dependency-aware fusion with abstention versus baselines | FR-4.x, FR-6.3 |
| RQ4 traceable and reproducible evidence record | FR-1.4, FR-5.x |
| RQ5 (extension) cross-modal leak measure | FR-4.7, FR-3.8 |
