from __future__ import annotations

import re
from datetime import date
from typing import Any

from agent.data.repo import DataRepo


def assess_benchmark(repo: DataRepo, req: dict[str,str], eligible_scopes: list[dict[str,Any]]) -> tuple[dict[str,Any] | None,dict[str,str]]:
    m=re.search(r"delivery_\d+",req["question"])
    if not m:return None,{}
    did=m.group(0); as_of=req["as_of"]
    d=repo.rows("delivery", "SELECT * FROM delivery_report WHERE delivery_id=?",(did,))
    if not d or d[0]["delivery_date"]>as_of:
        return {"status":"benchmark_assessed","reference_delivery_id":did,"usable":False,"finding":"The reference delivery is missing or outside the reporting cutoff, so it cannot support the current outcome benchmark."},{did:"requested benchmark reference (not visible by cutoff)"}
    delivery=dict(d[0]); scopes=repo.rows("scopes","SELECT * FROM case_scopes WHERE scope_id=?",(delivery["scope_id"],))
    adrows=repo.rows("ads","SELECT * FROM ads WHERE ad_id=?",(delivery["ad_id"],))
    reports=repo.rows("outcomes","SELECT * FROM outcome_reports WHERE delivery_id=? AND reported_on<=? ORDER BY reported_on,report_id",(did,as_of))
    latest={}
    for r in reports:latest[r["event"]]=dict(r)
    refscope=dict(scopes[0]) if scopes else {}
    refad=dict(adrows[0]) if adrows else {}
    event_row=latest.get(req["success_event"])
    event_ok=bool(event_row and event_row["stage"]=="outcome" and event_row["count"] is not None and "dashboard placeholder" not in (event_row.get("measurement_definition") or "").casefold())
    same_campaign=bool(refad and refad["campaign_id"]==req["campaign_id"] and refad["ad_source"]=="campaign")
    eligible=refscope.get("eligible")!=0
    audience_ok=any(refscope.get("audience")==s["audience"] for s in eligible_scopes) if refscope else False
    def window_lengths(defs):
        vals=set()
        for text in defs:
            for a,b in re.findall(r"(\d{4}-\d{2}-\d{2}) through (\d{4}-\d{2}-\d{2})",text or ""):
                vals.add((date.fromisoformat(b)-date.fromisoformat(a)).days+1)
        return vals
    ref_windows=window_lengths([x.get("measurement_definition") or "" for x in latest.values()])
    current_deliveries=repo.deliveries([s["scope_id"] for s in eligible_scopes],as_of)
    current_ids=[d["delivery_id"] for d in current_deliveries]
    current_reports=repo.reports("outcomes",current_ids,as_of)
    current_defs=[r.get("measurement_definition") or "" for r in current_reports if r["event"]==req["success_event"]]
    current_windows=window_lengths(current_defs)
    windowed=bool(ref_windows and current_windows and ref_windows.intersection(current_windows))
    usable=event_ok and same_campaign and eligible and audience_ok and windowed
    reasons=[]
    if not same_campaign:reasons.append("the reference is not a campaign ad for this client goal")
    if not event_ok:reasons.append("the reference has no settled report for the requested qualifying event")
    if not eligible:reasons.append("the reference scope is marked ineligible")
    if not audience_ok:reasons.append("the reference audience does not match an eligible request scope")
    if not windowed:reasons.append("the reference measurement window is missing or differs from the current cohort window")
    count=latest.get(req["success_event"],{}).get("count")
    finding=(f"The reference is usable for this outcome benchmark with {count} confirmed qualifying outcomes." if usable else "Reject this reference as an outcome benchmark because " + "; ".join(reasons) + ".")
    item={"status":"benchmark_assessed","comparison_id":None,"reference_delivery_id":did,"usable":usable,"finding":finding,"checks":{"same_campaign_goal":same_campaign,"qualifying_event_match":event_ok,"eligible_scope":eligible,"audience_match":audience_ok,"measurement_window_match":windowed}}
    refs={did:"requested benchmark delivery",delivery["scope_id"]:"benchmark delivery audience and eligibility",delivery["ad_id"]:"benchmark creative and campaign identity"}
    refs.update({r["report_id"]:f"benchmark {r['event']} report and measurement definition" for r in latest.values()})
    return item,refs
