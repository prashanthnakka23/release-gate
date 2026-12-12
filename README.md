# release-gate

Decides whether a model version goes to production, and says no for the right reasons.

```
python gate.py --demo
```

No API key, no services, no install. Standard library only. Python 3.10+.

Built by [Prashanth Nakka](https://www.linkedin.com/in/prashanthnakka). Five years running data platforms and production infrastructure, now pointed at the part of ML that breaks after the notebook.

---

## The problem

Most teams promote a model on one number. The new version scored higher on the eval set, so it ships.

That number is an average. Here is what it hides, using scenario 2 from this repo:

```
ticket-router  v13 -> v15
  eval overall: 83.4% -> 85.1%     <- the number in the Slack thread
    en         86.0% -> 91.0%  +5.0%
    hi         80.9% -> 71.8%  -9.1%  <- every Hindi-speaking customer
    te         78.1% -> 81.9%  +3.7%
```

Overall went up 1.7 points. One language lost nine. If Hindi tickets are 22% of your volume, roughly one in five customers just got a worse product, and the dashboard says you improved.

And accuracy is only one of the ways a release goes wrong. The model can be better and trained on data nobody checked. It can be better and cost twice as much to serve. It can be better on an eval set that no longer looks like production.

Each of those has an owner on a different team. None of them sit in the same review. This puts them in one place and makes the call.

## What it checks, in order

| # | Check | Area | Fails when |
|---|---|---|---|
| 1 | **Data contract** on the training snapshot | DataOps | missing columns, wrong types, nulls over limit, values outside the allowed set, too few rows, data older than the contract allows |
| 2 | **Slice-level eval** against production's model | MLOps / LLMOps | any slice drops more than 3 points, with enough examples, and the drop survives a paired sign test |
| 3 | **Serving budget** from a traffic replay | Cloud / FinOps | p95 latency, error rate, or cost per 1k requests over budget (token pricing, so it works for LLM endpoints) |
| 4 | **Drift** between production's training data and the candidate's | DataOps / MLOps | PSI 0.10 to 0.25 sends it to canary; above 0.25 blocks |

The order is the opinion. If the contract fails, the eval numbers describe a model trained on data nobody vouched for, so the gate stops there and does not show them. Drift is the only check that downgrades instead of blocking: the training data moved, the evals still pass, so prove it on 10% of live traffic before giving it the rest.

## What comes out

```
PROMOTE  -> candidate gets 100% of traffic   exit 0
CANARY   -> candidate gets 10%               exit 10
BLOCK    -> candidate gets 0%                exit 20
```

Exit codes so CI can branch on it. Plus three files, each optional:

- `--record decision.json`: the full decision, every reason, all evidence, and a SHA-256 of every input (both snapshots, eval set, replay, contract, policy). Six months later, "why did v16 ship" has an answer that does not depend on anyone's memory.
- `--tfvars traffic.auto.tfvars.json`: the traffic split, in the shape `deploy/terraform` reads.
- `--httproute route-weights.json`: the same split as a kustomize patch for a Gateway API `HTTPRoute`.

Nobody types a traffic percentage by hand. The gate writes it, IaC applies it.

## The five scenarios

The model in every example is a support-ticket router: an LLM that labels incoming tickets as billing, outage, account, refund or other.

| Scenario | What happened | Decision |
|---|---|---|
| `01-clean-promote` | Small, even gain on every slice | PROMOTE |
| `02-slice-regression` | Overall up 1.7 points, Hindi down 9.1 | BLOCK |
| `03-drift-canary` | Evals pass, training data is much more chat-heavy than production's | CANARY 10% |
| `04-broken-contract` | Labels missing on about 4% of rows, newest data a month old | BLOCK, before evals run |
| `05-over-budget` | Best accuracy of the lot, 3x the output tokens, p95 1.6 s | BLOCK on cost and latency |

Scenario 5 is the one people argue with. The model is better. It also costs $1.84 per thousand requests against a $1.50 budget. Whether that trade is worth it is a business decision, and the gate's job is to make sure someone actually makes it instead of finding out from the invoice. Raise the budget in `policy.json` and it ships.

## Run it on your own release

A release is a directory:

```
my-release/
  release.json            model, baseline_version, candidate_version, slice_column
  baseline_snapshot.csv   data production's model was trained on
  candidate_snapshot.csv  data the candidate was trained on
  eval.csv                example_id, <slice_column>, baseline_correct, candidate_correct
  replay.csv              request_id, status, latency_ms, input_tokens, output_tokens
  policy.override.json    optional, per-release threshold overrides
```

```
python gate.py my-release \
  --record out/decision.json \
  --tfvars deploy/terraform/traffic.auto.tfvars.json \
  --httproute deploy/k8s/overlays/canary/route-weights.json
```

`eval.csv` is paired on purpose: the same examples scored by both models. That is what makes the sign test possible, and it is the cheapest way to stop a noisy small slice from blocking a release. A slice with fewer than 80 examples is reported as too small to judge, never as a pass.

`contract.json` and `policy.json` are the knobs. The contract belongs to whoever owns the data. The policy belongs to whoever owns the service. Keeping them in separate files is deliberate.

## Deploy side

```
deploy/
  terraform/      Cloud Run service, two revisions, traffic split from the gate's tfvars,
                  candidate tagged so it can be smoke-tested at 0%, and a GCS bucket with
                  a retention lock for decision records
  k8s/base/       stable and candidate Deployments, Services, HTTPRoute defaulting to 100/0
  k8s/overlays/   canary overlay that applies the gate's weight patch
```

GCP because that is where I have run the most production. The split itself is cloud-agnostic: anything that takes two weights can take the gate's output.

## CI

- `ci.yml`: unit tests on Python 3.10 and 3.12, the demo, a check that `examples/` regenerates byte-for-byte, `terraform fmt` and `validate`, kustomize render with a weights-sum check, and a Docker build and run.
- `release-gate.yml`: on any pull request that touches `releases/`, gates each changed release directory, writes the report to the job summary, uploads decision records and tfvars as artifacts, and fails the check on BLOCK.

## Running it inside someone else's environment

The gate is one directory of standard-library Python and a short Dockerfile. That is deliberate. In a customer's cluster you often cannot pip install, cannot reach PyPI, and cannot get a new base image approved this quarter. `docker build` or a plain `python3` is usually all you get.

## What this is not

- **Not a model server.** `deploy/` points at an image you bring. There is no `/predict` here.
- **Not an eval harness.** It consumes eval results; it does not produce them. Use whatever scores your model and write `eval.csv`.
- **The example data is synthetic.** `scripts/make_examples.py` generates it from a fixed seed so every scenario is reproducible. The numbers are chosen to show each failure clearly, not measured from a real model.
- **The Terraform is checked by `terraform validate` in CI, not applied** to a live project from this repo.

## Layout

```
gate.py                 entry point
gate/contracts.py       data contract + PSI drift
gate/evals.py           per-slice scoring + paired sign test
gate/budget.py          latency, errors, token cost from a replay
gate/decide.py          ordering, decision, lineage, tfvars and HTTPRoute output
gate/cli.py             report rendering and flags
contract.json           data contract for the training snapshot
policy.json             eval, budget, drift and rollout thresholds
examples/               five release candidates
scripts/                example data generator
tests/                  unit and end-to-end tests
deploy/                 Terraform and Kubernetes
```

## License

MIT
