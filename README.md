# Campaign Budget Planner

A deterministic Python agent that turns campaign requests and historical performance data into budget allocations with supporting metrics, evidence references, and a concise rationale.

> **Hackathon project:** Built during the HackerRank Orchestrate December 2026 hackathon challenge. The supplied challenge dataset is not included in this repository.

## What it does

- Reads campaign requests, briefs, ad metadata, delivery and outcome reports, guardrails, spending limits, A/B tests, and video segment metrics.
- Applies request cutoffs, eligibility rules, budget ceilings, guardrails, and indivisible block calculations.
- Writes one plan per request to a CSV, with citations to the source records.
- Includes an independent consistency evaluator and focused regression tests.

The implementation is deterministic and does not call an LLM or require an API key. In its original challenge run, the evaluator marked 430 of 500 plans as consistent with implemented checks and flagged 70 for further review, mainly for creative, comparison, and related free-text analysis. Passing those checks does not establish optimality.

## Run

Requires Python 3.11 or newer. The implementation uses the Python standard library.

Place the challenge input files in a `dataset/` directory at the repository root. The input data is intentionally excluded; use data you are authorized to access. Then run:

```powershell
python code/main.py
python code/main.py --case case_82
python code/main.py --sample
python code/evaluation/main.py --output output.csv
```

The full run writes `output.csv` at the root and scored traces under `code/traces/`. `--sample` writes sample output separately. See [`code/README.md`](code/README.md) for implementation details.

## UI demo

The interface was designed in Google Stitch and implemented in `ui/`. To connect it to the planner, first generate `output.csv`, then start the local web app:

```powershell
python code/main.py
python code/server.py
```

Open <http://127.0.0.1:8000/ui/>. The dashboard fetches the latest CSV through the local `/api/plans` endpoint. If you open the page directly as a file or the output is missing, it stays in fictional demo mode; you can also import a CSV manually.

Approval controls are demo interactions only; they do not change campaign budgets. Review badges in the UI are inferred from fields in the output CSV. Use the evaluator report for the full audit. The server binds to loopback by default and serves only the UI and planner API.

## Project structure

- `code/agent/` ? planner, policy parsing, data access, output generation
- `code/evaluation/` ? independent output checks
- `code/tests/` ? regression tests, which require the supplied dataset

## Limitations

Creative assets are not fully inspected by the deterministic pipeline. Some creative and test requests need human review, and the evaluator checks consistency rather than comparing against an answer key. Treat plans as decision support and review them before acting on a campaign budget.
