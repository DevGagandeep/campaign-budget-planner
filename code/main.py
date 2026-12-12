from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agent.core.planner import build_case
from agent.data.repo import DataRepo
from agent.output.writer import rationale, write_csv


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic campaign budget plans")
    parser.add_argument("--dataset", type=Path, default=Path(__file__).resolve().parents[1] / "dataset")
    parser.add_argument("--case", help="Generate only this case")
    parser.add_argument("--sample", action="store_true", help="Run the 37 sample cases")
    parser.add_argument("--offline", action="store_true", help="Use deterministic local processing only")
    parser.add_argument("--fresh", action="store_true", help="Ignore model caches (no model calls are made in this baseline)")
    parser.add_argument("--output", type=Path, help="Output CSV path; defaults to dataset parent/output.csv")
    args = parser.parse_args()
    dataset = args.dataset.resolve()
    requests = DataRepo(dataset).requests(sample=args.sample)
    if args.case:
        requests = [r for r in requests if r["case_id"] == args.case]
        if not requests:
            print(f"No matching case in selected input: {args.case}", file=sys.stderr)
            return 2
    repo = DataRepo(dataset)
    plans = []
    traces = []
    try:
        for req in requests:
            plan = build_case(repo, req)
            plan["rationale"] = rationale(req, plan)
            plans.append(plan)
            tool_calls=["get_brief", "get_scopes", "get_performance", "get_limit", "get_comparisons"]
            if plan.get("creative_recommendations"):tool_calls.append("get_video_segments")
            traces.append(json.dumps({"case_id": req["case_id"], "spec": req, "tool_calls": tool_calls, "ledger": plan["evidence"], "review_reasons": plan["review_reasons"], "verdict": "needs_review" if plan["needs_review"] else "computed"}, ensure_ascii=False, separators=(",", ":")))
    finally:
        repo.close()
    default_output = dataset.parent / ("sample_output.generated.csv" if args.sample else "output.csv")
    output = args.output.resolve() if args.output else default_output
    write_csv(output, plans)
    trace_dir = Path(__file__).resolve().parent / "traces"
    trace_dir.mkdir(exist_ok=True)
    trace_path = trace_dir / ("sample.jsonl" if args.sample else "scored.jsonl")
    trace_path.write_text("\n".join(traces) + ("\n" if traces else ""), encoding="utf-8", newline="\n")
    print(f"Wrote {len(plans)} plans to {output}")
    print(f"Wrote traces to {trace_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
