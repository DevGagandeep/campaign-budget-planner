"""Independent consistency checks. This module does not import agent code."""
from __future__ import annotations

import csv
import json
import re
import sqlite3
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json", "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


class Auditor:
    def __init__(self, dataset: Path):
        self.dataset = dataset
        self.db = {}

    def con(self, name: str):
        if name not in self.db:
            p = (self.dataset / name).resolve()
            self.db[name] = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
        return self.db[name]

    def close(self):
        for c in self.db.values():
            c.close()

    def case(self, req: dict[str, str], row: dict[str, str]) -> tuple[str, list[str]]:
        errors: list[str] = []
        cid, asof, campaign = req["case_id"], req["as_of"], req["campaign_id"]
        try:
            allocations = json.loads(row["allocations_json"])
            metrics = json.loads(row["decision_metrics_json"])
            refs = json.loads(row["evidence_refs_json"])
            comparisons = json.loads(row["comparisons_json"])
            for col in ("creative_recommendations_json", "comparisons_json"):
                json.loads(row[col])
        except Exception as e:
            return "fail", [f"invalid JSON: {e}"]
        if set(row) != set(HEADER):
            errors.append("CSV field set differs from output contract")
        if not isinstance(allocations, list) or not isinstance(metrics, list) or not isinstance(refs, list):
            return "fail", ["JSON output fields must be arrays"]
        benchmark_sources={r.get("source_id") for r in refs if "benchmark" in r.get("detail","").casefold()}
        try:
            budget = Decimal(req["budget_usd"])
            unallocated = Decimal(str(row["unallocated_budget_usd"]))
            amounts = [Decimal(str(a["allocation_usd"])) for a in allocations]
            if sum(amounts, unallocated) != budget:
                errors.append("allocation total plus unallocated does not equal request budget")
            if unallocated < 0 or any(x < 0 for x in amounts):
                errors.append("negative budget amount")
        except Exception:
            errors.append("invalid numeric budget amount")

        scopes = {x[0]:(x[1],x[2]) for x in self.con("case_scopes.sqlite").execute("SELECT scope_id,eligible,max_spend_usd FROM case_scopes WHERE case_id=?", (cid,))}
        ads = {x[0] for x in self.con("ads.sqlite").execute("SELECT ad_id FROM ads WHERE campaign_id=? AND ad_source='campaign'", (campaign,))}
        scope_ids=list(scopes)
        deliveries=[]
        if scope_ids:
            marks=','.join('?'*len(scope_ids))
            deliveries=list(self.con("delivery_report.sqlite").execute(f"SELECT delivery_id,scope_id,ad_id,spend_usd FROM delivery_report WHERE delivery_date<=? AND scope_id IN ({marks})", (asof,*scope_ids)))
        delivery_pairs: dict[tuple[str,str], list[tuple[str,float]]] = defaultdict(list)
        for did, sid, adid, spend in deliveries:
            if adid in ads:
                delivery_pairs[(adid,sid)].append((did,spend))
        allowed = {(m.get("ad_variant_id"),m.get("scope",{}).get("scope_id")):m for m in metrics}
        for key in delivery_pairs:
            if key not in allowed:
                errors.append(f"missing decision metric for {key}")
        # Recompute pooled primary and guardrail metrics directly from source rows.
        outdb, secdb = self.con("outcome_reports.sqlite"), self.con("secondary_reports.sqlite")
        for (adid,sid), ds in delivery_pairs.items():
            m = allowed.get((adid,sid))
            if not m:
                continue
            dids=[x[0] for x in ds]
            marks=','.join('?'*len(dids))
            ores=list(outdb.execute(f"SELECT report_id,delivery_id,count,reported_on,stage,measurement_definition FROM outcome_reports WHERE event=? AND reported_on<=? AND delivery_id IN ({marks}) ORDER BY reported_on,report_id",(req['success_event'],asof,*dids)))
            sres=list(secdb.execute(f"SELECT report_id,delivery_id,numerator,denominator,window_days,reported_on FROM secondary_reports WHERE metric=? AND reported_on<=? AND delivery_id IN ({marks}) ORDER BY reported_on,report_id",(req['secondary_metric'],asof,*dids)))
            olatest={}
            for x in ores: olatest[x[1]]=x
            slatest={}
            for x in sres: slatest[x[1]]=x
            spend=round(sum(x[1] for x in ds),2)
            counts=[olatest.get(did) for did in dids]
            counts=[x if x is not None and x[4]=="outcome" and "dashboard placeholder" not in (x[5] or "").casefold() else None for x in counts]
            outcomes=None if any(x is None or x[2] is None for x in counts) else sum(x[2] for x in counts)
            secs=[slatest.get(did) for did in dids]
            nums=None if any(x is None or x[2] is None for x in secs) else sum(x[2] for x in secs)
            denoms=None if any(x is None or x[3] is None or x[3]==0 for x in secs) else sum(x[3] for x in secs)
            raw_rate=(100*nums/denoms) if nums is not None and denoms else None
            rate=round(raw_rate,2) if raw_rate is not None else None
            if abs(float(m.get("spend_usd",-1))-spend)>.011: errors.append(f"spend does not recompute for {adid}/{sid}")
            if m.get("qualifying_outcomes") != outcomes: errors.append(f"qualifying outcomes do not recompute for {adid}/{sid}")
            primary=m.get("primary",{}); secondary=m.get("secondary",{})
            expected_name={"cost_per_outcome":"cost_per_outcome","max_confirmed_outcomes":"max_confirmed_outcomes","net_value":"net_value"}.get(req['objective'])
            if primary.get("name") != expected_name: errors.append(f"primary metric name wrong for {adid}/{sid}")
            expected_primary=None
            if outcomes is not None:
                if req["objective"]=="max_confirmed_outcomes":expected_primary=round(float(outcomes),2)
                elif req["objective"]=="cost_per_outcome":expected_primary=round(spend/outcomes,2) if outcomes else None
                else:
                    unit=Decimal(req.get("outcome_value_usd") or "0")
                    for val,aid in re.findall(r"\$(\d+(?:\.\d+)?) per qualifying (?:unit|order|outcome)[^$]{0,60}?for (ad_\d+)",req["question"],re.I):
                        if aid==adid:unit=Decimal(val)
                    for val,aid in re.findall(r"\$(\d+(?:\.\d+)?)\s+for\s+(ad_\d+)",req["question"],re.I):
                        if aid==adid and unit==0:unit=Decimal(val)
                    scope_marks=','.join('?'*len(scopes))
                    lrows=list(self.con("ad_limits.sqlite").execute(f"SELECT reason,effective_on,reported_on FROM ad_limits WHERE ad_id=? AND scope_id IN ({scope_marks}) AND effective_on<=? AND reported_on<=? ORDER BY effective_on,reported_on",(adid,*scopes,asof,asof))) if scopes else []
                    for reason,_,_ in lrows:
                        mval=re.search(r"contribution is \$(\d+(?:\.\d+)?) per qualifying (?:order|unit|outcome)",reason,re.I)
                        if mval:unit=Decimal(mval.group(1))
                    incentive=Decimal(req.get("incentive_cost_usd") or "0")
                    if not req.get("incentive_cost_usd"):
                        im=re.search(r"\$(\d+(?:\.\d+)?) per (?:qualifying )?(?:order|unit|outcome) incentive",req["question"],re.I)
                        if im:incentive=Decimal(im.group(1))
                    expected_primary=round(float((unit-incentive)*outcomes-Decimal(str(spend))),2)
            actual_primary=primary.get("value")
            if (actual_primary is None)!=(expected_primary is None) or (actual_primary is not None and expected_primary is not None and abs(float(actual_primary)-float(expected_primary))>.011): errors.append(f"primary value does not recompute for {adid}/{sid}")
            if secondary.get("value") != rate: errors.append(f"secondary rate does not recompute for {adid}/{sid}")
            if secondary.get("operator") != req["secondary_operator"] or abs(float(secondary.get("limit",-1))-float(req["secondary_limit_pct"]))>.001:
                errors.append(f"secondary threshold does not match request for {adid}/{sid}")
            raw_counts=[olatest.get(did) for did in dids]
            valid_counts=[x if x is not None and x[4]=="outcome" and "dashboard placeholder" not in (x[5] or "").casefold() else None for x in raw_counts]
            primary_status="pending" if any(x is not None and x[2] is None and x[4]=="outcome" for x in valid_counts if x) else ("unavailable" if any(x is None for x in valid_counts) else "confirmed")
            if req["objective"]=="cost_per_outcome" and outcomes==0:primary_status="unavailable"
            if primary.get("status")!=primary_status:errors.append(f"primary status is inconsistent for {adid}/{sid}")
            target_match=re.search(r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|thirty)_day",req["secondary_metric"].casefold())
            token=target_match.group(1) if target_match else None
            target=int(token) if token and token.isdigit() else {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"thirty":30}.get(token)
            partial=target is not None and any(x is not None and x[4]<target for x in secs)
            sec_status="pending" if any(x is not None and x[2] is None for x in secs) else ("unavailable" if any(x is None or not x[3] for x in secs) else ("partial_window" if partial else "confirmed"))
            if secondary.get("status")!=sec_status:errors.append(f"secondary status is inconsistent for {adid}/{sid}")
            if rate is not None:
                passes=raw_rate<=float(req['secondary_limit_pct']) if req['secondary_operator']=='<=' else raw_rate>=float(req['secondary_limit_pct'])
                if secondary.get("meets_limit") is not passes: errors.append(f"secondary pass/fail is wrong for {adid}/{sid}")

        testdb=self.con("ab_tests.sqlite")
        for comparison in comparisons:
            if comparison.get("status")=="proposed":
                if "estimated_cost_usd" in comparison:
                    expected=2*Decimal(str(comparison.get("media_per_arm_usd",0)))+Decimal(str(comparison.get("setup_fee_usd",0)))
                    if abs(Decimal(str(comparison["estimated_cost_usd"]))-expected)>.01: errors.append("proposed-test cost does not reconcile")
                    if comparison.get("fits_budget") is not (expected<=Decimal(str(comparison.get("available_for_test_usd",-1)))): errors.append("proposed-test budget conclusion is incorrect")
                if comparison.get("required_recipients_per_arm") is not None and comparison.get("available_recipients_per_arm") is not None:
                    if comparison.get("fits_recipients") is not (comparison["required_recipients_per_arm"]<=comparison["available_recipients_per_arm"]): errors.append("proposed-test recipient conclusion is incorrect")
                if comparison.get("result_date") and comparison.get("fits_deadline") is not None:
                    if comparison["fits_deadline"] is not (comparison["result_date"]<=req["decision_deadline"]): errors.append("proposed-test deadline conclusion is incorrect")
                rule=comparison.get("decision_rule","")
                if req["secondary_metric"] not in rule or req["secondary_operator"] not in rule: errors.append("proposed-test decision rule omits the secondary guardrail")
            elif comparison.get("status")=="analyzed":
                comp_id=comparison.get("comparison_id")
                raw=list(testdb.execute("SELECT arm_id,delivery_id,reported_on FROM ab_tests WHERE comparison_id=?",(comp_id,)))
                if not raw or any(x[2]>asof for x in raw):
                    errors.append(f"completed comparison is missing or future dated: {comp_id}");continue
                if sorted({x[0] for x in raw})!=sorted(comparison.get("arms",[])): errors.append(f"completed comparison arms do not match source: {comp_id}")
                for result in comparison.get("arm_results",[]):
                    arm=result.get("arm_id");dids=[x[1] for x in raw if x[0]==arm]
                    if sorted(dids)!=sorted(result.get("delivery_ids",[])): errors.append(f"comparison delivery IDs wrong for {comp_id}/{arm}");continue
                    marks=','.join('?'*len(dids))
                    drows=list(self.con("delivery_report.sqlite").execute(f"SELECT delivery_id,scope_id,spend_usd,delivery_date FROM delivery_report WHERE delivery_id IN ({marks})",dids))
                    if len(drows)!=len(dids) or any(x[1] not in scopes or x[3]>asof for x in drows): errors.append(f"comparison delivery outside case/cutoff: {comp_id}/{arm}");continue
                    spend=sum(x[2] for x in drows)
                    od=list(outdb.execute(f"SELECT delivery_id,count,reported_on,stage,measurement_definition FROM outcome_reports WHERE event=? AND delivery_id IN ({marks}) AND reported_on<=? ORDER BY reported_on,report_id",(req["success_event"],*dids,asof)))
                    latest={}
                    for x in od:latest[x[0]]=x
                    vals=[latest.get(d) for d in dids]
                    vals=[x if x is not None and x[3]=="outcome" and "dashboard placeholder" not in (x[4] or "").casefold() else None for x in vals]
                    count=None if any(x is None or x[1] is None for x in vals) else sum(x[1] for x in vals)
                    sr=list(secdb.execute(f"SELECT delivery_id,numerator,denominator,reported_on FROM secondary_reports WHERE metric=? AND delivery_id IN ({marks}) AND reported_on<=? ORDER BY reported_on,report_id",(req["secondary_metric"],*dids,asof)))
                    sl={}
                    for x in sr:sl[x[0]]=x
                    sv=[sl.get(d) for d in dids]
                    num=None if any(x is None or x[1] is None for x in sv) else sum(x[1] for x in sv)
                    den=None if any(x is None or not x[2] for x in sv) else sum(x[2] for x in sv)
                    rate=round(100*num/den,2) if num is not None and den else None
                    if abs(float(result.get("spend_usd",-1))-spend)>.011: errors.append(f"comparison spend mismatch: {comp_id}/{arm}")
                    if result.get("primary",{}).get("qualifying_outcomes")!=count: errors.append(f"comparison outcome mismatch: {comp_id}/{arm}")
                    if result.get("secondary",{}).get("value")!=rate: errors.append(f"comparison guardrail mismatch: {comp_id}/{arm}")

        ad_limits=self.con("ad_limits.sqlite")
        usage: dict[tuple[str,str],Decimal]=defaultdict(Decimal)
        scope_usage: dict[str,Decimal]=defaultdict(Decimal)
        for a in allocations:
            adid=a.get("ad_variant_id");sid=a.get("scope",{}).get("scope_id")
            amt=Decimal(str(a.get("allocation_usd",0)))
            if adid not in ads or (adid,sid) not in delivery_pairs: errors.append(f"allocation lacks campaign delivery: {adid}/{sid}")
            if sid not in scopes or scopes[sid][0] != 1: errors.append(f"allocation uses ineligible or foreign scope: {sid}")
            m=allowed.get((adid,sid))
            if not m: errors.append(f"allocation lacks decision metric: {adid}/{sid}")
            elif m['primary'].get('status') not in ('confirmed','projected') or m['secondary'].get('meets_limit') is not True or not (m.get('qualifying_outcomes') or 0)>0:
                errors.append(f"allocation lacks confirmed qualifying and passing guardrail evidence: {adid}/{sid}")
            usage[(adid,sid)]+=amt;scope_usage[sid]+=amt
        for sid,amt in scope_usage.items():
            cap=scopes[sid][1]
            if cap is not None and amt>Decimal(str(cap)): errors.append(f"scope cap exceeded: {sid}")
        for (adid,sid),amt in usage.items():
            limits=list(ad_limits.execute("SELECT max_spend_usd,remaining_capacity,effective_on,reported_on FROM ad_limits WHERE ad_id=? AND scope_id=? AND effective_on<=? AND reported_on<=? ORDER BY effective_on DESC,reported_on DESC LIMIT 1",(adid,sid,asof,asof)))
            if limits and limits[0][0] is not None and amt>Decimal(str(limits[0][0])): errors.append(f"ad cap exceeded: {adid}/{sid}")
        covered=re.search(r"shared cap covers (.*?) together\.",req["question"],re.I)
        if covered:
            shared_ads=set(re.findall(r"ad_\d+",covered.group(1)))
            shared_values=[(x[0],Decimal(x[1])) for x in re.findall(r"shared cap (?:published and )?effective on (\d{4}-\d{2}-\d{2}) (?:is|was) \$(\d+(?:\.\d+)?)",req["question"],re.I) if x[0]<=asof]
            if shared_values:
                latest_date=max(x[0] for x in shared_values)
                cap=max(x[1] for x in shared_values if x[0]==latest_date)
                used=sum((Decimal(str(a.get("allocation_usd",0))) for a in allocations if a.get("ad_variant_id") in shared_ads),Decimal(0))
                if used>cap:errors.append("shared ad cap exceeded")
        # Evidence references must resolve to a real record. Case-level scope may cite its request ID.
        idtables={"delivery_":"delivery_report.sqlite","outcome-report_":"outcome_reports.sqlite","secondary-report_":"secondary_reports.sqlite","ad-limit_":"ad_limits.sqlite","ab-test_":"ab_tests.sqlite","video-segment_":"video_segment_metrics.sqlite","ad_":"ads.sqlite","scope_":"case_scopes.sqlite"}
        for ref in refs:
            source=ref.get("source_id","")
            if source==cid: continue
            dbn=next((v for k,v in idtables.items() if source.startswith(k)),None)
            if not dbn: errors.append(f"unrecognized evidence source {source}");continue
            table={"delivery_report.sqlite":"delivery_report","outcome_reports.sqlite":"outcome_reports","secondary_reports.sqlite":"secondary_reports","ad_limits.sqlite":"ad_limits","ab_tests.sqlite":"ab_tests","video_segment_metrics.sqlite":"video_segment_metrics","ads.sqlite":"ads","case_scopes.sqlite":"case_scopes"}[dbn]
            pk={"delivery_report":"delivery_id","outcome_reports":"report_id","secondary_reports":"report_id","ad_limits":"limit_id","ab_tests":"comparison_id","video_segment_metrics":"segment_report_id","ads":"ad_id","case_scopes":"scope_id"}[table]
            item=self.con(dbn).execute(f"SELECT * FROM {table} WHERE {pk}=?",(source,)).fetchone()
            if not item:
                errors.append(f"evidence ID does not exist: {source}");continue
            if table=="case_scopes":
                casevalue=self.con(dbn).execute("SELECT case_id FROM case_scopes WHERE scope_id=?",(source,)).fetchone()[0]
                if casevalue!=cid and source not in benchmark_sources: errors.append(f"scope evidence belongs to another case: {source}")
            elif table=="ads":
                if (item[1]!=campaign or item[5]!="campaign") and source not in benchmark_sources: errors.append(f"ad evidence is not a campaign ad: {source}")
            elif table=="delivery_report":
                if item[2]>asof or (item[1] not in scopes and source not in benchmark_sources): errors.append(f"delivery evidence is future dated or outside case: {source}")
            elif table in ("outcome_reports","secondary_reports"):
                reported=item[5] if table=="outcome_reports" else item[6]
                if reported>asof: errors.append(f"future-dated report citation: {source}")
                delivery=item[1]
                drow=self.con("delivery_report.sqlite").execute("SELECT scope_id,delivery_date FROM delivery_report WHERE delivery_id=?",(delivery,)).fetchone()
                if not drow or (drow[0] not in scopes and source not in benchmark_sources) or drow[1]>asof: errors.append(f"report citation is outside case or cutoff: {source}")
            elif table=="ad_limits":
                if item[1] not in scopes or item[6]>asof or item[5]>asof: errors.append(f"ad-limit citation is outside case or cutoff: {source}")
            elif table=="video_segment_metrics":
                drow=self.con("delivery_report.sqlite").execute("SELECT scope_id,delivery_date FROM delivery_report WHERE delivery_id=?",(item[1],)).fetchone()
                if item[7]>asof or not drow or drow[0] not in scopes or drow[1]>asof: errors.append(f"video-segment citation is outside case or cutoff: {source}")
            elif table=="ab_tests":
                ds=self.con(dbn).execute("SELECT delivery_id,reported_on FROM ab_tests WHERE comparison_id=?",(item[0],)).fetchall()
                if not ds or any(d[1]>asof for d in ds): errors.append(f"A/B citation is future dated: {source}")
        
        return ("fail" if errors else "pass"), errors


def read_output(path: Path) -> list[dict[str,str]]:
    with path.open(encoding="utf-8-sig",newline="") as f:
        r=csv.DictReader(f)
        if r.fieldnames != HEADER: raise ValueError(f"wrong header: {r.fieldnames}")
        return list(r)
