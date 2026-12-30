# SIGNALTRACE: Fusion, Abstention, Calibration and Metrics

Version 0.1 | 2026-12-20 | Read `PRD.md`, `DATA_MODEL.md` and `ENGINES.md` first.

This is the original research part of the project. Everything else is wrapped or measured against it. Four fusion methods must be implemented and run on identical inputs so they can be compared: naive average, independent product, corroboration, and dependency-aware combination. All thresholds below are configuration values to be tuned on validation data; defaults shown are placeholders.

## 1. What fusion does

**Input:** all `EngineResult` objects for one claim, the claim, a domain `D` and a prior `pi`. **Output:** a `Verdict` (supported, contradicted, inconclusive or abstain) with reasons, the contributing evidence, a calibrated probability when available, and the location-information metric.

Fusion never changes engine outputs, never sees ground truth, and never labels media genuine or fake.

## 2. Setting up the question

A place-and-time claim defines a **claimed set** `S` of cells and time bins. Verification needs an alternative, so the analyst (or the evaluation configuration) fixes a **domain** `D`: the set of cells and time bins in which the clip could plausibly have been made. The question is whether the clip was made inside `S` rather than in `D \ S`.

- `x` is one (cell, time bin) element of `D`.
- `pi(x)` is the prior over `D`. Default: uniform. Document any other choice.
- Engine `e` supplies `L_e(x)`, a likelihood proportional to `P(data_e | x)`, over its declared support.

**Support rule.** Compute with `D_e = D ∩ support_e`. Cells outside an engine's support receive no contribution from that engine (a log-likelihood of zero, which means unknown, not impossible). If the claimed set `S` lies mostly outside `support_e`, the engine's claim relation is `inconclusive`.

**Missing axes.** An engine with only a time likelihood is treated as constant across space; one with only a place likelihood is constant across time.

**Floor.** Replace each engine likelihood by `max(L_e(x), eps * max_x L_e(x))` with `eps` configurable (placeholder 1e-3). This stops one wrong engine from vetoing every cell. Log the floor in the verdict configuration.

**Numerics.** Work in log space.

## 3. Per-engine claim evidence

For each usable engine compute the Bayes factor for "inside S" versus "outside S":

```
LR_e = [ sum_{x in S ∩ D_e} pi_S(x) * L_e(x) ]  /  [ sum_{x in (D \ S) ∩ D_e} pi_notS(x) * L_e(x) ]
log_lr_e = ln(LR_e)
```

where `pi_S` and `pi_notS` are `pi` renormalised within each set. Store `log_lr_e` in the evidence record. Relation: `supports` if `log_lr_e` exceeds `+delta`, `contradicts` if below `-delta`, otherwise `inconclusive` (`delta` configurable). Engines with `quality` of `ambiguous` or `unusable`, or status other than `ok` or `degraded`, are excluded and listed in the reasons.

## 4. Dependency groups

Build a graph whose nodes are usable engines. Connect two engines if their `source_tags` intersect. Each connected component is a **dependency group**. Examples: an engine that reads image pixels and the map search driven by clues from those pixels share `image.pixels`; ENF and the audio events engine share `audio.stream`.

Two engines in the same group must never be counted as independent confirmation.

## 5. Fusion methods

Every method outputs a score used for the verdict thresholds and a list of contributions.

### M1. Naive average

`s_e = sigmoid(log_lr_e)`, `score = mean(s_e)`. Supported if `score >= tau_s`, contradicted if `score <= tau_c`, else inconclusive. Treats all engines equally and ignores dependence. Baseline.

### M2. Independent product

At the cell level: `Lambda(x) = sum_e ln L_e(x)`. Posterior `P(x) ∝ pi(x) exp(Lambda(x))`. Claim posterior odds: `prior_odds * LR`, with

```
LR = [ sum_{x in S} pi_S(x) exp(Lambda(x)) ] / [ sum_{x in D\S} pi_notS(x) exp(Lambda(x)) ]
```

Assumes engines are independent. Baseline. Duplicating an engine inflates the evidence, which is the failure mode M4 is designed to avoid.

### M3. Corroboration

Count usable engines whose relation is `supports` and those whose relation is `contradicts`. Supported if at least `k` support and none contradict. Contradicted if at least `k` contradict and none support. Otherwise inconclusive. Default `k = 2`. Counting uses dependency groups, so engines in one group count once. Baseline inspired by published detector-corroboration work.

### M4. Dependency-aware combination (proposed method [A])

Within each dependency group `g` with `n_g` engines, combine log-likelihoods with a redundancy discount:

```
Lambda_g(x) = (1 / (1 + (n_g - 1) * rho)) * sum_{e in g} ln L_e(x)
Lambda(x)   = sum_g Lambda_g(x)
```

`rho` in [0, 1] is the assumed within-group correlation. `rho = 0` reproduces M2; `rho = 1` gives the group mean, so a group contributes no more than one engine. Default `rho = 1` (conservative). The claim likelihood ratio and the posterior are then computed exactly as in M2, using this `Lambda(x)`.

Rationale: if `n` equally informative scores have pairwise correlation `rho`, the variance of their sum is inflated by `1 + (n-1) rho`, so dividing by that factor keeps evidence from growing just because the same source was read several times. This is a heuristic, not a theorem; it must be tested, and `rho` swept in the evaluation (0, 0.25, 0.5, 0.75, 1). `rho` can also be estimated from validation data as the correlation of engine log-likelihood-ratio errors within a group.

**Required test:** duplicating one engine's result must leave M4 evidence unchanged when `rho = 1`, while M2 evidence increases.

### M5. Evidential variant (optional, after M1 to M4)

Represent each engine as a subjective-logic or Dirichlet opinion (belief, disbelief, uncertainty) and fuse with a rule that handles dependence, in the spirit of the evidential fusion literature. Implement only if time allows.

## 6. Probability, calibration and strength of evidence

Convert the combined evidence into a calibrated probability on validation data:

```
p = sigmoid(a * Lambda_claim + b)        # Lambda_claim = ln(LR) + ln(prior_odds)
```

Fit `a` and `b` on validation items only (temperature or Platt scaling). Never fit on test data.

Report:

- **Expected calibration error** with equal-mass bins and a reliability diagram.
- **Cllr** using the claim likelihood ratios from true and false claims:

```
Cllr = 0.5 * [ (1/N_true) * sum_i log2(1 + 1/LR_i) + (1/N_false) * sum_j log2(1 + LR_j) ]
```

Lower is better; Cllr of 1 corresponds to an uninformative system. It rewards both discrimination and calibration.

- **d-prime** between true and false claims, using the calibrated scores.

## 7. Abstention

An abstention selector decides whether to answer. Implement two versions.

**Rule-based (default).** Abstain if any of these hold:

1. fewer than `n_min` usable dependency groups (default 2);
2. `max(p, 1 - p) < tau_conf`;
3. information gain minus control gain is below `delta_bits`;
4. an unresolved conflict: strong `supports` and strong `contradicts` from different groups, with neither dominating;
5. every usable engine has quality `degraded`.

Record every triggered reason.

**Learned (optional).** A small model (logistic regression first) predicts whether a non-abstaining verdict would be correct, from: number of usable groups, `|Lambda_claim|`, `max(p, 1-p)`, candidate set size `N1`, information gain, engine quality scores and agreement fraction. Train on validation data only. Choose the threshold to hit a target coverage or a target error rate.

**Reporting.** A risk-coverage curve: sort items by confidence, and for each coverage level report the error rate among answered items. Report the area under this curve and the error rate at fixed coverages. Always compare methods at **equal coverage**.

## 8. Verdict states

If not abstaining: `supported` if `p >= tau_s`, `contradicted` if `p <= tau_c`, otherwise `inconclusive`. Defaults `tau_s = 0.8`, `tau_c = 0.2` are placeholders. If abstaining, state `abstain` with `abstain_reasons`. Authenticity claims in the first version return the evidence list, with `inconclusive` or `abstain` unless an engine gives a direct, documented contradiction.

## 9. Location-information metric [A, proposal]

Let `P` be the fused posterior over `D` and `pi` the prior.

```
N0   = exp(H(pi))                 # effective candidates before evidence (= |D| for uniform prior)
N1   = exp(H(P))                  # effective candidates after evidence
bits = log2(N0 / N1)              # = (H(pi) - H(P)) / ln 2
KL   = sum_x P(x) * ln(P(x) / pi(x))
```

For a uniform prior, `bits` equals `KL` in bits. Compute the same quantities for the null control run and store `control_bits`. A claim check is persuasive only if the information gain is clearly above its control and concentrates near the claimed set. Forensicability and evidential-weight literature supports the idea of measuring information gain, but this specific metric is not published; report it as a proposal.

## 10. Pseudocode

```python
def fuse(claim, results, cfg) -> Verdict:
    D, pi = build_domain_and_prior(claim, cfg)
    usable = [r for r in results if is_usable(r)]
    reasons = excluded_reasons(results, usable)
    per_engine = {r.id: claim_log_lr(r, claim, D, pi, cfg) for r in usable}   # section 3
    groups = dependency_groups(usable)                                        # section 4

    if cfg.method == "average":        score = mean(sigmoid(v) for v in per_engine.values())
    elif cfg.method == "corroboration": score = corroboration_score(per_engine, groups, cfg.k)
    else:
        rho = 0.0 if cfg.method == "product" else cfg.rho                    # M2 or M4
        Lam = combine_cells(usable, groups, rho, cfg.eps_floor)              # per-cell, log space
        LR  = claim_lr_from_cells(Lam, claim, D, pi)
        score = calibrated_probability(LR, cfg.calibration)                  # section 6
    P = posterior(Lam, pi) if cfg.method in ("product", "dependency_aware") else None
    gain = info_gain(P, pi, control=cfg.control_bits) if P is not None else None

    abstain, why = abstention_selector(score, usable, groups, gain, cfg)
    state = "abstain" if abstain else threshold_state(score, cfg.tau_s, cfg.tau_c)
    return Verdict(state=state, probability=score_if_probability(score), abstain_reasons=why,
                   contributions=contributions(usable, groups, rho_or_none), info_gain=gain,
                   config=cfg.dict(), config_hash=hash_config(cfg))
```

## 11. Tests (synthetic engines with known likelihood surfaces)

1. **Independent evidence:** two independent synthetic engines peaking at the true cell; M2 and M4 (`rho = 0`) agree and the posterior concentrates there.
2. **Duplicate engine:** copy one engine's result and mark both with the same tag; M2 evidence grows, M4 with `rho = 1` does not change.
3. **No usable engines:** the verdict is `abstain` with a reason.
4. **Conflicting groups of similar strength:** the verdict is `abstain`.
5. **Flat likelihood:** information gain is zero.
6. **Scale invariance:** multiplying an engine's likelihood by a constant does not change any verdict.
7. **Floor:** a single engine returning near-zero on the true cell cannot make the verdict certain against the others.
8. **Calibration:** on deliberately over-confident synthetic scores, recalibration reduces expected calibration error on held-out items; Cllr matches a hand-computed toy example.
9. **Determinism:** the same inputs and configuration give the same verdict and hash.

## 12. Open items

- The prior `pi` and the definition of the domain `D` per evaluation item.
- Default thresholds (`tau_s`, `tau_c`, `tau_conf`, `delta`, `delta_bits`, `eps`), to be tuned on validation data.
- Whether to implement M5 and a learned abstention selector.
- Claims with multiple places or time ranges.
- Handling of authenticity claims beyond listing evidence.
