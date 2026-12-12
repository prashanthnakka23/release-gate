"""Serving budget: what the candidate costs to run, measured, not estimated.

Input is a replay of real traffic against the candidate endpoint (one row per
request). A model that is more accurate and twice as slow, or that writes twice
as many output tokens, is a different product with a different bill.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Budget:
    requests: int
    p50_ms: float
    p95_ms: float
    error_rate: float
    cost_per_1k: float


def _pct(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    i = min(len(sorted_vals) - 1, max(0, round(q * (len(sorted_vals) - 1))))
    return sorted_vals[i]


def measure(rows: list[dict[str, str]], pricing: dict) -> Budget:
    ok = [r for r in rows if r["status"] == "200"]
    lat = sorted(float(r["latency_ms"]) for r in ok)
    tin = sum(int(r["input_tokens"]) for r in ok)
    tout = sum(int(r["output_tokens"]) for r in ok)
    cost = tin / 1e6 * pricing["input_per_million"] + tout / 1e6 * pricing["output_per_million"]
    n = max(len(ok), 1)
    return Budget(
        requests=len(rows),
        p50_ms=_pct(lat, 0.50),
        p95_ms=_pct(lat, 0.95),
        error_rate=(len(rows) - len(ok)) / max(len(rows), 1),
        cost_per_1k=round(cost / n * 1000, 4),
    )


def breaches(b: Budget, policy: dict) -> list[str]:
    out = []
    if b.p95_ms > policy["p95_latency_ms"]:
        out.append(f"p95 latency {b.p95_ms:.0f} ms, budget {policy['p95_latency_ms']} ms")
    if b.error_rate > policy["max_error_rate"]:
        out.append(f"error rate {b.error_rate:.2%}, budget {policy['max_error_rate']:.2%}")
    if b.cost_per_1k > policy["max_cost_per_1k_requests"]:
        out.append(
            f"cost ${b.cost_per_1k:.2f} per 1k requests, "
            f"budget ${policy['max_cost_per_1k_requests']:.2f}")
    return out
