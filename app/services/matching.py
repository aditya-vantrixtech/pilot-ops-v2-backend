"""Skill matching between a job's required skills and a person's skills.

Ported from the frontend's lib/matching/*. Differences, on purpose:
- A required skill counts once however many aliases it has (the FE counted every matching
  alias string, which could push the percentage above 100).
- A job with no required skills yields 0%, not NaN.
- Rounding is half-up like JavaScript's Math.round, not Python's banker's rounding.
"""

import math
from collections.abc import Iterable

from app.models.skill import Skill


def tokens(skill: Skill) -> set[str]:
    return {skill.name.strip().lower(), *(a.strip().lower() for a in (skill.aliases or []) if a)}


def match(required: Iterable[Skill], available: Iterable[Skill]) -> tuple[list[Skill], int]:
    """Return (matched required skills, percentage 0-100)."""
    required = list(required)
    if not required:
        return [], 0
    have: set[str] = set()
    for s in available:
        have |= tokens(s)
    matched = [s for s in required if tokens(s) & have]
    return matched, math.floor(len(matched) / len(required) * 100 + 0.5)
