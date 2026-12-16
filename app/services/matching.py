"""Talent <-> job matching.

Skill comparison, in three layers:
- Normalisation: names and aliases are lowercased and stripped of everything but a-z, 0-9, + and #,
  so "React.js", "ReactJS" and "react js" are one token while "C", "C++" and "C#" stay distinct.
- Union-Find (`SkillGroups`): skill records that share any token are merged into one group, transitively
  (A~B via "x", B~C via "y" -> one group). Equivalence is worked out once, on the skills table, so
  comparing people needs no strings at all.
- Bitmask index (`SkillIndex`): one bit per distinct required group and skill_id -> bit for every member
  of those groups. A person's mask is the OR of their skills' bits; the matched count is a popcount.
  The endpoint feeds it posting lists straight from the skill link tables, so only people sharing at
  least one skill with the job are ever read.
- A required group counts once however many of its skills or aliases hit, a job with no required skills
  yields 0%, and rounding is half-up like JavaScript's Math.round.

The overall score blends skills with experience, salary, notice period and location. A criterion the
job doesn't specify is skipped and the remaining weights are renormalised, so a job that only lists
skills still scores purely on skills.
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.models.skill import Skill

WEIGHTS = {"skills": 50, "experience": 20, "salary": 15, "notice": 10, "location": 5}
UNKNOWN = 0.5  # neutral score when the job asks for something but the person's data is missing


_NOT_TOKEN = re.compile(r"[^a-z0-9+#]")


def normalize(text: str | None) -> str:
    return _NOT_TOKEN.sub("", (text or "").lower())


def tokens(skill: Skill) -> set[str]:
    return {t for t in map(normalize, [skill.name, *(skill.aliases or [])]) if t}


def pct(x: float) -> int:
    return math.floor(x * 100 + 0.5)


class SkillGroups:
    """Disjoint-set union over skill ids: skills sharing a normalised token are one group."""

    def __init__(self, skills: Iterable[Skill]):
        self._parent: dict[str, str] = {}
        self._size: dict[str, int] = {}
        self._token_owner: dict[str, str] = {}  # token -> a skill id carrying it
        for s in skills:
            self._parent.setdefault(s.id, s.id)
            self._size.setdefault(s.id, 1)
            for t in tokens(s):
                if (other := self._token_owner.setdefault(t, s.id)) != s.id:
                    self._union(s.id, other)
        self._members: dict[str, list[str]] = {}
        for sid in self._parent:
            self._members.setdefault(self.find(sid), []).append(sid)

    def find(self, sid: str) -> str:
        root = sid
        while self._parent[root] != root:
            root = self._parent[root]
        while self._parent[sid] != root:  # path compression
            self._parent[sid], sid = root, self._parent[sid]
        return root

    def _union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self._size[ra] < self._size[rb]:  # union by size
            ra, rb = rb, ra
        self._parent[rb] = ra
        self._size[ra] += self._size[rb]

    def group(self, sid: str) -> str | None:
        return self.find(sid) if sid in self._parent else None

    def group_of_token(self, token: str) -> str | None:
        owner = self._token_owner.get(token)
        return self.find(owner) if owner else None

    def members(self, root: str) -> list[str]:
        return self._members.get(root, [])


class SkillIndex:
    """One bit per distinct required group; maps skill ids (and tokens) to those bits."""

    def __init__(self, required: Iterable[Skill], groups: SkillGroups):
        self.required = list(required)
        self.groups = groups
        self._bit: dict[str, int] = {}  # group root -> bit
        self._req_root: list[str | None] = []
        for s in self.required:
            root = groups.group(s.id)
            self._req_root.append(root)
            if root is not None and root not in self._bit:
                self._bit[root] = 1 << len(self._bit)
        self.full = (1 << len(self._bit)) - 1

    def wanted_skill_ids(self) -> list[str]:
        """Every skill id that satisfies some requirement: the posting lists to fetch."""
        return [sid for root in self._bit for sid in self.groups.members(root)]

    def bit_for(self, skill_id: str) -> int:
        root = self.groups.group(skill_id)
        return self._bit.get(root, 0) if root else 0

    def mask(self, available: Iterable[Skill]) -> int:
        """Mask for skill objects that may not be in `groups` (matched by token)."""
        m = 0
        for s in available:
            if self.groups.group(s.id) is not None:  # known record: its group is already resolved
                m |= self.bit_for(s.id)
            else:
                for t in tokens(s):
                    if root := self.groups.group_of_token(t):
                        m |= self._bit.get(root, 0)
            if m == self.full:  # nothing left to find
                break
        return m

    def matched(self, mask: int) -> list[Skill]:
        return [s for s, r in zip(self.required, self._req_root, strict=True) if r and mask & self._bit[r]]

    def ratio(self, mask: int) -> float:
        return mask.bit_count() / len(self._bit) if self._bit else 0.0


def match(required: Iterable[Skill], available: Iterable[Skill]) -> tuple[list[Skill], int]:
    """Return (matched required skills, skill percentage 0-100).

    Groups are built from the required skills only, so a person's skill whose aliases span two
    requirements satisfies both without merging them into one.
    """
    required = list(required)
    idx = SkillIndex(required, SkillGroups(required))
    if not idx.full:
        return [], 0
    m = idx.mask(available)
    return idx.matched(m), pct(idx.ratio(m))


# ---- job criteria -----------------------------------------------------------------
_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)")
_PLUS = re.compile(r"(\d+(?:\.\d+)?)\s*\+")
_NUM = re.compile(r"\d+(?:\.\d+)?")


def parse_experience(text: str | None) -> tuple[float | None, float | None]:
    """'3-5 years' -> (3, 5); '5+ years' / '5 years' -> (5, None); '' -> (None, None)."""
    text = text or ""
    if m := _RANGE.search(text):
        lo, hi = float(m[1]), float(m[2])
        return (lo, hi) if lo <= hi else (hi, lo)
    if m := _PLUS.search(text):
        return float(m[1]), None
    if m := _NUM.search(text):
        return float(m[0]), None
    return None, None


def _places(text: str | None) -> frozenset[str]:
    return frozenset(p.strip().lower() for p in re.split(r"[,/;|]", text or "") if p.strip())


@dataclass(frozen=True)
class JobCriteria:
    exp_min: float | None = None
    exp_max: float | None = None
    budget_max: float | None = None
    max_notice_days: int | None = None
    places: frozenset[str] = field(default_factory=frozenset)
    remote: bool = False

    @classmethod
    def of(cls, job) -> "JobCriteria":
        lo, hi = parse_experience(job.experience)
        return cls(
            exp_min=lo,
            exp_max=hi,
            budget_max=float(job.budget_max) if job.budget_max else None,
            max_notice_days=job.max_notice_days,
            places=_places(job.location),
            remote=(job.work_mode or "").strip().lower() == "remote",
        )


@dataclass(frozen=True)
class Person:
    experience: float | None
    salary: float | None  # what they would cost: expected CTC for candidates, current salary for employees
    notice_days: int | None
    location: str | None


# ---- component scores, each 0..1 ---------------------------------------------------
def experience_score(c: JobCriteria, x: float | None) -> float | None:
    if c.exp_min is None:
        return None
    if x is None:
        return UNKNOWN
    if x < c.exp_min:  # under-qualified: linear fall-off to 0 at zero experience
        return max(0.0, 1 - (c.exp_min - x) / max(c.exp_min, 1))
    if c.exp_max is not None and x > c.exp_max:  # over-qualified: mild penalty, floor 0.5
        return max(0.5, 1 - 0.5 * (x - c.exp_max) / max(c.exp_max, 1))
    return 1.0


def salary_score(c: JobCriteria, s: float | None) -> float | None:
    if not c.budget_max:
        return None
    if not s:
        return UNKNOWN
    return 1.0 if s <= c.budget_max else max(0.0, 1 - (s - c.budget_max) / c.budget_max)


def notice_score(c: JobCriteria, n: int | None) -> float | None:
    if c.max_notice_days is None:
        return None
    if n is None:
        return UNKNOWN
    return 1.0 if n <= c.max_notice_days else max(0.0, 1 - (n - c.max_notice_days) / 90)


def location_score(c: JobCriteria, loc: str | None) -> float | None:
    if not c.places and not c.remote:
        return None
    if c.remote:
        return 1.0
    have = _places(loc)
    if not have:
        return UNKNOWN
    return 1.0 if have & c.places else 0.0


def score(c: JobCriteria, skill_ratio: float, p: Person) -> tuple[int, dict[str, int]]:
    """Weighted overall score (0-100) plus the per-criterion breakdown (only criteria that applied)."""
    parts = {
        "skills": skill_ratio,
        "experience": experience_score(c, p.experience),
        "salary": salary_score(c, p.salary),
        "notice": notice_score(c, p.notice_days),
        "location": location_score(c, p.location),
    }
    used = {k: v for k, v in parts.items() if v is not None}
    total = sum(WEIGHTS[k] for k in used)
    overall = sum(WEIGHTS[k] * v for k, v in used.items()) / total
    return pct(overall), {k: pct(v) for k, v in used.items()}
