"""Scoring by code. No LLM, no randomness that is not seeded."""

import math
import random
import re
from dataclasses import dataclass

from app.services.extraction.names import normalize_name
from harness.data import Question

MAX_EXTRA_WORDS = 3  # "Python version 3.12" is 3.12


def contains(value: str, form: str) -> bool:
    """Whole words only. And 3.12 is not in 3.12.1 or in 10.3.12, where more numbers follow."""
    found = re.search(
        rf"(?<!\S)(?<!\d ){re.escape(normalize_name(form))}(?!\S)(?! \d)", normalize_name(value)
    )
    return found is not None


def matches(value: str, forms: list[str], wrong: list[str]) -> bool:
    """Is this one value one of the accepted forms? "3.12 and 3.10" is not."""
    if any(contains(value, bad) for bad in wrong):
        return False
    for form in forms:
        extra = len(normalize_name(value).split()) - len(normalize_name(form).split())
        if contains(value, form) and extra <= MAX_EXTRA_WORDS:
            return True
    return False


def is_correct(question: Question, values: list[str]) -> bool:
    """All expected values and nothing else. For "unknown" this means no value at all."""
    values = [v for v in values if normalize_name(v)]
    missing = list(question.expected)
    for value in values:
        accepted = [f for f in question.expected if matches(value, f, question.wrong)]
        if not accepted:
            return False
        missing = [forms for forms in missing if forms not in accepted]
    return not missing


@dataclass
class Rate:
    good: int
    total: int

    @property
    def value(self) -> float | None:
        return self.good / self.total if self.total else None

    def interval(self) -> tuple[float, float] | None:
        """Wilson, 95%. Unlike the simple formula it is sensible for few cases and near 0 or 1."""
        if not self.total:
            return None
        z, n, p = 1.96, self.total, self.good / self.total
        middle = (p + z * z / (2 * n)) / (1 + z * z / n)
        half = z / (1 + z * z / n) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
        return max(0.0, middle - half), min(1.0, middle + half)

    def __str__(self) -> str:
        between = self.interval()
        if between is None or self.value is None:
            return "–"
        return f"{self.value:.0%} ({self.good}/{self.total}, {between[0]:.0%}–{between[1]:.0%})"


@dataclass
class Comparison:
    """Two systems on the same questions, so only where they differ tells something."""

    only_first: int
    only_second: int
    difference: float
    low: float
    high: float

    @property
    def proven(self) -> bool:
        return self.low > 0 or self.high < 0


def compare(groups: list[list[tuple[bool, bool]]], rounds: int = 10_000) -> Comparison:
    """Each group is one scenario: (first is right, second is right) per question.

    Questions of one scenario rise and fall together, so whole scenarios are drawn again and again
    (a cluster bootstrap). Treating questions as independent would claim too much certainty.
    """
    pairs = [pair for group in groups for pair in group]
    if not pairs:
        return Comparison(0, 0, 0.0, 0.0, 0.0)

    def difference(chosen: list[list[tuple[bool, bool]]]) -> float:
        flat = [pair for group in chosen for pair in group]
        return sum(int(a) - int(b) for a, b in flat) / len(flat)

    rng = random.Random(9)
    drawn = sorted(difference(rng.choices(groups, k=len(groups))) for _ in range(rounds))
    return Comparison(
        only_first=sum(a and not b for a, b in pairs),
        only_second=sum(b and not a for a, b in pairs),
        difference=difference(groups),
        low=drawn[int(0.025 * rounds)],
        high=drawn[int(0.975 * rounds) - 1],
    )
