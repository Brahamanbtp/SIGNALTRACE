"""Base interface, configuration, and registry for external baselines (EVALUATION.md 7)."""

from abc import ABC
from typing import Literal

from pydantic import BaseModel, Field

from signaltrace.core.schemas import SignalTraceModel, VerdictState


class BaselineConfig(BaseModel):
    """Configuration for an external baseline run."""

    temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    max_budget_usd: float = Field(default=1.0, ge=0.0)
    tau_s: float = Field(default=0.8, ge=0.0, le=1.0)
    tau_c: float = Field(default=0.2, ge=0.0, le=1.0)


class BaselineResult(SignalTraceModel):
    """Standardized output from an external baseline wrapper."""

    system: str
    model_version: str
    config_hash: str
    status: Literal["ok", "dropped", "failed"]
    state: VerdictState
    probability: float | None = Field(default=None, ge=0.0, le=1.0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    drop_reason: str | None = None
    notes: str | None = None


def normalize_verdict_label(raw_label: str) -> VerdictState:
    """Map external label strings strictly onto the 4 permitted VerdictStates."""
    cleaned = raw_label.strip().lower()
    if "support" in cleaned:
        return VerdictState.supported
    if "contradict" in cleaned or "refute" in cleaned:
        return VerdictState.contradicted
    if "abstain" in cleaned:
        return VerdictState.abstain
    return VerdictState.inconclusive


class ExternalBaseline(ABC):
    """Abstract base class for external baseline wrappers."""

    name: str
    model_version: str


class BaselineRegistry:
    """Registry of available external baseline wrappers."""

    def __init__(self) -> None:
        self._baselines: dict[str, ExternalBaseline] = {}

    def register(self, baseline: ExternalBaseline) -> None:
        if baseline.name in self._baselines:
            raise ValueError(f"Baseline '{baseline.name}' is already registered.")
        self._baselines[baseline.name] = baseline

    def get(self, name: str) -> ExternalBaseline:
        if name not in self._baselines:
            raise KeyError(f"Baseline '{name}' is not registered.")
        return self._baselines[name]

    def list_names(self) -> list[str]:
        return sorted(self._baselines.keys())
