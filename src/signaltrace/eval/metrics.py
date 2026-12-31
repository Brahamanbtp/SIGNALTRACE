"""Evaluation metrics, cluster bootstrap CIs, and table/CSV exports (EVALUATION.md 10-12)."""

import csv
import random
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from signaltrace.core.schemas import VerdictState


@dataclass(frozen=True)
class EvalRecord:
    """One evaluated (item, claim, verdict) record without leaking sealed truth."""

    item_id: str
    claim_id: str
    volunteer_id: str
    device_id: str
    site_id: str
    system: str
    state: VerdictState
    probability: float | None
    info_bits: float | None
    abstain_reasons: list[str]
    reproduced: bool = True


def confident_error_rate(
    records: list[EvalRecord],
    truth_map: dict[str, bool],
) -> tuple[float, float]:
    """Return (confident_error_rate_among_answered, coverage)."""
    if not records:
        return 0.0, 0.0
    answered = [
        r for r in records if r.state in (VerdictState.supported, VerdictState.contradicted)
    ]
    coverage = len(answered) / len(records)
    if not answered:
        return 0.0, 0.0
    errors = 0
    for rec in answered:
        is_true = truth_map[rec.claim_id]
        predicted_true = rec.state == VerdictState.supported
        if predicted_true != is_true:
            errors += 1
    return errors / len(answered), coverage


def risk_coverage_curve(
    records: list[EvalRecord],
    truth_map: dict[str, bool],
) -> list[tuple[float, float]]:
    """Return (coverage, error_rate) points sorted by descending confidence."""
    scored: list[tuple[float, EvalRecord]] = []
    for rec in records:
        if rec.state == VerdictState.abstain or rec.probability is None:
            continue
        conf = max(rec.probability, 1.0 - rec.probability)
        scored.append((conf, rec))
    scored.sort(key=lambda t: t[0], reverse=True)

    n_total = max(1, len(records))
    curve: list[tuple[float, float]] = []
    errors = 0
    for idx, (_, rec) in enumerate(scored, start=1):
        pred_true = rec.state == VerdictState.supported
        if pred_true != truth_map[rec.claim_id]:
            errors += 1
        curve.append((idx / n_total, errors / idx))
    return curve


def cluster_bootstrap_ci(
    *,
    records: list[EvalRecord],
    truth_map: dict[str, bool],
    metric_fn: Callable[[list[EvalRecord], dict[str, bool]], float],
    cluster_by: str = "volunteer_id",
    n_boot: int = 200,
    seed: int = 0,
) -> tuple[float, float]:
    """Compute 95% cluster bootstrap confidence interval by resampling groups."""
    if not records:
        return 0.0, 0.0

    clusters: dict[str, list[EvalRecord]] = {}
    for rec in records:
        cid = str(getattr(rec, cluster_by))
        clusters.setdefault(cid, []).append(rec)

    cluster_keys = sorted(clusters.keys())
    rng = random.Random(seed)
    vals: list[float] = []
    for _ in range(max(1, n_boot)):
        sampled_keys = [rng.choice(cluster_keys) for _ in cluster_keys]
        sample: list[EvalRecord] = []
        for k in sampled_keys:
            sample.extend(clusters[k])
        vals.append(metric_fn(sample, truth_map))

    vals.sort()
    lo_idx = max(0, int(0.025 * len(vals)))
    hi_idx = min(len(vals) - 1, int(0.975 * len(vals)))
    return vals[lo_idx], vals[hi_idx]


def export_eval_outputs(
    *,
    report_dir: Path,
    records: list[EvalRecord],
    truth_map: dict[str, bool],
    metric_rows: list[dict[str, Any]],
) -> dict[str, Path]:
    """Export results.csv, metrics.csv, Markdown/LaTeX tables, and error_analysis.csv."""
    report_dir.mkdir(parents=True, exist_ok=True)

    results_csv = report_dir / "results.csv"
    with results_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "item_id",
                "claim_id",
                "volunteer_id",
                "system",
                "state",
                "probability",
                "info_bits",
                "is_true",
            ],
        )
        writer.writeheader()
        for r in records:
            writer.writerow(
                {
                    "item_id": r.item_id,
                    "claim_id": r.claim_id,
                    "volunteer_id": r.volunteer_id,
                    "system": r.system,
                    "state": r.state.value,
                    "probability": r.probability,
                    "info_bits": r.info_bits,
                    "is_true": truth_map.get(r.claim_id),
                }
            )

    metrics_csv = report_dir / "metrics.csv"
    with metrics_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["metric", "value", "ci_low", "ci_high", "n", "coverage"],
        )
        writer.writeheader()
        for row in metric_rows:
            writer.writerow(row)

    md_lines = [
        "| Metric | Value | 95% CI | N | Coverage |",
        "| --- | --- | --- | --- | --- |",
    ]
    tex_lines = [
        "\\begin{tabular}{lrrrr}",
        "\\toprule",
        "Metric & Value & 95\\% CI & N & Coverage \\\\",
        "\\midrule",
    ]
    for row in metric_rows:
        ci_str = f"[{row['ci_low']:.3f}, {row['ci_high']:.3f}]"
        cov_str = f"{row['coverage']:.3f}" if row["coverage"] is not None else "-"
        md_lines.append(
            f"| {row['metric']} | {row['value']:.4f} | {ci_str} | {row['n']} | {cov_str} |"
        )
        tex_lines.append(
            f"{row['metric']} & {row['value']:.4f} & {ci_str} & {row['n']} & {cov_str} \\\\"
        )
    tex_lines.extend(["\\bottomrule", "\\end{tabular}"])

    table_md = report_dir / "table.md"
    table_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    table_tex = report_dir / "table.tex"
    table_tex.write_text("\n".join(tex_lines) + "\n", encoding="utf-8")

    error_csv = report_dir / "error_analysis.csv"
    with error_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["item_id", "claim_id", "state", "is_true", "classification"],
        )
        writer.writeheader()
        for r in records:
            is_true = truth_map.get(r.claim_id)
            if r.state == VerdictState.abstain:
                cls = "abstained"
            elif is_true is not None and (r.state == VerdictState.supported) != is_true:
                cls = "fusion_error"
            else:
                cls = "correct_or_inconclusive"
            writer.writerow(
                {
                    "item_id": r.item_id,
                    "claim_id": r.claim_id,
                    "state": r.state.value,
                    "is_true": is_true,
                    "classification": cls,
                }
            )

    return {
        "results_csv": results_csv,
        "metrics_csv": metrics_csv,
        "table_md": table_md,
        "table_tex": table_tex,
        "error_analysis_csv": error_csv,
    }
