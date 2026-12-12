# Campaign budget agent

This package reads the supplied CSV, briefs and SQLite files and writes one plan per request. The current implementation is deterministic and makes no model calls, so it runs without an API key and reports zero model cost. It has a read-only SQLite repository, cutoff-aware report pooling, guardrail checks, effective ad/scope limits, shared-cap parsing, complete-block projections, compact CSV output, per-case JSONL traces and an independent evaluator.

## Run

From the repository root with Python 3.11 or newer:

```powershell
python code/main.py
python code/main.py --fresh
python code/main.py --offline
python code/main.py --dataset .\dataset --case case_82
python code/main.py --sample
python code/evaluation/main.py --output output.csv
python -m pytest code/tests -q
```

The standard library is sufficient. `--fresh` and `--offline` are accepted for command compatibility; since no LLM is configured, both use the same local code path. Scored runs write `output.csv` at the repository root and traces under `code/traces/`. Sample runs write `sample_output.generated.csv` to avoid replacing the reference plans.

## Decision logic

Only campaign ads with visible deliveries in an eligible case scope are considered. Outcome and secondary reports use the latest revision visible by `as_of`; observed spend and report counts are pooled per ad and scope. Rates use the requested operator, including `>=`; equality passes. The allocator ranks qualifying outcomes per observed dollar, observes scope and ad ceilings, and applies dated shared caps. For indivisible requests, it projects whole outcomes with decimal floor arithmetic and funds at most one complete reservation. Net-value blocks subtract the specified incentive before comparing the projected contribution with block price.

Visible completed-test arms, conservative assignment/scope interpretation, requested benchmark checks, simple proposed-test cost checks, and video-segment opening suggestions are implemented. Full visual/audio creative cataloging, detailed creative briefs, test-quote alternatives and missing test start/timing facts still need review. The evaluator does not use an LLM claim judge. Treat these results as a deterministic starting point, not proof of optimality. No answer key exists for the scored cases.

## Evaluator and reproducibility

`evaluation/checks.py` queries the SQLite sources independently of the planner to recompute pooled metrics, verify citations and check budget, scope and ad limits. `evaluation/main.py` writes one verdict per scored case to `evaluation/evaluation.md`. The current audit checks consistency with the data; it does not prove optimality and it does not judge free-text claims with a model. The usage report covers the exact full run that generated `output.csv`: zero model calls, zero tokens and $0 estimated API cost. Identical inputs and code produce identical plans.

## Limitations to resolve before submission

- Add typed parsing and conservative handling for the remaining approval, capacity, format, artwork, finance and conditional rules in free text.
- Expand causal-validity and contamination checks for completed A/B comparisons, test-quote alternatives and missing timing, visual/audio creative inspection, and requested calculations.
- Add mutation checks for all required evaluator failure modes and review every `needs_review` result.
- Re-run the full audit after each correction. A passing deterministic check only means the output is internally consistent with the implemented rules.

## UI preview

Open `ui/index.html` from the repository root for the static dashboard. It starts with fictional demo rows and can import a planner `output.csv`. Its approval actions are local UI feedback and do not write budgets.

## Run the connected UI

With the authorized challenge dataset in the repository `dataset/` folder, run `python code/main.py` to generate `output.csv`, then start `python code/server.py` and open <http://127.0.0.1:8000/ui/>. The UI reads the latest output from the local `/api/plans` endpoint.
