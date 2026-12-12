"""Offline eval, compared slice by slice.

Aggregate accuracy is an average, and averages hide the customer who just got a
worse model. A candidate can gain two points overall while losing nine on one
language, one channel or one tenant. So the gate scores every slice, and a slice
regression blocks the release even when the headline number went up.

Small slices are noisy. A slice is only allowed to block when it has enough
examples, and the regression is checked with a paired sign test on the examples
that flipped, so a lucky handful does not stop a release.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class SliceScore:
    name: str
    n: int
    baseline: float
    candidate: float
    got_worse: int   # baseline right, candidate wrong
    got_better: int  # baseline wrong, candidate right
    p_value: float

    @property
    def delta(self) -> float:
        return self.candidate - self.baseline


def _sign_test_p(worse: int, better: int) -> float:
    """One-sided exact sign test: P(at least `worse` losses | no real difference)."""
    n = worse + better
    if n == 0:
        return 1.0
    return sum(math.comb(n, k) for k in range(worse, n + 1)) / 2 ** n


def _score(name: str, rows: list[dict[str, str]]) -> SliceScore:
    b = [int(r["baseline_correct"]) for r in rows]
    c = [int(r["candidate_correct"]) for r in rows]
    worse = sum(1 for x, y in zip(b, c) if x == 1 and y == 0)
    better = sum(1 for x, y in zip(b, c) if x == 0 and y == 1)
    n = len(rows)
    return SliceScore(name, n, sum(b) / n, sum(c) / n, worse, better, _sign_test_p(worse, better))


def score(rows: list[dict[str, str]], slice_column: str) -> tuple[SliceScore, list[SliceScore]]:
    overall = _score("overall", rows)
    groups: dict[str, list[dict[str, str]]] = {}
    for r in rows:
        groups.setdefault(r[slice_column], []).append(r)
    slices = [_score(k, v) for k, v in sorted(groups.items())]
    return overall, slices


def regressions(overall: SliceScore, slices: list[SliceScore], policy: dict) -> list[str]:
    """Human-readable reasons the eval should block. Empty list means it passes."""
    reasons = []
    tol = policy["max_slice_drop"]
    if overall.delta < -policy["max_overall_drop"]:
        reasons.append(
            f"overall accuracy fell {abs(overall.delta):.1%} "
            f"({overall.baseline:.1%} -> {overall.candidate:.1%})")
    for s in slices:
        if s.n < policy["min_slice_examples"]:
            continue
        if s.delta < -tol and s.p_value < policy["alpha"]:
            reasons.append(
                f"slice '{s.name}' fell {abs(s.delta):.1%} "
                f"({s.baseline:.1%} -> {s.candidate:.1%}, n={s.n}, "
                f"{s.got_worse} examples got worse vs {s.got_better} better, p={s.p_value:.3f})")
    return reasons
