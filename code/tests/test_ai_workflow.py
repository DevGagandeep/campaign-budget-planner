from __future__ import annotations

import copy
import sys
import tempfile
import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "code"))

from agent.ai.provider import AIError, ChatCompletionsProvider, validate_schema
from agent.ai.workflow import ANALYSIS_SCHEMA, REVIEW_SCHEMA, _validate_campaign_references, analyze_and_review, interpret_request, read_approvals, record_approval


class FakeProvider:
    def complete_json(self, *, system, user, schema_name, schema):
        if schema_name == "marketing_request_interpretation":
            return {"campaign_id": "campaign_01", "budget_usd": None, "decision_deadline": None, "as_of": None,
                    "objective": None, "success_event": None, "outcome_value_usd": None, "incentive_cost_usd": None,
                    "secondary_metric": None, "secondary_operator": None, "secondary_limit_pct": None,
                    "clarifications": ["What is the campaign_id?", "Which budget_usd is intended?", "What is the dollar value of a confirmed active user?", "What is the incentive cost in USD, if any?"], "conflicts": [], "assumptions": []}
        if schema_name == "campaign_evidence_analysis":
            return {"observed_facts": [{"statement": "One cited data point", "evidence_ids": ["report-1"]}],
                    "assumptions": ["Observed efficiency may not persist"], "data_quality": "limited", "risk_flags": []}
        return {"summary": "Human review is appropriate.", "risk_level": "medium", "evidence_consistent": True,
                "flags": ["limited sample"], "unsupported_claims": [], "assumptions": [],
                "referenced_evidence_ids": ["report-1"], "human_review_required": True}


def test_interpretation_never_fills_missing_request_fields():
    result = interpret_request("Promote campaign_01", FakeProvider())
    assert result["campaign_id"] == "campaign_01"
    assert result["budget_usd"] is None
    assert result["ready"] is False
    assert any("budget_usd" in x for x in result["clarifications"])
    assert "Please provide campaign_id." not in result["clarifications"]
    assert "Please provide budget_usd." not in result["clarifications"]
    assert any("supported objective" in x for x in result["clarifications"])
    assert not any("incentive cost" in x.lower() or "dollar value" in x.lower() for x in result["clarifications"])
    assert not result["conflicts"]


def test_net_value_interpretation_requests_value_and_incentive_when_missing():
    class NetValueProvider(FakeProvider):
        def complete_json(self, **kwargs):
            result = super().complete_json(**kwargs)
            if kwargs["schema_name"] == "marketing_request_interpretation":
                result["objective"] = "net_value"
                result["clarifications"] = []
            return result
    result = interpret_request("maximize net value", NetValueProvider())
    assert any("outcome value" in x.lower() for x in result["clarifications"])
    assert any("incentive cost" in x.lower() for x in result["clarifications"])


def test_interpreter_rejects_campaign_metrics_missing_from_planner_dataset():
    with tempfile.TemporaryDirectory() as folder:
        dataset = Path(folder)
        (dataset / "marketing_requests.csv").write_text(
            "case_id,campaign_id,success_event,secondary_metric\n"
            "case_1,campaign_01,confirmed_eligible_kit_request,kit_eligibility_rejection_rate\n",
            encoding="utf-8")
        result = {"campaign_id":"campaign_01", "success_event":"active user session", "secondary_metric":"unsubscribe rate",
                  "clarifications":[], "conflicts":[]}
        _validate_campaign_references(result, dataset)
        assert result["campaign_id"] == "campaign_01"
        assert len(result["conflicts"]) == 2
        assert any("confirmed_eligible_kit_request" in item for item in result["clarifications"])
        assert any("kit_eligibility_rejection_rate" in item for item in result["clarifications"])


def test_analysis_and_review_are_advisory_and_leave_plan_untouched():
    plan = {"allocations": [{"ad_variant_id": "ad_1", "allocation_usd": 50}], "unallocated": 5,
            "needs_review": False, "review_reasons": [], "metrics": [], "evidence": [{"source_id": "report-1", "detail": "confirmed outcome"}]}
    before = copy.deepcopy(plan)
    result = analyze_and_review({"case_id": "case_1", "campaign_id": "campaign_1"}, plan, FakeProvider())
    assert plan == before
    assert result["case_id"] == "case_1"
    assert result["agreement_with_deterministic_validation"] is False
    assert result["analysis"]["observed_facts"][0]["evidence_ids"] == ["report-1"]
    assert result["recommendation_snapshot"]["allocations"] == before["allocations"]


def test_schema_validator_rejects_missing_fields_and_invalid_nullable_types():
    try:
        validate_schema({"campaign_id": 3}, {"type": "object", "properties": {"campaign_id": {"type": ["string", "null"]}}, "required": ["campaign_id"], "additionalProperties": False})
    except AIError:
        pass
    else:
        raise AssertionError("Invalid provider JSON must be rejected")
    try:
        validate_schema(float("nan"), {"type": "number"})
    except AIError:
        pass
    else:
        raise AssertionError("Non-finite provider numbers must be rejected")
    objective = {"type": ["string", "null"], "enum": ["max_confirmed_outcomes", "net_value", "cost_per_outcome", None]}
    validate_schema("net_value", objective)
    try:
        validate_schema("Increase the number of active users", objective)
    except AIError:
        pass
    else:
        raise AssertionError("Objective must be a supported code or null")


def test_network_failure_retries_without_echoing_api_key():
    provider = ChatCompletionsProvider(base_url="https://example.invalid/v1", model="test", api_key="secret-value", retries=1)
    with patch("agent.ai.provider.urlopen", side_effect=URLError("secret-value")) as call:
        try:
            provider.complete_json(system="s", user="u", schema_name="x", schema={"type": "object"})
        except AIError as error:
            assert "secret-value" not in str(error)
            assert call.call_count == 2
        else:
            raise AssertionError("Network error must be reported")


def test_request_omits_temperature_for_reasoning_models_and_surfaces_safe_400_detail():
    provider = ChatCompletionsProvider(base_url="https://example.invalid/v1", model="gpt-6.2-sol", api_key="secret-value", retries=0)
    error = HTTPError("https://example.invalid", 400, "Bad Request", {}, BytesIO(json.dumps({"error":{"message":"Unsupported parameter: temperature; key secret-value"}}).encode()))
    with patch("agent.ai.provider.urlopen", side_effect=error) as call:
        try:
            provider.complete_json(system="s", user="u", schema_name="x", schema={"type":"object"})
        except AIError as exc:
            assert "Unsupported parameter: temperature" in str(exc)
            assert "secret-value" not in str(exc)
            sent = json.loads(call.call_args.args[0].data)
            assert "temperature" not in sent
        else:
            raise AssertionError("HTTP 400 must surface a safe detail")


def test_review_schemas_are_strict_json_schema_objects():
    assert ANALYSIS_SCHEMA["additionalProperties"] is False
    assert REVIEW_SCHEMA["additionalProperties"] is False


def test_unknown_ai_evidence_citations_force_human_review():
    class BadEvidenceProvider(FakeProvider):
        def complete_json(self, **kwargs):
            result = super().complete_json(**kwargs)
            if kwargs["schema_name"] == "campaign_evidence_analysis":
                result["observed_facts"][0]["evidence_ids"] = ["not-in-plan"]
            return result
    plan = {"allocations": [], "unallocated": 5, "needs_review": False, "review_reasons": [], "metrics": [],
            "evidence": [{"source_id": "report-1", "detail": "confirmed outcome"}]}
    result = analyze_and_review({"case_id": "case_1"}, plan, BadEvidenceProvider())
    assert result["evidence_consistent"] is False
    assert result["human_review_required"] is True
    assert "not-in-plan" in result["analysis"]["unsupported_evidence_ids"]


def test_human_approval_log_appends_recommendation_snapshots():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "approvals.jsonl"
        plan = {"allocations_json": "[]", "unallocated_budget_usd": "100"}
        record_approval(path, "case_1", "approved", "Reviewed evidence", plan, {"summary": "Looks consistent"})
        record_approval(path, "case_1", "rejected", "New information", plan, None)
        assert len(path.read_text(encoding="utf-8").splitlines()) == 2
        latest = read_approvals(path)["case_1"]
        assert latest["status"] == "rejected"
        assert latest["recommendation_snapshot"] == plan

