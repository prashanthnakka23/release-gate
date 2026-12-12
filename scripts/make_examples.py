#!/usr/bin/env python3
"""Regenerate examples/ deterministically. Run: python scripts/make_examples.py

The model in every scenario is a support-ticket router (an LLM that labels
incoming tickets as billing, outage, account, refund or other). Each scenario
is one release candidate with the evidence a real pipeline would hand the gate.
"""

from __future__ import annotations

import csv
import json
import os
import random
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EX = os.path.join(ROOT, "examples")
AS_OF = date(2026, 12, 1)

LANG = {"en": 0.58, "hi": 0.22, "te": 0.16, "es": 0.04}
CHANNEL = {"email": 0.45, "chat": 0.40, "voice": 0.15}
LABEL = {"billing": 0.30, "outage": 0.15, "account": 0.25, "refund": 0.18, "other": 0.12}


def pick(rng: random.Random, weights: dict[str, float]) -> str:
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def snapshot(seed: int, n: int = 2000, channel=CHANNEL, newest: date = AS_OF - timedelta(days=3),
             label_null_rate: float = 0.0) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        label = "" if rng.random() < label_null_rate else pick(rng, LABEL)
        rows.append({
            "ticket_id": f"T{seed:02d}{i:05d}",
            "language": pick(rng, LANG),
            "channel": pick(rng, channel),
            "text_len": int(rng.lognormvariate(5.6, 0.5)),
            "label": label,
            "created_at": (newest - timedelta(days=rng.randint(0, 59))).isoformat(),
        })
    return rows


# per slice: (n, baseline_correct, got_worse, got_better)
EVAL_GOOD = {"en": (600, 516, 20, 32), "hi": (220, 178, 10, 14), "te": (160, 125, 8, 11), "es": (40, 32, 2, 3)}
EVAL_HI_REGRESSION = {"en": (600, 516, 15, 45), "hi": (220, 178, 28, 8), "te": (160, 125, 6, 12), "es": (40, 32, 2, 3)}
EVAL_BIG_WIN = {"en": (600, 516, 12, 48), "hi": (220, 178, 6, 20), "te": (160, 125, 5, 16), "es": (40, 32, 1, 4)}


def eval_rows(seed: int, spec: dict) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for lang, (n, base_right, worse, better) in spec.items():
        both_right = base_right - worse
        both_wrong = n - base_right - better
        pairs = [(1, 1)] * both_right + [(1, 0)] * worse + [(0, 1)] * better + [(0, 0)] * both_wrong
        rng.shuffle(pairs)
        for j, (b, c) in enumerate(pairs):
            rows.append({"example_id": f"{lang}-{j:04d}", "language": lang,
                         "baseline_correct": b, "candidate_correct": c})
    return rows


def replay(seed: int, n: int = 1000, median_ms: float = 450, out_tokens: float = 150,
           error_rate: float = 0.003) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        ok = rng.random() >= error_rate
        rows.append({
            "request_id": f"r{i:05d}",
            "status": "200" if ok else "503",
            "latency_ms": round(rng.lognormvariate(0, 0.4) * median_ms, 1),
            "input_tokens": int(rng.gauss(600, 120)) if ok else 0,
            "output_tokens": max(1, int(rng.gauss(out_tokens, out_tokens * 0.25))) if ok else 0,
        })
    return rows


def write_csv(path: str, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


SCENARIOS = {
    "01-clean-promote": dict(
        version="v14", note="Small, even improvement on every slice. Nothing to argue about.",
        snap=dict(seed=11), eval=EVAL_GOOD, replay=dict(seed=21)),
    "02-slice-regression": dict(
        version="v15", note="Overall accuracy is up 1.7 points. Hindi tickets got 9 points worse.",
        snap=dict(seed=12), eval=EVAL_HI_REGRESSION, replay=dict(seed=22)),
    "03-drift-canary": dict(
        version="v16", note="Evals pass, but the training snapshot is far more chat-heavy than production's.",
        snap=dict(seed=13, channel={"email": 0.29, "chat": 0.57, "voice": 0.14}), eval=EVAL_GOOD,
        replay=dict(seed=23)),
    "04-broken-contract": dict(
        version="v17", note="Labels are missing on about 4% of rows and the newest row is a month old.",
        snap=dict(seed=14, newest=AS_OF - timedelta(days=31), label_null_rate=0.05), eval=EVAL_BIG_WIN,
        replay=dict(seed=24)),
    "05-over-budget": dict(
        version="v18", note="Best accuracy of the lot. Writes almost 3x the output tokens and is slower.",
        snap=dict(seed=15), eval=EVAL_BIG_WIN, replay=dict(seed=25, median_ms=820, out_tokens=420)),
}


def main() -> None:
    prod_snapshot = snapshot(seed=1)
    for name, s in SCENARIOS.items():
        d = os.path.join(EX, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "release.json"), "w", encoding="utf-8") as fh:
            json.dump({
                "model": "ticket-router",
                "baseline_version": "v13",
                "candidate_version": s["version"],
                "slice_column": "language",
                "note": s["note"],
            }, fh, indent=2)
            fh.write("\n")
        write_csv(os.path.join(d, "baseline_snapshot.csv"), prod_snapshot)
        write_csv(os.path.join(d, "candidate_snapshot.csv"), snapshot(**s["snap"]))
        write_csv(os.path.join(d, "eval.csv"), eval_rows(int(s["version"][1:]), s["eval"]))
        write_csv(os.path.join(d, "replay.csv"), replay(**s["replay"]))
        print("wrote", d)


if __name__ == "__main__":
    main()
