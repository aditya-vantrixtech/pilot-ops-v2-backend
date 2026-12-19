"""The 1-5 rating scale and how an overall rating is computed.

Overall rating = weighted average of the manager's item scores, rounded half-up to one decimal.
Items are weighted by `weight`; if every weight is 0 (goals without weights) they count equally.
The label follows the *displayed* (rounded) rating: its nearest whole number, halves going up,
so 3.5 reads "Exceeds Expectations" and 3.4 "Meets Expectations".
"""

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

MIN_SCORE, MAX_SCORE = 1, 5
SCALE: dict[int, str] = {
    1: "Needs Improvement",
    2: "Below Expectations",
    3: "Meets Expectations",
    4: "Exceeds Expectations",
    5: "Outstanding",
}
_ONE_DP = Decimal("0.1")


def round_rating(value: float | Decimal) -> float:
    """Round half-up to one decimal (Python's round() is banker's rounding on binary floats)."""
    return float(Decimal(str(value)).quantize(_ONE_DP, rounding=ROUND_HALF_UP))


def label_for(rating: float) -> str:
    nearest = int(Decimal(str(round_rating(rating))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return SCALE[min(MAX_SCORE, max(MIN_SCORE, nearest))]


def compute_overall(scored: Iterable[tuple[int, int]]) -> float:
    """`scored` = (score 1-5, weight >= 0) per item. Raises ValueError on empty input or bad scores."""
    pairs = list(scored)
    if not pairs:
        raise ValueError("no scored items")
    if any(not MIN_SCORE <= s <= MAX_SCORE for s, _ in pairs) or any(w < 0 for _, w in pairs):
        raise ValueError("scores must be 1-5 and weights non-negative")
    if sum(w for _, w in pairs) == 0:
        pairs = [(s, 1) for s, _ in pairs]
    total = sum(w for _, w in pairs)
    return round_rating(Decimal(sum(s * w for s, w in pairs)) / Decimal(total))
