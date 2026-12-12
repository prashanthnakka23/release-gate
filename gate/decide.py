"""Turn the three checks into one decision and an audit record.

Order matters. A broken data contract means the eval numbers describe a model
trained on data nobody vouched for, so contract failures stop the run before
anything else is trusted. Then eval regressions, then serving budget, then
drift, which is the only finding that downgrades to a canary instead of
blocking outright.

Decisions:
    PROMOTE  -> candidate takes 100% of traffic        (exit 0)
    CANARY   -> candidate takes policy.canary_percent  (exit 10)
    BLOCK    -> candidate takes 0%                     (exit 20)
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone

from . import budget, contracts, evals

EXIT = {"PROMOTE": 0, "CANARY": 10, "BLOCK": 20}


@dataclass
class Decision:
    model: str
    candidate_version: str
    baseline_version: str
    decision: str
    traffic_percent: int
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    lineage: dict = field(default_factory=dict)
    decided_at: str = ""

    @property
    def exit_code(self) -> int:
        return EXIT[self.decision]


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def evaluate(release_dir: str, contract_path: str, policy_path: str, as_of: date) -> Decision:
    rel = _load_json(os.path.join(release_dir, "release.json"))
    contract = _load_json(contract_path)
    policy = _load_json(policy_path)
    policy_override = os.path.join(release_dir, "policy.override.json")
    if os.path.exists(policy_override):
        for section, values in _load_json(policy_override).items():
            policy.setdefault(section, {}).update(values)

    paths = {k: os.path.join(release_dir, f) for k, f in {
        "baseline_snapshot": "baseline_snapshot.csv",
        "candidate_snapshot": "candidate_snapshot.csv",
        "eval": "eval.csv",
        "replay": "replay.csv",
    }.items()}

    d = Decision(
        model=rel["model"],
        candidate_version=rel["candidate_version"],
        baseline_version=rel["baseline_version"],
        decision="PROMOTE",
        traffic_percent=100,
        decided_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    d.lineage = {k: _sha256(p) for k, p in paths.items()}
    d.lineage["contract"] = _sha256(contract_path)
    d.lineage["policy"] = _sha256(policy_path)

    # 1. data contract on the candidate's training snapshot
    cand_rows = contracts.load_csv(paths["candidate_snapshot"])
    cres = contracts.check_contract(cand_rows, contract, as_of)
    d.evidence["contract"] = [asdict(f) for f in cres.findings]
    if cres.failed:
        d.reasons += [f"data contract: {f.check}: {f.detail}" for f in cres.findings if f.severity == "fail"]
        return _block(d)

    # 2. eval, slice by slice
    overall, slices = evals.score(contracts.load_csv(paths["eval"]), rel["slice_column"])
    d.evidence["eval"] = {
        "overall": asdict(overall),
        "slices": [asdict(s) for s in slices],
    }
    d.reasons += [f"eval: {r}" for r in evals.regressions(overall, slices, policy["eval"])]
    small = [s.name for s in slices if s.n < policy["eval"]["min_slice_examples"]]
    if small:
        d.warnings.append(
            f"eval: slices too small to judge ({', '.join(small)}); "
            f"add examples before trusting them")

    # 3. serving budget
    b = budget.measure(contracts.load_csv(paths["replay"]), policy["pricing"])
    d.evidence["budget"] = asdict(b)
    d.reasons += [f"budget: {r}" for r in budget.breaches(b, policy["budget"])]

    if d.reasons:
        return _block(d)

    # 4. drift between production's snapshot and the candidate's
    psi = contracts.drift(contracts.load_csv(paths["baseline_snapshot"]), cand_rows,
                          contract.get("drift_columns", {}))
    d.evidence["drift_psi"] = psi
    dp = policy["drift"]
    hard = {k: v for k, v in psi.items() if v >= dp["block_psi"]}
    soft = {k: v for k, v in psi.items() if dp["canary_psi"] <= v < dp["block_psi"]}
    if hard:
        d.reasons += [f"drift: '{k}' PSI {v:.3f} (block at {dp['block_psi']})" for k, v in hard.items()]
        return _block(d)
    if soft:
        d.decision = "CANARY"
        d.traffic_percent = policy["rollout"]["canary_percent"]
        d.warnings += [
            f"drift: '{k}' PSI {v:.3f}; training data moved, so prove it on live traffic first"
            for k, v in soft.items()]
    return d


def _block(d: Decision) -> Decision:
    d.decision = "BLOCK"
    d.traffic_percent = 0
    return d


def to_record(d: Decision) -> dict:
    rec = asdict(d)
    rec["exit_code"] = d.exit_code
    return rec


def to_httproute_patch(d: Decision, route: str = "ticket-router") -> dict:
    """Kustomize strategic patch for the Gateway API HTTPRoute in deploy/k8s."""
    return {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {"name": route},
        "spec": {"rules": [{"backendRefs": [
            {"name": f"{route}-stable", "port": 80, "weight": 100 - d.traffic_percent},
            {"name": f"{route}-candidate", "port": 80, "weight": d.traffic_percent},
        ]}]},
    }


def to_tfvars(d: Decision) -> dict:
    """What Terraform needs to apply the decision. Nothing else."""
    return {
        "model_name": d.model,
        "candidate_version": d.candidate_version,
        "baseline_version": d.baseline_version,
        "candidate_traffic_percent": d.traffic_percent,
    }
