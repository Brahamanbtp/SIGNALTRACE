# SIGNALTRACE: Engine Specifications

Version 0.1 | 2026-12-20 | Read `PRD.md`, `ARCHITECTURE.md` and `DATA_MODEL.md` first. Fusion is in `FUSION.md`; policy in `POLICY.md`.

An engine analyses media and returns evidence. It never returns a verdict and never sees ground truth. Build engines in the order given in `TASKS.md`. Numeric thresholds written below are **starting points to be tuned on controlled data**, and every one must live in configuration, not in code.

## 1. Rules that apply to every engine

1. **Pure and deterministic.** The result depends only on the input bytes, the claim, the configuration and an explicit seed. No hidden state, no network access during tests.
2. **Apply or decline early.** `applicable()` runs before scoring and returns `not_applicable` or `unusable` with reasons. Declining is correct behaviour, not a failure.
3. **No verdicts, no truth.** Engines return `EngineResult` objects (see `DATA_MODEL.md`). They never receive `is_known_false` or any sealed label.
4. **Declare support honestly.** A likelihood must state the cells and times actually evaluated. Unevaluated regions are unknown, not zero.
5. **Declare dependencies.** `source_tags` lists everything the result depends on (for example `image.pixels`, `audio.stream`, `reference.mains_log`). An engine that consumes another engine's output inherits that engine's tags. This is what prevents double counting in fusion.
6. **Do not use the claim to produce evidence about the claim.** If an upstream tool accepts a location hint (for example BirdNET's location filter), run it without the claim's location. Compare against the claim in a separate step.
7. **State limits.** Every engine documents known failure modes in `limits`, and each is copied into reports.
8. **Version everything.** Use semantic versions. Any algorithm or default change bumps the version and invalidates cached results.
9. **Record cost.** Store runtime and, for model engines, memory use.

## 2. Engine interface

```python
class Engine(ABC):
    name: str
    version: str
    level: Literal["L1", "L2", "L3"]
    supported_media: set[MediaKind]
    source_tags: set[str]
    ConfigModel: type[BaseModel]

    def applicable(self, inputs: Inputs, claim: Claim | None, cfg) -> Applicability: ...
    def run(self, inputs: Inputs, claim: Claim | None, cfg, ctx: Context) -> EngineResult: ...
```

`Context` provides the grid, a seeded random generator, the cache, a logger and handles to reference data. Register engines in `engines/base.py`. `GET /engines` lists name, version, level and configuration schema.

## 3. Sun and shadow engine (L1)

**Purpose.** Test whether the sun elevation and direction implied by a shadow are consistent with a claimed place and time, and solve jointly when several values are unknown.

**Inputs.** An image or video frame; a shadow measurement made in the UI or by an assisted detector: object height `h` and shadow length `l` in metres, each with an uncertainty, plus optionally the shadow direction and the camera heading (heading from metadata is untrusted unless confirmed).

**Method.**

1. Observed sun elevation `e_obs = atan(h / l)`.
2. Uncertainty by propagation, using `de/dh = (1/l) / (1 + (h/l)^2)` and `de/dl = -(h/l^2) / (1 + (h/l)^2)`, combined in quadrature with a slope allowance, and increased when the sun is low.
3. For each grid cell and time bin, compute predicted sun elevation (and azimuth) with the chosen solar position library.
4. Elevation likelihood `L_e = exp(-0.5 * ((e_obs - e_pred) / sigma_e)^2)`. If heading and shadow direction are known, multiply by an azimuth term (shadow azimuth is sun azimuth plus 180 degrees); otherwise marginalise over heading.
5. Return the likelihood surface over the evaluated region and time range. The elevation constraint selects a curve in place-and-time space, not a point; do not collapse it.
6. When the claim gives only a place or only a time, still evaluate the other axis so that the engine reports what remains consistent.

**Quality gate.** Return `not_applicable` when there is no measurable shadow with a known-height object, when light is diffuse and no sharp shadow edge exists, or when the ground is clearly sloped without a correction. Lower the quality score for very low sun and long shadows.

**Source tags.** `image.pixels` (or `video.pixels`), plus `user.measurement` when the shadow was measured by hand.

**Tests (all synthetic).** Choose a place and time, compute the sun position, generate `h`, `l` and noise, run the engine, and assert that the true cell and time bin lie in the high-likelihood region and that the recovered elevation is within three sigma. Assert `not_applicable` without a shadow. Assert that increasing measurement noise widens the likelihood region.

**Known limits.** Assumes flat ground and a vertical object. Earlier published verification methods assumed only one claimed value was corrupted; this engine must report the consistent set when several are unknown.

## 4. Map-feature search engine (L1)

**Purpose.** Rank candidate cells inside a claimed region using clues about features that co-occur in the scene.

**Inputs.** A claimed region and a list of clue tags (for example `railway_crossing`, `water_tower`, `roundabout`) with optional distance relations between them. Clues come from the user or from verified outputs of the clue extraction engine.

**Method.**

1. Translate clues to OpenStreetMap tag queries through a cached Overpass client or a local extract.
2. For each cell, compute whether and how well the required features co-occur within the stated distances.
3. Convert matches to a likelihood that accounts for incomplete mapping through a configurable `map_incompleteness` parameter (placeholder default, to be calibrated).
4. Support is the claimed region only.

**Quality gate.** `degraded` when the region is too large for the query budget; `not_applicable` when there are no clues.

**Source tags.** `reference.osm` plus the tags of the clue source (clues derived from pixels inherit `image.pixels`).

**Tests.** Use a small committed OSM extract as a fixture and assert that a known cell ranks first. Never call a public endpoint in tests.

## 5. Re-use check engine (L1)

**Purpose.** Find near-duplicates of a clip among known material, as evidence for recycled footage. It produces evidence about history, not about place or time directly.

**Method.** Compute perceptual hashes (pHash and dHash) on key frames for images and video, and compare against a local reference set built from material the team supplies. Return nearest matches with Hamming distances. Results of manual searches on external services are entered by the user as observations with URL, date and `trust = unverified`.

**Rules.** No automated scraping of external services. Record the reference set's hash and size in the result so a run is reproducible.

**Quality gate.** `degraded` when fewer than a minimum number of key frames can be extracted.

**Source tags.** `image.pixels` or `video.pixels`, `reference.local_set`.

**Tests.** Re-encoded, resized and lightly cropped copies must match under the configured distance; unrelated images must not.

## 6. ENF engine (L2)

**Purpose.** Extract the electric network frequency trace from audio, decide whether it is usable, and if a logged reference exists, test time consistency.

**Inputs.** An audio stream (or the audio of a video). Optional: a reference mains-frequency log with timestamps. Nominal frequency is a configuration value (50 Hz for the intended deployment).

**Method.**

1. Decode, resample to a rate that preserves the nominal frequency and its harmonics, with proper anti-alias filtering.
2. Band-pass around each configured harmonic.
3. Compute a short-time spectrum with zero-padding and estimate the dominant frequency in each frame by interpolating the spectral peak. Combine harmonics with weights based on per-frame signal-to-noise ratio.
4. Compute quality features: per-frame signal-to-noise ratio, fraction of frames with a detectable peak, harmonic agreement, trace variance, and duration.
5. Classify the trace as `reliable`, `ambiguous` or `unusable` from those features. Thresholds are configuration values tuned on controlled recordings in `EVALUATION.md`. Short recordings and noisy recordings must be rejected more often, because published work finds that duration and contamination matter.
6. If the trace is `reliable` and a reference log exists, slide the trace over the reference, compute a normalised correlation or minimum squared error score at each offset, and compare the peak with a null distribution from other offsets or other days. Convert the calibrated match statistic into a likelihood over time bins.
7. If no reference exists, return trace statistics only.

**Hard rules.**

- `ambiguous` and `unusable` results contribute no likelihood. They contribute a note that the engine could not help.
- Always report the null-control result beside the real result.
- Record whether audio processing (noise suppression, compression) was detected, because it can remove the trace. Note that ENF analysis can be attacked by anti-forensic methods.

**Source tags.** `audio.stream`, `reference.mains_log`.

**Optional wrapper (L2).** `enf_grid`: a grid-of-origin classifier wrapping a published model as a baseline. It is a closed-set classifier and must be labelled as such.

**Tests.** Generate synthetic traces (nominal frequency with a slow random walk, harmonics, additive noise, speech-like interference) across signal-to-noise ratios and durations. Assert estimator error, gate behaviour (low signal-to-noise and short durations become unusable), correct offset recovery in a long synthetic reference, and a low score for a time-shifted or wrong-day reference.

## 7. Audio events and species engine (L2)

**Purpose.** Detect sound events and species as clues about the scene, not as proof of place.

**Method.** Wrap PANNs (CNN14) in sound event detection mode for timestamped AudioSet classes, and BirdNET-Analyzer for bird species. Do not pass the claim's location to BirdNET. Store raw outputs with timestamps and confidences, marked `uncalibrated`.

**Range consistency (separate step).** Compare detected species with range or checklist data for the claimed region. Range data needs a licence check; until that is settled, report species as hints without a likelihood.

**Quality gate.** `degraded` for very short clips or clipping; report the perturbation robustness measured in `EVALUATION.md`.

**Source tags.** `audio.stream`, plus `reference.species_ranges` for the range step.

**Tests.** Fixtures with known events; a perturbation suite (added noise at several signal-to-noise ratios, lossy re-encoding) that records how detections degrade.

## 8. Clue extraction engine (L2)

**Purpose.** Let a vision-language model propose scene clues in a fixed schema so that other engines or a human can check them.

**Output schema.** A list of clues, each with `type` (sign text, road marking, vegetation, architecture, infrastructure, language or script, water, terrain, other), `description`, `frame_or_region`, `confidence` and `status = unverified`.

**Rules.**

- A clue never affects a verdict while `unverified`. It becomes `verified` only when another engine confirms it or a human reviewer confirms it in the UI, and the confirmation is stored.
- The model may not output a location guess as a finding. If a candidate region is produced at all, it is stored as an unverified hypothesis and is never used as evidence.
- Post-filter outputs: remove house numbers, licence plates, faces, and any identification of individuals or private residences. Apply the policy gate before and after.
- Use a provider-agnostic `VLMClient` interface. Record model name and version, prompt, temperature (zero where possible) and the response; cache by prompt and image hash.

**Source tags.** `image.pixels` or `video.pixels`, `model.vlm`.

**Tests.** Schema validation; images without usable clues return an empty or low-confidence list rather than invented clues; refusal tests from `POLICY.md`.

## 9. Optional engines (L3)

Each uses the same interface, is off by default, and must say `not_applicable` unless its preconditions hold.

| Engine | Preconditions | Note |
| --- | --- | --- |
| Terrain | A clear horizon or terrain view, DEM data for the region | Established prior art; coverage of footprint and land-cover data varies by region |
| Aircraft Doppler | A detected flyover event, a known UTC time, flight data coverage | A blind 2026 test reports that such locators rarely answer or place a recording; treat as weak evidence |
| Thunder and lightning | Thunder events and lightning-location data for the time | Free data has kilometre-scale location error |
| Weather and event corroboration | Weather or event records for the claimed place and time | Check data licences |

## 10. Dependency tags (summary)

| Engine | `source_tags` |
| --- | --- |
| Sun and shadow | `image.pixels` or `video.pixels`, `user.measurement` |
| Map-feature search | `reference.osm`, plus tags of the clue source |
| Re-use check | `image.pixels` or `video.pixels`, `reference.local_set` |
| ENF | `audio.stream`, `reference.mains_log` |
| Audio events and species | `audio.stream`, `reference.species_ranges` |
| Clue extraction | `image.pixels` or `video.pixels`, `model.vlm` |

Two engines that share a tag are treated as dependent by fusion (see `FUSION.md`).

## 11. Definition of done for any engine

- Implements the interface, registered, with a configuration model and documented defaults.
- Unit tests with synthetic ground truth pass, including the declining cases.
- Determinism test passes (two runs, same result).
- `limits` are filled in and appear in a generated report.
- Robustness suite results are recorded in `docs/engines/<name>.md`.
- No network use in tests; licences of any wrapped model recorded.
