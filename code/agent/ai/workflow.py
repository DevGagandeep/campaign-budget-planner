from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from datetime import date
from pathlib import Path
from typing import Any

from agent.ai.provider import AIError, ChatCompletionsProvider


INTERPRET_SCHEMA = {"type":"object","additionalProperties":False,"properties":{
    "campaign_id":{"type":["string","null"]},"budget_usd":{"type":["number","null"]},
    "decision_deadline":{"type":["string","null"]},"as_of":{"type":["string","null"]},
    "objective":{"type":["string","null"],"enum":["max_confirmed_outcomes","net_value","cost_per_outcome",None]},"success_event":{"type":["string","null"]},
    "outcome_value_usd":{"type":["number","null"]},"incentive_cost_usd":{"type":["number","null"]},
    "secondary_metric":{"type":["string","null"]},"secondary_operator":{"type":["string","null"]},
    "secondary_limit_pct":{"type":["number","null"]},"clarifications":{"type":"array","items":{"type":"string"}},
    "conflicts":{"type":"array","items":{"type":"string"}},"assumptions":{"type":"array","items":{"type":"string"}}},
    "required":["campaign_id","budget_usd","decision_deadline","as_of","objective","success_event","outcome_value_usd","incentive_cost_usd","secondary_metric","secondary_operator","secondary_limit_pct","clarifications","conflicts","assumptions"]}

ANALYSIS_SCHEMA = {"type":"object","additionalProperties":False,"properties":{
    "observed_facts":{"type":"array","items":{"type":"object","additionalProperties":False,"properties":{"statement":{"type":"string"},"evidence_ids":{"type":"array","items":{"type":"string"}}},"required":["statement","evidence_ids"]}},
    "assumptions":{"type":"array","items":{"type":"string"}},
    "data_quality":{"type":"string","enum":["adequate","limited","insufficient"]},
    "risk_flags":{"type":"array","items":{"type":"string"}}},
    "required":["observed_facts","assumptions","data_quality","risk_flags"]}

REVIEW_SCHEMA = {"type":"object","additionalProperties":False,"properties":{
    "summary":{"type":"string"},"risk_level":{"type":"string","enum":["low","medium","high"]},
    "evidence_consistent":{"type":"boolean"},"flags":{"type":"array","items":{"type":"string"}},
    "unsupported_claims":{"type":"array","items":{"type":"string"}},
    "assumptions":{"type":"array","items":{"type":"string"}},
    "referenced_evidence_ids":{"type":"array","items":{"type":"string"}},
    "human_review_required":{"type":"boolean"}},
    "required":["summary","risk_level","evidence_consistent","flags","unsupported_claims","assumptions","referenced_evidence_ids","human_review_required"]}


def interpret_request(text: str, provider: ChatCompletionsProvider | None = None) -> dict[str, Any]:
    text = text.strip()
    if not text:
        raise AIError("Enter a marketing request to interpret.")
    provider = provider or ChatCompletionsProvider.from_env()
    result = provider.complete_json(
        schema_name="marketing_request_interpretation", schema=INTERPRET_SCHEMA,
        system="Extract only facts explicitly stated in the request. Never infer or invent campaign data. The objective must be exactly one of max_confirmed_outcomes, net_value, cost_per_outcome, or null. Map plain language to one of those codes only when the goal is unambiguous; otherwise use null and ask which objective is intended. For optional outcome_value_usd and incentive_cost_usd, return null without asking when objective is not net_value or is unclear. For net_value, clarify value/contribution and incentive cost only if the request does not establish them. Clarify other missing required fields. Report contradictory instructions in conflicts. Keep assumptions empty unless the request explicitly labels one as an assumption. Do not generate a case_id.",
        user=text)
    required = ("campaign_id","budget_usd","decision_deadline","as_of","objective","success_event","secondary_metric","secondary_operator","secondary_limit_pct")
    missing = [key for key in required if result.get(key) is None]
    missing.extend(key for key in ("campaign_id", "objective", "success_event", "secondary_metric") if isinstance(result.get(key), str) and not result[key].strip())
    clarification_text = " ".join(result["clarifications"]).casefold()
    aliases = {"campaign_id": ("campaign_id", "campaign"), "budget_usd": ("budget_usd", "budget"),
               "decision_deadline": ("decision_deadline", "deadline", "target date"), "as_of": ("as_of", "cutoff"),
               "objective": ("objective", "maximize", "maximise", "minimize", "minimise", "goal"),
               "success_event": ("success_event", "success event", "qualify", "measurement window"),
               "secondary_metric": ("secondary_metric", "secondary metric", "guardrail"),
               "secondary_operator": ("secondary_operator", "operator"),
               "secondary_limit_pct": ("secondary_limit_pct", "limit", "threshold")}
    generated = []
    for key in missing:
        if not any(alias in clarification_text for alias in aliases.get(key, (key.casefold(),))):
            if key == "objective":
                generated.append("Which supported objective should the planner use: maximize confirmed outcomes, maximize net value, or minimize cost per outcome?")
            else:
                generated.append(f"Please provide {key}.")
    result["clarifications"] = list(dict.fromkeys(result["clarifications"] + generated))
    if result.get("objective") != "net_value":
        value_terms = ("outcome value", "value of a confirmed", "dollar value", "incentive cost", "incentive_cost_usd", "outcome_value_usd")
        result["clarifications"] = [q for q in result["clarifications"] if not any(term in q.casefold() for term in value_terms)]
    else:
        clarify_text = " ".join(result["clarifications"]).casefold()
        if result.get("outcome_value_usd") is None and not any(term in clarify_text for term in ("outcome value", "dollar value", "contribution")):
            result["clarifications"].append("Please provide the outcome value or signed contribution per qualifying outcome.")
        if result.get("incentive_cost_usd") is None and not any(term in clarify_text for term in ("incentive cost", "incentive_cost_usd")):
            result["clarifications"].append("Please provide the incentive cost per qualifying outcome, or confirm it is zero.")
    if result["secondary_operator"] not in (None, "<=", ">="):
        result["conflicts"].append("secondary_operator must be <= or >=")
    if result["budget_usd"] is not None and result["budget_usd"] < 0:
        result["conflicts"].append("budget_usd cannot be negative")
    if result["objective"] not in (None, "max_confirmed_outcomes", "net_value", "cost_per_outcome"):
        result["conflicts"].append("objective must match a supported deterministic planner objective")
    if result["secondary_limit_pct"] is not None and not 0 <= result["secondary_limit_pct"] <= 100:
        result["conflicts"].append("secondary_limit_pct must be between 0 and 100")
    parsed_dates = {}
    for field in ("as_of", "decision_deadline"):
        if result[field] is not None:
            try:
                parsed_dates[field] = date.fromisoformat(result[field])
            except (TypeError, ValueError):
                result["conflicts"].append(f"{field} must use YYYY-MM-DD format")
    if parsed_dates.get("as_of") and parsed_dates.get("decision_deadline") and parsed_dates["decision_deadline"] < parsed_dates["as_of"]:
        result["conflicts"].append("decision_deadline cannot precede as_of")
    if result["objective"] == "net_value" and result["outcome_value_usd"] is None:
        result["clarifications"].append("Please provide outcome_value_usd or signed contribution terms for each eligible product.")
    _validate_campaign_references(result, Path(__file__).resolve().parents[3] / "dataset")
    result["conflicts"] = list(dict.fromkeys(result["conflicts"]))
    result["clarifications"] = list(dict.fromkeys(result["clarifications"]))
    result["ready"] = not result["clarifications"] and not result["conflicts"]
    return result


def _validate_campaign_references(result: dict[str, Any], dataset: Path) -> None:
    """Check interpreted campaign/event/guardrail IDs against the actual planner input catalog."""
    request_file = dataset / "marketing_requests.csv"
    if not request_file.is_file():
        result["conflicts"].append("Planner request dataset is unavailable for reference validation")
        return
    with request_file.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    campaign = result.get("campaign_id")
    campaign_rows = [row for row in rows if row.get("campaign_id", "").casefold() == str(campaign or "").casefold()]
    if not campaign_rows:
        if campaign:
            result["conflicts"].append(f"campaign_id '{campaign}' is not present in the planner dataset")
        return
    result["campaign_id"] = campaign_rows[0]["campaign_id"]
    for field, column, label in (("success_event", "success_event", "success_event"), ("secondary_metric", "secondary_metric", "secondary_metric")):
        value = result.get(field)
        if not value:
            continue
        supported = sorted({row[column] for row in campaign_rows if row.get(column)})
        match = next((item for item in supported if item.casefold() == str(value).strip().casefold()), None)
        if match:
            result[field] = match
        else:
            choices = ", ".join(supported) or "none"
            result["conflicts"].append(f"{label} '{value}' is not configured for campaign {result['campaign_id']}")
            result["clarifications"].append(f"Choose a {label} supported for {result['campaign_id']}: {choices}.")


def analyze_campaign(request: dict[str, Any], plan: dict[str, Any], provider: ChatCompletionsProvider | None = None) -> dict[str, Any]:
    provider = provider or ChatCompletionsProvider.from_env()
    evidence = plan.get("evidence", [])
    facts = {
        "request": {key: request.get(key) for key in ("case_id","campaign_id","question","as_of","budget_usd","objective","success_event","secondary_metric","secondary_operator","secondary_limit_pct")},
        "metrics": plan.get("metrics", []), "allocations": plan.get("allocations", []),
        "unallocated": plan.get("unallocated"), "deterministic_needs_review": plan.get("needs_review"),
        "deterministic_review_reasons": plan.get("review_reasons", []), "evidence_references": evidence,
        "deterministic_rationale": plan.get("rationale", ""),
    }
    analysis = provider.complete_json(
        schema_name="campaign_evidence_analysis", schema=ANALYSIS_SCHEMA,
        system="Analyze the campaign recommendation using only the supplied request, metrics and evidence references. Every observed fact must cite one or more exact IDs from evidence_references. Separate observations from assumptions. Flag missing, pending, partial or unusual data; do not infer causation from observational comparisons. Never change or recalculate allocations.",
        user=json.dumps(facts, ensure_ascii=False, separators=(",", ":")))
    known_ids = {item.get("source_id") for item in evidence}
    invalid = sorted({source for fact in analysis["observed_facts"] for source in fact["evidence_ids"] if source not in known_ids})
    analysis["unsupported_evidence_ids"] = invalid
    analysis["evidence_consistent"] = not invalid
    if invalid:
        analysis["risk_flags"].append("AI analysis cited evidence IDs absent from the deterministic evidence list")
    return analysis


def analyze_and_review(request: dict[str, Any], plan: dict[str, Any], provider: ChatCompletionsProvider | None = None) -> dict[str, Any]:
    provider = provider or ChatCompletionsProvider.from_env()
    analysis = analyze_campaign(request, plan, provider)
    evidence = plan.get("evidence", [])
    known_ids = {item.get("source_id") for item in evidence}
    facts = {
        "request": {key: request.get(key) for key in ("case_id","campaign_id","question","as_of","budget_usd","objective","success_event","secondary_metric","secondary_operator","secondary_limit_pct")},
        "metrics": plan.get("metrics", []), "allocations": plan.get("allocations", []),
        "unallocated": plan.get("unallocated"), "deterministic_needs_review": plan.get("needs_review"),
        "deterministic_review_reasons": plan.get("review_reasons", []), "evidence_references": evidence,
        "deterministic_rationale": plan.get("rationale", ""), "ai_analysis": analysis,
    }
    review = provider.complete_json(
        schema_name="campaign_plan_review", schema=REVIEW_SCHEMA,
        system="You are an advisory campaign decision reviewer. Treat supplied request, metrics, cited evidence and AI analysis as context, not unquestioned truth. Distinguish observed facts from assumptions. Check whether each allocation and rationale is supported, and whether risks or evidence gaps need a human. Only return evidence IDs present in evidence_references. Never calculate or change budgets, allocations, constraints or planner results. Do not claim to have inspected source records beyond the supplied evidence.",
        user=json.dumps(facts, ensure_ascii=False, separators=(",", ":")))
    unknown = sorted(set(review["referenced_evidence_ids"]) - known_ids)
    if unknown:
        review["evidence_consistent"] = False
        review["flags"].append("AI reviewer cited evidence IDs absent from the deterministic evidence list")
        review["human_review_required"] = True
    if not analysis["evidence_consistent"]:
        review["evidence_consistent"] = False
        review["flags"].extend(analysis["risk_flags"])
        review["human_review_required"] = True
    review["flags"] = list(dict.fromkeys(review["flags"]))
    review["analysis"] = analysis
    review["case_id"] = request["case_id"]
    review["deterministic_needs_review"] = bool(plan.get("needs_review"))
    review["agreement_with_deterministic_validation"] = (review["human_review_required"] == bool(plan.get("needs_review")))
    review["recommendation_snapshot"] = {key: plan.get(key) for key in ("allocations", "unallocated", "metrics", "evidence", "rationale", "needs_review", "review_reasons")}
    review["reviewed_at"] = datetime.now(timezone.utc).isoformat()
    return review


def review_output(dataset: Path, output: Path, audit_path: Path, provider: ChatCompletionsProvider | None = None, request_rows: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    from agent.core.planner import build_case
    from agent.data.repo import DataRepo
    from agent.output.writer import rationale

    if request_rows is None:
        reqs_path = dataset / "marketing_requests.csv"
        with reqs_path.open(encoding="utf-8-sig", newline="") as f:
            request_rows = list(csv.DictReader(f))
    requests = {row["case_id"]: row for row in request_rows}
    with output.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    repo = DataRepo(dataset)
    reviews: list[dict[str, Any]] = []
    try:
        for row in rows:
            req = requests.get(row["case_id"])
            if not req:
                continue
            plan = build_case(repo, req)
            plan["rationale"] = rationale(req, plan)
            try:
                reviews.append(analyze_and_review(req, plan, provider))
            except AIError as error:
                reviews.append({"case_id": row["case_id"], "status": "unavailable", "error": str(error), "deterministic_needs_review": bool(plan["needs_review"])})
    finally:
        repo.close()
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    with audit_path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.writelines(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in reviews)
    return reviews


def read_reviews(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            result[item["case_id"]] = item
    return result


def record_approval(path: Path, case_id: str, status: str, note: str, recommendation: dict[str, Any] | None = None, ai_review: dict[str, Any] | None = None) -> dict[str, Any]:
    if status not in {"approved", "rejected"}:
        raise ValueError("status must be approved or rejected")
    record = {"case_id": case_id, "status": status, "note": note.strip(), "recorded_at": datetime.now(timezone.utc).isoformat(), "recommendation_snapshot": recommendation, "ai_review_snapshot": ai_review}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    return record


def read_approvals(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            item = json.loads(line)
            result[item["case_id"]] = item
    return result

