from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any


def _intent(question: str) -> bool:
    q=question.casefold()
    return any(x in q for x in ("propose a test", "recommend a test", "follow-up creative test", "follow up test", "test slot", "a/b test", "ab test", "opening-shot test", "opening shot test", "test next", "what should happen to the test", "recommend a comparison", "propose a comparison"))


def _variation(question: str) -> str:
    patterns=[
        (r"opening[- ]shot test", "opening shot"),
        (r"text-only a/b test for the ([^.,]+)", ""),
        (r"test that (?:gives|shows) (.+?)(?:\.|,)",""),
        (r"test (?:a|the) ([^.,]+?)(?:\s+while|\s+and|\.|,)",""),
        (r"test of the ([^.,]+)",""),
    ]
    q=question.casefold()
    for pattern,prefix in patterns:
        m=re.search(pattern,q,re.I)
        if m:
            val=(m.group(1).strip() if m.lastindex else prefix)
            if val:return val
    if "size cue" in q:return "timing of the size cue"
    if "opening" in q:return "video opening"
    if "text-only" in q or "text only" in q:return "prompt wording"
    return "one headline or opening element"


def _date_in_text(text: str, year: int, as_of: str) -> date | None:
    iso=re.search(r"start(?: date)?(?: is|:)?\s+(\d{4}-\d{2}-\d{2})",text,re.I)
    if iso:return date.fromisoformat(iso.group(1))
    match=re.search(r"(?:start(?: date)?(?: is)?\s+)?(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})(?:,?\s+(\d{4}))?",text,re.I)
    if not match:return None
    y=int(match.group(3) or year)
    result=date(y,datetime.strptime(match.group(1),"%B").month,int(match.group(2)))
    cutoff=date.fromisoformat(as_of)
    if not match.group(3) and result<cutoff:
        result=date(y+1,result.month,result.day)
    return result


def propose_test(req: dict[str,str], limit_rows: list[dict[str,Any]], remaining: Decimal, brief: str | None) -> dict[str,Any] | None:
    question=req["question"]
    if not _intent(question):return None
    variation=_variation(question)
    q=question.casefold()
    timing_requested=any(x in q for x in ("result date","review date","deadline support","in time","fits the deadline","deadline for the result"))
    if "text-only" in q or "text only" in q:
        arms=["current text-only version","revised text-only version"]
    elif "size cue" in q:
        arms=["current size-cue timing","size cue shown earlier"]
    elif "opening" in q:
        arms=["current opening","proposed opening edit"]
    else:
        named=re.findall(r"ad_\d+",question)
        arms=[f"current {named[0]} version",f"revised {named[0]} version"] if named else ["current approved version","proposed variant"]
    change=variation[:1].upper()+variation[1:]
    proposal={"status":"proposed","comparison_id":None,"arms":arms,"varied":[change],"held_fixed":["eligible audience","market and placement","offer","CTA","spend per arm"],"decision_rule":f"Switch only if the primary metric ({req['objective']}) improves and {req['secondary_metric']} remains {req['secondary_operator']} {req['secondary_limit_pct']}% after both arms settle."}

    texts=[question]+[r["reason"] for r in limit_rows]
    all_text="\n".join(texts)
    per_arm=None
    for pattern in (r"\$(\d+(?:\.\d+)?)\s+(?:of media )?per arm",r"per-arm media (?:floor|is) \$(\d+(?:\.\d+)?)",r"media is \$(\d+(?:\.\d+)?) per arm"):
        m=re.search(pattern,all_text,re.I)
        if m:per_arm=Decimal(m.group(1));break
    setup=Decimal("0")
    m=re.search(r"(?:one-time |one[- ]time )?\$(\d+(?:\.\d+)?)\s+(?:one-time )?(?:setup fee|setup charge|once)",all_text,re.I)
    if m:setup=Decimal(m.group(1))
    elif re.search(r"setup is \$(\d+(?:\.\d+)?) once",all_text,re.I):setup=Decimal(re.search(r"setup is \$(\d+(?:\.\d+)?) once",all_text,re.I).group(1))
    if re.search(r"no setup (?:charge|fee)",all_text,re.I):setup=Decimal("0")

    required=available=daily=review_days=None
    m=re.search(r"(?:must book|takes|needs)\s+(\d+)\s+(?:distinct |unique )?(?:eligible )?(?:recipients|people|users)",all_text,re.I)
    if m:required=int(m.group(1))
    m=re.search(r"(\d+) available per arm",all_text,re.I)
    if m:available=int(m.group(1))
    m=re.search(r"(?:room to )?assign\s+(\d+) per arm (?:per|each) day|(?:delivers|assigns)\s+(\d+) per arm (?:per|each) day",all_text,re.I)
    if m:daily=int(next(x for x in m.groups() if x))
    m=re.search(r"allow\s+(\w+) days? after delivery",all_text,re.I)
    if m:
        word=m.group(1).casefold();review_days=int(word) if word.isdigit() else {"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7}.get(word)
    start=_date_in_text(all_text,int(req["as_of"][:4]),req["as_of"])
    if per_arm is not None:
        total=2*per_arm+setup
        test_allowance=remaining
        if brief:
            m=re.search(r"testing allowance\D{0,30}(?:USD\s*)?\$?(\d+(?:\.\d+)?)",brief,re.I)
            if m:test_allowance=min(test_allowance,Decimal(m.group(1)))
        proposal.update({"estimated_cost_usd":float(total),"available_for_test_usd":float(test_allowance),"fits_budget":total<=test_allowance,"media_per_arm_usd":float(per_arm),"setup_fee_usd":float(setup)})
    if required is not None:proposal["required_recipients_per_arm"]=required
    if available is not None:
        proposal["available_recipients_per_arm"]=available
        proposal["fits_recipients"]=required<=available if required is not None else None
    if daily is not None:proposal["daily_assignment_per_arm"]=daily
    if review_days is not None:proposal["review_days"]=review_days
    if start is not None:proposal["start_date"]=start.isoformat()
    if start is not None and required is not None and daily and review_days is not None:
        delivery_days=math.ceil(required/daily)
        result=start+timedelta(days=delivery_days+review_days)
        proposal["delivery_days"]=delivery_days;proposal["result_date"]=result.isoformat()
        if timing_requested and req.get("decision_deadline"):
            proposal["fits_deadline"]=result.isoformat()<=req["decision_deadline"]
    elif timing_requested and req.get("decision_deadline"):
        proposal["fits_deadline"]=None
    return proposal
