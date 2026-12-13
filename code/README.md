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

The standard library is sufficient. `--fresh` and `--offline` keep deterministic local processing. Scored runs write `output.csv` at the repository root and traces under `code/traces/`. Sample runs write `sample_output.generated.csv` to avoid replacing the reference plans.

## Optional AI assistance

The deterministic planner remains the sole source of allocations, arithmetic, and constraint checks. Optional AI request interpretation and campaign analysis/review run as advisory steps. AI output cannot change `output.csv`.

1. Copy `.env.example` to `.env` and set `AI_PROVIDER`, `AI_MODEL`, and `AI_API_KEY`. `AI_BASE_URL` selects the API-compatible endpoint. Supported modes are `openai`, `openai_compatible`, and `ollama`; the latter uses a local OpenAI-compatible Ollama endpoint and needs no key. Provider responses use JSON-schema mode, are validated locally, and retry transient HTTP/network failures.
2. Run `python code/main.py --ai-review` after deterministic plans are generated. It writes per-case analysis and review records to `code/output/ai_reviews.jsonl`; unavailable AI calls are recorded and do not alter the plan CSV. This makes two model calls per case and can incur provider charges. Use `--sample` to limit the run while evaluating integration.
3. Start `python code/server.py` and open <http://127.0.0.1:8000/ui/>. The dashboard can interpret a natural-language request, display stored AI reviews, and persist approve/reject decisions in `code/output/approvals.jsonl`. Interpretation accepts only supported objective codes, checks campaign/event/guardrail identifiers against the campaign's existing request rows, and marks unsupported references for clarification. AI text is not converted into a plan automatically; clarify the request, then use the existing structured planner workflow.

The supplied challenge dataset is intentionally excluded from the public repository. Without an authorized `dataset/marketing_requests.csv`, the interpreter cannot verify campaign, success-event, or guardrail references and will keep the request marked as needing attention.

The AI review file may include every request in `dataset/marketing_requests.csv`, including flagged cases. Summarize coverage and agreement with `python code/evaluation/ai_metrics.py`. The dataset has no gold labels for interpretation accuracy or qualitative AI review quality; those require human judgments. No API credentials were supplied, so no live provider call is claimed.

## Decision logic

Only campaign ads with visible deliveries in an eligible case scope are considered. Outcome and secondary reports use the latest revision visible by `as_of`; observed spend and report counts are pooled per ad and scope. Rates use the requested operator, including `>=`; equality passes. The allocator ranks qualifying outcomes per observed dollar, observes scope and ad ceilings, and applies dated shared caps. For indivisible requests, it projects whole outcomes with decimal floor arithmetic and funds at most one complete reservation. Net-value blocks subtract the specified incentive before comparing the projected contribution with block price.

Visible completed-test arms, conservative assignment/scope interpretation, requested benchmark checks, simple proposed-test cost checks, and video-segment opening suggestions are implemented. Full visual/audio creative cataloging, detailed creative briefs, test-quote alternatives and missing test start/timing facts still need review. The evaluator does not use an LLM claim judge. Treat these results as a deterministic starting point, not proof of optimality. No answer key exists for the scored cases.

## Evaluator and reproducibility

`evaluation/checks.py` queries the SQLite sources independently of the planner to recompute pooled metrics, verify citations and check budget, scope and ad limits. `evaluation/main.py` writes one verdict per scored case to `evaluation/evaluation.md`. The current audit checks consistency with the data; it does not prove optimality. AI review runs are separate from scored CSV output and should be reported separately from the deterministic usage report.

## Limitations to resolve before submission

- Add typed parsing and conservative handling for the remaining approval, capacity, format, artwork, finance and conditional rules in free text.
- Expand causal-validity and contamination checks for completed A/B comparisons, test-quote alternatives and missing timing, visual/audio creative inspection, and requested calculations.
- Add mutation checks for all required evaluator failure modes and review every `needs_review` result.
- Re-run the full audit after each correction. A passing deterministic check only means the output is internally consistent with the implemented rules.

