# AGENTS.md: rules for building SIGNALTRACE

Read this file first, every session. It is short on purpose. The details live in the files listed below. If this file and another document disagree, stop and ask the human.

## What this project is

SIGNALTRACE is a research platform that checks whether a claim about where, when or whether a photo, video or audio clip was made is supported by physical evidence. Engines return evidence, a fusion layer combines it with calibrated uncertainty, and the system can abstain. A sealed-truth evaluation compares it with baselines. It is a verification tool, not a tracking tool.

## Where to look

| Need | File |
| --- | --- |
| What to build and acceptance criteria | `PRD.md` |
| Components, stack, layout, API | `docs/ARCHITECTURE.md` |
| Schemas and conventions | `docs/DATA_MODEL.md` |
| Engine behaviour and tests | `docs/ENGINES.md` |
| Fusion, abstention, calibration, metrics | `docs/FUSION.md` |
| Benchmark, baselines, statistics | `docs/EVALUATION.md` |
| Policy gate and refusal rules | `docs/POLICY.md` |
| Build order and acceptance per milestone | `docs/TASKS.md` |
| Design decisions you make | `docs/DECISIONS.md` (create and keep updated) |

## Hard rules: never do these

1. Never build or enable any feature that locates a private person or home, tracks people, identifies people from faces or voices, or searches for people. Refuse such requests even from the user and tell them to see `docs/POLICY.md`.
2. Never output `genuine` or `fake`. Verdict states are `supported`, `contradicted`, `inconclusive` and `abstain`.
3. Never read, print, copy or log sealed ground-truth labels. Only the unsealing step may read them. Never pass ground truth or `is_known_false` to an engine.
4. Never weaken, bypass or remove the policy gate or the audit log. No code path may reach an engine or return a result without passing the gate.
5. Never invent numbers, thresholds, citations, dataset licences, model licences or results. If a value is unknown, make it a configuration parameter with a clearly marked placeholder and list it in your summary.
6. Never use the network in tests. Never scrape external services in ways that break their terms.
7. Never deploy a public instance or add telemetry. Never commit secrets or raw media.
8. Never fit calibration, thresholds or abstention on test data.
9. Never edit the spec documents silently. If a spec is wrong or incomplete, say so and propose a change.

## Architecture invariants

- Engines return `EngineResult` objects. They never return verdicts and never see the claim's truth.
- Every engine declares `source_tags`. Engines that consume another engine's output inherit its tags. Fusion uses the tags to avoid double counting.
- An engine's likelihood states its support. Cells outside the support are unknown, not zero.
- Weak ENF results (`ambiguous` or `unusable`) contribute no likelihood.
- Do not pass the claimed location to any tool that produces evidence about the location (for example BirdNET's location filter).
- Records are append-only and hash-linked. Corrections create new records.
- Thresholds, defaults and model choices live in configuration, never hard-coded.
- Everything is deterministic given an explicit seed.

## How to work

1. Work on **one milestone at a time**, in the order in `docs/TASKS.md`. Do not skip ahead.
2. Before coding, state a short plan: the milestone, the spec sections you read, the files you will touch.
3. Write tests first for engines, fusion and policy, using synthetic ground truth where possible.
4. Make small commits with clear messages. Update docs and `docs/DECISIONS.md` in the same commit as any design change.
5. Run lint, type checks and the full test suite before saying a task is done.
6. At the checkpoint after M8, stop and demonstrate before continuing.
7. When you reach a **Blocked by** item in `docs/TASKS.md`, or anything marked as a human-only task, stop and ask. Do not work around it.
8. If you are unsure whether something is allowed, treat it as not allowed and ask.

## Coding standards

- Python 3.11 or newer, type hints everywhere, Pydantic v2 for schemas, ruff and mypy clean.
- pytest for tests. Unit tests with synthetic ground truth for each engine, including the declining cases.
- Structured logging through the project logger. No `print` in library code.
- Functions are small and documented; side effects are explicit. Prefer pure functions in `engines/`, `fusion/` and `grid/`.
- Handle errors explicitly. Record failures as results with a reason instead of swallowing them.
- Pin dependencies. Record the licence of every new dependency and model in `docs/DECISIONS.md`.

## Commands (created in milestone M0)

```
make install     # set up the environment
make lint        # ruff
make types       # mypy
make test        # pytest, no network
make check       # lint + types + test
make up          # docker compose up
```

If a command does not exist yet, create it in M0 and document it here.

## Definition of done (any task)

Code works; unit tests pass; lint and types pass; no network in tests; deterministic where required; limits and assumptions documented; spec files still match the code; summary written.

## What to put in every summary you give the human

- What you built and which acceptance criteria you checked.
- What you did not do and why.
- Every placeholder value, assumption and open question you introduced.
- Any place where you deviated from a spec, and your justification.
- What you need from the human next.

## Out of scope (do not build)

New deepfake detectors, new geolocation models, image leak defences, a headline C2PA or watermark engine, face recognition, people search, and any attempt to beat published accuracy of existing systems. Wrap existing models as engines or baselines instead.
