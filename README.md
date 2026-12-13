# Campaign Budget Planner

A deterministic Python agent that turns campaign requests and historical performance data into budget allocations with supporting metrics, evidence references, and a concise rationale.

> **Hackathon project:** Built during the HackerRank Orchestrate December 2026 hackathon challenge. The supplied challenge dataset is not included in this repository.

## What it does

- Reads campaign requests, briefs, ad metadata, delivery and outcome reports, guardrails, spending limits, A/B tests, and video segment metrics.
- Applies request cutoffs, eligibility rules, budget ceilings, guardrails, and indivisible block calculations.
- Writes one plan per request to a CSV, with citations to the source records.
- Includes an independent consistency evaluator and focused regression tests.

Plan generation and budget allocation are deterministic and do not call an LLM. The optional natural-language interpreter uses a configured OpenAI-compatible API and never creates allocations. In its original challenge run, the evaluator marked 430 of 500 plans as consistent with implemented checks and flagged 70 for further review, mainly for creative, comparison, and related free-text analysis. Passing those checks does not establish optimality.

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

The interface was designed in Google Stitch and implemented in `ui/`. It includes a natural-language request interpreter that presents extracted details and missing or unsupported fields as a readable summary. Interpretation is advisory and does not create or change a budget plan.

To run the connected planner, place authorized challenge inputs in `dataset/`, then run:

```powershell
python code/main.py
python code/server.py
```

Open <http://127.0.0.1:8000/ui/>. For the AI interpreter, copy `.env.example` to `.env` and set `AI_MODEL` and `AI_API_KEY`; Ollama can be used locally without an API key. Never commit `.env`. The supplied challenge dataset is not in this public repository, so campaign/event/guardrail references cannot be verified until authorized data is added.

Approval controls record review decisions locally and do not change campaign budgets. The server binds to loopback by default.


## Project structure

- `code/agent/` ? planner, policy parsing, data access, output generation
- `code/evaluation/` ? independent output checks
- `code/tests/` ? regression tests, which require the supplied dataset

## Limitations

Creative assets are not fully inspected by the deterministic pipeline. Some creative and test requests need human review, and the evaluator checks consistency rather than comparing against an answer key. Treat plans as decision support and review them before acting on a campaign budget.
