"""Dataset registry and group-disjoint splitting (docs/EVALUATION.md section 6)."""

import csv
import random
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from signaltrace.core.schemas import DatasetItem
from signaltrace.store.models import ConsentRecordRow, DatasetItemRow


class GroupLeakageError(ValueError):
    """Raised when any volunteer_id, device_id, or site_id appears in multiple splits."""


class MissingConsentError(ValueError):
    """Raised when an evaluation dataset item lacks a valid, non-withdrawn consent record."""


def verify_no_group_leakage(items: list[DatasetItem]) -> None:
    """Assert that no volunteer_id, device_id, or site_id appears in two splits."""
    for field in ("volunteer_id", "device_id", "site_id"):
        seen: dict[str, str] = {}
        for item in items:
            grp_val = str(getattr(item, field))
            prev_split = seen.get(grp_val)
            if prev_split is not None and prev_split != item.split:
                raise GroupLeakageError(
                    f"Group leakage on {field}='{grp_val}': "
                    f"splits '{prev_split}' and '{item.split}'."
                )
            seen[grp_val] = item.split


def assign_group_disjoint_splits(
    items: list[DatasetItem],
    *,
    ratios: tuple[float, float, float] = (0.6, 0.2, 0.2),
    seed: int = 0,
) -> list[DatasetItem]:
    """Assign connected components of (volunteer, device, site) wholly to train/val/test."""
    if not items:
        return []
    n = len(items)
    adj: list[list[int]] = [[] for _ in range(n)]
    by_key: dict[tuple[str, str], list[int]] = {}
    for idx, it in enumerate(items):
        for field in ("volunteer_id", "device_id", "site_id"):
            key = (field, str(getattr(it, field)))
            by_key.setdefault(key, []).append(idx)

    for indices in by_key.values():
        for i in range(len(indices) - 1):
            a, b = indices[i], indices[i + 1]
            adj[a].append(b)
            adj[b].append(a)

    visited = [False] * n
    components: list[list[int]] = []
    for start in range(n):
        if visited[start]:
            continue
        stack = [start]
        visited[start] = True
        comp: list[int] = []
        while stack:
            curr = stack.pop()
            comp.append(curr)
            for nxt in adj[curr]:
                if not visited[nxt]:
                    visited[nxt] = True
                    stack.append(nxt)
        components.append(comp)

    rng = random.Random(seed)
    rng.shuffle(components)

    total_ratio = sum(ratios)
    t_cut = ratios[0] / total_ratio
    v_cut = (ratios[0] + ratios[1]) / total_ratio
    split_names: list[Literal["train", "val", "test"]] = ["train", "val", "test"]
    _ = split_names

    assigned: dict[int, Literal["train", "val", "test"]] = {}
    cum = 0
    for comp in components:
        frac = cum / max(1, n)
        if frac < t_cut:
            sp: Literal["train", "val", "test"] = "train"
        elif frac < v_cut:
            sp = "val"
        else:
            sp = "test"
        for idx in comp:
            assigned[idx] = sp
        cum += len(comp)

    out = [items[i].model_copy(update={"split": assigned[i]}) for i in range(n)]
    verify_no_group_leakage(out)
    return out


def register_dataset_items(
    *,
    session: Session,
    items: list[DatasetItem],
) -> None:
    """Validate consent and group disjointness, then persist DatasetItems."""
    verify_no_group_leakage(items)
    for item in items:
        consent = session.execute(
            select(ConsentRecordRow).where(ConsentRecordRow.id == item.consent_id)
        ).scalar_one_or_none()
        if consent is None or consent.withdrawn_at is not None:
            raise MissingConsentError(
                f"Item '{item.id}' has missing or withdrawn consent '{item.consent_id}'."
            )
        existing = session.execute(
            select(DatasetItemRow).where(DatasetItemRow.id == item.id)
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                DatasetItemRow(
                    id=item.id,
                    media_sha256=item.media_sha256,
                    volunteer_id=item.volunteer_id,
                    device_id=item.device_id,
                    site_id=item.site_id,
                    split=item.split,
                    consent_id=item.consent_id,
                    label_ref=item.label_ref,
                )
            )
    session.flush()


def load_manifest_csv(path: Path) -> list[DatasetItem]:
    """Load DatasetItem records from a CSV manifest."""
    items: list[DatasetItem] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            sp_raw = row["split"].strip()
            split: Literal["train", "val", "test"] = (
                "val" if sp_raw == "val" else ("test" if sp_raw == "test" else "train")
            )
            items.append(
                DatasetItem(
                    id=row["id"].strip(),
                    media_sha256=row["media_sha256"].strip(),
                    volunteer_id=row["volunteer_id"].strip(),
                    device_id=row["device_id"].strip(),
                    site_id=row["site_id"].strip(),
                    split=split,
                    consent_id=row["consent_id"].strip(),
                    label_ref=row["label_ref"].strip(),
                )
            )
    return items
