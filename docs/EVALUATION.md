# SIGNALTRACE: Evaluation Protocol

Version 0.1 | 2026-12-20 | Read `PRD.md`, `DATA_MODEL.md`, `ENGINES.md` and `FUSION.md` first.

The evaluation decides whether the project's central claim holds. It must be able to fail: if the proposed fusion does not beat the baselines, that result is reported as it is. The aim is **not** to beat published accuracy of existing geolocation or detection systems.

## 1. Questions and hypotheses

| Research question | Hypothesis [A] | Primary test |
| --- | --- | --- |
| RQ2 Engine reliability | Each engine ranks the truth above its null control by a stated margin on known-truth data | Per-engine metrics against controls (section 8) |
| RQ3 Fusion with abstention | Dependency-aware fusion (M4) has a lower confident-error rate than naive average (M1) and independent product (M2) at equal coverage | Risk-coverage comparison with cluster bootstrap |
| RQ3b Abstention | Abstaining lowers the error rate among answered items | Risk-coverage curve is monotone enough to show a gain |
| RQ4 Traceability | Deterministic engines reproduce results from logged configuration | Reproduce command on all items |

Do not hypothesise overall superiority over external systems. Compare, and report.

## 2. Study design in one paragraph

A set of consented clips is recorded with logged true place, time and (for ENF) a mains-frequency reference. Each clip is paired with true claims and systematically false claims. Truth is sealed by hash before any system runs. Every system receives the same clip and claim and returns a verdict or abstains. Each run is repeated with null controls. Metrics are computed with confidence intervals that account for grouping, and the analysis plan is fixed before the labels are unsealed.

## 3. Data collection protocol

**Participants and consent.** Volunteers sign a consent form that states what is recorded, how it is stored, who sees it, how long it is kept and how to withdraw. Each volunteer gets a pseudonymous code. No private homes, no bystanders' faces or voices in identifiable form, no children, no celebrities. Ethics approval is obtained before collection.

**Recording scenarios.** Use a scripted mix so that each engine has data it can work with and data it should decline:

| Scenario | Purpose |
| --- | --- |
| Outdoor video with clear shadows, several times of day and seasons | Sun and shadow engine |
| Indoor or outdoor audio near mains-powered equipment, various durations | ENF engine |
| Same audio recorded on battery-powered devices away from mains hum | Negative cases that ENF must reject |
| Scenes with distinctive map features | Map-feature search |
| Re-uploaded and re-encoded copies | Re-use check and robustness |
| Overcast days and no-shadow scenes | Engines must decline |

**Logged ground truth.** True time from a device clock synchronised to network time or GPS time, with the offset checked before and after each session. True place from GPS with an accuracy estimate. Device model and settings. For ENF, a mains-frequency logger running during recording, with its own clock check.

**Diversity.** Several volunteers, several devices, several sites, several days. The unit of generalisation is the group, not the clip, so prefer many groups with fewer clips each over few groups with many clips.

**Sample size.** Do not fix numbers in advance. Run a pilot first, then choose the size so that the confidence intervals on the primary metric are narrow enough to be informative, and record the achieved widths. The pilot data is excluded from the test set.

## 4. Claims

Each clip receives:

- one **true claim** (true place and time within tolerance);
- several **false claims** generated on a grid of difficulty: time offsets (for example one hour, three hours, one day, one month) and place offsets (for example 10 km, 100 km, 1000 km), plus combined errors.

The tolerance defining a true place or time claim is fixed in the pre-registration. The `is_known_false` flag lives only in the sealed labels. Claims are balanced so that chance performance is known.

## 5. Sealing protocol

1. Write `labels.json` (true place, true time, claim truth values, mains log references) in the canonical JSON form from `DATA_MODEL.md`.
2. Compute its SHA-256 and commit the hash to the repository. Send the hash with a timestamp to the supervisor (email is acceptable).
3. Store the labels file separately with restricted access.
4. No code path except `eval unseal` may read it. A test must enforce this.
5. After all runs, unseal, verify the hash, and compute metrics. Any mismatch invalidates the run.

## 6. Splits

- Assign each **volunteer, device and site group** wholly to one split. Never split by clip.
- Splits: `train` (only if a learned component needs it), `val` (all threshold tuning, calibration and abstention fitting), `test` (touched once for the final analysis).
- If there are too few groups for a fixed split, use leave-one-group-out cross-validation and report it as such.
- A test must assert that no group appears in two splits.

## 7. Systems compared

| ID | System | Notes |
| --- | --- | --- |
| `chance` | Prior or random verdict | Establishes the floor |
| `sig.average` | Platform, fusion M1 | Same engines as the proposed method |
| `sig.product` | Platform, fusion M2 | |
| `sig.corroboration` | Platform, fusion M3 | |
| `sig.dependency_aware` | Platform, fusion M4 (proposed) | |
| `base.vlm_verifier` | A vision-language model prompted with the clip frames and the claim, temperature zero, fixed prompt | Image-based; cannot use ENF. Record model name, version, prompt and cost |
| `base.time_model` | A GT-Loc-style time and place prediction model, its output converted to a claim likelihood ratio with the same domain procedure as `FUSION.md` | Check code and licence availability first |
| `base.agent` | The public Nguyen et al. (ICMR 2026) agent code | Map its outputs to the four verdict states; record API cost |
| `base.reverse_image` | Reverse-image search done manually | Subset only |
| `human.alone` | Analyst without the system | Subset only |
| `human.assisted` | Analyst using the system | Subset only; randomised order; fixed time limit; analyst never sees labels |

Wrappers for external systems live in `eval/baselines/` and must record version, configuration and cost. If an external system cannot be run, document why and drop it explicitly.

## 8. Null controls and ablations

Every run is repeated automatically with:

1. **Time-shift control:** audio shifted so that the true ENF alignment is destroyed, or the reference replaced with another day.
2. **Scrambled-claim control:** claimed place and time replaced with random draws from the domain.
3. **Negative-signal clips:** recordings without a mains hum, to measure the ENF rejection rate.
4. **Engine ablation:** remove each engine in turn and measure the change in confident-error rate.
5. **Duplication diagnostic:** duplicate one engine's output to show M2 inflates evidence and M4 does not.
6. **Dependence sweep:** run M4 with `rho` in 0, 0.25, 0.5, 0.75 and 1.

A result counts as evidence only if it clearly exceeds its control.

## 9. Robustness suite

Apply to every clip and record degradation curves per engine: additive noise at several signal-to-noise ratios, lossy re-encoding with common codecs and bitrates, resizing and cropping for images and video, and trimming recordings to shorter durations (important for ENF).

## 10. Metrics

Defined in `FUSION.md` and `DATA_MODEL.md`. Report all of:

- **Primary:** confident-error rate at equal coverage. A confident error is a non-abstaining `supported` or `contradicted` verdict that disagrees with the sealed truth. Report error among answered items, error among all items, and coverage.
- **Risk-coverage curve** and its area; error at fixed coverages.
- **d-prime** between true and false claims using calibrated scores.
- **Calibration:** expected calibration error, reliability diagram, Cllr.
- **Per engine:** ENF frequency error, match rate, correct rejection rate of unusable and negative clips; sun and shadow direction and time error and interval coverage; audio event precision, recall and F1 under perturbation.
- **Information gain** (bits, KL) beside its control.
- **Reproducibility rate:** share of analyses that re-run to identical results.
- **Cost:** runtime, memory and API cost per item; analyst time for human conditions.

## 11. Statistics and pre-registration

- **Pre-registration:** before unsealing, write `docs/prereg/<date>.md` containing hypotheses, systems, metrics, thresholds (fitted on `val` only), exclusion rules, the pilot description and the analysis code commit hash. Commit it and record its SHA-256.
- **Unit of resampling:** groups, not clips. Use a cluster bootstrap (resample volunteers, devices or sites) for 95 percent intervals.
- **Comparisons:** paired differences between systems on the same items. Use permutation tests or paired bootstrap, and correct for the number of pre-registered comparisons (Holm correction).
- **Effect sizes first:** with a small volunteer set, report effects with intervals and avoid strong significance claims.
- **Negative results:** every pre-registered comparison is reported, whatever the outcome.

## 12. Outputs

All outputs are written under `reports/<run_id>/` and regenerate from stored results:

- `results.csv` (one row per item and system), `metrics.csv` (metric, value, interval, n, coverage);
- tables in Markdown and LaTeX for the dissertation;
- figures: risk-coverage curves, reliability diagrams, ENF quality gate behaviour versus signal-to-noise ratio and duration, ablation bars, robustness curves;
- an error analysis sheet that classifies failures: engine declined correctly, engine wrong, fusion error, ambiguous claim, data problem.

## 13. Command-line interface

```
signaltrace eval register   --manifest data/manifest.csv
signaltrace eval seal       --labels labels.json
signaltrace eval run        --system sig.dependency_aware --split val
signaltrace eval controls   --system sig.dependency_aware --split val
signaltrace eval calibrate  --split val
signaltrace eval prereg     --file docs/prereg/<date>.md
signaltrace eval run        --system all --split test
signaltrace eval unseal     --labels labels.json
signaltrace eval metrics    --run <run_id>
signaltrace eval report     --run <run_id>
```

## 14. External demonstration cases

The ACM Multimedia 2025 and ICMR 2026 Multimedia Verification challenge cases (about seventy in total, access by request) can serve as demonstrations and as a qualitative check of the pipeline. They are too few for statistics and are not part of the primary analysis.

## 15. Threats to validity

| Threat | Handling |
| --- | --- |
| Few volunteers, devices and sites | Report groups explicitly; leave-one-group-out; modest claims |
| Group leakage between splits | Enforced by tests; photographer and site leakage is known to distort geolocation rankings |
| Pretrained baselines may have seen test sites | Use new sites and private recordings; state the risk |
| VLM and API nondeterminism or changes | Fix version and temperature, cache responses, record dates |
| Human conditions are small and noisy | Report as exploratory |
| ENF reference quality | Check logger clocks before and after sessions |
| Tuning on test data | Thresholds fitted on `val` only; test touched once |
| Choice of domain and prior | Fixed in the pre-registration; sensitivity reported |

## 16. Definition of done

- Labels sealed with a recorded hash; unsealing verified.
- Group-disjoint splits with a passing test.
- All systems in section 7 run or are explicitly dropped with a reason.
- Null controls and ablations run automatically.
- Pre-registration committed before unsealing.
- Metrics, figures and tables regenerated from a single command.
- Negative and null results included in the report.
