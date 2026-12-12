from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from checks import Auditor, read_output


def main() -> int:
    here=Path(__file__).resolve().parent
    root=here.parents[1]
    ap=argparse.ArgumentParser(description="Independently audit a campaign-plan CSV")
    ap.add_argument("--dataset",type=Path,default=root/"dataset")
    ap.add_argument("--output",type=Path,default=root/"output.csv")
    ap.add_argument("--report-dir",type=Path,default=here)
    args=ap.parse_args()
    requests=csv.DictReader((args.dataset/"marketing_requests.csv").open(encoding="utf-8-sig",newline=""))
    reqs=list(requests)
    rows=read_output(args.output)
    byid={x["case_id"]:x for x in rows}
    auditor=Auditor(args.dataset)
    results=[]
    try:
        for req in reqs:
            row=byid.get(req["case_id"])
            if row is None:
                verdict,errors="fail",["missing output row"]
            else:
                verdict,errors=auditor.case(req,row)
            q=req["question"].casefold()
            comparisons=json.loads(row.get("comparisons_json","[]")) if row else []
            creatives=json.loads(row.get("creative_recommendations_json","[]")) if row else []
            rationale_text=row.get("rationale","").casefold() if row else ""
            explicit_test=any(token in q for token in ("propose a test","recommend a test","follow-up creative test","follow up test","test slot","a/b test","ab test","opening-shot test","opening shot test","test next","what should happen to the test","recommend a comparison","propose a comparison","test the second variant"))
            missing_test=explicit_test and not any(c.get("status")=="proposed" for c in comparisons) and "follow-up test was not proposed because" not in rationale_text
            creative_intent=any(token in q for token in ("new creative","creative brief","creative recommendation","opening shot","opening-shot","timestamp","video segment","which portion of the video","what should the ad show"))
            missing_creative=creative_intent and not creatives
            missing_completed=any(x in q for x in ("completed comparison","use the comparison","compare the arms")) and not any(c.get("status")=="analyzed" for c in comparisons)
            missing_breakdown="which breakdown" in q and "useful delivery breakdown" not in rationale_text
            missing_benchmark="benchmark" in q and not any(c.get("status")=="benchmark_assessed" for c in comparisons)
            advanced=missing_test or missing_creative or missing_completed or missing_benchmark or missing_breakdown or "manual review is required" in rationale_text
            if verdict=="pass" and advanced:
                verdict="needs_review"
                errors.append("manual review required for test, benchmark, or creative-specific request; deterministic baseline does not produce all requested analysis")
            results.append((req["case_id"],verdict,"; ".join(errors) if errors else "all deterministic checks passed",req))
    finally:
        auditor.close()
    duplicate_ids=len(byid)!=len(rows)
    missing=set(x["case_id"] for x in reqs)-set(byid)
    extra=set(byid)-set(x["case_id"] for x in reqs)
    counts=Counter(r[1] for r in results)
    report=args.report_dir/"evaluation.md";report.parent.mkdir(parents=True,exist_ok=True)
    with report.open("w",encoding="utf-8",newline="\n") as f:
        f.write("# Evaluation\n\n")
        f.write(f"Audited {len(results)} scored cases against raw SQLite data. Verdicts: {dict(counts)}. Duplicate output IDs: {duplicate_ids}; missing IDs: {len(missing)}; extra IDs: {len(extra)}.\n\n")
        f.write("A `pass` means the output is internally consistent with the checks implemented here; the 500 scored cases have no answer key, so this does not prove optimality. `needs_review` marks unsupported or incompletely analyzed creative, comparison, benchmark, and related instructions. This evaluator does not use the agent's metric or allocation code and does not perform an LLM claim judge.\n\n")
        f.write("| Case | Verdict | Reason |\n|---|---|---|\n")
        for cid,v,reason,req in results:
            escaped=reason.replace("|","\\|")
            f.write(f"| {cid} | {v} | {escaped} |\n")
        f.write("\n## Summary by objective\n\n| Objective | Cases | Pass | Needs review | Fail |\n|---|---:|---:|---:|---:|\n")
        groups={}
        for cid,v,reason,req in results: groups.setdefault(req["objective"],Counter())[v]+=1
        for name,c in sorted(groups.items()): f.write(f"| {name} | {sum(c.values())} | {c['pass']} | {c['needs_review']} | {c['fail']} |\n")
        families={
            "shared cap":("shared cap",),"conditional funding":("only if","only when","conditional"),
            "indivisible block":("indivisible","full-budget alternatives","complete block"),
            "signed contribution/incentive":("contribution","incentive"),"approved wording/artwork":("approved wording","artwork","cleared render"),
            "format restriction":("caption-only","caption only","no attached media"),"minimum outcomes":("minimum confirmed","at least"),
            "benchmark":("benchmark","reference extract","peer campaign"),"test/comparison":("a/b","ab test","comparison","test slot","propose a test"),
            "creative/media":("creative","video segment","timestamp","opening shot"),"audited floor":("audited","at least",">="),
        }
        f.write("\n## Request-family counts (overlapping keyword scan)\n\n| Family | Cases |\n|---|---:|\n")
        for name,needles in families.items():
            count=sum(any(n in req["question"].casefold() for n in needles) for _,_,_,req in results)
            f.write(f"| {name} | {count} |\n")
        zero=[]
        for req in reqs:
            if req["case_id"] in byid and not json.loads(byid[req["case_id"]]["allocations_json"]): zero.append(req["case_id"])
        review_ids=[cid for cid,v,_,_ in results if v=="needs_review"]
        f.write("\n## Cases needing attention\n\n")
        f.write(f"Zero-allocation cases ({len(zero)}): {', '.join(zero) if zero else 'none'}.\n\n")
        f.write(f"Needs-review cases ({len(review_ids)}): {', '.join(review_ids) if review_ids else 'none'}.\n")
    (args.report_dir/"usage_report.md").write_text("""# Usage and cost report

This full run used deterministic local processing only. No model provider or model was called; input tokens: 0, output tokens: 0, total tokens: 0, estimated model cost: $0.00. For 500 requests, averages are 0 tokens and $0.00 per request. There are no one-time media or limit-text extraction calls. No API key was read or written. The run is reproducible for unchanged inputs and code.
""",encoding="utf-8",newline="\n")
    print(f"Audited {len(results)} cases: {dict(counts)}; report: {report}")
    return 1 if counts["fail"] or missing or extra or duplicate_ids else 0


if __name__=="__main__":
    raise SystemExit(main())
