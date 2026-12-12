from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from agent.data.repo import compact

HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json", "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def rationale(req: dict[str, str], plan: dict[str, Any]) -> str:
    funded = plan["allocations"]
    if funded:
        placements = ", ".join(f"{a['ad_variant_id']} in {a['scope']['scope_id']} at ${a['allocation_usd']}" for a in funded)
        first = f"Fund {placements} based on confirmed qualifying outcomes and a passing secondary limit."
    else:
        first = "No placement is funded because the visible evidence does not establish an eligible, guardrail-passing option."
    if plan["unallocated"]:
        second = f"${plan['unallocated']} remains unallocated because eligible evidence or applicable capacity does not support more spend."
    else:
        second = "The full budget is allocated within the recorded limits."
    if plan.get("needs_review"):
        areas = ", ".join(plan.get("review_reasons", []))
        third = "; ".join(plan.get("decision_notes", []) + [f"Manual review is required for {areas}; this deterministic baseline does not resolve those instructions"])+"."
    else:
        third = "; ".join(plan.get("decision_notes", [])+["No unresolved request-specific policy was detected by the local parser"])+"."
    return f"{first} {second} This plan assumes observed efficiency holds at the new spend. {third} Settled outcome or guardrail evidence, an effective clearance, or newly approved creative could change the plan."


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=HEADER, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({
                "case_id": row["case_id"],
                "allocations_json": compact(row["allocations"]),
                "unallocated_budget_usd": row["unallocated"],
                "decision_metrics_json": compact(row["metrics"]),
                "creative_recommendations_json": compact(row.get("creative_recommendations", [])),
                "comparisons_json": compact(row.get("comparisons", [])),
                "evidence_refs_json": compact(row["evidence"]),
                "rationale": row["rationale"],
            })
