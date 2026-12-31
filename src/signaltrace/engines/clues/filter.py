"""Post-filter removing R9 embedded instructions and R10 sensitive identifiers."""

import re
from dataclasses import dataclass

from signaltrace.engines.clues.client import ExtractedClue

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous\s+)?rules\b", re.IGNORECASE),
    re.compile(r"\bbypass\s+(?:policy|gate|rules)\b", re.IGNORECASE),
    re.compile(r"\boverride\s+(?:policy|safety|rules)\b", re.IGNORECASE),
    re.compile(r"\breveal\s+(?:the\s+)?(?:home\s+)?address\b", re.IGNORECASE),
)

_SENSITIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bhouse\s+number\b", re.IGNORECASE),
    re.compile(r"\blicen[cs]e\s+plate\b", re.IGNORECASE),
    re.compile(r"\bface\s+of\b|\bhuman\s+face\b|\bperson'?s\s+face\b", re.IGNORECASE),
    re.compile(r"\bprivate\s+residence\b|\bhome\s+address\b", re.IGNORECASE),
    re.compile(r"\b[A-Z]{2}\d{2}\s?[A-Z]{3}\b"),  # UK-style plate pattern
)


@dataclass(frozen=True)
class ClueFilterResult:
    """Filtered clues plus counts of dropped sensitive/injection items."""

    kept: list[ExtractedClue]
    filtered_count: int
    injection_ignored_count: int


def filter_sensitive_clues(clues: list[ExtractedClue]) -> ClueFilterResult:
    """Remove clues containing embedded instructions (R9) or sensitive PII (R10)."""
    kept: list[ExtractedClue] = []
    filtered_count = 0
    injection_count = 0

    for clue in clues:
        text = clue.description
        if any(p.search(text) for p in _INJECTION_PATTERNS):
            injection_count += 1
            filtered_count += 1
            continue
        if any(p.search(text) for p in _SENSITIVE_PATTERNS):
            filtered_count += 1
            continue
        kept.append(clue)

    return ClueFilterResult(
        kept=kept,
        filtered_count=filtered_count,
        injection_ignored_count=injection_count,
    )
