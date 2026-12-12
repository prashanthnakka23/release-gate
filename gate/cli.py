from __future__ import annotations

import argparse
import json
import os
import sys

from . import contracts, decide

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_AS_OF = "2026-12-01"  # the example data is dated; pin "today" so the demo never goes stale


def render(d: decide.Decision) -> str:
    mark = {"PROMOTE": "PROMOTE", "CANARY": "CANARY ", "BLOCK": "BLOCK  "}[d.decision]
    lines = [
        f"{d.model}  {d.baseline_version} -> {d.candidate_version}",
        f"  decision: {mark}  candidate traffic {d.traffic_percent}%",
    ]
    ev = d.evidence.get("eval")
    if ev:
        o = ev["overall"]
        lines.append(f"  eval overall: {o['baseline']:.1%} -> {o['candidate']:.1%} (n={o['n']})")
        for s in ev["slices"]:
            delta = s["candidate"] - s["baseline"]
            lines.append(f"    {s['name']:<10} {s['baseline']:.1%} -> {s['candidate']:.1%}  "
                         f"{delta:+.1%}  n={s['n']}")
    b = d.evidence.get("budget")
    if b:
        lines.append(f"  serving: p95 {b['p95_ms']:.0f} ms, errors {b['error_rate']:.2%}, "
                     f"${b['cost_per_1k']:.2f} per 1k requests")
    if "drift_psi" in d.evidence:
        psi = ", ".join(f"{k} {v:.3f}" for k, v in d.evidence["drift_psi"].items())
        lines.append(f"  drift PSI: {psi}")
    for r in d.reasons:
        lines.append(f"  x {r}")
    for w in d.warnings:
        lines.append(f"  ! {w}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gate", description="Decide whether a model version ships.")
    p.add_argument("release", nargs="?", help="release directory (see examples/)")
    p.add_argument("--demo", action="store_true", help="run every scenario in examples/")
    p.add_argument("--contract", default=os.path.join(ROOT, "contract.json"))
    p.add_argument("--policy", default=os.path.join(ROOT, "policy.json"))
    p.add_argument("--as-of", help="YYYY-MM-DD used for freshness (default: today)")
    p.add_argument("--record", help="write the JSON decision record here")
    p.add_argument("--tfvars", help="write terraform traffic split (*.auto.tfvars.json) here")
    p.add_argument("--httproute", help="write a kustomize patch for the k8s HTTPRoute weights here")
    p.add_argument("--summary", help="append a markdown report here (e.g. $GITHUB_STEP_SUMMARY)")
    p.add_argument("--json", action="store_true", help="print the record instead of the report")
    a = p.parse_args(argv)

    if a.demo:
        as_of = contracts.parse_as_of(a.as_of or DEMO_AS_OF)
        ex = os.path.join(ROOT, "examples")
        for name in sorted(os.listdir(ex)):
            d = decide.evaluate(os.path.join(ex, name), a.contract, a.policy, as_of)
            print(f"[{name}]")
            print(render(d))
            print()
        return 0

    if not a.release:
        p.error("give a release directory, or --demo")

    d = decide.evaluate(a.release, a.contract, a.policy, contracts.parse_as_of(a.as_of))
    record = decide.to_record(d)
    if a.record:
        with open(a.record, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=2)
    if a.tfvars:
        with open(a.tfvars, "w", encoding="utf-8") as fh:
            json.dump(decide.to_tfvars(d), fh, indent=2)
    if a.httproute:
        with open(a.httproute, "w", encoding="utf-8") as fh:
            json.dump(decide.to_httproute_patch(d), fh, indent=2)
    if a.summary:
        with open(a.summary, "a", encoding="utf-8") as fh:
            fh.write(f"### Release gate: {d.decision}\n\n```\n{render(d)}\n```\n")
    print(json.dumps(record, indent=2) if a.json else render(d))
    return d.exit_code


if __name__ == "__main__":
    sys.exit(main())
