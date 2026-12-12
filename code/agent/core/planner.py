from __future__ import annotations

import math
import re
from collections import defaultdict
from decimal import Decimal, ROUND_FLOOR
from typing import Any

from agent.data.repo import DataRepo
from agent.core.experiments import propose_test
from agent.core.benchmarks import assess_benchmark
from agent.parse.policies import contributions, incentive, is_block_case, min_outcomes, required_wording, review_flags, shared_caps, unresolved_limit

def _window_days(metric: str) -> int | None:
    m=re.search(r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|thirty)_day",metric.casefold())
    if not m:return None
    token=m.group(1)
    return int(token) if token.isdigit() else {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"thirty":30}[token]


def _latest(rows: list[dict[str, Any]], key: tuple[str, ...], date_key: str = "reported_on") -> dict[tuple[Any, ...], dict[str, Any]]:
    out: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        k = tuple(row[x] for x in key)
        if k not in out or (row[date_key], row.get("report_id", "")) >= (out[k][date_key], out[k].get("report_id", "")):
            out[k] = row
    return out


def build_case(repo: DataRepo, req: dict[str, str]) -> dict[str, Any]:
    cid, campaign, as_of = req["case_id"], req["campaign_id"], req["as_of"]
    budget = Decimal(req["budget_usd"] or "0")
    brief = repo.brief(campaign)
    scopes = repo.scopes(cid)
    ads = repo.ads(campaign)
    scope_ids = [s["scope_id"] for s in scopes]
    deliveries = repo.deliveries(scope_ids, as_of)
    ads_by_id = {a["ad_id"]: a for a in ads}
    deliveries = [d for d in deliveries if d["ad_id"] in ads_by_id]
    dids = [d["delivery_id"] for d in deliveries]
    outcome_rows = repo.reports("outcomes", dids, as_of)
    secondary_rows = repo.reports("secondary", dids, as_of)
    limits = repo.limits(scope_ids, as_of)
    shared = shared_caps(req["question"], as_of)
    threshold = min_outcomes(req["question"])
    required_phrase,wording_unparsed=required_wording(req["question"])
    unit_values = contributions(req["question"], limits, as_of)
    per_outcome_incentive = incentive(req, req["question"])
    block_case = is_block_case(req["question"])
    review = review_flags(req["question"])
    if wording_unparsed:
        review.append("required approved wording is not structured in the request")
    if brief is None:
        review.append("campaign brief unavailable")
    latest_outcomes = _latest(outcome_rows, ("delivery_id", "event"))
    latest_secondary = _latest(secondary_rows, ("delivery_id", "metric"))
    req_event, req_metric = req["success_event"], req["secondary_metric"]

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for d in deliveries:
        grouped[(d["ad_id"], d["scope_id"])].append(d)

    limit_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in limits:
        limit_groups[(row["ad_id"], row["scope_id"])].append(row)

    metric_entries: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    evidence: dict[str, str] = {cid: "request, objective, budget, cutoff and guardrail"}
    for scope in scopes:
        evidence[scope["scope_id"]] = "case market, audience, channel, eligibility and scope spending cap"
    for ad_id, scope_id in sorted(grouped):
        scope = next(s for s in scopes if s["scope_id"] == scope_id)
        ds = grouped[(ad_id, scope_id)]
        spend = sum(Decimal(str(d["spend_usd"])) for d in ds)
        primary_raw = [latest_outcomes.get((d["delivery_id"], req_event)) for d in ds]
        primary_parts = [x if x is not None and x["stage"]=="outcome" and "dashboard placeholder" not in (x.get("measurement_definition") or "").casefold() else None for x in primary_raw]
        sec_parts = [latest_secondary.get((d["delivery_id"], req_metric)) for d in ds]
        pending_primary = any(x is not None and x["count"] is None for x in primary_parts)
        missing_primary = any(x is None for x in primary_parts)
        pending_secondary = any(x is not None and x["numerator"] is None for x in sec_parts)
        missing_secondary = any(x is None for x in sec_parts)
        missing_denominator = any(x is None or not x["denominator"] for x in sec_parts)
        target_days=_window_days(req_metric)
        partial_window=target_days is not None and any(x is not None and x["window_days"]<target_days for x in sec_parts)
        outcomes = None if pending_primary or missing_primary else sum(int(x["count"]) for x in primary_parts)
        numerator = None if pending_secondary or missing_secondary else sum(int(x["numerator"]) for x in sec_parts)
        denominator = None if missing_denominator else sum(int(x["denominator"]) for x in sec_parts)
        rate = (100 * numerator / denominator) if numerator is not None and denominator else None
        primary_status = "pending" if pending_primary else ("unavailable" if missing_primary else "confirmed")
        secondary_status = "pending" if pending_secondary else ("unavailable" if missing_secondary or missing_denominator else ("partial_window" if partial_window else "confirmed"))
        op = req["secondary_operator"]
        limit_pct = float(req["secondary_limit_pct"] or "0")
        meets = None if rate is None else (rate <= limit_pct if op == "<=" else rate >= limit_pct)
        primary_value: float | None
        objective = req["objective"]
        if objective == "max_confirmed_outcomes":
            primary_value = round(float(outcomes), 2) if outcomes is not None else None
            primary_name, primary_unit = "max_confirmed_outcomes", "count"
        elif objective == "net_value":
            unit = unit_values.get(ad_id, Decimal(req["outcome_value_usd"] or "0"))
            primary_value = round(float((unit - per_outcome_incentive) * outcomes - spend), 2) if outcomes is not None else None
            primary_name, primary_unit = "net_value", "USD"
        else:
            primary_value = round(float(spend / outcomes), 2) if outcomes else None
            primary_name, primary_unit = "cost_per_outcome", "USD"
        if objective == "cost_per_outcome" and outcomes == 0:
            primary_status = "unavailable"
        metrics = {"ad_variant_id": ad_id, "scope": {"scope_id": scope_id}, "primary": {"name": primary_name, "value": primary_value, "unit": primary_unit, "status": primary_status}, "secondary": {"name": req_metric, "value": round(rate, 2) if rate is not None else None, "unit": "percent", "status": secondary_status, "operator": op, "limit": limit_pct, "meets_limit": meets, "numerator": numerator, "denominator": denominator}, "spend_usd": float(spend), "qualifying_outcomes": outcomes}
        metric_entries.append(metrics)
        for d in ds:
            evidence[d["delivery_id"]] = "historical spend and delivery for this ad and scope"
        evidence[ad_id] = "campaign creative variant identity"
        for x in primary_raw:
            if x:
                detail=f"latest visible {req_event} report"
                if x["stage"]!="outcome" or "dashboard placeholder" in (x.get("measurement_definition") or "").casefold():detail += "; excluded as non-qualifying funnel/dashboard placeholder evidence"
                else:detail += " count"
                evidence[x["report_id"]] = detail
        for x in sec_parts:
            if x:
                evidence[x["report_id"]] = f"latest visible {req_metric} guardrail counts"

        rows = limit_groups.get((ad_id, scope_id), [])
        latest_limit = rows[-1] if rows else None
        ad_cap = None if not latest_limit else latest_limit["max_spend_usd"]
        if latest_limit:
            evidence[latest_limit["limit_id"]] = "latest effective ad and placement limit"
        scope_cap = scope["max_spend_usd"]
        caps = [Decimal(str(x)) for x in (ad_cap, scope_cap) if x is not None]
        pair_cap = min(caps) if caps else budget
        eligible = bool(scope["eligible"] == 1 and outcomes and outcomes > 0 and spend > 0 and meets is True and primary_status == "confirmed" and secondary_status == "confirmed" and pair_cap > 0 and (threshold is None or outcomes >= threshold))
        efficiency = float(outcomes or 0) / float(spend) if spend else 0
        if objective == "net_value":
            value = (unit_values.get(ad_id, Decimal(req["outcome_value_usd"] or "0")) - per_outcome_incentive) * int(outcomes or 0) - spend
            eligible = eligible and value > 0
            efficiency = float(value / spend) if spend else 0
        limit_reason = latest_limit["reason"] if latest_limit else ""
        unresolved = unresolved_limit(limit_reason, ads_by_id[ad_id]["media_path"], ads_by_id[ad_id]["ad_copy"])
        if unresolved:
            eligible = False
            review.append("unresolved ad-limit creative constraint")
        if wording_unparsed or (required_phrase and (not ads_by_id[ad_id]["ad_copy"] or required_phrase.casefold() not in ads_by_id[ad_id]["ad_copy"].casefold())):
            eligible = False
            review.append("required approved wording could not be verified against ad copy")
        # Remaining capacity is a count ceiling; translate it conservatively
        # using observed outcomes per dollar for this ad/scope.
        outcome_rate = float(outcomes or 0) / float(spend) if spend else 0
        is_block = block_case or bool(latest_limit and "indivisible" in limit_reason.lower())
        if latest_limit and latest_limit["remaining_capacity"] is not None and outcome_rate > 0 and not is_block:
            pair_cap = min(pair_cap, Decimal(str(latest_limit["remaining_capacity"])) / Decimal(str(outcome_rate)))
        candidates.append({"ad_id": ad_id, "scope_id": scope_id, "cap": pair_cap, "eligible": eligible, "efficiency": efficiency, "outcomes": outcomes or 0, "outcome_rate": outcome_rate, "remaining_capacity": latest_limit["remaining_capacity"] if latest_limit else None, "rate": rate if rate is not None else math.inf, "block": is_block, "reason": limit_reason, "unit_value": unit_values.get(ad_id, Decimal(req["outcome_value_usd"] or "0"))})

    comparisons: list[dict[str, Any]] = []
    creative_recommendations: list[dict[str, Any]] = []
    if dids:
        marks=",".join("?" for _ in dids)
        visible=repo.rows("tests", f"SELECT * FROM ab_tests WHERE reported_on<=? AND delivery_id IN ({marks}) ORDER BY comparison_id,arm_id,delivery_id", (as_of,*dids))
        comp_ids=sorted({r["comparison_id"] for r in visible})
        delivery_by_id={d["delivery_id"]:d for d in deliveries}
        for comp_id in comp_ids:
            arms=repo.rows("tests", "SELECT * FROM ab_tests WHERE comparison_id=? AND reported_on<=? ORDER BY arm_id,delivery_id", (comp_id,as_of))
            if not arms or any(r["delivery_id"] not in delivery_by_id for r in arms):
                continue
            arm_ids=sorted({r["arm_id"] for r in arms})
            if len(arm_ids)<2:
                continue
            arm_ad_ids={aid:{delivery_by_id[r["delivery_id"]]["ad_id"] for r in arms if r["arm_id"]==aid} for aid in arm_ids}
            results=[];observed=[]
            for arm_id in arm_ids:
                ar=[r for r in arms if r["arm_id"]==arm_id]
                adels=[delivery_by_id[r["delivery_id"]] for r in ar]
                aspent=sum(Decimal(str(d["spend_usd"])) for d in adels)
                acounts=[latest_outcomes.get((d["delivery_id"],req_event)) for d in adels]
                acounts=[x if x is not None and x["stage"]=="outcome" and "dashboard placeholder" not in (x.get("measurement_definition") or "").casefold() else None for x in acounts]
                scounts=[latest_secondary.get((d["delivery_id"],req_metric)) for d in adels]
                aout=None if any(x is None or x["count"] is None for x in acounts) else sum(int(x["count"]) for x in acounts)
                anum=None if any(x is None or x["numerator"] is None for x in scounts) else sum(int(x["numerator"]) for x in scounts)
                aden=None if any(x is None or not x["denominator"] for x in scounts) else sum(int(x["denominator"]) for x in scounts)
                arate=round(100*anum/aden,2) if anum is not None and aden else None
                target_days=_window_days(req_metric)
                apartial=target_days is not None and any(x is not None and x["window_days"]<target_days for x in scounts)
                apass=None if arate is None else (arate<=limit_pct if op=="<=" else arate>=limit_pct)
                if objective=="max_confirmed_outcomes": apvalue=aout; aname="max_confirmed_outcomes"; aunit="count"
                elif objective=="net_value":
                    avalue=sum((unit_values.get(d["ad_id"],Decimal(req["outcome_value_usd"] or "0"))-per_outcome_incentive)*int((latest_outcomes.get((d["delivery_id"],req_event)) or {}).get("count") or 0)-Decimal(str(d["spend_usd"])) for d in adels)
                    apvalue=round(float(avalue),2) if aout is not None else None;aname="net_value";aunit="USD"
                else: apvalue=round(float(aspent/aout),2) if aout else None;aname="cost_per_outcome";aunit="USD"
                status="pending" if any(x is not None and x.get("count") is None for x in acounts) else ("unavailable" if aout is None else "confirmed")
                sstatus="pending" if any(x is not None and x.get("numerator") is None for x in scounts) else ("unavailable" if arate is None else ("partial_window" if apartial else "confirmed"))
                results.append({"arm_id":arm_id,"delivery_ids":[d["delivery_id"] for d in adels],"spend_usd":float(aspent),"primary":{"name":aname,"value":apvalue,"unit":aunit,"status":status,"qualifying_outcomes":aout},"secondary":{"name":req_metric,"value":arate,"unit":"percent","status":sstatus,"numerator":anum,"denominator":aden,"operator":op,"limit":limit_pct,"meets_limit":apass}})
                guardrail_text="pending" if apass is None else ("passes" if apass else "fails")
                observed.append(f"{arm_id}: spend ${aspent}, primary {aname} {apvalue if apvalue is not None else 'pending'}, {aout if aout is not None else 'pending'} qualifying outcomes, secondary {arate if arate is not None else 'pending'}% ({guardrail_text} {op} {limit_pct}%)")
            methods=[r["assignment_method"] for r in arms]
            varied=[]
            for item in sorted({r["changed_element"] for r in arms}):
                low=item.casefold()
                found=[]
                if "attachment changed from" in low or "media changed from" in low:found.append("media attachment")
                if "cta changed from" in low or "button changed from" in low or "cta label" in low and "changed" in low:found.append("CTA")
                if "added an opening line" in low or "caption adds" in low or "adds an opening line" in low:found.append("opening copy")
                if "headline changed" in low:found.append("headline")
                if found:
                    varied.extend(found)
                else:
                    change=re.search(r"changed from ([^.]+?) to ([^.]+)",item,re.I)
                    varied.append(f"{change.group(1).strip()} versus {change.group(2).strip()}" if change else item)
            for field,label in (("ad_copy","ad copy"),("cta","CTA"),("media_path","media asset")):
                values={ads_by_id[aid][field] for aids in arm_ad_ids.values() for aid in aids}
                if len(values)>1:
                    equivalent=(field=="cta" and any(x.casefold()=="cta" for x in varied)) or (field=="ad_copy" and any(x in varied for x in ("opening copy","headline","ad copy"))) or (field=="media_path" and "media attachment" in varied)
                    if not equivalent:varied.append(label)
            varied=sorted(set(varied))
            held=[]
            for item in sorted({r["held_fixed"] for r in arms}):
                fixed=re.search(r"both arms shared ([^.]+)",item,re.I)
                if fixed:
                    pieces=re.sub(r",?\s+and\s+",",",fixed.group(1)).split(",")
                    held.extend(x.strip().rstrip(".") for x in pieces if x.strip())
                else:
                    held.append(item)
            held=sorted(set(held))
            randomized=all("random" in m.casefold() and "not random" not in m.casefold() for m in methods)
            scope_ids={delivery_by_id[r["delivery_id"]]["scope_id"] for r in arms}
            scope_rows=[s for s in scopes if s["scope_id"] in scope_ids]
            mismatched=any(len({str(s[field]) for s in scope_rows})>1 for field in ("country","region","audience","platform","channel","device","os","language","age_band"))
            contaminated=any(any(term in m.casefold() for term in ("repeat subject","no shared key","no reconciled","non-random replenishment","contaminat")) for m in methods)
            if contaminated:
                interpretation="Contamination or missing identity reconciliation is documented; do not make a causal claim."
            elif not randomized:
                interpretation="Assignment was not documented as randomized; report observed arm results without a causal claim."
            elif mismatched:
                interpretation="Randomization is stated, but delivery scope dimensions differ; treat this as a full placement comparison, not an isolated creative effect."
            elif len(varied)==1:
                interpretation="Random assignment and matched delivery scope support a comparison of the single recorded variation."
            else:
                interpretation="Random assignment is documented, but the recorded changes are not isolated to one element; compare full ads only."
            comparisons.append({"status":"analyzed","comparison_id":comp_id,"arms":arm_ids,"varied":varied,"held_fixed":held,"arm_results":results,"finding":"Observed arm results: " + "; ".join(observed) + ".","interpretation":interpretation})
            evidence[comp_id]="completed comparison design and arm assignment"

    # The core rollout is deterministic. Specialized text policies are added in
    # parse/policies.py; unknown binding language will be held for review there.
    allocations: list[dict[str, Any]] = []
    left = budget
    scope_left = {s["scope_id"]: (Decimal(str(s["max_spend_usd"])) if s["max_spend_usd"] is not None else budget) for s in scopes}
    shared_left = {tuple(c["ads"]): c["amount"] for c in shared}
    candidates.sort(key=lambda x: (-x["efficiency"], -x["outcomes"], x["rate"], x["ad_id"], x["scope_id"]))
    for c in candidates:
        if left <= 0 or not c["eligible"]:
            continue
        if c["block"]:
            continue
        amount = min(left, c["cap"], scope_left[c["scope_id"]])
        for cap_ads, cap_left in shared_left.items():
            if c["ad_id"] in cap_ads:
                amount = min(amount, cap_left)
        if amount <= 0:
            continue
        allocations.append({"ad_variant_id": c["ad_id"], "scope": {"scope_id": c["scope_id"]}, "allocation_usd": int(amount) if amount == amount.to_integral_value() else float(amount)})
        left -= amount
        scope_left[c["scope_id"]] -= amount
        for cap_ads in shared_left:
            if c["ad_id"] in cap_ads:
                shared_left[cap_ads] -= amount
        c["allocated"] = amount

    # Complete-block policy: one indivisible reservation, no fractional spend.
    blocks = [c for c in candidates if c["eligible"] and c["block"]]
    if blocks:
        for c in blocks:
            term = c["cap"]
            if term <= budget and c["cap"] >= term:
                c["block_price"] = term
        feasible = [c for c in blocks if c.get("block_price") and c["block_price"] <= budget]
        if feasible:
            projections = []
            for c in feasible:
                observed_spend = Decimal(str(next(m["spend_usd"] for m in metric_entries if m["ad_variant_id"] == c["ad_id"] and m["scope"]["scope_id"] == c["scope_id"])))
                projected = int((c["block_price"] * Decimal(c["outcomes"]) / observed_spend).to_integral_value(rounding=ROUND_FLOOR))
                value = Decimal(projected) * (c["unit_value"] - per_outcome_incentive) - c["block_price"]
                has_capacity = c["remaining_capacity"] is None or projected <= int(c["remaining_capacity"])
                if has_capacity and (objective != "net_value" or value > 0):
                    c["projected_outcomes"] = projected
                    c["projected_net_value_usd"] = float(value)
                    projections.append(c)
            if projections:
                if objective == "net_value":
                    selected = sorted(projections, key=lambda c: (-c["projected_net_value_usd"], -c["projected_outcomes"], c["ad_id"]))[0]
                else:
                    selected = sorted(projections, key=lambda c: (-c["projected_outcomes"], -c["efficiency"], c["ad_id"]))[0]
                price = selected["block_price"]
                allocations = [{"ad_variant_id": selected["ad_id"], "scope": {"scope_id": selected["scope_id"]}, "allocation_usd": int(price) if price == price.to_integral_value() else float(price)}]
                left = budget - price
                projection={"qualifying_outcomes": selected["projected_outcomes"], "status": "projected"}
                if objective=="net_value":projection["net_value_usd"]=selected["projected_net_value_usd"]
                next(m for m in metric_entries if m["ad_variant_id"] == selected["ad_id"] and m["scope"]["scope_id"] == selected["scope_id"])["projection"] = projection

    decision_notes=[]
    qlower=req["question"].casefold()
    allow_test=True
    condition=re.search(r"only if.{0,80}current cohort has a settled count of zero",req["question"],re.I)
    if condition:
        named=re.findall(r"ad_\d+",req["question"])
        cohort=[d for d in deliveries if not named or d["ad_id"] in named]
        counts=[latest_outcomes.get((d["delivery_id"],req_event)) for d in cohort]
        if not counts or any(x is None or x["count"] is None for x in counts):
            allow_test=False
            review.append("settled-zero test condition could not be evaluated; test withheld")
        else:
            cohort_count=sum(int(x["count"]) for x in counts)
            if cohort_count != 0:
                allow_test=False
                review=[x for x in review if x!="conditional funding rule"]
                review=[x for x in review if x!="test design or feasibility"]
                decision_notes.append("The follow-up test was not proposed because the settled current cohort count is nonzero")
            else:
                review=[x for x in review if x!="conditional funding rule"]

    proposal=propose_test(req,limits,left,brief) if allow_test else None
    if proposal:
        comparisons.append(proposal)
        q=req["question"].casefold()
        needs_cost=any(x in q for x in ("per arm","setup fee","setup charge","test cost","cost of both"))
        needs_timing=any(x in q for x in ("result date","review date","deadline support","in time","fits the deadline","deadline for the result"))
        if needs_cost and "estimated_cost_usd" not in proposal:
            review.append("test quote cost could not be parsed")
        elif needs_timing and proposal.get("fits_deadline") is None:
            review.append("test timing could not be established")
        else:
            review=[x for x in review if x not in ("test design or feasibility","test or comparison analysis")]

    benchmark,benchmark_refs=assess_benchmark(repo,req,[s for s in scopes if s["eligible"]==1])
    if benchmark:
        comparisons.append(benchmark)
        evidence.update(benchmark_refs)
        decision_notes.append(benchmark["finding"])
        review=[x for x in review if x!="benchmark comparability"]

    if "which breakdown" in qlower or "breakdown matters" in qlower:
        by_ad=defaultdict(list)
        for m in metric_entries:
            if m["primary"]["status"]=="confirmed" and m["secondary"]["meets_limit"] is True:
                by_ad[m["ad_variant_id"]].append(m)
        repeated=sorted((k,v) for k,v in by_ad.items() if len({x["scope"]["scope_id"] for x in v})>1)
        dimensions=("region","country","audience","platform","channel","device","os","language","age_band")
        if repeated:
            ad_id,items=max(repeated,key=lambda x:len({m["scope"]["scope_id"] for m in x[1]}))
            used_scopes=[next(s for s in scopes if s["scope_id"]==m["scope"]["scope_id"]) for m in items]
            changed=[(d,sorted({str(s[d]) for s in used_scopes})) for d in dimensions if len({str(s[d]) for s in used_scopes})>1]
            if changed:
                names=[x[0] for x in changed]
                detail=", ".join(f"{d} ({' vs '.join(vals)})" for d,vals in changed[:2])
                decision_notes.append(f"The useful delivery breakdown for {ad_id} is {detail}; multiple scope dimensions vary, so this supports placement comparison rather than a causal claim")
            else:
                decision_notes.append(f"The repeated eligible delivery for {ad_id} has no varying scope dimension in the available records")
            review=[x for x in review if x!="delivery-dimension analysis"]
        else:
            review.append("no same-ad eligible scope pair supports a delivery breakdown")

    asks_video_opening="opening" in qlower and ("timestamp" in qlower or "opening-shot" in qlower or "opening shot" in qlower)
    if asks_video_opening and dids:
        marks=",".join("?" for _ in dids)
        segment_rows=repo.rows("segments",f"SELECT * FROM video_segment_metrics WHERE reported_on<=? AND delivery_id IN ({marks}) AND cta_clicks IS NOT NULL AND playbacks_at_start>0 ORDER BY segment_report_id",(as_of,*dids))
        measured=[]
        for seg in segment_rows:
            d=next((x for x in deliveries if x["delivery_id"]==seg[1]),None)
            if d and ads_by_id[d["ad_id"]]["media_path"].casefold().endswith(".mp4"):
                measured.append((seg[6]/seg[4],seg,d))
        if measured:
            rate,seg,d=max(measured,key=lambda x:(x[0],x[1][0]))
            start=f"{int(seg[2])//60000:02}:{(int(seg[2])//1000)%60:02}"
            end=f"{int(seg[3])//60000:02}:{(int(seg[3])//1000)%60:02}"
            creative_recommendations.append({"ad_variant_id":d["ad_id"],"element":"video opening","proposed_change":"Test opening with footage from this high-engagement segment; keep the remaining cut and offer fixed.","reference":f"{start}–{end}","reason":f"The segment recorded {seg[6]} CTA clicks from {seg[4]} playbacks at its start ({rate*100:.2f} per 100). Segment engagement guides a test and does not establish funding efficiency.","source_id":seg[0]})
            evidence[seg[0]]="video segment time bounds and CTA clicks per playback"
            review=[x for x in review if x!="creative or media inspection"]
        else:
            review.append("video opening request has no settled segment diagnostic")

    review = list(dict.fromkeys(review))
    return {"case_id": cid, "allocations": allocations, "unallocated": int(left) if left == left.to_integral_value() else float(left), "metrics": metric_entries, "creative_recommendations":creative_recommendations, "comparisons": comparisons, "evidence": [{"source_id": k, "detail": v} for k, v in sorted(evidence.items())], "needs_review": bool(review), "review_reasons": list(dict.fromkeys(review)), "decision_notes": decision_notes}
