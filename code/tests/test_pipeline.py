from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from decimal import Decimal

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"code"))

from agent.core.planner import build_case
from agent.data.repo import DataRepo
from agent.parse.policies import shared_caps, contributions, incentive, is_block_case
from evaluation.checks import Auditor
from agent.output.writer import HEADER

DATA=ROOT/"dataset"


def requests(repo, sample=False):
    return {x["case_id"]:x for x in repo.requests(sample=sample)}


def output_row(req, plan):
    def js(x):return json.dumps(x,ensure_ascii=False,separators=(",",":"))
    return {"case_id":req["case_id"],"allocations_json":js(plan["allocations"]),"unallocated_budget_usd":str(plan["unallocated"]),"decision_metrics_json":js(plan["metrics"]),"creative_recommendations_json":"[]","comparisons_json":"[]","evidence_refs_json":js(plan["evidence"]),"rationale":"test rationale"}


def amounts(plan):
    return sorted((x["ad_variant_id"],x["scope"]["scope_id"],round(float(x["allocation_usd"]),2)) for x in plan["allocations"])


def test_sample_gate_all_37_plans_and_metrics():
    repo=DataRepo(DATA)
    try:
        expected={r["case_id"]:r for r in csv.DictReader((DATA/"sample_output.csv").open(encoding="utf-8-sig",newline=""))}
        reqs=requests(repo,True)
        assert len(reqs)==37
        for cid,req in reqs.items():
            plan=build_case(repo,req);gold=expected[cid]
            assert amounts(plan)==sorted((x["ad_variant_id"],x["scope"]["scope_id"],round(float(x["allocation_usd"]),2)) for x in json.loads(gold["allocations_json"]))
            assert abs(float(plan["unallocated"])-float(gold["unallocated_budget_usd"]))<=.01
            got={(x["ad_variant_id"],x["scope"]["scope_id"]):x for x in plan["metrics"]}
            for metric in json.loads(gold["decision_metrics_json"]):
                key=(metric["ad_variant_id"],metric["scope"]["scope_id"]); actual=got[key]
                for part in ("primary","secondary"):
                    for field,value in metric[part].items():
                        if isinstance(value,(int,float)) and actual[part].get(field) is not None:
                            assert abs(float(actual[part][field])-float(value))<=.01
                        else: assert actual[part].get(field)==value
    finally: repo.close()


def test_audited_derived_cases():
    repo=DataRepo(DATA)
    try:
        reqs=requests(repo)
        p82=build_case(repo,reqs["case_82"])
        assert amounts(p82)==[("ad_135","scope_1381",72.0),("ad_136","scope_1382",38.0)]
        assert p82["unallocated"]==15
        caps=shared_caps(reqs["case_82"]["question"],reqs["case_82"]["as_of"])
        assert caps[0]["amount"]==110 and caps[0]["effective_on"]=="2026-10-05"
        p54=build_case(repo,reqs["case_54"]);assert amounts(p54)==[("ad_41","scope_336",150.0)] and p54["unallocated"]==10
        p245=build_case(repo,reqs["case_245"]);assert amounts(p245)==[("ad_33","scope_449",150.0)]
        assert p245["metrics"][[m["ad_variant_id"] for m in p245["metrics"]].index("ad_33")]["projection"]["qualifying_outcomes"]==20
        p91=build_case(repo,reqs["case_91"])
        assert any(x["ad_variant_id"]=="ad_58" and x["allocation_usd"]==83 for x in p91["allocations"])
        assert not any(x["ad_variant_id"]=="ad_61" and x["scope"]["scope_id"]=="scope_313" for x in p91["allocations"])
        proposal=next(x for x in p91["comparisons"] if x["status"]=="proposed")
        assert proposal["estimated_cost_usd"]==48 and proposal["available_for_test_usd"]==27 and proposal["fits_budget"] is False
        sample=reqs["case_01"] if "case_01" in reqs else next(x for x in repo.requests(True) if x["case_id"]=="case_01")
        p01=build_case(repo,sample)
        assert any(x["status"]=="analyzed" for x in p01["comparisons"])
        assert any(x["status"]=="proposed" for x in p01["comparisons"])
        assert p01["creative_recommendations"][0]["reference"]=="00:03–00:04"
        assert p01["creative_recommendations"][0]["source_id"]=="video-segment_02"
        p55=build_case(repo,reqs["case_55"])
        assert not any(x["status"]=="proposed" for x in p55["comparisons"])
        assert any("nonzero" in x for x in p55["decision_notes"])
        p46=build_case(repo,reqs["case_46"])
        benchmark=next(x for x in p46["comparisons"] if x["status"]=="benchmark_assessed")
        assert benchmark["usable"] is False
        assert benchmark["checks"]["qualifying_event_match"] is False
    finally: repo.close()


def test_text_policy_parsing_and_cutoff():
    repo=DataRepo(DATA)
    try:
        reqs=requests(repo)
        r=reqs["case_245"]
        scopes=[s["scope_id"] for s in repo.scopes("case_245")]
        vals=contributions(r["question"],repo.limits(scopes,r["as_of"]),r["as_of"])
        assert vals["ad_33"]==Decimal("10.50") and vals["ad_34"]==Decimal("7.40")
        assert incentive(r,r["question"])==Decimal("0.75")
        assert is_block_case(reqs["case_54"]["question"])
        assert {x["effective_on"] for x in repo.limits(["scope_313"],reqs["case_91"]["as_of"]) if x["ad_id"]=="ad_58"}=={"2026-04-02","2026-04-06"}
    finally: repo.close()


def test_evaluator_mutations_catch_six_errors():
    repo=DataRepo(DATA);aud=Auditor(DATA)
    try:
        req=requests(repo)["case_91"];plan=build_case(repo,req);base=output_row(req,plan)
        def fails(mutator):
            row=json.loads(json.dumps(base));mutator(row)
            verdict,errors=aud.case(req,row)
            assert verdict=="fail",errors
        def overcap(row):
            a=row["allocations_json"];a=json.loads(a);a[0]["allocation_usd"]+=1;row["allocations_json"]=json.dumps(a);row["unallocated_budget_usd"]=str(float(row["unallocated_budget_usd"])-1)
        fails(overcap)
        def future(row):
            conn=repo.connection('outcomes')
            future_id=conn.execute("select report_id from outcome_reports where reported_on>? limit 1",(req['as_of'],)).fetchone()[0]
            r=json.loads(row['evidence_refs_json']);r.append({'source_id':future_id,'detail':'future report'});row['evidence_refs_json']=json.dumps(r)
        fails(future)
        def unapproved(row):
            a=json.loads(row['allocations_json']);a[0]['ad_variant_id']='ad_12';row['allocations_json']=json.dumps(a)
        fails(unapproved)
        def clicks(row):
            m=json.loads(row['decision_metrics_json']);m[0]['primary']['name']='clicks';row['decision_metrics_json']=json.dumps(m)
        fails(clicks)
        def unreconciled(row):row['unallocated_budget_usd']=str(float(row['unallocated_budget_usd'])+1)
        fails(unreconciled)
        req82=requests(repo)["case_82"];plan82=build_case(repo,req82);row82=output_row(req82,plan82)
        a=json.loads(row82["allocations_json"]);a[-1]["allocation_usd"]+=1;row82["allocations_json"]=json.dumps(a);row82["unallocated_budget_usd"]=str(float(row82["unallocated_budget_usd"])-1)
        verdict,errors=aud.case(req82,row82)
        assert verdict=="fail" and any("shared ad cap" in x for x in errors),errors
    finally:aud.close();repo.close()
