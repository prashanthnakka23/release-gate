"""Data contracts and drift for the snapshot a candidate model was trained on.

A model is only as trustworthy as the data under it. Before anyone looks at eval
numbers, the snapshot has to pass its contract: right columns, right types,
acceptable nulls, enough rows, fresh enough. Then it gets compared with the
snapshot production was trained on, column by column, using PSI.
"""

from __future__ import annotations

import csv
import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class Finding:
    check: str
    severity: str  # "fail" | "warn" | "ok"
    detail: str


@dataclass
class ContractResult:
    rows: int
    findings: list[Finding] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return any(f.severity == "fail" for f in self.findings)


def load_csv(path: str) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _is_null(v: str | None) -> bool:
    return v is None or v.strip() == ""


def _parses(kind: str, v: str) -> bool:
    try:
        if kind == "int":
            int(v)
        elif kind == "float":
            float(v)
        elif kind == "date":
            date.fromisoformat(v[:10])
        return True
    except ValueError:
        return False


def check_contract(rows: list[dict[str, str]], contract: dict, as_of: date) -> ContractResult:
    res = ContractResult(rows=len(rows))
    cols = contract["columns"]
    present = set(rows[0].keys()) if rows else set()

    missing = [c for c in cols if c not in present]
    if missing:
        res.findings.append(Finding("schema", "fail", f"missing columns: {', '.join(missing)}"))
    else:
        res.findings.append(Finding("schema", "ok", f"{len(cols)} columns present"))

    min_rows = contract.get("min_rows", 0)
    if len(rows) < min_rows:
        res.findings.append(Finding("volume", "fail", f"{len(rows)} rows, contract needs {min_rows}"))
    else:
        res.findings.append(Finding("volume", "ok", f"{len(rows)} rows"))

    for name, spec in cols.items():
        if name not in present or not rows:
            continue
        values = [r.get(name) for r in rows]
        nulls = sum(_is_null(v) for v in values)
        null_rate = nulls / len(values)
        max_null = spec.get("max_null_rate", 0.0)
        if null_rate > max_null:
            res.findings.append(Finding(
                f"nulls:{name}", "fail",
                f"{null_rate:.1%} null, contract allows {max_null:.1%}"))

        kind = spec.get("type", "str")
        if kind != "str":
            bad = sum(1 for v in values if not _is_null(v) and not _parses(kind, v))
            if bad:
                res.findings.append(Finding(f"type:{name}", "fail", f"{bad} values are not {kind}"))

        allowed = spec.get("allowed")
        if allowed:
            unknown = Counter(v for v in values if not _is_null(v) and v not in allowed)
            if unknown:
                top = ", ".join(f"{k} ({n})" for k, n in unknown.most_common(3))
                res.findings.append(Finding(f"domain:{name}", "fail", f"values outside contract: {top}"))

    fresh = contract.get("freshness")
    if fresh and fresh["column"] in present and rows:
        dates = [date.fromisoformat(r[fresh["column"]][:10]) for r in rows
                 if not _is_null(r.get(fresh["column"])) and _parses("date", r[fresh["column"]])]
        if dates:
            age = (as_of - max(dates)).days
            if age > fresh["max_age_days"]:
                res.findings.append(Finding(
                    "freshness", "fail",
                    f"newest row is {age} days old, contract allows {fresh['max_age_days']}"))
            else:
                res.findings.append(Finding("freshness", "ok", f"newest row is {age} days old"))
    return res


# --- drift -----------------------------------------------------------------

def _psi(expected: list[float], actual: list[float]) -> float:
    eps = 1e-4
    total = 0.0
    for e, a in zip(expected, actual):
        e, a = max(e, eps), max(a, eps)
        total += (a - e) * math.log(a / e)
    return total


def _categorical_dist(values: list[str], categories: list[str]) -> list[float]:
    c = Counter(values)
    n = max(len(values), 1)
    return [c.get(k, 0) / n for k in categories]


def _numeric_bins(baseline: list[float], n_bins: int = 10) -> list[float]:
    s = sorted(baseline)
    return [s[int(len(s) * i / n_bins)] for i in range(1, n_bins)]


def _numeric_dist(values: list[float], edges: list[float]) -> list[float]:
    counts = [0] * (len(edges) + 1)
    for v in values:
        i = 0
        while i < len(edges) and v > edges[i]:
            i += 1
        counts[i] += 1
    n = max(len(values), 1)
    return [x / n for x in counts]


def drift(baseline: list[dict[str, str]], candidate: list[dict[str, str]],
          columns: dict[str, str]) -> dict[str, float]:
    """PSI per column. `columns` maps column name to "categorical" or "numeric"."""
    out: dict[str, float] = {}
    for name, kind in columns.items():
        b = [r[name] for r in baseline if not _is_null(r.get(name))]
        c = [r[name] for r in candidate if not _is_null(r.get(name))]
        if not b or not c:
            continue
        if kind == "numeric":
            bf, cf = [float(x) for x in b], [float(x) for x in c]
            edges = _numeric_bins(bf)
            out[name] = round(_psi(_numeric_dist(bf, edges), _numeric_dist(cf, edges)), 4)
        else:
            cats = sorted(set(b) | set(c))
            out[name] = round(_psi(_categorical_dist(b, cats), _categorical_dist(c, cats)), 4)
    return out


def parse_as_of(s: str | None) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date() if s else date.today()
