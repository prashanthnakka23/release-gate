import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gate import budget, contracts, decide, evals  # noqa: E402

AS_OF = date(2026, 12, 1)
CONTRACT = os.path.join(ROOT, "contract.json")
POLICY = os.path.join(ROOT, "policy.json")


def run(name):
    return decide.evaluate(os.path.join(ROOT, "examples", name), CONTRACT, POLICY, AS_OF)


class Scenarios(unittest.TestCase):
    def test_clean_promote(self):
        d = run("01-clean-promote")
        self.assertEqual(d.decision, "PROMOTE")
        self.assertEqual(d.traffic_percent, 100)
        self.assertEqual(d.exit_code, 0)

    def test_slice_regression_blocks_even_though_overall_improved(self):
        d = run("02-slice-regression")
        overall = d.evidence["eval"]["overall"]
        self.assertGreater(overall["candidate"], overall["baseline"])
        self.assertEqual(d.decision, "BLOCK")
        self.assertTrue(any("slice 'hi'" in r for r in d.reasons))

    def test_moderate_drift_goes_to_canary(self):
        d = run("03-drift-canary")
        self.assertEqual(d.decision, "CANARY")
        self.assertEqual(d.traffic_percent, 10)
        self.assertEqual(d.exit_code, 10)

    def test_broken_contract_stops_before_eval(self):
        d = run("04-broken-contract")
        self.assertEqual(d.decision, "BLOCK")
        self.assertNotIn("eval", d.evidence)
        self.assertTrue(any("freshness" in r for r in d.reasons))
        self.assertTrue(any("nulls:label" in r for r in d.reasons))

    def test_best_model_still_blocked_on_cost(self):
        d = run("05-over-budget")
        self.assertEqual(d.decision, "BLOCK")
        self.assertTrue(any("cost" in r for r in d.reasons))
        self.assertTrue(any("p95" in r for r in d.reasons))

    def test_lineage_hashes_every_input(self):
        d = run("01-clean-promote")
        for k in ("baseline_snapshot", "candidate_snapshot", "eval", "replay", "contract", "policy"):
            self.assertEqual(len(d.lineage[k]), 64)


class Contracts(unittest.TestCase):
    CONTRACT = {
        "min_rows": 2,
        "columns": {"a": {"type": "int"}, "b": {"type": "str", "allowed": ["x", "y"]}},
        "freshness": {"column": "d", "max_age_days": 5},
    }

    def test_type_domain_and_missing_column(self):
        rows = [{"a": "1", "b": "x", "d": "2026-11-30"}, {"a": "oops", "b": "z", "d": "2026-11-30"}]
        res = contracts.check_contract(rows, self.CONTRACT, AS_OF)
        checks = {f.check for f in res.findings if f.severity == "fail"}
        self.assertEqual(checks, {"type:a", "domain:b"})

    def test_stale_data_fails(self):
        rows = [{"a": "1", "b": "x", "d": "2026-11-01"}] * 2
        res = contracts.check_contract(rows, self.CONTRACT, AS_OF)
        self.assertTrue(res.failed)

    def test_identical_distributions_have_zero_psi(self):
        rows = [{"c": k, "n": str(i)} for i, k in enumerate("aabbbc" * 50)]
        psi = contracts.drift(rows, rows, {"c": "categorical", "n": "numeric"})
        self.assertEqual(psi, {"c": 0.0, "n": 0.0})


class Evals(unittest.TestCase):
    POLICY = {"max_overall_drop": 0.0, "max_slice_drop": 0.03, "min_slice_examples": 20, "alpha": 0.05}

    def rows(self, slice_name, worse, better, same):
        out = [{"s": slice_name, "baseline_correct": "1", "candidate_correct": "0"}] * worse
        out += [{"s": slice_name, "baseline_correct": "0", "candidate_correct": "1"}] * better
        out += [{"s": slice_name, "baseline_correct": "1", "candidate_correct": "1"}] * same
        return out

    def test_small_slice_cannot_block(self):
        rows = self.rows("big", 0, 10, 200) + self.rows("tiny", 5, 0, 5)
        overall, slices = evals.score(rows, "s")
        self.assertEqual(evals.regressions(overall, slices, self.POLICY), [])

    def test_noisy_drop_is_not_significant(self):
        # 6 worse vs 3 better on a 100 example slice: a 3% drop that a coin could produce
        rows = self.rows("a", 6, 3, 91) + self.rows("b", 0, 10, 200)
        overall, slices = evals.score(rows, "s")
        self.assertEqual(evals.regressions(overall, slices, self.POLICY), [])

    def test_real_drop_blocks(self):
        rows = self.rows("a", 15, 1, 84) + self.rows("b", 0, 30, 200)
        overall, slices = evals.score(rows, "s")
        reasons = evals.regressions(overall, slices, self.POLICY)
        self.assertEqual(len(reasons), 1)
        self.assertIn("slice 'a'", reasons[0])


class Budget(unittest.TestCase):
    def test_cost_and_errors(self):
        rows = [{"status": "200", "latency_ms": "100", "input_tokens": "1000000", "output_tokens": "0"},
                {"status": "503", "latency_ms": "0", "input_tokens": "0", "output_tokens": "0"}]
        b = budget.measure(rows, {"input_per_million": 2.0, "output_per_million": 0})
        self.assertEqual(b.error_rate, 0.5)
        self.assertEqual(b.cost_per_1k, 2000.0)


class Cli(unittest.TestCase):
    def test_exit_codes_and_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tf = os.path.join(tmp, "traffic.auto.tfvars.json")
            route = os.path.join(tmp, "route.json")
            p = subprocess.run(
                [sys.executable, os.path.join(ROOT, "gate.py"), os.path.join(ROOT, "examples", "03-drift-canary"),
                 "--as-of", "2026-12-01", "--tfvars", tf, "--httproute", route],
                capture_output=True, text=True)
            self.assertEqual(p.returncode, 10, p.stderr)
            with open(tf) as fh:
                self.assertEqual(json.load(fh)["candidate_traffic_percent"], 10)
            with open(route) as fh:
                weights = [b["weight"] for b in json.load(fh)["spec"]["rules"][0]["backendRefs"]]
            self.assertEqual(weights, [90, 10])


if __name__ == "__main__":
    unittest.main()
